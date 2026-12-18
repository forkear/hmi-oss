"""Poderes por agente (skills y herramientas) y memoria de trabajo por modelo."""

import json
from pathlib import Path

import pytest
import yaml

from hmi import context_limits as C
from hmi import context_stats as S
from hmi import powers as P
from hmi import team_actions as A


def _skill(base: Path, cat: str, name: str, desc: str) -> None:
    d = base / "skills" / cat / name
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {desc}\n---\n\n# {name}\n")


@pytest.fixture
def env(tmp_path, monkeypatch):
    hermes = tmp_path / "hermes"
    prof = hermes / "profiles" / "dev"
    prof.mkdir(parents=True)
    cfg = {"model": {"default": "qwen.gguf", "base_url": "http://127.0.0.1:9/v1"},
           "platform_toolsets": {"cli": ["terminal", "file", "skills", "browser", "computer_use"]},
           "skills": {"creation_nudge_interval": 15}}
    (prof / "config.yaml").write_text(yaml.safe_dump(cfg))
    (prof / "SOUL.md").write_text("Sos dev, desarrollador.")
    _skill(prof, "software-development", "systematic-debugging", "4-phase root cause debugging.")
    _skill(prof, "billetera-x", "billetera-x", "Use when working on the BilleteraX project (~/proyectos/billetera-x).")
    _skill(prof, "research", "product-research", "Use when Ana asks to research products.")
    _skill(prof, "email", "himalaya", "Himalaya CLI: IMAP/SMTP email from terminal.")
    _skill(prof, "autonomous-ai-agents", "opencode", "Delegate coding to OpenCode CLI.")
    _skill(prof, ".archive", "old", "archivada")
    monkeypatch.setattr(A, "profile_dir", lambda name: hermes / "profiles" / name)
    monkeypatch.setattr(A, "existing_profiles", lambda: {p.name for p in (hermes / "profiles").iterdir()})
    monkeypatch.setattr(A, "agent_role", lambda name: "dev")
    monkeypatch.setattr(P, "tool_costs", lambda prof, cfg, enabled: {"total": 9000, "exact": True,
                                                                       "save": {t: 500 for t in enabled}})
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(C, "_path", lambda: data / "context-limits.json")
    monkeypatch.setattr(C, "team_opencode_path", lambda: data / "opencode-team.json")
    monkeypatch.setattr(C, "server_window", lambda base: 131072)
    host = tmp_path / "opencode.json"
    host.write_text(json.dumps({"provider": {"local": {"options": {"baseURL": "http://127.0.0.1:9/v1"},
                                                       "models": {"qwen": {"limit": {"context": 120064, "output": 16384}}}}},
                                "model": "local/qwen"}))
    monkeypatch.setattr(C, "_host_opencode", lambda: host)
    return {"prof": prof, "data": data, "host": host}


def _cfg(prof):
    return yaml.safe_load((prof / "config.yaml").read_text())


def test_skills_listing_and_flags(env):
    names = {s["name"] for s in P.skills_of(env["prof"])}
    assert names == {"systematic-debugging", "billetera-x", "product-research", "himalaya", "opencode"}   # sin .archive
    v = P.view("dev")
    by = {s["name"]: s for s in v["skills"]}
    assert by["billetera-x"]["private"] and by["product-research"]["private"] and by["himalaya"]["private"]
    assert by["opencode"]["conflict"] and not by["opencode"]["private"]
    assert by["systematic-debugging"]["class"] and not by["systematic-debugging"]["private"]
    assert v["start"]["tools"] == 9000 and v["window"] == 131072


def test_default_off_turns_off_private_and_conflicting(env):
    off = P.default_off("dev")
    assert set(off) == {"billetera-x", "product-research", "himalaya", "opencode"}
    cfg = _cfg(env["prof"])
    assert cfg["skills"]["creation_nudge_interval"] == 15                 # lo demás del config queda igual
    assert set(cfg["skills"]["disabled"]) == set(off)
    assert P.default_off("dev") == []                                     # la segunda vez no hace nada


