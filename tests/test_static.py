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
