"""Asignar una tarea con pasos que siguen: cada paso nuevo espera al anterior (parent) y va al mismo proyecto."""

import asyncio

import pytest

from hmi import app, team, team_actions


class FakeClient:
    def __init__(self):
        self.sent = []

    async def send(self, m):
        self.sent.append(m)


def test_assign_with_then_chains_parents(monkeypatch):
    made = []

    async def fake_assign(agent, title, body, opencode_model="", parent="", created_by="hmi", project=""):
        tid = f"t_new{len(made) + 1:04d}"
        made.append({"id": tid, "agent": agent, "title": title, "parent": parent, "project": project})
        return {"id": tid, "agent": agent, "title": title, "project": project}

    monkeypatch.setattr(team_actions, "assign_task", fake_assign)
    monkeypatch.setattr(team_actions, "check_task", lambda agent, title, body, *a: (agent, title, body))
    monkeypatch.setattr(team, "team", lambda *a, **k: {"profiles": [], "tasks": []})

    async def no_broadcast(*a, **k):
        return None
    monkeypatch.setattr(app.hub, "broadcast", no_broadcast)
    c = FakeClient()
    msg = {"agent": "atlas", "title": "Modo oscuro", "body": "hacelo", "project": "clima",
           "then": [{"agent": "cipher", "title": "Revisar", "body": "revisá"}, {"agent": "atlas", "title": "Corregir", "body": "corregí"}]}
    asyncio.run(app.team_do(c, "team_assign", msg))
    assert [(m["agent"], m["parent"], m["project"]) for m in made] == [
        ("atlas", "", "clima"), ("cipher", "t_new0001", "clima"), ("atlas", "t_new0002", "clima")]
    assert [m["n"] for m in c.sent if m.get("type") == "team_progress"] == [1, 2, 3]
    done = next(m for m in c.sent if m.get("type") == "team_done")
    assert done["ok"] and "sigue Cipher y después Atlas" in done["message"]


    # el mismo pedido otra vez (se cortó la conexión): lo confirma, no lo repite
    msg["key"] = "k1"
    asyncio.run(app.team_do(c, "team_assign", msg))
    n = len(made)
    asyncio.run(app.team_do(c, "team_assign", msg))
    assert len(made) == n and c.sent[-1]["ok"] and "sigue Cipher" in c.sent[-1]["message"]


STEPS = [{"agent": a, "title": "Tarea", "body": "hacela"} for a in ("nova", "orion", "iris")]


def test_nothing_is_created_if_someone_is_not_in_the_project(monkeypatch):
    from hmi import members, projects
    made = []
    monkeypatch.setattr(team_actions, "existing_profiles", lambda: {"nova", "orion", "iris"})
    monkeypatch.setattr(projects, "exists", lambda slug: True)
    monkeypatch.setattr(members, "of", lambda slug: ["iris", "nova"])

    async def fake(*a, **k):
        made.append(a)
        return {"id": "t_1", "agent": a[0], "title": a[1]}
    monkeypatch.setattr(team_actions, "assign_task", fake)
    with pytest.raises(team_actions.TeamError, match="orion no está"):
        asyncio.run(team_actions.assign_chain(STEPS, "juego"))
    assert made == []


@pytest.mark.parametrize("stuck", [False, True])
def test_if_one_fails_the_others_are_undone(monkeypatch, stuck):
    made, gone = [], []
    monkeypatch.setattr(team_actions, "check_task", lambda *a: a)

    async def fake(agent, title, *a, **k):
        if len(made) == 2:
            raise team_actions.TeamError("Hermes no respondió")
        made.append(f"t_{len(made)}")
        return {"id": made[-1], "agent": agent, "title": title}

    async def drop(ids):
        if stuck and ids == ["t_0"]:
            raise team_actions.TeamError("está trabajando")
        gone.extend(ids)
    monkeypatch.setattr(team_actions, "assign_task", fake)
    monkeypatch.setattr(team_actions, "delete_tasks", drop)
    with pytest.raises(team_actions.TeamError, match="Quedó" if stuck else "no respondió"):
        asyncio.run(team_actions.assign_chain(STEPS))
    assert gone == (["t_1"] if stuck else ["t_1", "t_0"])
