"""Una sola lista de modelos: los servidores de la red también quedan para OpenCode, y cada agente de OpenCode
trabaja en el servidor de su «Programa con» (o en internet, sin ocupar lugar en ninguno)."""

import json

import pytest

from hmi import crew, nodes as N, team, team_actions as A, worker


@pytest.fixture
def oc(tmp_path, monkeypatch):
    path = tmp_path / "opencode.json"
    path.write_text(json.dumps({"model": "casa/qwen", "provider": {
        "casa": {"npm": "@ai-sdk/openai-compatible", "name": "Casa", "options": {"baseURL": "http://gpu:8080/v1"},
                 "models": {"qwen": {"name": "qwen"}}}}}))
    monkeypatch.setattr(team, "opencode_path", lambda: path)
    return path


def node(url, models, name="Visión", ok=True, vision=(), source="opencode"):
    return N.Node(id="", url=url, name=name, ok=ok, models=list(models), vision=list(vision), source=source)


def test_sync_adds_missing_servers_and_models(oc):
    found = [node("http://gpu:8080/v1", ["qwen", "/modelos/otro"], name="Casa", source="manual"),
             node("http://ojos:1235/v1", ["qwen3-vl", "text-embedding-nomic-embed-text-v1.5"], vision=["qwen3-vl"]),
             node("http://caido:1/v1", ["x"], ok=False)]
    assert team.sync_servers(found) == 2
    prov = json.loads(oc.read_text())["provider"]
    assert set(prov["casa"]["models"]) == {"qwen", "otro"}
    new = next(p for p in prov.values() if p["options"]["baseURL"] == "http://ojos:1235/v1")
    assert list(new["models"]) == ["qwen3-vl"]
    assert not any("caido" in p["options"]["baseURL"] for p in prov.values())
    assert team.sync_servers(found) == 0                      # ya está: no reescribe
    found[0].name = "Victoria"                                # un solo nombre por máquina: el de la lista
    assert team.sync_servers(found) == 1
    assert json.loads(oc.read_text())["provider"]["casa"]["name"] == "Victoria"


def test_remove_takes_it_out_of_opencode_but_not_the_default(oc):
    team.sync_servers([node("http://ojos:1235/v1", ["vl"])])
    assert team.remove_servers_at("http://ojos:1235") == 1
    assert len(json.loads(oc.read_text())["provider"]) == 1
    with pytest.raises(team.OpenCodeError, match="predeterminado"):
        team.remove_servers_at("http://gpu:8080/v1")


@pytest.fixture
def agents(oc, monkeypatch):
    chosen = {}
    monkeypatch.setattr(A, "agent_opencode", lambda n: chosen.get(n, ""))
    monkeypatch.setattr(A, "existing_profiles", lambda: {"iris", "lince"})
    monkeypatch.setattr(crew, "is_crew", lambda n: True)
    monkeypatch.setattr(N, "_profile_cfg", lambda a: (None, {"model": {"base_url": "http://viejo:1/v1", "default": "q"}}))
    return chosen


def test_agent_server_comes_from_its_programming_model(agents):
    assert N.agent_node("iris") == {"url": "http://gpu:8080/v1", "model": "qwen"}       # el predeterminado
    agents["iris"] = "opencode/big-pickle-free"
    assert N.agent_node("iris") == {"url": "", "model": "opencode/big-pickle-free"}    # internet: sin servidor
    assert worker.model_for("iris") == "opencode/big-pickle-free"
    assert worker.model_for("lince") == "casa/qwen"          # sin elegir: el predeterminado (no el campo viejo)


def test_cloud_agents_do_not_wait_for_a_server(agents, monkeypatch):
    agents["iris"] = "openrouter/algo"
    monkeypatch.setattr(N, "find", lambda url: node(url, ["qwen"], name="Casa") if url == "http://gpu:8080/v1" else None)
    cap = N.capacity()
    cloud = next(n for n in cap["by_node"] if n["url"] == "")
    assert cloud["agents"] == ["iris"] and cap["total"] == 2
    monkeypatch.setattr(worker, "node_slots", lambda: {"http://gpu:8080/v1": 1})
    monkeypatch.setattr(worker, "running_by_node", lambda: {"http://gpu:8080/v1": 1})   # la casa, llena
    monkeypatch.setattr(worker, "jobs", {})
    picked = worker.pick([{"id": "t_1", "assignee": "lince"}, {"id": "t_2", "assignee": "iris"}])
    assert [t["id"] for t in picked] == ["t_2"]


def test_migration_keeps_what_each_agent_was_using(oc, tmp_path, monkeypatch):
    team.sync_servers([node("http://otra:9/v1", ["grande"], name="Otra")])
    root = tmp_path / "crew"
    root.mkdir()
    monkeypatch.setattr(crew, "root", lambda: root)
    monkeypatch.setattr(crew, "names", lambda: {"iris", "lince", "nova"})
    where = {"iris": ("http://otra:9/v1", "grande"), "lince": ("http://gpu:8080/v1", "qwen"), "nova": ("http://nada:1/v1", "x")}
    monkeypatch.setattr(N, "profile_node", lambda a: {"url": where[a][0], "model": where[a][1]})
    monkeypatch.setattr(A, "agent_opencode", lambda n: "")
    wrote = {}
    monkeypatch.setattr(A, "_write_agent_model", lambda n, m: wrote.__setitem__(n, m))
    assert A.migrate_crew_models() == ["iris"]
    assert wrote == {"iris": f"{next(p for p, v in json.loads(oc.read_text())['provider'].items() if v['name'] == 'Otra')}/grande"}
    assert A.migrate_crew_models() == []                     # una sola vez
