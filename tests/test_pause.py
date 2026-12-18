"""Pausar y reanudar tareas en cola: estacionadas en "scheduled" sin fecha (el despachador no las toma)."""

import asyncio
import sqlite3

import pytest

from hmi import team, team_actions as A


def _board(tmp_path, monkeypatch, rows):
    home = tmp_path / ".hermes"
    home.mkdir()
    con = sqlite3.connect(home / "kanban.db")
    con.execute("CREATE TABLE tasks (id, title, body, assignee, status, created_by, created_at, started_at, completed_at, "
                "workspace_kind, workspace_path, result, last_failure_error, scheduled_until)")
    con.execute("CREATE TABLE task_runs (id INTEGER PRIMARY KEY, task_id, status, outcome, started_at, ended_at, summary, error)")
    con.execute("CREATE TABLE task_comments (id INTEGER PRIMARY KEY, task_id, author, body, created_at)")
    for tid, status, until in rows:
        con.execute("INSERT INTO tasks VALUES (?, 'x', '', 'dev', ?, 'default', 1, NULL, NULL, NULL, NULL, '', '', ?)", (tid, status, until))
    con.commit()
    monkeypatch.setattr(A, "_queue", lambda home_=None: team.tasks(home, limit=200))
    calls = []

    async def fake(*args, **_kw):
        calls.append(args)
        return ""
    monkeypatch.setattr(A, "run_hermes", fake)
    return home, calls


def test_paused_means_scheduled_without_deadline(tmp_path, monkeypatch):
    home, _ = _board(tmp_path, monkeypatch, [("t_aaaa1", "scheduled", None), ("t_aaaa2", "scheduled", 9999999999), ("t_aaaa3", "todo", None)])
    paused = {t["id"]: t["paused"] for t in team.tasks(home)}
    assert paused == {"t_aaaa1": True, "t_aaaa2": False, "t_aaaa3": False}


def test_pause_whole_queue_skips_running(tmp_path, monkeypatch):
    _, calls = _board(tmp_path, monkeypatch, [("t_q0001", "todo", None), ("t_q0002", "ready", None), ("t_q0003", "running", None),
                                              ("t_q0004", "done", None)])
    msg = asyncio.run(A.pause_tasks())
    assert "2 tareas pausadas" in msg
    assert calls == [("kanban", "schedule", "t_q0001", A.PAUSE_NOTE, "--ids", "t_q0002")]
    assert "SCHEDULED_UNTIL" not in A.PAUSE_NOTE        # sin fecha: solo se sale reanudando


def test_pause_running_task_says_use_stop(tmp_path, monkeypatch):
    _board(tmp_path, monkeypatch, [("t_r0001", "running", None)])
    with pytest.raises(A.TeamError, match="Detener"):
        asyncio.run(A.pause_tasks(["t_r0001"]))


def test_resume_only_paused(tmp_path, monkeypatch):
    _, calls = _board(tmp_path, monkeypatch, [("t_p0001", "scheduled", None), ("t_p0002", "scheduled", 9999999999), ("t_p0003", "todo", None)])
    assert asyncio.run(A.resume_tasks(["t_p0003"])) == "Esa tarea no estaba pausada."
    assert "reanudada" in asyncio.run(A.task_action("t_p0001", "resume"))
    assert calls[-1] == ("kanban", "unblock", "t_p0001", "--reason", "Reanudada desde la HMI.")
    asyncio.run(A.resume_tasks())                       # todas: la programada con fecha no se toca
    assert calls[-1][:3] == ("kanban", "unblock", "t_p0001") and "t_p0002" not in calls[-1]
