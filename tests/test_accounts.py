"""Cuentas de proveedores para OpenCode: la clave va a su auth.json (solo el dueño la lee) y nunca se devuelve."""

import asyncio
import json
import os
import stat

import pytest

from hmi import main_model, team


@pytest.fixture
def oc(tmp_path, monkeypatch):
    auth = tmp_path / "data" / "auth.json"
    cfg = tmp_path / "opencode.json"
    cfg.write_text(json.dumps({"model": "modelos/qwen"}))
    monkeypatch.setattr(team, "opencode_auth_path", lambda: auth)
    monkeypatch.setattr(team, "opencode_path", lambda: cfg)
    listed = ["opencode/big-pickle", "modelos/qwen"]

    async def models(refresh=False):
        return listed + [f"{pid}/m{i}" for pid in json.loads(auth.read_text()) for i in range(3)] if auth.exists() else listed
    monkeypatch.setattr(team, "opencode_models", models)
    monkeypatch.setattr(team.providers, "check", lambda pid, key: ("clave" if "mala" in key else "red" if "corte" in key else "", [], {}))
    return auth, cfg


def run(c):
    return asyncio.run(c)


def test_add_saves_private_file_and_counts_models(oc):
    auth, _ = oc
    assert run(team.add_account("openrouter", "sk-or-v1-abcdef123")) == 3
    assert json.loads(auth.read_text()) == {"openrouter": {"type": "api", "key": "sk-or-v1-abcdef123"}}
    assert stat.S_IMODE(os.stat(auth).st_mode) == 0o600
    assert team.accounts() == [{"id": "openrouter", "name": "OpenRouter"}]
    assert "sk-or" not in json.dumps(team.accounts())


def test_keeps_other_accounts(oc):
    auth, _ = oc
    auth.parent.mkdir(parents=True)
    auth.write_text(json.dumps({"deepseek": {"type": "api", "key": "sk-old-123456"}}))
    run(team.add_account("openrouter", "sk-or-v1-abcdef123"))
    assert set(json.loads(auth.read_text())) == {"deepseek", "openrouter"}


@pytest.mark.parametrize("pid,key", [("nadie", "sk-123456789"), ("openrouter", "corta"), ("openrouter", "sk con espacios 123")])
def test_rejects_bad_input(oc, pid, key):
    with pytest.raises(team.OpenCodeError):
        run(team.add_account(pid, key))
    assert not oc[0].exists()


def test_remove_refuses_the_default_model(oc):
    auth, cfg = oc
    run(team.add_account("deepseek", "sk-1234567890"))
    cfg.write_text(json.dumps({"model": "deepseek/deepseek-chat"}))
    with pytest.raises(team.OpenCodeError, match="predeterminado"):
        run(team.remove_account("deepseek"))
    cfg.write_text(json.dumps({"model": "modelos/qwen"}))
    run(team.remove_account("deepseek"))
    assert json.loads(auth.read_text()) == {}
    with pytest.raises(team.OpenCodeError):
        run(team.remove_account("deepseek"))


def test_account_messages_are_owner_only():
    from hmi import users
    assert users.required("opencode_account_add") == "dueno"
    assert users.required("opencode_account_remove") == "dueno"


@pytest.mark.parametrize("key,says", [("sk-mala-123456", "no acepta"), ("sk-corte-123456", "no pude hablar")])
def test_a_key_that_does_not_work_is_not_saved(oc, key, says):
    with pytest.raises(team.OpenCodeError, match=says):
        run(team.add_account("anthropic", key))
    assert not oc[0].exists()


def test_remove_refuses_the_one_the_main_agent_uses(oc, monkeypatch):
    run(team.add_account("anthropic", "sk-ant-1234567"))
    monkeypatch.setattr(main_model, "current", lambda: {"url": "https://api.anthropic.com/v1", "model": "claude-opus-5-6"})
    with pytest.raises(team.OpenCodeError, match="primero dale otro"):
        run(team.remove_account("anthropic"))
    assert team.account_keys() == {"anthropic": "sk-ant-1234567"}
