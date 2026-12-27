"""La pantalla del equipo: que pese poco, que no se mande lo que no cambió y que un servidor apagado no la frene."""

import os
import threading
import time

from hmi import nodes as N, team, yamlfile


def snapshot(**kw):
    done = {"id": "t_1", "title": "Vieja", "status": "done", "assignee": "nova", "body": "pedido " * 200, "summary": "x" * 900, "comments": [{"body": "hola"}],
            "project": "juego", "needed": 0, "after": [], "completed": 5, "paused": False}
    return {"profiles": [], "tasks": [done, {**done, "id": "t_2", "status": "running", "body": "pedido"}], "updated": time.time_ns(), **kw}


def test_finished_tasks_travel_without_their_text_and_nothing_travels_twice(monkeypatch):
    now = {"extra": 1}
    monkeypatch.setattr(team, "team", lambda: snapshot(**now))
    first = team.message()
    assert first["tasks"][0] == {"id": "t_1", "title": "Vieja", "status": "done", "assignee": "nova", "project": "juego", "completed": 5}
    assert first["tasks"][1]["body"] == "pedido" and first["tasks"][1]["comments"]
    assert team.message(first["sig"]) == {"type": "team", "sig": first["sig"], "same": True}      # la hora no cuenta como cambio
    now["extra"] = 2
    again = team.message(first["sig"])
    assert "same" not in again and again["extra"] == 2 and again["sig"] != first["sig"]


def test_yaml_is_read_again_only_when_it_changes(tmp_path):
    f = tmp_path / "a.yaml"
    f.write_text("model: {default: uno}")
    a = yamlfile.load(f)
    a["model"]["default"] = "tocado"
    assert yamlfile.load(f) == {"model": {"default": "uno"}}                # quien la modifica no toca la guardada
    f.write_text("model: {default: dos}")
    os.utime(f, ns=(1, 1))
    assert yamlfile.load(f)["model"]["default"] == "dos"


def test_a_slow_server_is_asked_in_the_background(monkeypatch):
    gate, asked = threading.Event(), []

    def probe(n):
        asked.append(n.url)
        if len(asked) > 2:
            gate.wait(5)
        n.ok = len(asked) <= 2
        return n
    monkeypatch.setattr(N, "probe", probe)
    monkeypatch.setattr(N, "_saved", lambda: [])
    monkeypatch.setattr(N, "_discovered", lambda: [N.Node(id="", url="http://a/v1"), N.Node(id="", url="http://b/v1")])
    N._cache.clear()
    assert [n.ok for n in N.listing()] == [True, True] and len(asked) == 2
    for url, (at, n) in list(N._cache.items()):
        N._cache[url] = (at - N.CACHE_TTL - 1, n)
    t0 = time.monotonic()
    assert all(n.ok for n in N.listing()) and all(n.ok for n in N.listing())
    assert time.monotonic() - t0 < 1                                        # no esperó a nadie
    gate.set()
    end = time.monotonic() + 5
    while N._asking and time.monotonic() < end:
        time.sleep(0.01)
    assert len(asked) == 4 and not any(n.ok for n in N.listing())           # y ya sabe que se apagaron
    N._cache.clear()