def test_set_power_skills_and_tools(env):
    P.set_power("dev", "skill", "systematic-debugging", False)
    assert "systematic-debugging" in _cfg(env["prof"])["skills"]["disabled"]
    P.set_power("dev", "skill", "systematic-debugging", True)
    assert "systematic-debugging" not in _cfg(env["prof"])["skills"]["disabled"]
    P.set_power("dev", "tool", "computer_use", False)
    assert "computer_use" not in _cfg(env["prof"])["platform_toolsets"]["cli"]
    P.set_power("dev", "tool", "web", True)
    assert "web" in _cfg(env["prof"])["platform_toolsets"]["cli"]
    with pytest.raises(P.PowersError):
        P.set_power("dev", "tool", "terminal", False)                    # necesaria
    with pytest.raises(P.PowersError):
        P.set_power("dev", "skill", "no-existe", True)
    with pytest.raises(P.PowersError):
        P.set_power("otro", "skill", "billetera-x", True)


def test_agent_context_limit(env):
    from hmi.nodes import key_for
    K = key_for("http://127.0.0.1:9/v1", "qwen.gguf")
    rows = C.agent_models()
    assert rows[0]["agents"] == ["dev"] and rows[0]["compact_at"] == int(131072 * 0.75)
    C.set_limit("agents", K, 65536)
    assert _cfg(env["prof"])["model"]["context_length"] == 65536
    assert C.agent_window(K) == 65536
    assert C.agent_models()[0]["compact_at"] == 49152
    with pytest.raises(C.ContextError):
        C.set_limit("agents", K, 8000)                         # menos del mínimo
    with pytest.raises(C.ContextError):
        C.set_limit("agents", K, 300000)                       # más de lo que tiene el servidor
    C.set_limit("agents", K, None)
    assert "context_length" not in _cfg(env["prof"])["model"]
    hist = C.load()["history"]
    assert [h["value"] for h in hist] == [65536, None]
    data = C.load()                                                       # el segundo cambio, una hora después
    data["history"][1]["at"] += 3600
    C._save(data)
    t0 = hist[0]["at"]
    assert C.value_at("agents", K, t0 - 1) is None                 # antes del primer cambio
    assert C.value_at("agents", K, t0 + 60) == 65536
    assert C.value_at("agents", K, t0 + 7200) is None              # volvió a la del modelo


def test_opencode_limit_uses_a_team_copy(env):
    before = env["host"].read_text()
    C.set_limit("opencode", "local/qwen", 65536)
    assert env["host"].read_text() == before                              # la configuración del usuario no se toca
    team = json.loads(C.team_opencode_config().read_text())
    lim = team["provider"]["local"]["models"]["qwen"]["limit"]
    assert lim["context"] == 65536 and lim["output"] == 16384
    C.set_limit("opencode", "local/qwen", 32768)                          # con poca memoria la reserva se achica
    lim = json.loads(C.team_opencode_config().read_text())["provider"]["local"]["models"]["qwen"]["limit"]
    assert lim == {"context": 32768, "output": 8192}
    with pytest.raises(C.ContextError):
        C.set_limit("opencode", "otro/modelo", 65536)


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


def test_same_model_on_two_nodes_keeps_separate_memory(env, monkeypatch):
    """Dos servidores con el mismo modelo (por ejemplo dos 3090 con Qwen): cada uno con su memoria de trabajo."""
    import yaml as Y
    from hmi.nodes import key_for
    hermes = env["prof"].parent
    other = hermes / "maria"
    other.mkdir()
    (other / "config.yaml").write_text(Y.safe_dump({"model": {"default": "qwen.gguf", "base_url": "http://10.0.0.2:8080/v1"}}))
    rows = {r["key"]: r for r in C.agent_models()}
    k1, k2 = key_for("http://127.0.0.1:9/v1", "qwen.gguf"), key_for("http://10.0.0.2:8080/v1", "qwen.gguf")
    assert set(rows) == {k1, k2} and rows[k1]["agents"] == ["dev"] and rows[k2]["agents"] == ["maria"]
    C.set_limit("agents", k2, 65536)
    assert "context_length" not in _cfg(env["prof"])["model"]                   # dev, en el otro nodo, no cambia
    assert Y.safe_load((other / "config.yaml").read_text())["model"]["context_length"] == 65536
