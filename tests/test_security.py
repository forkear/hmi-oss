"""Lo que salió de la revisión de seguridad antes de publicar."""

import asyncio
import dataclasses
import json
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest
from starlette.requests import Request

from hmi import auth, mcp_server, people, preview, push

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def data(tmp_path, monkeypatch):
    for m in (mcp_server, people, push):
        monkeypatch.setattr(m, "settings", dataclasses.replace(m.settings, data_dir=tmp_path))
    return tmp_path


def test_a_deleted_account_leaves_nothing_behind(data):
    from hmi import app
    ana, leo = mcp_server.new_key("cuenta", "ana"), mcp_server.new_key("cuenta", "leo")
    push._save({"ana": [{"endpoint": "x"}], "leo": [{"endpoint": "y"}]})
    people.add("ana", "Prefiere respuestas cortas")
    app.forget_person("ana")
    assert mcp_server.who(ana) is None and mcp_server.who(leo) and push.devices("ana") == 0 and push.devices("leo") == 1
    assert people.notes("ana") == []


def test_a_forgotten_password_can_be_reset_from_the_machine(tmp_path, monkeypatch, capsys):
    import server
    from hmi import app, users
    st, ss = users.UserStore(tmp_path / "u.json"), auth.SessionStore(tmp_path / "s.json", 30)
    st.add("ana", "la-vieja-1", "dueno", "Ana")
    old = ss.create("a", "ana")
    monkeypatch.setattr(app, "users", st)
    monkeypatch.setattr(app, "sessions", ss)
    monkeypatch.setattr(server.getpass, "getpass", lambda *_: "la-nueva-22")
    assert server.set_password() == 0
    assert st.verify("ana", "la-nueva-22") and not st.verify("ana", "la-vieja-1") and not ss.valid(old)


def test_changing_the_password_closes_the_other_sessions(tmp_path):
    st = auth.SessionStore(tmp_path / "s.json", 30)
    here, there, other = st.create("a", "ana"), st.create("b", "ana"), st.create("c", "leo")
    st.revoke_user("ana", keep=here)
    assert st.valid(here) and not st.valid(there) and st.valid(other)


def _post(token: str, outside: bool) -> int:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}).encode()

    async def receive():
        return {"type": "http.request", "body": body}
    req = Request({"type": "http", "method": "POST", "path": "/mcp", "query_string": b"", "headers": [(b"authorization", f"Bearer {token}".encode())]}, receive)
    return asyncio.run(mcp_server.http(req, outside)).status_code


def test_inner_keys_dont_work_from_outside(data, monkeypatch):
    from hmi import runtime
    monkeypatch.setattr(runtime.users, "any", lambda: True)
    monkeypatch.setattr(runtime.users, "get", lambda u: {"username": u, "role": "dev"} if u == "ana" else None)
    main, task = mcp_server.new_key("principal", "principal"), mcp_server.new_key("agente", "nova", "t")
    ana, gone = mcp_server.new_key("cuenta", "ana"), mcp_server.new_key("cuenta", "se-fue")
    assert [_post(k, True) for k in (main, task, ana, gone, "x")] == [401, 401, 200, 401, 401]
    assert [_post(k, False) for k in (main, task, ana)] == [200, 200, 200]
    mcp_server.revoke_tasks()
    assert _post(task, False) == 401 and _post(main, False) == 200


def test_a_preview_doesnt_pass_a_session_to_the_next_person(monkeypatch):
    seen = []

    def app(req):
        seen.append(req.headers.get("cookie"))
        return httpx.Response(200, headers={"set-cookie": "sesion=de-ana; Path=/"})
    real = httpx.AsyncClient
    monkeypatch.setattr(preview.httpx, "AsyncClient", lambda **k: real(**k, transport=httpx.MockTransport(app)))
    monkeypatch.setattr(preview, "_client", None)

    async def twice():
        for _ in range(2):
            await preview._proxy(Request({"type": "http", "method": "GET", "path": "/", "query_string": b"", "headers": [], "server": ("x", 80), "scheme": "http"}), 8000, "172.31.0.5")
    asyncio.run(twice())
    assert seen == [None, None]


def test_preview_errors_dont_run_what_the_address_says(tmp_path):
    r = preview._static(tmp_path, "/<script>alert(1)</script>")
    assert r.status_code == 404 and b"<script>" not in r.body


@pytest.mark.skipif(not shutil.which("node"), reason="sin node")
def test_pictures_from_the_internet_wait_for_a_tap(tmp_path):
    js = tmp_path / "js"
    js.mkdir()
    shutil.copy(ROOT / "public/js/markdown.js", js)
    (js / "i18n.js").write_text("export const T = (s) => s;")
    (tmp_path / "package.json").write_text('{"type":"module"}')
    (tmp_path / "t.js").write_text('import { renderMarkdown as r } from "./js/markdown.js";'
                                   'console.log(r("Mirá ![gato](https://malo.example/x.png?d=secreto&b=1) y https://b.example/y.jpg\\n\\n'
                                   '<iframe src=\\"https://malo.example\\"></iframe>\\n\\nhttps://youtu.be/abcdefg12"));')
    out = subprocess.run(["node", "t.js"], cwd=tmp_path, capture_output=True, text=True, timeout=20)
    assert not out.stderr and "<img" not in out.stdout and "<iframe" not in out.stdout
    assert 'data-src="https://malo.example/x.png?d=secreto&amp;b=1"' in out.stdout and "gato · malo.example" in out.stdout
