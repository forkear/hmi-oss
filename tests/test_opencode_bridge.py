"""OpenCode: leer lo que responde, mirar qué cambió, verificar y con qué modelo."""

import json

from hmi import opencode_bridge as B

def test_parse_events_and_short_instructions():
    ev = [json.dumps({"type": "text", "sessionID": "s1", "part": {"type": "text", "text": "hola"}}), "basura",
          json.dumps({"type": "error", "sessionID": "s1", "error": {"message": "modelo caído"}})]
    p = B.parse_events(ev)
    assert p["session"] == "s1" and p["text"] == ["hola"] and p["errors"] == ["modelo caído"]


def test_checks_the_syntax_of_what_changed(tmp_path):
    (tmp_path / "hola.js").write_text("function saludar(n) { return 'Hola ' + n; }\n")
    ok, lines = B.verify(str(tmp_path), ["hola.js"])
    assert ok and any("sintaxis de hola.js: ok" in x for x in lines)
    (tmp_path / "hola.js").write_text("function saludar(n) { return 'Hola ' + ; }\n")
    ok, lines = B.verify(str(tmp_path), ["hola.js"])
    assert not ok and any("sintaxis de hola.js: FALLÓ" in x for x in lines)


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


def test_model_follows_the_agent_unless_the_task_chose_one(monkeypatch):
    """Cambiar el modelo del agente con la tarea pausada o bloqueada vale al retomarla; el de la tarea, siempre."""
    agent_model = {"dev": "local/qwen"}
    monkeypatch.setattr("hmi.team_actions.agent_opencode", lambda name: agent_model.get(name, ""))
    monkeypatch.setattr("hmi.team.opencode_config", lambda: {"model": "local/default"})
    from hmi.worker import model_for
    inherited = ("dev", "Hacé X.")
    old = ("dev", "Hacé X.\nModelo de OpenCode para esta tarea: local/viejo")       # tareas de antes
    chosen = ("dev", "Hacé X.\nModelo de OpenCode elegido para esta tarea: opencode/glm-free")
    assert model_for(*inherited) == model_for(*old) == "local/qwen"
    agent_model["dev"] = "opencode/deepseek-free"                     # el usuario lo cambia con la tarea pausada
    assert model_for(*inherited) == model_for(*old) == "opencode/deepseek-free"
    assert model_for(*chosen) == "opencode/glm-free"
    agent_model.clear()
    assert model_for(*inherited) == "local/default"
