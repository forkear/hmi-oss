"""La reunión se escucha: sigue sonando al reconectar y avisa si no hay voz."""

import asyncio

import pytest

from hmi import meeting_live as L
from hmi.runtime import hub, Client


class Dev(Client):
    def __init__(self, user="ana", device="d1", tts=True):
        super().__init__(ws=None, user=user, device=device, tts=tts)
        self.sent = []

    async def send(self, m):
        self.sent.append(m)


LINE = {"n": 0, "agent": "nova", "text": "Hola a todos, arrancamos."}


@pytest.fixture
def room(monkeypatch):
    monkeypatch.setattr(hub, "rooms", {})
    monkeypatch.setattr(L, "current", None)
    monkeypatch.setattr(L, "listener", None)

    async def audio(agent, text):
        return ["QUJD"], [text]
    monkeypatch.setattr(L, "_voice_audio", audio)

    def join(c):
        hub.room(c.user).clients.add(c)
        return c
    return join


def test_reconnected_device_keeps_the_sound(room):
    old, new, other = room(Dev()), room(Dev()), room(Dev(device="d2"))
    L.listener = old                      # la conexión vieja todavía figura abierta
    asyncio.run(L.snapshot(other))
    assert L.listener is old
    asyncio.run(L.snapshot(new))
    assert L.listener is new
    asyncio.run(L._say(LINE))
    assert new.sent[-1]["audio"] and not other.sent[-1]["audio"] and not old.sent[-1]["audio"]


def test_another_user_or_unknown_device_does_not_take_it(room):
    old = room(Dev(device=""))
    L.listener = old
    asyncio.run(L.snapshot(room(Dev(device=""))))
    assert L.listener is old
    L.listener = mine = room(Dev())
    asyncio.run(L.snapshot(room(Dev(user="beto"))))
    assert L.listener is mine


def test_reconnecting_while_the_voice_is_generated(room, monkeypatch):
    L.listener = old = room(Dev())
    new = Dev()

    async def slow(agent, text):
        hub.room("ana").clients.discard(old)
        room(new)
        await L.snapshot(new)
        return ["QUJD"], [text]
    monkeypatch.setattr(L, "_voice_audio", slow)
    asyncio.run(L._say(LINE))
    assert new.sent[-1]["audio"] == ["QUJD"]


def test_says_when_there_is_no_voice(room, monkeypatch):
    async def none(agent, text):
        return [], []
    monkeypatch.setattr(L, "_voice_audio", none)
    L.listener = c = room(Dev())
    asyncio.run(L._say(LINE))
    assert c.sent[-1]["no_voice"] is True
    c.tts = False                         # con la voz apagada no es una falla
    asyncio.run(L._say(LINE))
    assert "no_voice" not in c.sent[-1]


def test_entering_a_meeting_nobody_hears_makes_it_sound_there(room):
    a, b = room(Dev(device="d1")), room(Dev(user="beto", device="d2"))
    asyncio.run(L.listen(a, if_free=True))                       # arrancó sola: la escucha el primero que entra
    assert L.listener is a and a.sent[-1]["on"]
    asyncio.run(L.listen(b, if_free=True))                       # ya suena en otro: no se la saca
    assert L.listener is a and not b.sent
    a.tts = False                                                # lo silenció: queda libre
    asyncio.run(L.listen(b, if_free=True))
    assert L.listener is b
