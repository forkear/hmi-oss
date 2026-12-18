"""Servidores de modelos de la red para OpenCode y el modelo con el que programa cada agente."""

import asyncio
import json

import pytest

from hmi import team as T
from hmi import team_actions as A


def run(c):
    return asyncio.run(c)


@pytest.fixture
def oc(tmp_path, monkeypatch):
    path = tmp_path / "opencode.json"
    path.write_text(json.dumps({"provider": {"local": {"name": "Local", "options": {"baseURL": "http://a:1/v1"},
                                                       "models": {"qwen": {}}}}, "model": "local/qwen"}))
    monkeypatch.setenv("HMI_OPENCODE_CONFIG", str(path))

    async def probe(url, key=""):
        return {"ok": True, "url": T._norm_url(url), "models": ["gemma-4", "mistral"], "took": 0.1}

    monkeypatch.setattr(T, "probe_server", probe)

    async def models(refresh=False):
        cfg = json.loads(path.read_text())
        return [f"{p}/{m}" for p, v in cfg["provider"].items() for m in v["models"]] + ["opencode/free"]

    monkeypatch.setattr(T, "opencode_models", models)
    return path


def test_urls_are_normalized():
    assert T._norm_url("http://192.168.1.30:8080") == "http://192.168.1.30:8080/v1"
    assert T._norm_url("http://pc.lan:1234/v1/") == "http://pc.lan:1234/v1"
    for bad in ("ftp://x", "http://x y", "javascript:alert(1)", ""):
        with pytest.raises(T.OpenCodeError):
            T._norm_url(bad)


def test_add_and_remove_server(oc):
    r = run(T.add_server("PC del taller", "http://192.168.1.30:8080", "", ["gemma-4"]))
    assert r == {"id": "pc-del-taller", "models": ["pc-del-taller/gemma-4"]}
    cfg = json.loads(oc.read_text())
    assert cfg["provider"]["pc-del-taller"]["options"]["baseURL"] == "http://192.168.1.30:8080/v1"
    assert list(cfg["provider"]["pc-del-taller"]["models"]) == ["gemma-4"]
    assert cfg["provider"]["local"]["models"] == {"qwen": {}}             # lo demás queda igual
    assert list(oc.parent.glob("opencode.json.bak-*"))                    # con copia previa
    with pytest.raises(T.OpenCodeError):
        T.remove_server("local")                                          # es el predeterminado
    T.remove_server("pc-del-taller")
    assert "pc-del-taller" not in json.loads(oc.read_text())["provider"]


def test_agent_model_lives_in_its_soul(oc, tmp_path, monkeypatch):
    prof = tmp_path / "profiles" / "dev"
    prof.mkdir(parents=True)
    (prof / "SOUL.md").write_text("# SOUL\n\nSos dev.\n")
    monkeypatch.setattr(A, "profile_dir", lambda name: tmp_path / "profiles" / name)
    monkeypatch.setattr(A, "existing_profiles", lambda: {"dev"})
    assert A.agent_opencode("dev") == ""
    run(A.set_agent_opencode("dev", "opencode/free"))
    assert A.agent_opencode("dev") == "opencode/free"
    run(A.set_agent_opencode("dev", "local/qwen"))                        # se reemplaza, no se repite
    soul = (prof / "SOUL.md").read_text()
    assert soul.count("<!-- hmi:opencode -->") == 1 and "`-m local/qwen`" in soul and soul.startswith("# SOUL\n\nSos dev.")
    run(A.set_agent_opencode("dev", ""))                                  # volver al predeterminado
    assert A.agent_opencode("dev") == "" and "hmi:opencode" not in (prof / "SOUL.md").read_text()
    with pytest.raises(A.TeamError):
        run(A.set_agent_opencode("dev", "nada/inventado"))
