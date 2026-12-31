"""La inteligencia artificial para las aplicaciones (hmi/app_ai.py): cada una con su clave, y nada de internet sin permiso."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from hmi import app_ai, eyes, main_model, nodes, projects, system, users, worker


HOME, NET = "http://192.168.1.9:8080/v1", "https://api.ejemplo.com/v1"


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(app_ai, "_path", lambda: tmp_path / "app-ai.json")
    monkeypatch.setattr(nodes, "outside", lambda u: u.startswith("https://api."))
    monkeypatch.setattr(nodes, "listing", lambda *a: [])
    monkeypatch.setattr(nodes, "find", lambda u: None)
    monkeypatch.setattr(system, "models", lambda: {"main": {"url": HOME, "model": "m", "key": "secreta"}})
    app_ai._running.clear()
    app_ai._mine.clear()


def ask(body, path="v1/chat/completions", slug="gastos", mime="application/json"):
    s, m, out = asyncio.run(app_ai.serve(slug, "POST", path, mime, body if isinstance(body, bytes) else json.dumps(body).encode()))
    return s, json.loads(out) if m == "application/json" else out


def server(monkeypatch, answer, seen):
    """Un servidor de modelos de mentira."""
    import httpx
    real = httpx.AsyncClient

    def handle(req):
        seen.append((str(req.url), req.headers.get("authorization"), json.loads(req.content)))
        return answer(req) if callable(answer) else httpx.Response(200, json=answer)
    monkeypatch.setattr(app_ai.httpx, "AsyncClient", lambda **k: real(transport=httpx.MockTransport(handle)))


OK = {"choices": [{"message": {"content": "hola"}}], "model": "nombre-verdadero"}


def test_each_project_has_its_key():
    k = app_ai.key_for("gastos")
    assert app_ai.who(k) == "gastos" and app_ai.key_for("gastos") == k
    assert not app_ai.who(k.replace("gastos", "otro")) and not app_ai.who("gastos.") and not app_ai.who("") and not app_ai.who("ñ.ñ")
    assert app_ai._path().stat().st_mode & 0o77 == 0


def test_answers_with_the_model_in_use_without_naming_it(monkeypatch):
    seen = []
    server(monkeypatch, OK, seen)
    s, out = ask({"model": "gpt-9", "messages": [{"role": "user", "content": "hola"}], "max_tokens": 99999, "tool_x": 1})
    url, key, body = seen[0]
    assert s == 200 and out["model"] == "texto" and "nombre-verdadero" not in json.dumps(out)
    assert url == HOME + "/chat/completions" and key == "Bearer secreta" and body["model"] == "m"
    assert body["max_tokens"] == app_ai.MAX_OUT and "tool_x" not in body
    assert app_ai.public("gastos")["used"] == {"texto": 1}
    assert not app_ai._running[HOME] and not app_ai._mine["gastos"]


def test_nothing_from_the_internet_without_permission(monkeypatch):
    seen = []
    server(monkeypatch, OK, seen)
    monkeypatch.setattr(system, "models", lambda: {"main": {"url": NET, "model": "caro", "key": "k"}})
    monkeypatch.setattr(main_model, "pick", lambda found: ([], ""))
    msg = {"messages": [{"role": "user", "content": "hola"}]}
    s, out = ask(msg)
    assert s == 503 and out["error"]["code"] == "sin_modelo" and not seen
    app_ai.set_options("gastos", net=True)
    assert ask(msg)[0] == 200 and seen[0][0].startswith(NET)
    assert ask(msg, slug="otro")[0] == 503                       # el permiso es de ese proyecto


def test_a_photo_goes_to_the_one_that_sees_and_only_inside_the_message(monkeypatch):
    seen = []
    server(monkeypatch, OK, seen)
    monkeypatch.setattr(eyes, "resolve", lambda: {"url": HOME, "model": "ojos", "key": ""})
    photo = lambda u: {"messages": [{"role": "user", "content": [{"type": "text", "text": "?"}, {"type": "image_url", "image_url": {"url": u}}]}]}   # noqa: E731
    assert ask(photo("data:image/jpeg;base64,Zm90bw=="))[0] == 200 and seen[0][2]["model"] == "ojos"
    for bad in ("http://192.168.1.1/admin.jpg", "file:///etc/passwd", "data:text/html;base64,Zm90bw==", None):
        s, out = ask(photo(bad))
        assert s == 400 and out["error"]["code"] == "foto"
    assert len(seen) == 1


def test_turned_off_wrong_or_too_big():
    app_ai.set_options("gastos", on=False)
    assert ask({})[1]["error"]["code"] == "apagada"
    assert ask({}, slug="otro")[0] == 400 and ask(b"[1]", slug="otro")[0] == 400 and ask({}, "v1/files", slug="otro")[0] == 404
    assert ask(b"x" * (app_ai.MAX_BODY + 1), slug="otro")[0] == 413
    assert ask({"input": ""}, "v1/audio/speech", "otro")[0] == 400 and ask(b"nada", "v1/audio/transcriptions", "otro", "text/plain")[0] == 400


def test_the_audio_arrives_whole(monkeypatch):
    from hmi import hearing, runtime
    heard = []

    async def transcribe(audio, mime):
        heard.append((audio, mime))
        return "comprar pan"
    monkeypatch.setattr(hearing, "server", lambda u: None)
    monkeypatch.setattr(runtime.stt, "transcribe", transcribe)
    audio = b"\x00\r\n--x\r\n\r\n\xff--b" * 50
    form = (b'--b1\r\nContent-Disposition: form-data; name="model"\r\n\r\nescucha\r\n--b1\r\nContent-Disposition: form-data; name="file"; filename="nota.m4a"\r\n'
            b"Content-Type: application/octet-stream\r\n\r\n" + audio + b"\r\n--b1--\r\n")
    assert ask(form, "v1/audio/transcriptions", mime="multipart/form-data; boundary=b1") == (200, {"text": "comprar pan"})
    assert heard == [(audio, "audio/mp4")]
    assert ask(form, "v1/audio/transcriptions", mime="multipart/form-data; boundary=otra")[0] == 400


def test_a_model_that_fails_is_an_answer_and_leaves_the_place_free(monkeypatch):
    import httpx

    def down(req):
        raise httpx.ConnectError("no")
    server(monkeypatch, down, [])
    s, out = ask({"messages": [{"role": "user", "content": "hola"}]})
    assert s == 502 and out["error"]["code"] == "modelo" and not app_ai._running[HOME]


def test_agents_go_first(monkeypatch):
    monkeypatch.setattr(app_ai, "YIELD", 0.6)
    monkeypatch.setattr(nodes, "find", lambda u: SimpleNamespace(ok=True, sessions=1))
    monkeypatch.setattr(nodes, "_sessions", lambda n: 1)
    monkeypatch.setattr(worker, "jobs", {"t": SimpleNamespace(node=HOME, waiting=False)})

    async def go():
        t = asyncio.get_running_loop().time()
        await app_ai._turn(HOME)
        return asyncio.get_running_loop().time() - t
    assert asyncio.run(go()) >= 0.5                              # espera, pero no para siempre
    monkeypatch.setattr(worker, "jobs", {})
    assert asyncio.run(go()) < 0.3


def test_streaming_passes_through_and_frees_the_place(monkeypatch):
    import httpx
    server(monkeypatch, lambda r: httpx.Response(200, content=b'data: {"a":1}\n\ndata: [DONE]\n\n'), [])

    async def go():
        s, m, out = await app_ai.serve("gastos", "POST", "v1/chat/completions", "", json.dumps({"stream": True, "messages": [{"role": "user", "content": "x"}]}).encode())
        assert s == 200 and m == "text/event-stream" and app_ai._running[HOME] == 1
        return b"".join([x async for x in out])
    assert b"[DONE]" in asyncio.run(go()) and not app_ai._running[HOME]


def test_the_agents_know_and_choose_an_application():
    for kind in ("app", "django", "flask", "fastapi"):
        assert "AI_BASE_URL" in projects.KINDS[kind]["rules"]
    for text in ("le saco una foto al ticket y se anota el gasto, que lea el ticket", "una web que reconozca plantas y analice la foto", "transcribir mis audios", "le saco una foto al ticket y se anota", "an app that reads receipts"):
        assert projects.guess_kind(text) == "app", text
    assert projects.guess_kind("una página con fotos de mi viaje") == "static"


def test_the_variables_reach_the_project_without_stepping_on_its_own(tmp_path, monkeypatch):
    from hmi import preview, sandbox
    base = tmp_path / "gastos"
    base.mkdir()
    monkeypatch.setattr(sandbox, "enabled", lambda: True)
    monkeypatch.setattr(sandbox, "settings", SimpleNamespace(stack=True))
    monkeypatch.setattr(projects, "exists", lambda s: True)
    monkeypatch.setattr(projects, "path_of", lambda s: base)
    monkeypatch.setattr(projects, "_cfg", lambda b, k: "")
    monkeypatch.setattr(preview, "config", lambda s: {})
    sandbox.provide("gastos")
    assert not (base / ".env").exists()                          # sin servidor no hay a quién dársela
    monkeypatch.setattr(preview, "config", lambda s: {"command": "npm start"})
    (base / ".env").write_text("AI_API_KEY=la-suya\nOTRA=1\n")
    sandbox.provide("gastos")
    assert (base / ".env").read_text() == "AI_API_KEY=la-suya\nOTRA=1\n"
    (base / ".env").write_text("OTRA=1\n")
    sandbox.provide("gastos")
    assert sandbox.env_file_vars(base, sandbox.PROJECT_VARS) == {"AI_BASE_URL": sandbox.AI_URL, "AI_API_KEY": app_ai.key_for("gastos")}
    assert "OTRA=1" in (base / ".env").read_text() and ".env" in (base / ".gitignore").read_text()
    out = tmp_path / "ajeno"
    out.write_text("x")
    (base / ".env").unlink()
    (base / ".env").symlink_to(out)
    sandbox.provide("gastos")
    assert out.read_text() == "x"


def test_who_can_change_it():
    assert users.allowed("observador", "project_ai") and not users.allowed("lider", "project_ai_set") and users.allowed("dueno", "project_ai_set")
