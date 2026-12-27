"""Consumo: de dónde salen los tokens, a quién se le anotan y qué dice la comparación de modelos."""

import dataclasses
import json
import sqlite3
import time

import pytest

from hmi import context_stats, effort, projects, usage

M, M2 = "casa/qwen", "casa/otro"


@pytest.fixture
def home(tmp_path, monkeypatch):
    s = dataclasses.replace(usage.settings, data_dir=tmp_path / "data", hermes_home=tmp_path / "hermes")
    monkeypatch.setattr(usage, "settings", s)
    monkeypatch.setattr(usage, "_synced", 0.0)
    monkeypatch.setattr(projects, "root", lambda: tmp_path / "proyectos")
    monkeypatch.setattr(usage, "_project_names", lambda: {"juego": "Juego"})
    monkeypatch.setattr(context_stats, "_opencode_dbs", lambda: [tmp_path / "oc.db"])
    monkeypatch.setattr(usage, "model_key", lambda url, model: f"casa/{model}")
    (tmp_path / "hermes").mkdir()
    con = sqlite3.connect(tmp_path / "oc.db")
    con.executescript("CREATE TABLE session (id TEXT, directory TEXT); "
                      "CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT, time_created INT, time_updated INT, data TEXT);")
    con.commit(); con.close()
    con = sqlite3.connect(tmp_path / "hermes" / "kanban.db")
    con.executescript("CREATE TABLE tasks (id TEXT, title TEXT, workspace_kind TEXT, workspace_path TEXT); CREATE TABLE task_runs "
                      "(id INTEGER PRIMARY KEY, task_id TEXT, profile TEXT, status TEXT, outcome TEXT, started_at INT, ended_at INT, summary TEXT, error TEXT);")
    con.commit(); con.close()
    return tmp_path


NOW = int(time.time()) - 5000


def run(home, task, start, end, outcome="completed", agent="nova", work=None):
    con = sqlite3.connect(home / "hermes" / "kanban.db")
    if not con.execute("SELECT 1 FROM tasks WHERE id = ?", (task,)).fetchone():
        con.execute("INSERT INTO tasks VALUES (?,?,'dir',?)", (task, f"Tarea {task}", str(work or home / "proyectos" / "juego")))
    con.execute("INSERT INTO task_runs (task_id, profile, status, outcome, started_at, ended_at) VALUES (?,?,?,?,?,?)",
                (task, agent, "done" if outcome == "completed" else outcome, outcome, NOW + start, NOW + end))
    con.commit(); con.close()


def msg(home, mid, at, new, out, cached=0, model=M, folder="juego", cost=0.0, reasoning=0):
    con = sqlite3.connect(home / "oc.db")
    d = str(home / "proyectos" / folder)
    con.execute("INSERT INTO session SELECT ?, ? WHERE NOT EXISTS (SELECT 1 FROM session WHERE id = ?)", (d, d, d))
    pid, mod = model.split("/")
    con.execute("INSERT OR REPLACE INTO message VALUES (?,?,?,?,?)", (mid, d, (NOW + at) * 1000, (NOW + at) * 1000, json.dumps(
        {"role": "assistant", "providerID": pid, "modelID": mod, "cost": cost,
         "tokens": {"input": new, "output": out, "reasoning": reasoning, "cache": {"read": cached, "write": 0}}})))
    con.commit(); con.close()


def test_tokens_go_to_the_task_agent_and_project(home):
    run(home, "t_1", 0, 100)
    run(home, "t_2", 200, 300, agent="iris")
    msg(home, "a", 10, 100, 20, cached=1000, reasoning=5, cost=0.25)
    msg(home, "b", 250, 7, 3)
    msg(home, "c", 260, 1, 1, folder=".ramas/juego--t_2")          # la rama aparte de la tarea
    usage.sync(True)
    r = usage.report()
    assert r["total"] == {"input": 108, "cached": 1000, "output": 29, "calls": 3, "cost": 0.25}
    assert {g["key"]: g["input"] for g in r["agents"]} == {"nova": 100, "iris": 8}
    assert [(g["key"], g["name"], g["calls"]) for g in r["projects"]] == [("juego", "Juego", 3)]
    assert usage.report(agent="iris")["total"]["output"] == 4


def test_reading_twice_does_not_count_twice_and_updates_unfinished(home):
    run(home, "t_1", 0, 100)
    msg(home, "a", 10, 50, 1)
    usage.sync(True)
    msg(home, "a", 10, 50, 30)                 # el mismo mensaje, ya completo
    usage.sync(True); usage.sync(True)
    assert usage.report()["total"]["output"] == 30 and usage.report()["total"]["calls"] == 1


def test_history_survives_deleting_everything(home):
    run(home, "t_1", 0, 100)
    msg(home, "a", 10, 50, 5)
    usage.sync(True)
    (home / "oc.db").unlink(); (home / "hermes" / "kanban.db").unlink()
    usage.sync(True)
    r = usage.report(slug="juego", days=0)
    assert r["total"]["input"] == 50 and r["tasks"]["done"] == 1 and r["top"][0]["title"] == "Tarea t_1"


