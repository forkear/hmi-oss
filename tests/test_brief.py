"""El estado del equipo que recibe el agente principal."""

from hmi import brief, crew, team, team_requests


def test_brief_lists_agents_projects_and_waiting(monkeypatch):
    monkeypatch.setattr(team, "team", lambda: {
        "profiles": [{"id": "default", "main": True}, {"id": "orion", "class": "dev", "current": {"title": "Juego"}},
                     {"id": "vigia", "class": "security"}],
        "tasks": [{"id": "t_1", "title": "Juego", "assignee": "orion", "status": "running", "project": "kaka"},
                  {"id": "t_2", "title": "Revisión", "assignee": "vigia", "status": "review", "project": "kaka"},
                  {"id": "t_3", "title": "Otra", "assignee": "vigia", "status": "ready", "project": "kaka"}],
        "projects": [{"slug": "kaka", "name": "Kaka"}, {"slug": "viejo", "name": "Viejo", "archived": True}]})
    monkeypatch.setattr(team_requests, "pending", lambda: [])
    monkeypatch.setattr(crew, "is_crew", lambda n: n == "orion")
    text = brief.build()
    assert "orion (dev, OpenCode directo) trabajando en «Juego»" in text and "vigia (security) 1 en cola" in text
    assert "Kaka (kaka): 1 trabajando, 1 en cola, 1 esperan decisión" in text and "Viejo" not in text
    assert "t_2 «Revisión» (vigia, espera revisión)" in text
    brief._shown.clear()
    assert brief.context_for("s1") and brief.context_for("s1") == ""
