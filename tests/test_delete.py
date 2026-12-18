"""Eliminar tareas (una o todas las pausadas) y las referencias de dependencias entre tareas."""

import asyncio
import sqlite3

import pytest

from hmi import team, team_actions as A


def _board(tmp_path, monkeypatch, rows, links=()):
    home = tmp_path / ".hermes"
    home.mkdir()
    con = sqlite3.connect(home / "kanban.db")
    con.execute("CREATE TABLE tasks (id, title, body, assignee, status, created_by, created_at, started_at, completed_at, "
                "workspace_kind, workspace_path, result, last_failure_error, scheduled_until)")
    con.execute("CREATE TABLE task_runs (id INTEGER PRIMARY KEY, task_id, status, outcome, started_at, ended_at, summary, error)")
    con.execute("CREATE TABLE task_comments (id INTEGER PRIMARY KEY, task_id, author, body, created_at)")
    con.execute("CREATE TABLE task_links (parent_id, child_id)")
    for tid, status in rows:
        con.execute("INSERT INTO tasks VALUES (?, ?, '', 'dev', ?, 'default', 1, NULL, NULL, NULL, NULL, '', '', NULL)",
                    (tid, f"tarea {tid}", status))
    con.executemany("INSERT INTO task_links VALUES (?, ?)", links)
    con.commit()
    monkeypatch.setattr(A, "_queue", lambda home_=None: team.tasks(home, limit=200))
    real = team.dependents
    monkeypatch.setattr(team, "dependents", lambda ids, home_=None: real(ids, home))
    calls = []

    async def fake(*args, **_kw):
        calls.append(args)
        return ""
    monkeypatch.setattr(A, "run_hermes", fake)
    return home, calls


def test_delete_one_archives_then_removes(tmp_path, monkeypatch):
    _, calls = _board(tmp_path, monkeypatch, [("t_d0001", "scheduled"), ("t_d0002", "todo")])
    assert asyncio.run(A.task_action("t_d0001", "delete")) == "Tarea eliminada."
    assert calls == [("kanban", "archive", "t_d0001"), ("kanban", "archive", "--rm", "t_d0001")]


def test_delete_running_is_refused(tmp_path, monkeypatch):
    _, calls = _board(tmp_path, monkeypatch, [("t_r0001", "running")])
    with pytest.raises(A.TeamError, match="detenela"):
        asyncio.run(A.task_action("t_r0001", "delete"))
    assert calls == []


def test_delete_says_who_stops_waiting(tmp_path, monkeypatch):
    _board(tmp_path, monkeypatch, [("t_p0001", "scheduled"), ("t_c0001", "todo"), ("t_c0002", "done")],
           links=[("t_p0001", "t_c0001"), ("t_p0001", "t_c0002")])
    msg = asyncio.run(A.task_action("t_p0001", "delete"))
    assert "«tarea t_c0001» ya no la espera" in msg and "t_c0002" not in msg


def test_delete_all_paused_only(tmp_path, monkeypatch):
    _, calls = _board(tmp_path, monkeypatch, [("t_s0001", "scheduled"), ("t_s0002", "scheduled"), ("t_s0003", "todo"), ("t_s0004", "done")])
    assert asyncio.run(A.delete_tasks()) == "2 tareas eliminadas."
    assert calls[0][:2] == ("kanban", "archive") and set(calls[0][2:]) == {"t_s0001", "t_s0002"}
    assert calls[1][:3] == ("kanban", "archive", "--rm")


def test_nothing_paused(tmp_path, monkeypatch):
    _, calls = _board(tmp_path, monkeypatch, [("t_n0001", "todo")])
    assert asyncio.run(A.delete_tasks()) == "No había tareas pausadas para eliminar."
    assert calls == []


def test_dependency_references(tmp_path, monkeypatch):
    home, _ = _board(tmp_path, monkeypatch, [("t_a0001", "running"), ("t_b0001", "todo"), ("t_c0001", "todo"), ("t_x0001", "done")],
                     links=[("t_a0001", "t_b0001"), ("t_b0001", "t_c0001"), ("t_x0001", "t_b0001")])
    rows = {t["id"]: t for t in team.tasks(home)}
    assert (rows["t_b0001"]["waits"], rows["t_b0001"]["needed"]) == (1, 1)      # la terminada no cuenta
    assert (rows["t_a0001"]["waits"], rows["t_a0001"]["needed"]) == (0, 1)
    d = team.task_detail("t_b0001", home)
    assert [p["id"] for p in d["parents"]] == ["t_a0001", "t_x0001"]
    assert [c["id"] for c in d["children"]] == ["t_c0001"] and d["children"][0]["title"] == "tarea t_c0001"
