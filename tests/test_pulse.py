"""Estado del sistema: el pulso de cada tarea en curso sale del tablero, de la sesión del agente y de OpenCode."""

import json
import os
import sqlite3
import time
from pathlib import Path

from hmi import pulse as P


def test_classify():
    now = 10_000
    assert P.classify(now, {"last_at": now - 10}) == "ok"
    assert P.classify(now, {"last_at": now - P.QUIET - 1}) == "quieto"
    assert P.classify(now, {"last_at": now - P.STALL - 1}) == "trabado"
    assert P.classify(now, {"last_at": now - P.STALL - 1, "opencode": True}) == "ok"      # OpenCode trabajando
    assert P.classify(now, {"last_at": now, "alive": False}) == "trabado"                  # proceso muerto
    assert P.classify(now, {"last_at": now - 900, "heartbeat": now - 5}) == "ok"           # el latido cuenta


def _home(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    (home / "profiles" / "dev").mkdir(parents=True)
    (home / "config.yaml").write_text("model:\n  default: M\n")
    (home / "profiles" / "dev" / "config.yaml").write_text("model:\n  default: M\n")
    monkeypatch.setattr("hmi.crew.root", lambda: home / "profiles")
    (home / "profile.yaml").write_text("display_name: Nova\n")
    now = time.time()
    k = sqlite3.connect(home / "kanban.db")
    k.execute("CREATE TABLE tasks (id, title, assignee, status, created_at, started_at, completed_at, workspace_kind, "
              "workspace_path, worker_pid, last_heartbeat_at, current_run_id, consecutive_failures, block_kind)")
    k.execute("CREATE TABLE task_runs (id INTEGER PRIMARY KEY, task_id, profile, status, started_at, ended_at, metadata, "
              "worker_pid, last_heartbeat_at)")
    k.execute("CREATE TABLE task_links (parent_id, child_id)")
    k.execute("CREATE TABLE task_events (id INTEGER PRIMARY KEY, task_id, run_id, kind, payload, created_at)")
    k.execute("INSERT INTO tasks VALUES ('t_run1', 'Hacer login', 'dev', 'running', ?, ?, NULL, 'dir', '/w/login', ?, ?, 1, 0, NULL)",
              (now - 900, now - 800, os.getpid(), now - 800))
    k.execute("INSERT INTO tasks VALUES ('t_next', 'Revisar: Hacer login', 'dev', 'todo', ?, NULL, NULL, 'dir', '/w/login', NULL, NULL, NULL, 0, NULL)", (now,))
    k.execute("INSERT INTO tasks VALUES ('t_old', 'Vieja', 'dev', 'done', 1, 1, 2, NULL, NULL, NULL, NULL, NULL, 0, NULL)")
    k.execute("INSERT INTO task_runs VALUES (1, 't_run1', 'dev', 'running', ?, NULL, ?, ?, ?)",
              (now - 800, json.dumps({"worker_session_id": "s1"}), os.getpid(), now - 800))
    k.execute("INSERT INTO task_links VALUES ('t_run1', 't_next')")
    k.execute("INSERT INTO task_events (task_id, kind, payload, created_at) VALUES ('t_run1', 'heartbeat', NULL, ?)", (now,))
    k.execute("INSERT INTO task_events (task_id, kind, payload, created_at) VALUES ('t_run1', 'timed_out', ?, ?)",
              (json.dumps({"reason": "180 s"}), now))
    k.commit()
    st = sqlite3.connect(home / "profiles" / "dev" / "state.db")
    st.execute("CREATE TABLE sessions (id, message_count, tool_call_count, api_call_count, last_activity_at, "
               "last_activity_description, started_at)")
    st.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id, role, content, tool_calls, tool_name, tool_call_id, timestamp)")
    st.execute("INSERT INTO sessions VALUES ('s1', 9, 4, 5, ?, 'corriendo tests', ?)", (now - 300, now - 800))
    calls = json.dumps([{"id": "c1", "function": {"name": "terminal", "arguments": json.dumps({"command": "pytest -q"})}}])
    st.execute("INSERT INTO messages VALUES (1, 's1', 'assistant', '', ?, NULL, NULL, ?)", (calls, now - 300))
    st.commit()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    return home, now


