"""El doble factor: los códigos, los de respaldo, el ingreso y ./hmictl doble-factor."""
import base64
import time

import pytest
from fastapi.testclient import TestClient

from hmi import twofactor as F
from hmi.auth import LoginLimiter, SessionStore
from hmi.users import UserError, UserStore

PW = "clave-larga-1"


def now(secret, off=0):
    return F.code_at(secret, int(time.time()) // F.STEP + off)


def test_los_codigos_son_los_de_la_norma():
    secret = base64.b32encode(b"12345678901234567890").decode()                 # RFC 6238, apéndice B
    for t, code in ((59, "287082"), (1111111109, "081804"), (2000000000, "279037"), (20000000000, "353130")):
        assert F.code_at(secret, t // 30) == code


def test_el_enlace_y_el_qr():
    s = F.setup("ana", "hmi.casa", fresh=True)
    key = s["key"].replace(" ", "")
    assert s["uri"].startswith("otpauth://totp/HMI%20hmi.casa:ana?") and f"secret={key}" in s["uri"] and "issuer=HMI%20hmi.casa" in s["uri"]
    assert F.setup("ana", "hmi.casa")["key"] == s["key"] and F.waiting("ana") == key                # la misma hasta confirmar
    segno = pytest.importorskip("segno")
    dark = sum(sum(r) for r in segno.make(s["uri"], error="m", micro=False).matrix)
    import re
    assert sum(int(n) for n in re.findall(r"M\d+ \d+h(\d+)", s["qr"]["path"])) == dark


@pytest.fixture
def store(tmp_path):
    u = UserStore(tmp_path / "users.json")
    u.add("ana", PW, "dueno", "Ana")
    return u


def test_activar_usar_y_quitar(store):
    secret = F.new_secret()
    with pytest.raises(UserError):
        store.tfa_on("ana", secret, "000000" if now(secret) != "000000" else "000001")
    assert not store.two_factor("ana")["on"]                                   # un código malo no lo deja a medias
    backups = store.tfa_on("ana", secret, now(secret, -1))
    assert len(set(backups)) == F.BACKUPS and backups[0] not in store.path.read_text()
    code = now(secret)
    assert store.tfa_check("ana", f"{code[:3]} {code[3:]}") and not store.tfa_check("ana", code)     # el mismo no sirve dos veces
    assert not store.tfa_check("ana", now(secret, -5)) and not store.tfa_check("ana", "")
    assert store.tfa_check("ana", backups[0].upper()) and not store.tfa_check("ana", backups[0])
    assert store.two_factor("ana")["left"] == F.BACKUPS - 1
    assert secret not in str(store.listing()) and secret not in str(store.get("ana")) and store.listing()[0]["two_factor"] == "on"
    store.tfa_off("ana", ask=True, close=True)
    assert store.two_factor("ana") == {"on": False, "ask": True, "since": 0, "left": 0}


def test_quitarlo_desde_afuera_cierra_las_sesiones(store, tmp_path):
    s = SessionStore(tmp_path / "s.json", 30)
    s.cut = store.cut
    t = s.create("x", "ana")
    assert s.valid(t)
    UserStore(store.path).tfa_off("ana", close=True)                           # otro proceso, el mismo archivo
    assert not s.valid(t) and s.valid(s.create("x", "ana"))


@pytest.fixture
def web(store, tmp_path, monkeypatch):
    from hmi import app as A
    s = SessionStore(tmp_path / "s.json", 30)
    s.cut = store.cut
    for k, v in {"users": store, "sessions": s, "limiter": LoginLimiter(), "codes": LoginLimiter()}.items():
        monkeypatch.setattr(A, k, v)

    async def quick(_):
        return None
    monkeypatch.setattr(A.asyncio, "sleep", quick)
    c = TestClient(A.app, base_url="https://hmi.casa")
    c.go = lambda code="", pw=PW: c.post("/api/login", json={"username": "ana", "password": pw, "code": code}, headers={"origin": "https://hmi.casa"})
    return c


def test_el_ingreso_pide_el_codigo(web, store):
    assert web.go().status_code == 200
    secret = F.new_secret()
    backups = store.tfa_on("ana", secret, now(secret, -1))
    web.cookies.clear()
    r = web.go()
    assert r.status_code == 401 and r.json() == {"error": "code"} and not web.cookies
    assert web.go(pw="otra-cosa").json()["error"] == "invalid"                 # sin la contraseña no cuenta que tiene doble factor
    assert web.go("000000" if now(secret) != "000000" else "000001").json()["error"] == "bad_code" and not web.cookies
    assert web.go(now(secret)).status_code == 200 and web.cookies
    web.cookies.clear()
    assert web.go(backups[0]).status_code == 200


def test_probar_codigos_se_frena_por_cuenta(web, store, monkeypatch):
    from hmi import app as A
    secret = F.new_secret()
    store.tfa_on("ana", secret, now(secret, -1))
    for _ in range(5):
        monkeypatch.setattr(A, "limiter", LoginLimiter())                      # cada vez desde otra dirección
        assert web.go("999999" if now(secret) != "999999" else "999998").status_code == 401
    monkeypatch.setattr(A, "limiter", LoginLimiter())
    assert web.go(now(secret)).status_code == 429                              # ni con el bueno, hasta que pase el rato


def test_se_lo_piden_y_lo_asocia_al_entrar(web, store):
    store.tfa_off("ana", ask=True, close=True)
    r = web.go().json()
    assert r["error"] == "enroll" and r["setup"]["uri"].startswith("otpauth://") and not web.cookies
    bad = web.go("abc").json()
    assert bad["error"] == "bad_code" and bad["message"]
    key = r["setup"]["key"].replace(" ", "")
    done = web.go(now(key)).json()
    assert done["ok"] and len(done["backups"]) == F.BACKUPS and store.two_factor("ana")["on"]


def test_el_comando(store, monkeypatch, capsys):
    import dataclasses

    import server
    from hmi import config
    monkeypatch.setattr(config, "settings", dataclasses.replace(config.settings, data_dir=store.path.parent))
    secret = F.new_secret()
    store.tfa_on("ana", secret, now(secret))
    assert server.two_factor("", "") == 0 and "ana" in capsys.readouterr().out
    assert server.two_factor("remove", "nadie") == 1
    assert server.two_factor("remove", "ANA") == 0 and not store.two_factor("ana")["on"]
    assert server.two_factor("require", "ana") == 0 and store.two_factor("ana")["ask"]
