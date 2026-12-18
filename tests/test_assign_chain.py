"""Asignar una tarea con pasos que siguen: cada paso nuevo espera al anterior (parent) y va al mismo proyecto."""

import asyncio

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
    done = next(m for m in c.sent if m.get("type") == "team_done")
    assert done["ok"] and "sigue cipher y después atlas" in done["message"]
