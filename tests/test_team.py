"""Panel Equipo: perfiles de Hermes, tareas del kanban (solo lectura) y configuración de OpenCode."""

import asyncio
import json
import sqlite3

import pytest

from hmi import team


def _home(tmp_path):
    home = tmp_path / "hermes"
    (home / "profiles" / "dev").mkdir(parents=True)
    (home / "config.yaml").write_text("model:\n  default: Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf\n")
    (home / "SOUL.md").write_text("# SOUL\n\n_Sos Aurora._\n")
    (home / "profile.yaml").write_text("display_name: Aurora\n")
    (home / "profiles" / "dev" / "profile.yaml").write_text("description: Desarrollador con OpenCode\n")
    (home / "profiles" / "dev" / "config.yaml").write_text("model:\n  default: otro-modelo.gguf\n")
    (home / "profiles" / ".deleted").mkdir()                     # carpeta interna de Hermes: no es un perfil
    (home / "profiles" / "a-medias").mkdir()                     # sin config.yaml: tampoco
    con = sqlite3.connect(home / "kanban.db")
    con.executescript("""
      CREATE TABLE tasks (id TEXT, title TEXT, body TEXT, assignee TEXT, status TEXT, created_by TEXT, created_at INT,
        started_at INT, completed_at INT, workspace_kind TEXT, workspace_path TEXT, result TEXT, last_failure_error TEXT);
      CREATE TABLE task_runs (id INTEGER PRIMARY KEY, task_id TEXT, status TEXT, outcome TEXT, started_at INT,
        ended_at INT, summary TEXT, error TEXT);
      CREATE TABLE task_comments (id INTEGER PRIMARY KEY, task_id TEXT, author TEXT, body TEXT, created_at INT);
      INSERT INTO tasks VALUES ('t1','Gastos CSV','hacelo','dev','done','principal',100,110,184,'dir','/home/u/equipo/dev/g',NULL,NULL);
      INSERT INTO tasks VALUES ('t2','Otra','b','dev','running','principal',200,210,NULL,'scratch',NULL,NULL,NULL);
      INSERT INTO task_runs (task_id,status,outcome,started_at,ended_at,summary) VALUES ('t1','done','completed',110,184,'3 tests OK, token=abcdefghijkl');
      INSERT INTO task_comments (task_id,author,body,created_at) VALUES ('t1','principal','bien',190);
    """)
    con.commit()
    con.close()
    return home


def test_team_reads_profiles_and_tasks(tmp_path, monkeypatch):
    monkeypatch.setattr("hmi.crew.root", lambda: tmp_path / "hermes" / "profiles")
    monkeypatch.setattr("hmi.worker.model_for", lambda name, body="": "local/otro-modelo.gguf")
    t = team.team(_home(tmp_path))
    assert [p["id"] for p in t["profiles"]] == ["default", "dev"]
    main, dev = t["profiles"]
    assert main["main"] and main["name"] == "Aurora" and main["model"] == "Qwen4-35B-A3B-UD-IQ4_XS"
    assert dev["description"] == "Desarrollador con OpenCode" and dev["model"] == "otro-modelo"
    assert dev["current"]["id"] == "t2" and dev["done"] == 1 and dev["last"]["title"] == "Gastos CSV"
    first, second = t["tasks"]
    assert first["id"] == "t2"                                   # lo que está en curso, primero
    assert second["took"] == 74 and second["workspace"] == "/home/u/equipo/dev/g"
    assert "abcdefghijkl" not in second["summary"]               # secretos enmascarados
    assert second["comments"] == []                              # el panel no lleva los comentarios de las hechas…
    assert team.tasks(_home(tmp_path / "otra"))[1]["comments"][0]["body"] == "bien"   # …la lista completa sí


def test_team_without_kanban(tmp_path):
    home = tmp_path / "vacio"
    home.mkdir()
    assert team.team(home)["tasks"] == [] and team.team(home)["profiles"][0]["main"]


@pytest.fixture
def oc(tmp_path, monkeypatch):
    path = tmp_path / "opencode.json"
    path.write_text(json.dumps({"$schema": "x", "provider": {"local": {"name": "Local", "options": {"baseURL": "http://h/v1"},
                    "models": {"Qwen": {"name": "Qwen", "limit": {"context": 120064}}}}}, "model": "local/Qwen"}, indent=2))
    monkeypatch.setenv("HMI_OPENCODE_CONFIG", str(path))
    monkeypatch.setattr(team, "_models_cache", (1e18, ["local/Qwen", "opencode/glm-free"]))
    return path


def test_opencode_config(oc):
    c = team.opencode_config()
    assert c["model"] == "local/Qwen"
    assert c["providers"][0]["models"] == [{"id": "local/Qwen", "name": "Qwen", "context": 120064}]


def test_set_opencode_model_keeps_the_rest_and_backs_up(oc):
    before = asyncio.run(team.set_opencode_model("opencode/glm-free"))
    data = json.loads(oc.read_text())
    assert before == "local/Qwen" and data["model"] == "opencode/glm-free"
    assert data["provider"]["local"]["options"]["baseURL"] == "http://h/v1" and data["$schema"] == "x"
    backups = list(oc.parent.glob("opencode.json.bak-*"))
    assert len(backups) == 1 and json.loads(backups[0].read_text())["model"] == "local/Qwen"


@pytest.mark.parametrize("model", ["inventado/modelo", "local/Qwen; rm -rf ~", "", "sin-barra"])
def test_set_opencode_model_rejects_unknown(oc, model):
    with pytest.raises(team.OpenCodeError):
        asyncio.run(team.set_opencode_model(model))
    assert json.loads(oc.read_text())["model"] == "local/Qwen"
    assert asyncio.run(team.test_opencode_model(model))["ok"] is False
