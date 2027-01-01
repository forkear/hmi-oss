"""Vista previa de proyectos: nombres, pases firmados y qué archivos se sirven."""

import asyncio
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from hmi import preview as V
from hmi import projects as P


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    P.create("Juego")
    base = tmp_path / "equipo" / "proyectos" / "juego"
    (base / "index.html").write_text("<h1>juego</h1>")
    (base / ".env").write_text("SECRETO=1")
    return base


def test_host_names():
    assert V.slug_from_host("p-sokoban.miservidor.lan") == "sokoban"
    assert V.slug_from_host("P-Sokoban.miservidor.lan:443") == "sokoban"
    for bad in ("aurora.miservidor.lan", "p-.miservidor.lan", "p-x.otro.lan", "p-a.b.miservidor.lan", "p-../x.miservidor.lan"):
        assert V.slug_from_host(bad) is None


def test_session_hosts():
    t = "ab" * 9
    assert V.parse_host(f"p-juego--{t}.miservidor.lan") == ("juego", t)
    assert V.parse_host("p-juego.miservidor.lan") == ("juego", "")
    assert V.parse_host("p-a--b.miservidor.lan") == (None, "")
    longest = V.host_for("x" * 40, t)
    assert len(longest.split(".")[0]) <= 63                        # límite de DNS


def test_serving_needs_a_session_and_hides_secrets(home, tmp_path, monkeypatch):
    V.sessions.items = {}
    monkeypatch.setattr(V.sessions, "_save", lambda: None)
    assert TestClient(V.app, base_url="https://p-juego.miservidor.lan").get("/").status_code == 401
    url = V.open_url("juego")
    host = url.split("//")[1].split("/")[0]
    c = TestClient(V.app, base_url=f"https://{host}")
    r = c.get("/")
    assert r.status_code == 200 and r.text == "<h1>juego</h1>"
    assert "set-cookie" not in r.headers                           # sin cookies
    assert c.get("/.env").status_code == 404
    assert c.get("/.git/config").status_code == 404
    assert "frame-ancestors" in r.headers["content-security-policy"]
    token = host.split("--")[1].split(".")[0]
    assert TestClient(V.app, base_url=f"https://p-otro--{token}.miservidor.lan").get("/").status_code == 404
    fake = "0" * V.TOKEN_LEN
    assert TestClient(V.app, base_url=f"https://p-juego--{fake}.miservidor.lan").get("/").status_code == 401
    V.sessions.items[token]["e"] = 1                               # vencida
    assert c.get("/").status_code == 401


def test_describe_kinds(home):
    assert V.describe("juego")["kind"] == "static"
    (home / "hmi-preview.json").write_text('{"command": "python3 app.py"}')
    d = V.describe("juego")
    assert d["kind"] == "server" and d["running"] is False


def test_server_app_with_setup_and_port(home, tmp_path):
    """Una app con servidor: la preparación corre una vez (y de nuevo si cambian las dependencias) y el
    comando recibe el puerto por $PORT."""
    import json
    import socket
    import sys
    P.create("Con servidor")
    base = P.path_of("con-servidor")
    (base / "server.py").write_text(
        "import sys, http.server, socketserver\n"
        "port = int(sys.argv[1])\n"
        "socketserver.TCPServer(('127.0.0.1', port), http.server.SimpleHTTPRequestHandler).serve_forever()\n")
    (base / "requirements.txt").write_text("nada\n")
    (base / "hmi-preview.json").write_text(json.dumps({
        "setup": "echo x >> .preparado", "command": f"{sys.executable} server.py $PORT", "ready_timeout": 20}))
    runner = V.Runner()

    async def go():
        st = await runner.start("con-servidor")
        assert st["running"]
        with socket.create_connection(("127.0.0.1", st["port"]), timeout=3):
            pass
        await runner.stop("con-servidor")
        await runner.start("con-servidor")                  # sin cambios: no se prepara de nuevo
        await runner.stop("con-servidor")
        (base / "requirements.txt").write_text("otra cosa\n")
        await runner.start("con-servidor")                  # cambiaron las dependencias: se prepara
        await runner.stop("con-servidor")
    asyncio.run(go())
    assert (base / ".preparado").read_text().count("x") == 2
    assert "preparación" in runner.tail("con-servidor")


def test_failed_setup_is_reported(home):
    import json
    P.create("Falla")
    (P.path_of("falla") / "hmi-preview.json").write_text(json.dumps({"setup": "exit 3", "command": "true"}))
    with pytest.raises(RuntimeError, match="preparación"):
        asyncio.run(V.Runner().start("falla"))


