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


def test_loop_detection(tmp_path, monkeypatch):
    home, st, oc = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(L, "run_info", lambda task_id: L.__dict__["_run_info_for_test"](home, task_id))
    L._run_info_for_test = lambda h, i: {"status": "running", "session": "s1", "profile": "dev", "workspace": "/w/login"}
    monkeypatch.setattr(L.settings.__class__, "hermes_home", property(lambda self: home), raising=False)
    assert L.loop_info("t_abcd1") is None                              # una sola llamada
    for n in range(6):
        call = json.dumps([{"id": f"x{n}", "function": {"name": "browser_exec",
                                                       "arguments": json.dumps({"code": f"# Verificando animaciones\nsleep({n})\n" + "x" * 300})}}])
        st.execute("INSERT INTO messages (session_id, role, content, tool_calls, timestamp) VALUES ('s1', 'assistant', '', ?, 2000)", (call,))
    st.commit()
    loop = L.loop_info("t_abcd1")
    assert loop and loop["tool"] == "browser_exec" and loop["times"] == 6 and loop["args"].startswith("# Verificando")


def _calls(*cmds):
    return [("terminal", json.dumps({"command": c}), None) for c in cmds]


def test_cycle_detection():
    # caso real (t_9993b877): 4 comandos distintos en círculo; nunca hay dos iguales seguidos
    ring = ["sed -n '44,47p' a.css", "sed -n '446,451p' a.css", "sed -n '488,496p' a.css", "sed -n '678,682p' a.css"]
    seq = _calls(*(ring * 3))[::-1]                     # de la más nueva a la más vieja
    assert L.find_loop(seq) == (4, 3)
    assert L.find_loop(_calls(*(ring * 2))[::-1]) is None                 # dos vueltas todavía no
    assert L.find_loop(_calls("ls", "git status", "pytest", "cat a", "ls -la")[::-1]) is None   # trabajo normal
    assert L.find_loop(_calls(*["pytest -q"] * 5)) == (1, 5)              # la misma llamada seguida sigue siendo período 1
    assert L.find_loop(_calls("git diff", *(["npm run build", "cat src/app.js"] * 3))[::-1]) == (2, 3)   # lo de antes no importa


def test_loop_info_cycle_and_done(tmp_path, monkeypatch):
    home, st, oc = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(L, "run_info", lambda task_id: {"status": "running", "session": "s1", "profile": "dev", "workspace": "/w/login"})
    st.execute("INSERT INTO messages (session_id, role, content, timestamp) VALUES ('s1', 'tool', ?, 1500)",
               ("OPENCODE: terminó.\\nSIGUIENTE PASO: el trabajo está hecho y verificado. Completá la tarea YA",))
    for n in range(3):
        for c in ("sed -n '1,2p' a.css", "git diff --stat"):
            call = json.dumps([{"id": "x", "function": {"name": "terminal", "arguments": json.dumps({"command": c})}}])
            st.execute("INSERT INTO messages (session_id, role, content, tool_calls, timestamp) VALUES ('s1', 'assistant', '', ?, 2000)", (call,))
    st.commit()
    loop = L.loop_info("t_abcd1")
    assert loop["period"] == 2 and loop["times"] == 3 and loop["done"] is True and "ciclo de 2 pasos" in loop["args"]
