import pytest

from hmi import conversations, runtime


@pytest.mark.asyncio
async def test_deleted_session_rotates_to_a_new_one(monkeypatch):
    created = []

    async def ensure(sid):
        created.append(sid)
        return sid != "viejo"

    async def get_session(sid):
        return None

    sent = []

    async def broadcast(msg):
        sent.append(msg)

    monkeypatch.setattr(runtime.hermes, "ensure_session", ensure)
    monkeypatch.setattr(runtime.hermes, "get_session", get_session)
    monkeypatch.setattr(runtime.hub, "broadcast", broadcast)
    runtime.state.update(session_id="viejo", context=50)

    await conversations.ensure_current_session()

    assert runtime.state.session_id != "viejo" and runtime.state.session_id.startswith("hmi-")
    assert runtime.state.data["context"] == 0
    assert created == ["viejo", runtime.state.session_id]
    assert sent and sent[0]["type"] == "switched" and sent[0]["notice"]


@pytest.mark.asyncio
async def test_existing_session_is_kept(monkeypatch):
    async def ensure(sid):
        return True

    monkeypatch.setattr(runtime.hermes, "ensure_session", ensure)
    runtime.state.update(session_id="actual")
    await conversations.ensure_current_session()
    assert runtime.state.session_id == "actual"


class FakeClient:
    def __init__(self):
        self.sent = []

    async def send(self, msg):
        self.sent.append(msg)


def _wire(monkeypatch, exists=True, delete_ok=True):
    calls = {"deleted": [], "broadcast": []}

    async def get_session(sid):
        return {"id": sid} if exists else None

    async def delete_session(sid):
        calls["deleted"].append(sid)
        return delete_ok

    async def ensure(sid):
        return True

    async def broadcast(msg):
        calls["broadcast"].append(msg)

    async def current():
        return {"id": runtime.state.session_id}

    monkeypatch.setattr(runtime.hermes, "get_session", get_session)
    monkeypatch.setattr(runtime.hermes, "delete_session", delete_session)
    monkeypatch.setattr(runtime.hermes, "ensure_session", ensure)
    monkeypatch.setattr(runtime.hub, "broadcast", broadcast)
    monkeypatch.setattr(conversations, "current_session", current)
    return calls


@pytest.mark.asyncio
async def test_clear_deletes_current_session_in_hermes_and_starts_fresh(monkeypatch):
    calls = _wire(monkeypatch)
    runtime.state.update(session_id="hmi-actual", context=40)
    client = FakeClient()

    assert await conversations.clear_current_session(client)

    assert calls["deleted"] == ["hmi-actual"]
    assert {"type": "deleted", "id": "hmi-actual"} in client.sent
    assert runtime.state.session_id != "hmi-actual" and runtime.state.data["context"] == 0
    sw = calls["broadcast"][-1]
    assert sw["type"] == "switched" and sw["history"] == []


@pytest.mark.asyncio
async def test_clear_without_session_in_hermes_just_starts_fresh(monkeypatch):
    calls = _wire(monkeypatch, exists=False)
    runtime.state.update(session_id="hmi-nueva-sin-mensajes")
    client = FakeClient()

    assert await conversations.clear_current_session(client)

    assert calls["deleted"] == [] and client.sent == []
    assert calls["broadcast"][-1]["type"] == "switched"


@pytest.mark.asyncio
async def test_clear_keeps_session_if_hermes_refuses(monkeypatch):
    calls = _wire(monkeypatch, delete_ok=False)
    runtime.state.update(session_id="hmi-actual")
    client = FakeClient()

    assert not await conversations.clear_current_session(client)

    assert runtime.state.session_id == "hmi-actual" and calls["broadcast"] == []
    assert client.sent[-1]["type"] == "error"


@pytest.mark.asyncio
async def test_delete_inactive_keeps_current_and_active(monkeypatch):
    rows = [
        {"id": "hmi-actual", "source": "api_server", "last_active": 10},
        {"id": "hmi-vieja", "source": "api_server", "last_active": 5},
        {"id": "tg-activa", "source": "telegram", "last_active": 9},
        {"id": "tg-vieja", "source": "telegram", "last_active": 3},
        {"id": "tg-cerrada", "source": "telegram", "last_active": 8, "ended_at": 8},
        {"id": "cron-1", "source": "cron", "last_active": 1},
    ]
    deleted = []

    async def list_sessions():
        return rows

    async def delete_session(sid):
        deleted.append(sid)
        return True

    monkeypatch.setattr(runtime.hermes, "list_sessions", list_sessions)
    monkeypatch.setattr(runtime.hermes, "delete_session", delete_session)
    runtime.state.update(session_id="hmi-actual")

    assert await conversations.delete_inactive("own") == (1, 0)
    assert deleted == ["hmi-vieja"]
    deleted.clear()
    assert await conversations.delete_inactive("other") == (2, 0)
    assert sorted(deleted) == ["tg-cerrada", "tg-vieja"]