def test_hermes_sessions_count_only_what_grew(home):
    con = sqlite3.connect(home / "hermes" / "state.db")
    con.execute("CREATE TABLE sessions (id TEXT, model TEXT, billing_base_url TEXT, started_at REAL, last_activity_at REAL, input_tokens INT, "
                "cache_read_tokens INT, cache_write_tokens INT, output_tokens INT, api_call_count INT)")
    con.execute("INSERT INTO sessions VALUES ('s', 'qwen', '', ?, ?, 100, 500, 0, 10, 2)", (NOW, NOW + 50))
    con.commit()
    usage.sync(True)
    con.execute("UPDATE sessions SET input_tokens = 130, output_tokens = 15, api_call_count = 3"); con.commit(); con.close()
    usage.sync(True); usage.sync(True)
    r = usage.report()
    assert r["total"] == {"input": 130, "cached": 500, "output": 15, "calls": 3, "cost": 0}
    assert r["agents"][0]["key"] == "default" and r["kinds"][0]["label"] == "Charlas"


def test_models_compared_by_result_not_only_by_tokens(home):
    for i in range(8):                                    # qwen: 8 tareas, una necesitó un segundo intento
        t = f"t_{i}"
        if i == 0:
            run(home, t, 0, 60, "blocked"); msg(home, "x", 5, 10, 0)
            run(home, t, 100, 160); msg(home, "y", 105, 90, 0)
        else:
            run(home, t, i * 200, i * 200 + 120); msg(home, t, i * 200 + 5, 100, 0)
    run(home, "p", 3000, 3010, "reclaimed"); msg(home, "p", 3001, 5, 0)          # la cortó una persona: no cuenta
    run(home, "otro", 4000, 4060); msg(home, "o", 4001, 40, 0, model=M2)
    usage.sync(True)
    by = {m["model"]: m for m in usage.report()["models"]}
    a, b = by[M], by[M2]
    assert (a["tasks"], a["runs"], a["done"], a["first"], a["tried"], a["blocked"], a["failed"]) == (8, 9, 8, 7, 8, 1, 0)
    assert a["per_task"] == 100 and a["minutes"] == 2.0 and not a["few"]
    assert b["tasks"] == 1 and b["few"]


def test_effort_splits_the_same_model(home):
    run(home, "t_1", 0, 100); msg(home, "a", 10, 5, 5)
    run(home, "t_2", 200, 300); msg(home, "b", 210, 5, 5)
    with usage._db() as con:
        con.execute("INSERT INTO esfuerzo VALUES ('t_2', ?, 'off')", (NOW + 200,))
    usage.sync(True)
    assert {(m["effort"], m["tasks"]) for m in usage.report()["models"]} == {("", 1), ("off", 1)}


def test_direct_calls_carry_who_asked_and_never_raise(home, monkeypatch):
    tok = usage.scope.set({"kind": "meeting", "slug": "juego"})
    try:
        usage.record("http://x/v1", "qwen", {"prompt_tokens": 100, "completion_tokens": 9, "prompt_tokens_details": {"cached_tokens": 60}})
        usage.record("http://x/v1", "qwen", None)
    finally:
        usage.scope.reset(tok)
    r = usage.report(slug="juego")
    assert r["total"] == {"input": 40, "cached": 60, "output": 9, "calls": 1, "cost": 0} and r["kinds"][0]["key"] == "meeting"
    monkeypatch.setattr(usage, "_db", lambda: 1 / 0)
    usage.record("http://x/v1", "qwen", {"prompt_tokens": 1})


def test_series_has_every_day_in_the_persons_timezone():
    at = 1_800_000_000 // 86400 * 86400 + 3600                  # 01:00 UTC: en UTC-3 todavía es el día anterior
    rows = [{"at": at, "input": 5, "output": 1}, {"at": at + 3 * 86400, "input": 2, "output": 0}]
    s = usage._series(rows, 180, 0)
    assert s["step"] == 1 and [p["input"] for p in s["points"]] == [5, 0, 0, 2]
    assert s["points"][0]["day"] == at // 86400 - 1
    long = usage._series(rows + [{"at": at + 80 * 86400, "input": 9, "output": 0}], 0, 0)
    assert long["step"] == 7 and sum(p["input"] for p in long["points"]) == 16


QWEN = ("{%- if reasoning_effort is not none and reasoning_effort not in ('xhigh', 'high', 'low', 'off') -%}{%- endif -%}"
        "{%- set effort = reasoning_effort if reasoning_effort is not none else 'high' -%}{{ enable_thinking }}")


