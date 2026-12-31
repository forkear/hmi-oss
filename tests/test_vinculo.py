"""Conectar Infra con el código corto o su QR: la puerta de verdad (casa/puerta.py) y HMI de verdad (hmi/casa.py), por HTTPS."""

import asyncio
import json
import re
import socket
import threading
import time

import pytest

from casa import puerta, vinculo
from hmi import casa
from hmi.config import settings


@pytest.fixture
def infra(tmp_path, monkeypatch, request):
    home = tmp_path / "infra"
    for d in ("puerta", "publico"):
        (home / d).mkdir(parents=True)
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    p = home / "puerta"
    for k, v in {"HOME": home, "API": port, "PUERTOS": "0-0", "IA": 0, "DOMINIO": "", "CERT": p / "server.crt", "KEY": p / "server.key", "VINCULO": p / "vinculo.json",
                 "CONECTADA": p / "conectada", "freno": puerta.Freno()}.items():
        monkeypatch.setattr(puerta, k, v)
    (tmp_path / "data").mkdir()
    for k, v in {"data_dir": tmp_path / "data", "cert_file": tmp_path / "nada" / "x.crt"}.items():
        was = getattr(settings, k)
        object.__setattr__(settings, k, v)
        request.addfinalizer(lambda k=k, was=was: object.__setattr__(settings, k, was))
    puerta.certificado()
    puerta.clave()
    loop = asyncio.new_event_loop()
    task = loop.create_task(puerta.servir())

    def run():
        try:
            loop.run_until_complete(task)
        except asyncio.CancelledError:
            pass
    t = threading.Thread(target=run, daemon=True)
    t.start()
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), 1).close()
            break
        except OSError:
            time.sleep(0.05)
    yield f"127.0.0.1:{port}"
    loop.call_soon_threadsafe(task.cancel)
    t.join(5)


def fp():
    return puerta.texto_clave().rpartition(".")[2]


def qr(address):
    return vinculo.texto_qr("127.0.0.1", int(address.rpartition(":")[2]), puerta.codigo_para_mostrar(), fp())


def test_escanear_conecta_y_el_codigo_no_sirve_dos_veces(infra):
    text = qr(infra)
    assert casa.unasked()
    casa.connect(text, "")
    d = casa.houses()[0]
    assert d["url"] == f"https://{infra}" and f"{d['key']}.{d['fp']}" == puerta.texto_clave() and not casa.unasked()
    assert puerta.CONECTADA.exists() and not puerta.VINCULO.exists()       # la pantalla de Infra deja de mostrarlo
    casa.forget("casa")
    with pytest.raises(casa.CasaError, match="ya se usó"):
        casa.connect(text, "")
    assert not casa.houses()


def test_a_mano_como_lo_escriba(infra):
    c = puerta.codigo_para_mostrar()
    assert puerta.codigo_para_mostrar() == c                       # volver a mirar la pantalla no lo cambia
    casa.connect(infra, f" {c[:4].lower()} - {c[4:].lower()} ", "Garaje")
    assert casa.houses()[0]["name"] == "Garaje"


def test_la_clave_larga_sigue_sirviendo(infra):
    casa.connect(infra, puerta.texto_clave())
    assert casa.houses()


def test_vence(infra):
    c = puerta.codigo_para_mostrar()
    puerta.VINCULO.write_text(json.dumps({"codigo": c, "vence": time.time() - 1}))
    with pytest.raises(casa.CasaError):
        casa.connect(infra, c)
    puerta.VINCULO.write_text(json.dumps({"codigo": c, "vence": time.time() + 600}))
    assert puerta.codigo_para_mostrar() != c                       # le quedaba poco: se muestra otro


def test_adivinar_se_frena(infra):
    c = puerta.codigo_para_mostrar()
    bad = "22222222" if c != "22222222" else "33333333"
    for _ in range(5):
        with pytest.raises(casa.CasaError, match="Ese código no es"):
            casa.connect(infra, bad)
    with pytest.raises(casa.CasaError, match="Demasiados intentos"):
        casa.connect(infra, c)
    assert puerta.codigo_vigente() == c and not casa.houses()


def test_dos_a_la_vez_entra_una(infra, monkeypatch):
    c, out = puerta.codigo_para_mostrar(), []
    monkeypatch.setattr(casa, "_save", lambda all_: None)

    def one():
        try:
            casa.connect(infra, c)
            out.append(True)
        except casa.CasaError:
            out.append(False)
    ts = [threading.Thread(target=one) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(out) == [False, False, False, True]


def test_otra_maquina_en_el_medio_no_engana(infra, monkeypatch):
    text = qr(infra)
    other = text[:-32] + "0" * 32
    with pytest.raises(casa.CasaError, match="no es la Infra del QR"):
        casa.connect(other, "")
    # a mano no hay huella para comparar: quien se mete recibe una prueba atada a la suya, que a la Infra de verdad no le sirve
    c = puerta.codigo_vigente()
    real = casa._peer
    monkeypatch.setattr(casa, "_peer", lambda h, p: (real(h, p)[0], "f" * 32))
    with pytest.raises(casa.CasaError, match="Ese código no es"):
        casa.connect(infra, c)
    assert puerta.codigo_vigente() == c


def test_quien_no_sabe_el_codigo_no_se_hace_pasar_por_infra(infra, monkeypatch):
    c = puerta.codigo_para_mostrar()
    real = vinculo.prueba
    monkeypatch.setattr(vinculo, "prueba", lambda code, h, who, *a: "0" * 64 if who == "infra" and threading.current_thread() is not threading.main_thread() else real(code, h, who, *a))
    with pytest.raises(casa.CasaError, match="no es tu Infra"):
        casa.connect(infra, c)
    assert not casa.houses()


def test_el_qr_con_la_camara_comun_explica(infra):
    import httpx
    r = httpx.get(qr(infra), verify=False, trust_env=False)
    assert r.status_code == 200 and "Más → Servidores" in r.text and puerta.codigo_vigente() not in r.text.replace("-", "")


def test_el_dibujo_se_puede_leer():
    segno = pytest.importorskip("segno")
    text = vinculo.texto_qr("192.168.100.150", 8490, "K7M49TXQ", "a1" * 16)
    rows = [re.sub(r"\x1b\[[0-9;]*m", "", x) for x in vinculo.dibujo(text).split("\n")]
    assert len(set(map(len, rows))) == 1 and len(rows[0]) <= 40 and len(rows) <= 20      # entra en una pantalla chica
    px = [[ch in a for ch in row] for row in rows for a in ("█▀", "█▄")]
    want = [[not x for x in r] for r in segno.make(text, error="l", micro=False).matrix]
    assert [r[2:-2] for r in px[2:2 + len(want)]] == want
    big = [[(int(c), len(s) // 2) for c, s in re.findall(r"\x1b\[(4[07])m( +)", x)] for x in vinculo.dibujo(text, True).split("\n")]
    assert [[c == 47 for c, n in r for _ in range(n)][2:-2] for r in big][2:-2] == want
    assert vinculo.leer_qr(text) == ("https://192.168.100.150:8490", "K7M49TXQ", "a1" * 16)


@pytest.mark.parametrize("t", ["", "https://x", "K7M4-9TX", "K7M4-9TXQQ", "K7M4-9TX0", "WIFI:S:casa;;", "https://1.2.3.4:8490/v/K7M49TXQ/zz"])
def test_lo_que_no_es(t):
    assert not vinculo.limpio(t) and vinculo.leer_qr(t) is None


def test_ahora_no(infra):
    casa.later()
    assert not casa.unasked()
