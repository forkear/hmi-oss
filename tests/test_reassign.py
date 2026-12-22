"""Reasignar una tarea a otro agente: solo si no está trabajando, mismo motor, y del equipo del proyecto."""

import asyncio

import pytest

from hmi import crew, members, team, team_actions as A


@pytest.fixture
def board(monkeypatch):
    state = {"task": {"id": "t_abc123", "assignee": "dev", "status": "blocked", "project": None}, "calls": []}

    async def fake(*args, **_kw):
        state["calls"].append(args)
        return ""
    monkeypatch.setattr(A, "run_hermes", fake)
    monkeypatch.setattr(team, "task_detail", lambda tid, *a, **k: dict(state["task"]) if tid == "t_abc123" else None)
    monkeypatch.setattr(A, "existing_profiles", lambda: {"default", "dev", "maria", "viejo"})
    monkeypatch.setattr(crew, "is_crew", lambda n: n != "viejo")
    monkeypatch.setattr(members, "is_member", lambda slug, n: n in ("dev", "maria"))
    return state


def run(coro):
    return asyncio.run(coro)


@pytest.mark.parametrize("status", ["todo", "ready", "scheduled", "blocked", "triage"])
def test_reassigns_and_leaves_a_comment(board, status):
    board["task"]["status"] = status
    msg = run(A.task_action("t_abc123", "reassign", "maria: sabe más de esto"))
    assert msg == "Ahora la tarea es de maria."
    assert board["calls"][0] == ("kanban", "assign", "t_abc123", "maria")
    assert board["calls"][1][:5] == ("kanban", "comment", "--author", "usuario", "t_abc123")
    assert "Reasignada de dev a maria. sabe más de esto" in board["calls"][1][5]


@pytest.mark.parametrize("status", ["running", "claimed"])
def test_working_task_must_be_stopped_first(board, status):
    board["task"]["status"] = status
    with pytest.raises(A.TeamError, match="frenala"):
        run(A.reassign_task("t_abc123", "maria"))
    assert board["calls"] == []


def test_finished_task_is_not_reassigned(board):
    board["task"]["status"] = "done"
    with pytest.raises(A.TeamError, match="terminó"):
        run(A.reassign_task("t_abc123", "maria"))


def test_unknown_agent_and_same_agent(board):
    with pytest.raises(A.TeamError, match="no es un agente"):
        run(A.reassign_task("t_abc123", "nadie"))
    assert run(A.reassign_task("t_abc123", "dev")) == "Ya era de dev."
    assert board["calls"] == []


def test_engines_must_match(board):
    with pytest.raises(A.TeamError, match="motores distintos"):
        run(A.reassign_task("t_abc123", "viejo"))


def test_project_task_needs_a_member(board, monkeypatch):
    board["task"]["project"] = "tienda"
    monkeypatch.setattr(members, "is_member", lambda slug, n: n == "dev")
    with pytest.raises(A.TeamError, match="equipo de «tienda»"):
        run(A.reassign_task("t_abc123", "maria"))
    assert board["calls"] == []


def test_mcp_tool_is_for_leads():
    from hmi import mcp_server as m
    t = m.BY_NAME["tarea_reasignar"]
    assert t.action == "reassign" and t.need == "team_task"
