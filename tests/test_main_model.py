"""El modelo del agente principal: se prueba antes, y si Hermes no vuelve queda el de antes."""

import asyncio
import dataclasses

import pytest
import yaml

from hmi import bench, main_model as M, nodes as N

OLD = {"model": {"provider": "custom", "base_url": "http://viejo:1/v1", "default": "viejo", "api_key": "k"}, "memory": {"x": 1}}


@pytest.fixture
def env(tmp_path, monkeypatch):
    (tmp_path / "config.yaml").write_text(yaml.safe_dump(OLD))
    monkeypatch.setattr(M, "settings", dataclasses.replace(M.settings, hermes_home=tmp_path))
    node = N.Node(id="a", url="http://gpu:8080/v1", ok=True, models=["/m/qwen.gguf", "chico", "nomic-embed"],
                  info={"/m/qwen.gguf": {"chat": True, "tools": True, "context": 65536}, "chico": {"chat": True, "context": 8192},
                        "nomic-embed": {"chat": False}})
    monkeypatch.setattr(N, "find", lambda url: node if url == node.url else None)
    works = {"tools": True}

    async def tools(m):
        return works["tools"]
    monkeypatch.setattr(bench, "uses_tools", tools)
    return tmp_path / "config.yaml", works


def use(model, up=True, url="http://gpu:8080/v1"):
    calls = []

    async def restart():
        calls.append(1)
        return up
    try:
        asyncio.run(M.use(url, model, restart))
        return "", calls
    except (M.MainModelError, bench.BenchError) as e:
        return str(e), calls


def test_changes_only_the_model(env):
    path, _ = env
    assert use("qwen.gguf") == ("", [1])
    cfg = yaml.safe_load(path.read_text())
    assert cfg["model"]["base_url"] == "http://gpu:8080/v1" and cfg["model"]["default"] == "qwen.gguf" and cfg["memory"] == {"x": 1}


def test_goes_back_if_hermes_does_not_start(env):
    err, calls = use("qwen.gguf", up=False)
    assert "anterior" in err and calls == [1, 1] and yaml.safe_load(env[0].read_text()) == OLD


@pytest.mark.parametrize("model,url", [("chico", "http://gpu:8080/v1"), ("nomic-embed", "http://gpu:8080/v1"), ("nada", "http://gpu:8080/v1"),
                                       ("qwen.gguf", "http://otro:1/v1")])
def test_refuses_without_touching_anything(env, model, url):
    err, calls = use(model, url=url)
    assert err and calls == [] and yaml.safe_load(env[0].read_text()) == OLD


def test_refuses_a_model_that_does_not_use_tools(env):
    env[1]["tools"] = False
    err, calls = use("qwen.gguf")
    assert "herramienta" in err and calls == [] and yaml.safe_load(env[0].read_text()) == OLD
