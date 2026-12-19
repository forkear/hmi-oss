"""Avisos Web Push: claves, suscripciones y a quién le llegan."""

import asyncio
import dataclasses

import pytest

from hmi import push


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(push, "settings", dataclasses.replace(push.settings, data_dir=tmp_path))


SUB = {"endpoint": "https://push.example/abc", "keys": {"p256dh": "BPk", "auth": "xyz"}}


def test_key_and_subscriptions():
    k = push.public_key()
    assert len(k) > 80 and push.public_key() == k              # se crea una vez y se reusa
    assert push.subscribe("ana", SUB) == 1 and push.subscribe("ana", SUB) == 1
    with pytest.raises(ValueError):
        push.subscribe("ana", {"endpoint": "http://inseguro"})
    push.unsubscribe("ana", SUB["endpoint"])
    assert push.devices("ana") == 0


def test_notify_all_respects_roles(monkeypatch):
    from hmi import runtime
    push.subscribe("ana", SUB)
    push.subscribe("obs", {**SUB, "endpoint": "https://push.example/obs"})
    roles = {"ana": "dueno", "obs": "observador"}
    monkeypatch.setattr(runtime.users, "get", lambda u: {"role": roles[u]})
    monkeypatch.setattr(runtime.users, "any", lambda: True)
    sent = []
    monkeypatch.setattr(push, "_send", lambda user, payload: sent.append(user) or 1)
    assert asyncio.run(push.notify_all("t", "b", need="team_assign")) == 1 and sent == ["ana"]
