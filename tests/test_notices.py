"""Avisos del equipo: Aurora los cuenta solo cuando puede (libre, hablando con ella, alguien conectado)."""

import asyncio

from hmi import app as A


class FakeClient:
    pass


def run(c):
    return asyncio.run(c)


def test_notice_waits_until_aurora_is_free(monkeypatch):
    sent = []

    async def fake_start(client, text, source):
        sent.append((client, text, source))

    monkeypatch.setattr(A, "start_turn", fake_start)
    c = FakeClient()
    monkeypatch.setattr(A.hub, "clients", {c})
    monkeypatch.setattr(A.hub, "active", c)
    A._notices[:] = [(A.time.time(), "dev terminó la tarea «X» (t_1)")]

    monkeypatch.setattr(A.hub, "turn", object())          # está respondiendo: espera
    run(A.deliver_notices())
    assert sent == [] and len(A._notices) == 1

    monkeypatch.setattr(A.hub, "turn", None)
    monkeypatch.setattr(A.hermes, "agent", "dev")          # hablás con un subagente: espera
    run(A.deliver_notices())
    assert sent == []

    monkeypatch.setattr(A.hermes, "agent", "default")
    run(A.deliver_notices())
    assert len(sent) == 1 and sent[0][0] is c and sent[0][2] == "notice"
    assert sent[0][1].startswith("[Aviso del equipo]\ndev terminó") and "No crees tareas" in sent[0][1]
    assert A._notices == []


def test_old_notices_are_dropped(monkeypatch):
    monkeypatch.setattr(A.hub, "clients", set())
    A._notices[:] = [(A.time.time() - A.NOTICE_MAX_AGE - 5, "viejo")]
    run(A.deliver_notices())
    assert A._notices == []
