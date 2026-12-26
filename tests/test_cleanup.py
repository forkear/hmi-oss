"""Liberar espacio: el guardián decide qué se borra; la app solo lo pide, y avisa una vez si el disco se llena."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from hmi import cleanup, docker_guard as G
from hmi.users import allowed

DF = {"Images": [{"Id": "sha256:vieja", "Size": 100, "SharedSize": 90, "Containers": 0},
                 {"Id": "sha256:usada", "Size": 100, "SharedSize": 90, "Containers": 1},
                 {"Id": "sha256:ajena", "Size": 900, "SharedSize": 0, "Containers": 0}],
      "BuildCache": [{"Size": 1000, "InUse": False, "Shared": False}, {"Size": 5000, "InUse": False, "Shared": True},
                     {"Size": 7000, "InUse": True, "Shared": False}]}


@pytest.fixture
def docker(monkeypatch):
    calls = []

    async def upstream(path, method="GET"):
        calls.append((method, path))
        if path.startswith("/images/json"):
            assert "hmi.image" in path and "dangling" in path
            return [{"Id": "sha256:vieja"}, {"Id": "sha256:usada"}]
        return DF if path.startswith("/system/df") else {"SpaceReclaimed": 1000} if path == "/build/prune" else []
    monkeypatch.setattr(G, "_upstream_json", upstream)
    return calls


def test_the_guard_only_deletes_hmi_leftovers(docker):
    assert asyncio.run(G.cleanup("GET")) == {"images": 1, "cache": 1000, "bytes": 1010}
    assert all(m == "GET" for m, _ in docker)                       # mirar no borra
    docker.clear()
    assert asyncio.run(G.cleanup("POST")) == {"images": 1, "cache": 1000, "ok": True}
    assert [c for c in docker if c[0] != "GET"] == [("DELETE", "/images/sha256:vieja"), ("POST", "/build/prune")]
    for method in ("DELETE", "PUT"):
        with pytest.raises(G.Denied):
            asyncio.run(G.cleanup(method))


@pytest.mark.parametrize("method,target", [
    ("DELETE", "/images/sha256:vieja"), ("POST", "/build/prune"), ("POST", "/images/prune"), ("POST", "/volumes/prune"),
    ("POST", "/containers/prune"), ("GET", "/system/df"), ("POST", "/hmi/cleanup?all=1"), ("POST", "/v1.47/hmi/cleanup")])
def test_nobody_else_can_ask_docker_to_delete(docker, method, target):
    with pytest.raises(G.Denied):
        asyncio.run(G.decide(method, target, b""))


def test_through_the_guards_socket(tmp_path, monkeypatch, docker):
    sock = str(tmp_path / "g.sock")
    monkeypatch.setenv("DOCKER_HOST", f"unix://{sock}")
    monkeypatch.setattr(cleanup, "settings", SimpleNamespace(stack=True, data_dir=tmp_path))
    free = iter([100, 700])
    monkeypatch.setattr(cleanup, "disk", lambda: {"used": 80, "free": next(free)})

    async def go():
        async with await asyncio.start_unix_server(G.handle, sock):
            return await cleanup.run()
    out = asyncio.run(go())
    assert out["freed"] == 600 and out["free"] == 700 and out["images"] == 1


def test_warns_once_until_it_goes_down(tmp_path, monkeypatch):
    monkeypatch.setattr(cleanup, "settings", SimpleNamespace(data_dir=tmp_path))
    seen = []
    for used in (80, 91, 95, 89, 92, 80, 90):
        monkeypatch.setattr(cleanup, "disk", lambda: {"used": used, "free": 1})
        seen.append(bool(cleanup.due()))
    assert seen == [False, True, False, False, False, False, True]


def test_only_the_owner():
    assert allowed("dueno", "system_clean") and not any(allowed(r, "system_clean") for r in ("lider", "desarrollador", "observador"))