def test_board(tmp_path, monkeypatch):
    home, now = _home(tmp_path, monkeypatch)
    b = P.board(home)
    agents = {a["id"]: a for a in b["agents"]}
    assert agents["default"]["name"] == "Nova" and agents["default"]["state"] == "libre"
    assert agents["dev"]["task"] == "t_run1" and agents["dev"]["queued"] == 1
    ids = [t["id"] for t in b["tasks"]]
    assert "t_old" not in ids and set(ids) == {"t_run1", "t_next"}               # lo viejo no aparece
    run = next(t for t in b["tasks"] if t["id"] == "t_run1")["run"]
    assert run["alive"] is True and run["tools"] == 4 and run["tool"] == "terminal" and run["tool_args"] == "pytest -q"
    assert run["pulse"] == "quieto" and agents["dev"]["state"] == "quieto"        # 300 s sin nada: > QUIET, < STALL
    assert b["links"] == [{"from": "t_run1", "to": "t_next"}]
    assert [e["kind"] for e in b["events"]] == ["timed_out"] and b["events"][0]["alarm"]   # sin latidos
    assert b["events"][0]["detail"] == "180 s"
    assert P.alerts(b) == 0


def test_dead_worker_is_stalled(tmp_path, monkeypatch):
    home, now = _home(tmp_path, monkeypatch)
    con = sqlite3.connect(home / "kanban.db")
    con.execute("UPDATE task_runs SET worker_pid = 999999999")
    con.commit()
    b = P.board(home)
    run = next(t for t in b["tasks"] if t["id"] == "t_run1")["run"]
    assert run["alive"] is False and run["pulse"] == "trabado" and P.alerts(b) == 1


def test_telemetria(tmp_path, monkeypatch):
    from hmi import team, usage
    home, now = _home(tmp_path, monkeypatch)
    con = sqlite3.connect(home / "kanban.db")
    con.execute("INSERT INTO tasks VALUES ('t_hoy', 'De hoy', 'dev', 'done', 1, 1, ?, NULL, NULL, NULL, NULL, NULL, 0, NULL)", (now - 60,))
    con.commit()
    monkeypatch.setattr(usage, "sync", lambda *a: None)
    monkeypatch.setattr(usage, "_path", lambda: tmp_path / "usage.db")
    with usage._db() as u:
        for i, (ago, calls) in enumerate([(5, 2), (125, 3), (5000, 4), (90000, 50)]):
            usage._put(u, id=str(i), at=int(now) - ago, kind="task", model="m", agent="dev", input=100, output=10, calls=calls)
    monkeypatch.setattr(team, "runs_on", lambda p: {"model": "M", "local": True, "server": "Casa", "state": "ok", "note": ""} if p["main"] else 1 / 0)
    monkeypatch.setattr(P, "_telemetry", None)
    t = P.telemetry(home)
    assert len(t["hour"]) == 60 and t["hour"][59] == 2 and t["hour"][57] == 3 and sum(t["hour"]) == 5
    assert t["tokens"] == 330 and t["calls"] == 9 and t["done"] == 1                # lo de anteayer no cuenta
    assert t["by"]["dev"] == {"tokens": 330, "done": 1}
    assert t["engines"] == {"default": {"model": "M", "local": True, "server": "Casa", "state": "ok", "note": ""}}   # el que falla, falta
    assert P.telemetry(home) is t                                                    # no se relee en cada cuadro


def test_telemetria_sin_datos(tmp_path, monkeypatch):
    from hmi import usage
    monkeypatch.setattr(usage, "sync", lambda *a: None)
    monkeypatch.setattr(usage, "_path", lambda: tmp_path / "no.db")
    monkeypatch.setattr("hmi.crew.root", lambda: tmp_path / "profiles")
    monkeypatch.setattr(P, "_telemetry", None)
    t = P.telemetry(tmp_path)
    assert t["hour"] == [0] * 60 and t["tokens"] is None and t["done"] is None
