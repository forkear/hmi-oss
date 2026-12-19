"""Decidir propuestas con la voz."""

import asyncio

from hmi import llm, meeting_live as L
from hmi.meeting import Meeting


class C:
    def __init__(self):
        self.sent = []

    async def send(self, m):
        self.sent.append(m)


def test_voice_decisions_map_to_numbered_pending(monkeypatch):
    mt = Meeting(id="m1", project="p", project_name="P", people=[{"id": "default", "name": "A", "main": True}])
    mt.proposals = [{"n": 0, "title": "Login", "status": "pending", "votes": [{"score": 2}], "agent": "nova"},
                    {"n": 1, "title": "Modo oscuro", "status": "pending", "votes": [{"score": 5}], "agent": "nova"},
                    {"n": 2, "title": "Tests", "status": "discarded", "votes": [], "agent": "nova"}]
    monkeypatch.setattr(L, "current", mt)

    async def fake(messages, *a, **k):
        assert "1. Modo oscuro" in messages[1]["content"] and "2. Login" in messages[1]["content"]
        return '[{"n": 1, "accion": "aprobar"}, {"n": 2, "accion": "descartar"}]'

    monkeypatch.setattr(llm, "complete", fake)
    done = []

    async def fake_prop(client, n, action, edit=None):
        done.append((n, action))

    monkeypatch.setattr(L, "proposal", fake_prop)
    c = C()
    asyncio.run(L.voice_decide(c, {"text": "aprobá la uno y descartá la dos"}))
    assert done == [(1, "approve"), (0, "discard")]
    assert "aprobada la 1" in c.sent[-1]["message"]
