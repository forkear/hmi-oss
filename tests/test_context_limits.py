"""Memoria de trabajo por modelo."""

import json

import pytest

from hmi import context_limits as C
from hmi import context_stats as S


@pytest.fixture
def env(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(C, "_path", lambda: data / "context-limits.json")
    monkeypatch.setattr(C, "team_opencode_path", lambda: data / "opencode-team.json")
    monkeypatch.setattr("hmi.nodes.context_for", lambda base, model="": 131072)
    host = tmp_path / "opencode.json"
    host.write_text(json.dumps({"provider": {"local": {"options": {"baseURL": "http://127.0.0.1:9/v1"},
                                                       "models": {"qwen": {"limit": {"context": 120064, "output": 16384}}}}},
                                "model": "local/qwen"}))
    monkeypatch.setattr(C, "_host_opencode", lambda: host)
    return {"data": data, "host": host}


def test_opencode_limit_uses_a_team_copy(env):
    before = env["host"].read_text()
    C.set_limit("local/qwen", 65536)
    assert env["host"].read_text() == before                              # la configuración del usuario no se toca
    team = json.loads(C.team_opencode_config().read_text())
    lim = team["provider"]["local"]["models"]["qwen"]["limit"]
    assert lim["context"] == 65536 and lim["output"] == 16384
    C.set_limit("local/qwen", 32768)                          # con poca memoria la reserva se achica
    lim = json.loads(C.team_opencode_config().read_text())["provider"]["local"]["models"]["qwen"]["limit"]
    assert lim == {"context": 32768, "output": 8192}
    with pytest.raises(C.ContextError):
        C.set_limit("otro/modelo", 65536)
    with pytest.raises(C.ContextError):
        C.set_limit("local/qwen", 8000)                                    # menos del mínimo
    with pytest.raises(C.ContextError):
        C.set_limit("local/qwen", 300000)                                  # más de lo que tiene el servidor
    C.set_limit("local/qwen", None)
    assert [h["value"] for h in C.load()["history"]] == [65536, 32768, None]


def test_outcomes():
    assert S.outcome_of("blocked", "", "Detenida automáticamente: el agente repitió…") == "bucle"
    assert S.outcome_of("done", "completed", "") == "ok"
    assert S.outcome_of("blocked", "blocked", "falta la clave") == "bloqueada"
    assert S.outcome_of("failed", "timed_out", "") == "falló"


def _runs(value, ok, bad=0, minutes=5, **kw):
    one = {"started": 1, "minutes": minutes, "agent": "dev", "title": "x", "opencode_peak": 20000, "opencode_model": "local/qwen",
           "opencode_limit": value, "server": "como venía", "cut": False, **kw}
    return [{**one, "result": "ok"}] * ok + [{**one, "result": "bucle"}] * bad


def test_advice_picks_the_context_that_worked_best(env, monkeypatch):
    """Gana el que más tareas termina bien, no el que tiene tres de suerte ni lo que cortó una persona."""
    monkeypatch.setattr(S, "runs", lambda days=90: _runs(65536, 28, 2) + _runs(98304, 6, 6) + _runs(32768, 3)
                        + _runs(98304, 0, 50, cut=True) + _runs(98304, 40, opencode_model=""))
    C.set_limit("local/qwen", 98304)
    monkeypatch.setattr(C, "server_at", lambda t: "como venía")
    a = S.advice()["local/qwen"]
    assert a["now"] == 98304 and a["best"] == 65536
    assert [(t["value"], t["runs"], t["ok"], t["few"], t["best"], t["current"]) for t in a["tried"]] == [
        (32768, 3, 3, True, False, False), (65536, 30, 28, False, True, False), (98304, 12, 6, False, False, True)]
    assert a["next"] == 81920                                             # anda bien: un poco más grande


def test_advice_says_nothing_without_enough_tasks(env, monkeypatch):
    monkeypatch.setattr(S, "runs", lambda days=90: _runs(65536, 4))
    monkeypatch.setattr(C, "server_at", lambda t: "como venía")
    a = S.advice()["local/qwen"]
    assert a["best"] is None and a["next"] is None and a["tried"][0]["few"]


def test_without_a_limit_opencode_gets_the_server_one(env):
    """Sin límite OpenCode no resume nunca y la tarea se corta al llenar el servidor."""
    env["host"].write_text(json.dumps({"provider": {"local": {"options": {"baseURL": "http://127.0.0.1:9/v1"}, "models": {"qwen": {}}}}}))
    lim = json.loads(C.team_opencode_config().read_text())["provider"]["local"]["models"]["qwen"]["limit"]
    assert lim["context"] == 131072