def test_only_the_levels_the_model_accepts(monkeypatch):
    info = effort.from_template(QWEN)
    assert set(info["levels"]) == {"off", "low", "high", "xhigh"} and info["default"] == "high"
    assert info["levels"]["off"] == {"chat_template_kwargs": {"enable_thinking": False}}      # «off» solo: llama.cpp da error
    monkeypatch.setattr(effort, "known", lambda m: info)
    assert [o["id"] for o in effort.options("casa/qwen")] == ["off", "low", "", "xhigh"]       # high ya es Normal
    assert set(effort.from_template("{% if enable_thinking %}")["levels"]) == {"off"}
    assert effort.from_template("hola")["levels"] == {}


def test_variants_from_opencode_catalog():
    text = 'opencode/beam-free\n{\n "id": "beam-free",\n "variants": {"low": {}, "max": {"a": {"b": 1}}}\n}\nopencode/simple\n{\n "variants": {}\n}\n'
    assert effort.parse_variants(text) == {"opencode/beam-free": ["low", "max"], "opencode/simple": []}


def test_run_uses_the_level_only_if_the_model_accepts_it(monkeypatch):
    monkeypatch.setattr(effort, "chosen", lambda a: "xhigh")
    monkeypatch.setattr(effort, "known", lambda m: effort.from_template(QWEN) if m == "casa/qwen.gguf"
                        else {"levels": {"xhigh": {"variant": "xhigh"}}, "default": ""} if m == "nube/x" else {"levels": {}, "default": ""})
    level, cfg, variant = effort.for_run("nova", "casa/qwen.gguf")
    assert level == "xhigh" and not variant
    assert cfg["provider"]["casa"]["models"]["qwen.gguf"]["options"] == {"chat_template_kwargs": {"reasoning_effort": "xhigh"}}
    assert effort.for_run("nova", "nube/x") == ("xhigh", {}, "xhigh")
    assert effort.for_run("nova", "otro/y") == ("", {}, "")


def test_a_level_the_server_rejects_is_not_saved(tmp_path, monkeypatch):
    from hmi import team_actions, worker
    monkeypatch.setattr(team_actions, "existing_profiles", lambda: {"nova"})
    monkeypatch.setattr(team_actions, "profile_dir", lambda n: tmp_path)
    monkeypatch.setattr(worker, "model_for", lambda a: "casa/qwen")
    monkeypatch.setattr(effort, "known", lambda m: effort.from_template(QWEN))
    monkeypatch.setattr(effort, "_try", lambda m, o: None)
    assert effort.choose("nova", "off") == "Sin pensar" and effort.chosen("nova") == "off"

    def no(m, o):
        raise effort.EffortError("rechazado")
    monkeypatch.setattr(effort, "_try", no)
    with pytest.raises(effort.EffortError):
        effort.choose("nova", "xhigh")
    assert effort.chosen("nova") == "off"
    assert effort.choose("nova", "") == "Normal" and effort.chosen("nova") == ""


def test_opencode_error_reason_is_kept():
    from hmi.opencode_bridge import parse_events
    e = {"type": "error", "error": {"name": "APIError", "data": {"message": "Conflicting thinking settings"}}}
    assert parse_events([json.dumps(e)])["errors"] == ["Conflicting thinking settings"]


def test_an_automatic_retry_is_a_failed_try_but_a_restart_or_a_person_is_not(home):
    run(home, "solo", 0, 60, "reclaimed"); run(home, "solo", 100, 160)            # no salió: la HMI la reintentó
    run(home, "luz", 200, 260, "reclaimed"); run(home, "luz", 300, 360)           # se reinició la máquina
    run(home, "freno", 400, 460, "blocked"); run(home, "freno", 500, 560)         # la detuvo una persona
    con = sqlite3.connect(home / "hermes" / "kanban.db")
    con.execute("CREATE TABLE task_comments (id INTEGER PRIMARY KEY, task_id TEXT, author TEXT, body TEXT, created_at INT)")
    con.execute("INSERT INTO task_comments VALUES (1,'solo','nova','Sigo.\nEl intento 1 no salió: no cambió ningún archivo. Lo reintenta solo.',?)", (NOW + 61,))
    con.execute("INSERT INTO task_comments VALUES (2,'luz','ana','este intento me gusta',?)", (NOW + 261,))
    con.execute("UPDATE task_runs SET summary = 'Detenida por el usuario desde el HMI.' WHERE task_id = 'freno' AND outcome = 'blocked'")
    con.commit(); con.close()
    usage.sync(True)
    with usage._db() as con:
        got = {}
        for r in con.execute("SELECT task, result FROM corrida ORDER BY started"):
            got.setdefault(r["task"], []).append(r["result"])
        from hmi import team_stats
        nova = team_stats.agents([dict(r) for r in con.execute("SELECT * FROM corrida ORDER BY started")])["nova"]
    assert got == {"solo": ["falló", "ok"], "luz": ["", "ok"], "freno": ["", "ok"]}
    assert (nova["tried"], nova["first"], nova["stuck"]) == (3, 2, 1)
