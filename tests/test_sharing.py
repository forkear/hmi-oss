"""El reparto entre servidores, con lo que tenga cada instalación: uno solo, varios iguales, varios distintos o internet."""

import dataclasses
import time
from types import SimpleNamespace

import pytest

from hmi import meeting_live, model_down as D, nodes, runtime, services, sharing, team, worker


@pytest.fixture
def servers(monkeypatch, tmp_path):
    conf = dataclasses.replace(D.settings, data_dir=tmp_path / "data")
    for m in (D, services, sharing):
        monkeypatch.setattr(m, "settings", conf)
    have, chosen = {}, {}

    def put(pid, model, sessions=1, vision=(), url=""):
        url = url or f"http://192.168.0.{len(have) + 5}:1/v1"
        have[pid] = nodes.Node(id=pid, url=url, name=pid.capitalize(), ok=True, kind="llamacpp", models=[model], sessions=sessions,
                               vision=list(vision), info={model: {"chat": True, "context": 65536}})
        return have[pid]
    monkeypatch.setattr(nodes, "listing", lambda refresh=False: list(have.values()))
    monkeypatch.setattr(nodes, "find", lambda url: next((n for n in have.values() if n.url == url), None))
    monkeypatch.setattr(nodes, "reachable", lambda url: True)
    monkeypatch.setattr(nodes, "_opencode_id", lambda pid, m: f"{pid}/{m}")
    monkeypatch.setattr(nodes, "_profile_cfg", lambda a: None)
    monkeypatch.setattr(nodes, "_main_url", lambda: have["casa"].url)
    monkeypatch.setattr(team, "provider_urls", lambda: {p: n.url for p, n in have.items()})
    monkeypatch.setattr(team, "opencode_config", lambda: {"model": "casa/qwen"})
    monkeypatch.setattr(services, "over", lambda model: None)
    monkeypatch.setattr(worker, "model_for", lambda a, body="": chosen.get(a, "casa/qwen"))
    monkeypatch.setattr(worker, "running_by_node", lambda: {})
    monkeypatch.setattr(meeting_live, "running", lambda: False)
    monkeypatch.setattr(runtime.hub, "turn", None)
    monkeypatch.setattr(sharing, "_last_chat", time.time())
    worker.jobs.clear()
    yield SimpleNamespace(put=put, chosen=chosen, quiet=lambda: monkeypatch.setattr(sharing, "_last_chat", time.time() - sharing.QUIET - 1))
    worker.jobs.clear()


def tasks(*agents, body=""):
    return [{"id": f"t_{a}", "assignee": a, "title": a, "body": body} for a in agents]


def where(got):
    return [(t["assignee"], t["model"]) for t in got]


def test_one_server_with_one_place_stays_as_it_was(servers):
    servers.put("casa", "qwen")
    servers.quiet()
    assert sharing.lent() == "" and where(worker.pick(tasks("nova", "orion"))) == [("nova", "casa/qwen")]
    assert "Casa" in worker.held["t_orion"]["text"]


def test_the_chat_place_is_lent_only_when_nobody_chats(servers, monkeypatch):
    servers.put("casa", "qwen", sessions=2)
    both = tasks("nova", "orion")
    assert len(worker.pick(both)) == 1                                   # se charló hace poco
    servers.quiet()
    assert len(worker.pick(both)) == 2
    monkeypatch.setattr(runtime.hub, "turn", object())                    # está contestando ahora
    assert len(worker.pick(both)) == 1
    monkeypatch.setattr(runtime.hub, "turn", None)
    monkeypatch.setattr(meeting_live, "running", lambda: True)
    assert len(worker.pick(both)) == 1
    monkeypatch.setattr(meeting_live, "running", lambda: False)
    sharing.set_options(lend=False)
    assert len(worker.pick(both)) == 1
    sharing.set_options(lend=True)
    sharing.chatting()
    assert len(worker.pick(both)) == 1 and worker.node_slots() == {"http://192.168.0.5:1/v1": 1}        # lo que se planifica no cuenta lo prestado


def test_the_same_model_elsewhere_is_used_without_asking(servers):
    servers.put("casa", "/modelos/Qwen.gguf")
    servers.put("taller", "qwen:latest", sessions=2)
    servers.chosen.update(dict.fromkeys(("nova", "orion", "iris", "lince"), "casa/Qwen.gguf"))
    got = worker.pick(tasks("nova", "orion", "iris", "lince", body="Modelo: casa/Qwen.gguf"))
    assert where(got) == [("nova", "casa/Qwen.gguf"), ("orion", "taller/qwen:latest"), ("iris", "taller/qwen:latest")]
    assert "Casa está ocupado" in got[1]["instead"] and not got[0]["instead"] and "t_lince" in worker.held


def test_another_model_only_if_allowed_and_never_blind_or_pinned(servers):
    from hmi.team_actions import TASK_MODEL
    servers.put("casa", "qwen")
    other = servers.put("taller", "gemma")
    two = tasks("nova", "orion")
    assert len(worker.pick(two)) == 1
    sharing.set_options(other_model=True)
    assert where(worker.pick(two))[1] == ("orion", "taller/gemma")
    assert len(worker.pick(tasks("nova", "orion", body=f"{TASK_MODEL} casa/qwen"))) == 1                 # la tarea pidió ese
    nodes.listing()[0].vision = ["qwen"]
    assert len(worker.pick(two)) == 1                                    # el suyo ve imágenes y el otro no
    other.vision = ["gemma"]
    assert len(worker.pick(two)) == 2
    assert sharing.another("casa/qwen", worker.free_places(), {"casa/qwen"}) == "taller/gemma"
    sharing.set_options(other_model=False)
    assert sharing.another("casa/qwen", worker.free_places(), {"casa/qwen"}) == ""


def test_the_internet_is_never_a_way_out(servers):
    servers.put("casa", "qwen")
    servers.put("nube", "qwen", sessions=8, url="https://api.ejemplo.com/v1")
    sharing.set_options(other_model=True)
    assert len(worker.pick(tasks("nova", "orion"))) == 1


def test_a_server_that_is_off_is_not_an_option(servers):
    servers.put("casa", "qwen")
    servers.put("taller", "qwen").ok = False
    assert len(worker.pick(tasks("nova", "orion"))) == 1
