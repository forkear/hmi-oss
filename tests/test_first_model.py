"""Instalar sin modelo: se nota, y el primero que sirve queda puesto; el de esta misma máquina se elige, se baja y se cuenta."""

import dataclasses
import hashlib
import http.server
import json
import threading
import time

import pytest
import yaml

from hmi import local_model as L, main_model as M, model_access as A, model_fetch as F, nodes as N, stack_init, system
from hmi.installer import from_answers
from hmi.users import UserStore


@pytest.fixture
def home(tmp_path, monkeypatch):
    s = dataclasses.replace(M.settings, hermes_home=tmp_path / "hermes", stack=True)
    for mod in (M, N, A, L, system):
        monkeypatch.setattr(mod, "settings", s)
    monkeypatch.setattr("hmi.sandbox_setup.settings", s)
    monkeypatch.setenv("HMI_OPENCODE_CONFIG", str(tmp_path / ".config/opencode/opencode.json"))
    return tmp_path


def test_installs_without_a_model(home):
    (home / "r.yaml").write_text("nombre: Aurora\nusuario: ana\ncontrasena: provisoria-1\nprovisoria: true\n")
    assert from_answers(home, home / "r.yaml") == 0
    assert M.missing()
    assert N._discovered() == []                              # no aparece un servidor que no existe
    cfg = json.loads((home / ".config/opencode/opencode.json").read_text())
    assert "model" not in cfg and "provider" not in cfg
    store = UserStore(home / "data" / "users.json")
    assert store.get("ana")["temporary"] is True
    store.set_password("ana", "otra-clave-9")
    assert "temporary" not in store.get("ana")


def test_a_real_model_is_not_missing(home):
    stack_init.init(home, name="Aurora", url="http://gpu:8080/v1", model="qwen", pw="clave-larga", owner="ana")
    assert not M.missing() and [n.url for n in N._discovered()][0] == "http://gpu:8080/v1"


def test_picks_the_first_that_works():
    small = N.Node(id="a", url="u1", ok=True, models=["chico"], info={"chico": {"context": 8192}})
    big = N.Node(id="b", url="u2", ok=True, models=["mudo", "bueno"], info={"mudo": {"tools": False}, "bueno": {"context": 65536}})
    good, why = M.pick([small, big])
    assert [(n.url, m) for n, m in good] == [("u2", "bueno")] and why == ""
    good, why = M.pick([small])
    assert good == [] and "8K" in why


def test_agents_reach_a_server_added_later(home, monkeypatch):
    stack_init.init(home, name="A", url="http://192.168.1.30:8080/v1", model="qwen", pw="clave-larga", owner="ana")
    assert A.sync() and A.listed() == ["192.168.1.30:8080"] and not A.sync()
    assert N.reachable("http://192.168.1.31:8080/v1") is False
    p = home / ".config/opencode/opencode.json"
    cfg = json.loads(p.read_text())
    cfg["provider"]["otro"] = {"options": {"baseURL": "http://192.168.1.31:8080/v1"}}
    cfg["provider"]["nube"] = {"options": {"baseURL": "https://1.1.1.1/v1"}}
    p.write_text(json.dumps(cfg))
    assert A.sync() and N.reachable("http://192.168.1.31:8080/v1") is True
    assert A.listed() == ["192.168.1.30:8080", "192.168.1.31:8080"]          # lo de internet no hace falta abrirlo


def test_which_version_fits():
    def v(gpu, ram):
        p = F.choose(gpu * 1024, ram * 1024)
        return p and p["version"]
    assert v(24, 32) == "UD-IQ4_XS" and v(24, 8) == "UD-IQ4_XS"
    assert v(32, 32) == "UD-Q4_K_XL" and v(48, 64) == "UD-Q6_K"
    assert v(16, 32) == "UD-IQ4_XS" and v(12, 16) == "UD-IQ2_S"
    assert v(4, 64) is None                                                  # chica: no se promete lo que no anda
    assert F.choose(8 * 1024, 8 * 1024)["model"] == F.choose(6 * 1024, 16 * 1024)["model"] == "Qwen3.5-4B"
    p = F.choose(24 * 1024, 32 * 1024)
    assert int(p["args"][p["args"].index("-c") + 1]) // int(p["args"][p["args"].index("-np") + 1]) >= M.MIN_CONTEXT
    assert "-ot" not in p["args"] and "-ngl" not in p["args"]


DATA = b"x" * 3_000_000


@pytest.fixture
def web():
    asked = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            start = int((self.headers.get("Range") or "bytes=0-")[6:-1])
            asked.append(start)
            self.send_response(206 if start else 200)
            self.end_headers()
            self.wfile.write(DATA[start:start + (1_000_000 if len(asked) == 1 else 9_999_999)])       # la primera vez se corta

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/x", asked
    srv.shutdown()


def test_a_cut_download_goes_on_where_it_was(home, web, monkeypatch):
    url, asked = web
    d = home / "modelo"
    d.mkdir()
    monkeypatch.setattr(F, "DIR", d)
    monkeypatch.setattr(F, "MARGIN", 0)
    seen = []
    monkeypatch.setattr(F.time, "sleep", lambda s: seen.append(L.state()))
    p = {"model": "M", "version": "v", "args": [], "files": [{"name": "m.gguf", "url": url, "size": len(DATA), "sha256": hashlib.sha256(DATA).hexdigest()}]}
    F.download(p)
    assert (d / "m.gguf").read_bytes() == DATA and asked == [0, 1_000_000]
    assert seen[0]["status"] == "esperando" and seen[0]["done"] == 1_000_000 and seen[0]["total"] == 3_000_000


def test_no_room_says_how_much(home, monkeypatch):
    d = home / "modelo"
    d.mkdir()
    monkeypatch.setattr(F, "DIR", d)

    def look(s):
        st = L.state()
        assert st["status"] == "fallo" and "GB" in st["message"]
        (d / "reintentar").touch()
    monkeypatch.setattr(F.time, "sleep", look)
    with pytest.raises(SystemExit):
        F.download({"model": "M", "version": "v", "args": [], "files": [{"name": "m", "url": "x", "size": 10**16, "sha256": ""}]})


def test_state_is_quiet_without_a_card(home):
    assert L.state()["status"] == ""
    (home / "modelo").mkdir()
    (home / "modelo" / "estado").write_text(f"situacion=no\ncuando={int(time.time())}\n")
    assert L.state()["status"] == ""
    (home / "modelo" / "estado").write_text("situacion=falta\n")
    assert "instalar-placa.sh" in L.state()["message"]
