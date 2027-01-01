"""Cada pedido de la pantalla llega a quien lo atiende (hmi/orders.py)."""

import asyncio
import re
from pathlib import Path

import pytest

from hmi import app, orders, users

PUBLIC = Path(__file__).resolve().parents[1] / "public" / "js"


class Client:
    user, role, tts, device = "ana", "dueno", False, ""

    def __init__(self):
        self.sent = []

    async def send(self, m):
        self.sent.append(m)


def test_every_order_has_one_place_and_a_permission():
    assert not set(orders.IN_ORDER) & set(orders.LATER)
    for kind in {*orders.IN_ORDER, *orders.LATER}:
        assert users.allowed("dueno", kind), kind


def test_everything_the_screen_asks_is_answered():
    asked = set()
    for f in PUBLIC.glob("*.js"):
        asked |= set(re.findall(r"(?:send|ask)\(\{ ?type: ?\"([a-z_]+)\"", f.read_text()))
    assert len(asked) > 60
    lost = {k for k in asked if k not in orders.IN_ORDER and k not in orders.LATER and not k.startswith(tuple(orders.BY_START))}
    assert lost == set()


def test_keys_go_in_order_and_the_rest_on_its_own(monkeypatch):
    got = []

    async def handle(client, kind, msg):
        await asyncio.sleep(0)
        got.append(kind)
    monkeypatch.setattr(app.terminal, "handle", handle)

    async def go():
        await orders.handle(Client(), "term_in", {})
        assert got == ["term_in"]                      # las teclas se esperan
        await orders.handle(Client(), "term_open", {})
        assert got == ["term_in"]                      # lo demás sigue por su lado
        await asyncio.sleep(0.01)
        assert got == ["term_in", "term_open"]
        await orders.handle(Client(), "no_existe", {})
    asyncio.run(go())


@pytest.mark.parametrize("kind", ["new_session", "clear_session", "delete_inactive", "restart_gateway"])
def test_while_it_answers_the_conversation_does_not_change(monkeypatch, kind):
    monkeypatch.setattr(app.hub, "turn", object())
    c = Client()
    asyncio.run(orders.handle(c, kind, {}))
    assert [m["type"] for m in c.sent] == ["error"]