def test_websocket_passes_through(home):
    """Los WebSocket de la app pasan por la vista previa (con la sesión del proyecto)."""
    import threading
    import time
    import websockets.sync.server as ws_server
    srv = ws_server.serve(lambda c: [c.send(f"eco:{m}") for m in c], "127.0.0.1", 0)
    port = srv.socket.getsockname()[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    class Proc:
        returncode = None
    V.runner.apps["juego"] = {"proc": Proc(), "port": port, "started": time.time(), "last": time.time()}
    try:
        token = V.sessions.create("juego", "")
        client = TestClient(V.app)
        with client.websocket_connect("/ws", headers={"host": V.host_for("juego", token)}) as ws:
            ws.send_text("hola")
            assert ws.receive_text() == "eco:hola"
        try:                                                   # sin sesión: no pasa
            with client.websocket_connect("/ws", headers={"host": V.host_for("juego")}) as ws:
                ws.receive_text()
            raise AssertionError("debió rechazarse")
        except Exception as e:  # noqa: BLE001
            assert "debió" not in str(e)
    finally:
        V.runner.apps.pop("juego", None)
        srv.shutdown()


def test_without_a_domain_previews_are_off(monkeypatch):
    """Una instalación nueva puede no tener dominio: las vistas previas se apagan con un mensaje claro, sin romper."""
    from hmi import preview as PV
    import dataclasses
    monkeypatch.setattr(PV, "settings", dataclasses.replace(PV.settings, preview_domain=""))
    assert PV.parse_host("p-clima.miservidor.lan") == (None, "")
    with pytest.raises(RuntimeError, match="HMI_PREVIEW_DOMAIN"):
        PV.open_url("clima")


def test_forms_of_the_app_reach_it_as_its_own_and_others_do_not(monkeypatch):
    """Django compara el Origin con su dirección (127.0.0.1): el de la propia vista previa no se le pasa; uno ajeno, sí."""
    import httpx
    from starlette.requests import Request
    seen = []

    def app(req):
        seen.append(req.headers.get("origin"))
        return httpx.Response(200, text="ok", headers={"Referrer-Policy": "no-referrer"})
    monkeypatch.setattr(V, "_client", httpx.AsyncClient(transport=httpx.MockTransport(app)))

    async def post(origin):
        async def receive():
            return {"type": "http.request", "body": b"a=1", "more_body": False}
        req = Request({"type": "http", "method": "POST", "path": "/", "query_string": b"", "scheme": "http", "server": ("x", 80),
                       "headers": [(b"host", b"p-juego--ab.casa.lan"), (b"origin", origin.encode())]}, receive)
        return await V._proxy(req, 9000)

    async def go():
        r = await post("https://p-juego--ab.casa.lan")
        assert r.headers["referrer-policy"] == "same-origin"      # con no-referrer el navegador manda «Origin: null»
        await post("https://malo.example")
        await post("https://p-otro--cd.casa.lan")
    asyncio.run(go())
    assert seen == [None, "https://malo.example", "https://p-otro--cd.casa.lan"]


def test_it_never_keeps_running_the_old_code(home, tmp_path):
    """Quedó prendida mientras el equipo guardaba cambios: al volver a pedirla, corre lo nuevo."""
    import json
    import sys
    import urllib.request
    P.create("Viva")
    base = P.path_of("viva")
    serve = ("import sys, http.server\n"
             "class H(http.server.BaseHTTPRequestHandler):\n"
             "    def do_GET(self):\n        self.send_response(200); self.end_headers(); self.wfile.write(b'%s')\n"
             "http.server.HTTPServer(('127.0.0.1', int(sys.argv[1])), H).serve_forever()\n")
    (base / "s.py").write_text(serve % "uno")
    (base / "hmi-preview.json").write_text(json.dumps({"command": f"{sys.executable} s.py $PORT", "ready_timeout": 20}))

    def save(text):
        P._git(base, "add", "-A")
        P._git(base, "-c", "user.name=x", "-c", "user.email=x@x", "commit", "-qm", text)
    save("uno")
    runner = V.Runner()

    async def go():
        async def says():
            st = await runner.start("viva")
            return (await asyncio.to_thread(lambda: urllib.request.urlopen(f"http://127.0.0.1:{st['port']}/", timeout=5).read())), st["since"]
        first, since = await says()
        assert first == b"uno" and "old" not in runner.status("viva")
        assert await says() == (b"uno", since)               # sin cambios: la misma, sin reiniciar
        (base / "s.py").write_text(serve % "dos")
        save("dos")
        assert runner.status("viva")["old"]
        assert (await says())[0] == b"dos" and "old" not in runner.status("viva")
        P._git(base, "pack-refs", "--all")
        assert "old" not in runner.status("viva")
        await runner.stop("viva")
    asyncio.run(go())
