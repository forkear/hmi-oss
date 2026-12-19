"""Permisos por rol: lo que la app oculta y el servidor frena."""

from hmi import users


def test_task_actions_depend_on_action():
    assert users.allowed("dev", "team_task", "comment")
    assert users.allowed("dev", "team_task", "followup")
    assert not users.allowed("dev", "team_task", "approve")
    assert not users.allowed("dev", "team_task", "delete")
    assert users.allowed("lider", "team_task", "stop")
    assert not users.allowed("observador", "team_task", "comment")


def test_creating_projects_and_meetings_need_a_leader():
    for kind in ("team_project", "meeting_start", "team_request"):
        assert not users.allowed("dev", kind)
        assert not users.allowed("observador", kind)
        assert users.allowed("lider", kind)
    assert users.allowed("observador", "team_project_detail")


def test_table_matches_server_rules():
    t = users.table()
    assert "meeting_start" in t["lead"] and "team_project" not in t["view"]
    assert t["actions"]["team_task"]["high"] == "lider"
    assert t["rank"]["dueno"] > t["rank"]["lider"]


def test_assign_to_unknown_agent_explains(monkeypatch):
    import asyncio
    import pytest
    from hmi import team_actions
    monkeypatch.setattr(team_actions, "existing_profiles", lambda: {"nova", "iris"})
    with pytest.raises(team_actions.TeamError) as e:
        asyncio.run(team_actions.assign_task("juego-kaka", "Juego", "Hacer el juego", project="kaka"))
    msg = str(e.value)
    assert "juego-kaka" in msg and "iris, nova" in msg and "AGENTE" in msg
