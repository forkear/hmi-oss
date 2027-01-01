"""En vivo: los pasos de un agente salen de su sesión de Hermes y de OpenCode, de a poco y sin repetir."""

import json
import sqlite3
from pathlib import Path

from hmi import live as L


def _setup(tmp_path, monkeypatch, status="running"):
    home = tmp_path / ".hermes"
    (home / "profiles" / "dev").mkdir(parents=True)
    k = sqlite3.connect(home / "kanban.db")
    k.execute("CREATE TABLE tasks (id, title, assignee, status, workspace_kind, workspace_path)")
    k.execute("CREATE TABLE task_runs (id INTEGER PRIMARY KEY, task_id, profile, status, started_at, ended_at, metadata)")
    k.execute("INSERT INTO tasks VALUES ('t_abcd1', 'Hacer login', 'dev', ?, 'dir', '/w/login')", (status,))
    k.execute("INSERT INTO task_runs VALUES (1, 't_abcd1', 'dev', 'running', 1000, NULL, ?)",
              (json.dumps({"worker_session_id": "s1"}),))
    k.commit()
    st = sqlite3.connect(home / "profiles" / "dev" / "state.db")
    st.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id, role, content, tool_calls, tool_name, tool_call_id, timestamp)")
    calls = json.dumps([{"id": "c1", "function": {"name": "terminal", "arguments": json.dumps({"command": "pytest -q"})}}])
    st.execute("INSERT INTO messages VALUES (1, 's1', 'user', 'tarea', NULL, NULL, NULL, 1001)")
    st.execute("INSERT INTO messages VALUES (2, 's1', 'assistant', 'Corro los tests', ?, NULL, NULL, 1002)", (calls,))
    st.execute("INSERT INTO messages VALUES (3, 's1', 'tool', '3 passed token=sk-abcdefghijklmnopqrstuvwx', NULL, 'terminal', 'c1', 1003)")
    st.execute("INSERT INTO messages VALUES (4, 'otra', 'assistant', 'no es de esta tarea', NULL, NULL, NULL, 1004)")
    st.commit()
    oc_dir = tmp_path / ".local" / "share" / "opencode"
    oc_dir.mkdir(parents=True)
    oc = sqlite3.connect(oc_dir / "opencode.db")
    oc.execute("CREATE TABLE session (id, directory, time_updated)")
    oc.execute("CREATE TABLE part (id, session_id, time_updated, data)")
    oc.execute("INSERT INTO session VALUES ('o1', '/w/login', 1005000)")
    oc.execute("INSERT INTO part VALUES ('p1', 'o1', 1005000, ?)",
               (json.dumps({"type": "tool", "tool": "edit", "state": {"status": "running", "input": {"filePath": "login.py"}}}),))
    oc.commit()
    monkeypatch.setattr(L.settings.__class__, "hermes_home", property(lambda self: home), raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    return home, st, oc


def test_poll_reads_steps_incrementally(tmp_path, monkeypatch):
    home, st, oc = _setup(tmp_path, monkeypatch)
    info = L.run_info("t_abcd1", home)
    assert info["session"] == "s1" and info["profile"] == "dev" and info["workspace"] == "/w/login"
    items, last = L.hermes_steps("dev", "s1", 0, home)
    kinds = [(i["kind"], i.get("tool")) for i in items]
    assert kinds == [("say", None), ("call", "terminal"), ("result", "terminal")]
    assert items[1]["args"] == "pytest -q" and items[1]["id"] == items[2]["id"] == "cc1"
    assert "sk-abcdef" not in items[2]["text"]                       # secretos tapados
    assert L.hermes_steps("dev", "s1", last, home)[0] == []           # nada nuevo
    parts, ms = L.opencode_steps("/w/login", 1000, 0)
    assert parts[0]["tool"] == "edit" and parts[0]["args"] == "login.py" and parts[0]["status"] == "running"
    assert L.opencode_steps("/w/login", 1000, ms)[0] == []
    assert L.opencode_steps("/otra", 1000, 0)[0] == []                # solo la carpeta de la tarea



def test_different_edits_of_one_file_are_not_a_loop(tmp_path, monkeypatch):
    """Cinco arreglos distintos seguidos en el mismo archivo es trabajar; cinco veces el mismo, estar trabado."""
    from hmi import sandbox, worker
    killed = []
    monkeypatch.setattr(sandbox, "kill", killed.append)

    def watch(edits):
        items = [{"id": f"o{i}", "kind": "call", "tool": "edit", "args": "public/app.js", "status": "completed",
                  "same": L.same("edit", {"filePath": "public/app.js", "newString": e})} for i, e in enumerate(edits)]
        monkeypatch.setattr(L, "opencode_steps", lambda *a: (items, 1))
        job = worker.Job(task="t_x", agent="turro", node="", container="c", step="work")
        ticks = iter([False, False, True])
        job.stop = type("S", (), {"wait": lambda self, s: next(ticks), "is_set": lambda self: False})()
        worker._watch_loops(job, str(tmp_path))
        return job.why_stopped
    assert watch("abcdefg") == "" and killed == []
    assert watch("aaa") == ""                                       # se miró dos veces: no son seis
    assert "public/app.js" in watch("aaaaa") and killed == ["c"]
