"""Puente subagente ↔ OpenCode: corre OpenCode, mira qué cambió, verifica y dice el siguiente paso."""

import json
import stat
import subprocess

import pytest

from hmi import opencode_bridge as B

FAKE = r'''#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
d = args[args.index("--dir") + 1]
msg = args[-1]
sess = args[args.index("--session") + 1] if "--session" in args else "ses_fake1"
mode = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "mode")).read().strip()
def ev(part): print(json.dumps({"type": part.get("type"), "sessionID": sess, "part": part}))
if mode == "length" and not msg.startswith("Seguí"):
    ev({"type": "tool", "tool": "write", "state": {"status": "completed"}})
    open(os.path.join(d, "a.js"), "w").write("const a = 1;\n")
    ev({"type": "step-finish", "reason": "length"})
    sys.exit(0)
code = {"ok": "function saludar(n) { return 'Hola ' + n; }\n", "bad": "function saludar(n) { return 'Hola ' + ; }\n",
        "length": "function saludar(n) { return 'Hola ' + n; }\n"}.get(mode)
if code:
    open(os.path.join(d, "hola.js"), "w").write(code)
    ev({"type": "tool", "tool": "write", "state": {"status": "completed"}})
ev({"type": "text", "text": "Listo: creé hola.js con saludar(). Se prueba con node."})
ev({"type": "step-finish", "reason": "stop"})
'''


@pytest.fixture
def work(tmp_path, monkeypatch):
    w = tmp_path / "proyecto"
    w.mkdir()
    subprocess.run(["git", "init", "-q", str(w)], check=True)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    exe = bin_dir / "opencode"
    exe.write_text(FAKE)
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr(B, "_opencode_bin", lambda: str(exe))
    monkeypatch.setattr(B, "resolve_task", lambda task_id=None, workdir=None: {
        "id": "t_test1", "title": "Saludo", "body": "Modelo de OpenCode elegido para esta tarea: local/qwen", "agent": "dev",
        "status": "running", "workspace": str(w)})
    (B.settings.data_dir / "opencode-bridge.json").unlink(missing_ok=True)
    return w, bin_dir / "mode"


def test_ok_says_complete(work):
    w, mode = work
    mode.write_text("ok")
    out = B.program("Creá hola.js con saludar(nombre)")
    assert "ARCHIVOS CAMBIADOS: hola.js" in out and "sintaxis de hola.js: ok" in out
    assert "local/qwen" in out and "SIGUIENTE PASO: el trabajo está hecho" in out and "kanban_complete" in out
    assert json.loads((B.settings.data_dir / "opencode-bridge.json").read_text())["t_test1"]["session"] == "ses_fake1"


def test_bad_syntax_asks_for_fix_then_block(work):
    w, mode = work
    mode.write_text("bad")
    out = B.program("Creá hola.js con saludar(nombre)")
    assert "sintaxis de hola.js: FALLÓ" in out and "intento 1 de 3" in out and "No lo arregles a mano" in out
    (w / "hola.js").unlink()
    B.program("Arreglá el error de sintaxis de hola.js")
    (w / "hola.js").unlink()
    out = B.program("Arreglá el error de sintaxis de hola.js")
    assert "Bloqueá la tarea" in out


def test_length_cut_continues_same_session(work):
    w, mode = work
    mode.write_text("length")
    out = B.program("Creá a.js y hola.js")
    assert "a.js" in out and "hola.js" in out and "el trabajo está hecho" in out


def test_no_changes(work):
    w, mode = work
    mode.write_text("nada")
    out = B.program("Fijate si ya está hecho el saludo")
    assert "ARCHIVOS CAMBIADOS: ninguno" in out and "no cambió ningún archivo" in out


def test_parse_events_and_short_instructions():
    ev = [json.dumps({"type": "text", "sessionID": "s1", "part": {"type": "text", "text": "hola"}}), "basura",
          json.dumps({"type": "error", "sessionID": "s1", "error": {"message": "modelo caído"}})]
    p = B.parse_events(ev)
    assert p["session"] == "s1" and p["text"] == ["hola"] and p["errors"] == ["modelo caído"]
    with pytest.raises(B.BridgeError):
        B.program("hacelo")


def test_folder_without_git_detects_new_files(tmp_path):
    w = tmp_path / "suelta"
    w.mkdir()
    (w / "viejo.txt").write_text("x")
    before = B.snapshot(str(w))
    assert before["git"] is False
    (w / "contar.py").write_text("def contar(t):\n    return len(t.split())\n")
    (w / "viejo.txt").unlink()
    (w / "__pycache__").mkdir()
    (w / "__pycache__" / "c.pyc").write_text("")
    assert B.changed_files(str(w), before) == ["contar.py", "viejo.txt"]


def test_resolve_task_from_caller_folder(tmp_path, monkeypatch):
    import sqlite3
    db = tmp_path / "kanban.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE tasks (id, title, body, assignee, status, workspace_kind, workspace_path, started_at)")
    w = tmp_path / "carpeta"
    w.mkdir()
    con.execute("INSERT INTO tasks VALUES ('t_abcd9', 'X', 'b', 'dev', 'running', 'dir', ?, 1)", (str(w),))
    con.commit()
    def ro():
        c = sqlite3.connect(db)
        c.row_factory = sqlite3.Row
        return c
    monkeypatch.setattr(B, "_kanban", ro)
    monkeypatch.delenv("HERMES_KANBAN_TASK", raising=False)
    assert B.resolve_task(None, str(w))["id"] == "t_abcd9"
    assert B.resolve_task("t_abcd9")["workspace"] == str(w)
    with pytest.raises(B.BridgeError):
        B.resolve_task(None, str(tmp_path))


def test_model_follows_the_agent_unless_the_task_chose_one(monkeypatch):
    """Cambiar el modelo del agente con la tarea pausada o bloqueada vale al retomarla; el de la tarea, siempre."""
    agent_model = {"dev": "local/qwen"}
    monkeypatch.setattr("hmi.team_actions.agent_opencode", lambda name: agent_model.get(name, ""))
    monkeypatch.setattr("hmi.team.opencode_config", lambda: {"model": "local/default"})
    inherited = {"agent": "dev", "body": "Hacé X.\nModelo de OpenCode: el que tenga configurado el agente cuando programe."}
    old = {"agent": "dev", "body": "Hacé X.\nModelo de OpenCode para esta tarea: local/viejo"}       # tareas de antes
    chosen = {"agent": "dev", "body": "Hacé X.\nModelo de OpenCode elegido para esta tarea: opencode/glm-free"}
    assert B.model_for(inherited) == B.model_for(old) == "local/qwen"
    agent_model["dev"] = "opencode/deepseek-free"                     # el usuario lo cambia con la tarea pausada
    assert B.model_for(inherited) == B.model_for(old) == "opencode/deepseek-free"
    assert B.model_for(chosen) == "opencode/glm-free"
    agent_model.clear()
    assert B.model_for(inherited) == "local/default"
