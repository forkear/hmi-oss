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
    monkeypatch.setattr("hmi.nodes.context_for", lambda base: 131072)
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


def test_stats_are_grouped_by_configuration_period(env, monkeypatch):
    """Cada cambio (slider o servidor) abre un período; una tarea sin OpenCode igual cuenta con la configuración que
    había (antes salía "OpenCode sin tocar"). El último período es el actual."""
    data = C.load()
    data["history"] = [{"at": 1000, "kind": "agents", "model": "qwen.gguf", "value": 65536},
                       {"at": 1001, "kind": "opencode", "model": "local/qwen", "value": 65536},
                       {"at": 2000, "kind": "server", "note": "K q8_0"}]
    C._save(data)
    runs = [{"started": 500, "minutes": 4, "result": "ok", "agent": "dev", "title": "a", "agent_peak": 90000, "opencode_peak": None},
            {"started": 1500, "minutes": 9, "result": "bucle", "agent": "darkbit", "title": "b", "agent_peak": 50000, "opencode_peak": None},
            {"started": 2500, "minutes": 2, "result": "ok", "agent": "dev", "title": "c", "agent_peak": 30000, "opencode_peak": 20000},
            {"started": 2600, "minutes": 3, "result": "ok", "agent": "dev", "title": "d", "agent_peak": 30000, "opencode_peak": None}]
    monkeypatch.setattr(S, "runs", lambda days=30: runs)
    g = S.summary()
    assert [x["current"] for x in g] == [True, False, False]
    assert g[0]["label"] == {"agents": "64K", "opencode": "64K", "server": "K q8_0"} and g[0]["runs"] == 2 and g[0]["ok"] == 2
    assert g[1]["label"] == {"agents": "64K", "opencode": "64K", "server": "como venía"} and g[1]["loops"] == 1
    assert g[2]["label"]["agents"] == "la del modelo" and g[2]["runs"] == 1
    assert [x["r"] for x in g[0]["timeline"]] == ["ok", "ok"]

