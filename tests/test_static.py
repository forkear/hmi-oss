"""La entrega de la app web y la puerta de entrada."""

import re
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from hmi.auth import LoginLimiter
from hmi.static import PublicFiles

PUBLIC = Path(__file__).parent.parent / "public"


@pytest.fixture(scope="module")
def web():
    app = FastAPI()
    app.mount("/", PublicFiles(directory=PUBLIC))
    return TestClient(app)


def test_text_travels_compressed_and_is_not_sent_twice(web):
    r = web.get("/js/team.js", headers={"Accept-Encoding": "gzip"})
    raw = (PUBLIC / "js/team.js").read_bytes()
    assert r.headers["content-encoding"] == "gzip" and r.content == raw
    assert int(r.headers["content-length"]) < len(raw) / 3 and "javascript" in r.headers["content-type"]
    again = web.get("/js/team.js", headers={"Accept-Encoding": "gzip", "If-None-Match": r.headers["etag"]})
    assert again.status_code == 304 and not again.content
    plain = web.get("/js/team.js", headers={"Accept-Encoding": "identity"})
    assert "content-encoding" not in plain.headers and plain.content == raw
    assert "content-encoding" not in web.get("/img/icon-192.png").headers


def needed(name: str, seen: set) -> set:
    text = (PUBLIC / "js" / name).read_text()
    for m in re.finditer(r'^import\b[^;]*?from "\./([\w-]+\.js)"', text, re.M | re.S):
        if m[1] not in seen:
            seen.add(m[1])
            needed(m[1], seen)
    return seen


def test_every_module_is_asked_for_at_once():
    html = (PUBLIC / "index.html").read_text()
    assert set(re.findall(r'rel="modulepreload" href="/js/([\w-]+\.js)"', html)) == needed("main.js", set())


def test_the_limiter_counts_a_whole_ipv6_network_as_one():
    lim = LoginLimiter()
    for i in range(5):
        assert lim.retry_after(f"2001:db8:1:2::{i:x}") == 0
        lim.failure(f"2001:db8:1:2::{i:x}")
    assert lim.retry_after("2001:db8:1:2:ffff::9") > 0 and lim.retry_after("2001:db8:1:3::1") == 0
    lim.failure("::ffff:10.0.0.5")
    assert "10.0.0.5" in lim.state


def test_many_logins_at_once_do_not_buy_more_tries(monkeypatch):
    """Los pedidos simultáneos pasaban todos el control antes de que el primero contara como fallo."""
    import asyncio
    import json
    from hmi import app as A
    tried = []
    monkeypatch.setattr(A, "limiter", LoginLimiter())
    monkeypatch.setattr(A.users, "any", lambda: True)
    monkeypatch.setattr(A.users, "verify", lambda u, p: tried.append(p))

    class Ask:
        headers, client = {}, type("C", (), {"host": "10.1.1.1"})()

        def __init__(self, body):
            self.body = body

        async def stream(self):
            yield self.body

    async def many():
        ask = [A.login(Ask(json.dumps({"username": "a", "password": str(i)}).encode())) for i in range(30)]
        return await asyncio.gather(*ask, A.login(Ask(b"x" * 5000)))
    out = [r.status_code for r in asyncio.run(many())]
    assert len(tried) == LoginLimiter.FREE_ATTEMPTS and out.count(429) >= 25 and 200 not in out


def test_every_page_of_the_more_menu_exists_and_can_be_reached():
    """Las páginas que settings.js sabe mostrar son las que se abren desde Más o desde una de sus entradas."""
    html, cfg, st = ((PUBLIC / f).read_text() for f in ("index.html", "js/config.js", "js/settings.js"))
    more = html[html.index('id="more"'):html.index('id="logoutBtn"')]
    linked = set(re.findall(r'data-page="(\w+)"', more)) | set(re.findall(r'go\(this, "(\w+)"\)', cfg)) | set(re.findall(r'openPage\("(\w+)"\)', (PUBLIC / "js/know.js").read_text()))
    known = set(re.findall(r'if \(page === "(\w+)"\) return', st)) | {"models"}
    assert linked == known
    parents = dict(re.findall(r'(\w+): "(\w+)"', re.search(r"PARENT = \{(.*?)\}", cfg)[1]))
    assert set(parents) <= known and set(parents.values()) <= known


def test_every_background_to_choose_has_its_pictures():
    """Un fondo nuevo se agrega en cuatro lugares: el botón, theme.js (que lo acepta), glass.css y las imágenes."""
    html, theme, css = ((PUBLIC / f).read_text() for f in ("index.html", "js/theme.js", "css/glass.css"))
    picks = re.search(r'id="bgStyles".*?</div>', html, re.S)[0]
    ids = re.findall(r'data-style="(\w+)"', picks)
    known = re.search(r"\[([^\]]+)\]\.indexOf\(bg\)", theme)[1]
    assert ids == re.findall(r'"(\w+)"', known) and "nada" in ids
    for i in ids:
        assert f'html[data-bg="{i}"]' in css
        for size in () if i == "nada" else ("", "-tel", "-mini"):
            assert f"/img/fondos/{i}{size}.webp" in css and (PUBLIC / f"img/fondos/{i}{size}.webp").is_file()
    head = html.split("</head>")[0]
    assert '<script src="/js/theme.js"></script>' in head       # antes de dibujar: sin módulo ni defer
    assert head.index("glass.css") > head.index("team.css")      # va último: pisa colores de los otros


def test_a_method_of_the_team_screen_is_not_covered_by_its_data():
    """`this.online = […]` tapaba al método `online()`: al volver la conexión la página se cortaba ahí."""
    s = (PUBLIC / "js/team.js").read_text()
    methods = set(re.findall(r"^  (?:async )?(\w+)\([^)]*\) \{", s, re.M)) - {"constructor"}
    data = set(re.findall(r"this\.(\w+) = ", s))
    assert methods and not methods & data
