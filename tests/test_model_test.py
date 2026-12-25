"""Probar un modelo desde la app: el resultado se ve siempre, y un modelo caído se sabe en segundos."""

import asyncio
import sys
import time
from pathlib import Path

from hmi import runtime as R
from hmi import model_down, sandbox, team

ERROR = ('timestamp=x level=ERROR message="stream error" providerID=opencode modelID=m small=false agent=build '
         'error.error="AI_APICallError: Upstream request failed: Model is unavailable."\n')


def test_gives_up_after_three_refusals_with_the_reason():
    r = model_down.Refused()
    assert not r(ERROR.replace("small=false", "small=true")) and r.count == 0          # el título de la charla no cuenta
    assert [r(ERROR) for _ in range(3)] == [False, False, True]
    assert r.why == "Upstream request failed: Model is unavailable."


def test_watched_command_stops_early_or_on_time(monkeypatch):
    monkeypatch.setattr(sandbox, "kill", lambda name: None)
    slow = [sys.executable, "-uc", "import time\nprint('uno'); print('basta'); time.sleep(30)"]
    t = time.monotonic()
    r = sandbox._watched(slow, "x", 20, lambda ln: "basta" in ln)
    assert "uno" in r.stdout and not r.timed_out and time.monotonic() - t < 10
    assert sandbox._watched(slow, "x", 1, lambda ln: False).timed_out
    ok = sandbox._watched([sys.executable, "-c", "print('LISTO')"], "x", 20, lambda ln: False)
    assert ok.returncode == 0 and "LISTO" in ok.stdout


class Phone(R.Client):
    def __init__(self, device):
        super().__init__(ws=None, user="ana", device=device)
        self.got = []

    async def send(self, msg):
        self.got.append(msg)


def test_result_reaches_the_phone_after_reconnecting(monkeypatch):
    monkeypatch.setattr(R, "hub", R.Hub())
    monkeypatch.setattr(R, "_results", {})
    old, new, other = Phone("tel"), Phone("tel"), Phone("compu")
    room = R.hub.room("ana")
    msg = {"type": "opencode_test", "ok": True}
    room.clients = {new, other}                              # se reconectó mientras se probaba
    asyncio.run(R.send_result(old, msg))
    assert new.got == [msg] and not old.got and not other.got
    assert R.pending_results(Phone("tel")) == [msg]          # se mandó a una conexión muerta: se repite al volver
    assert R.pending_results(Phone("tel")) == []
    asyncio.run(R.send_result(old, msg))
    R.heard_from(new)                                        # siguió hablando: le había llegado
    assert R.pending_results(Phone("tel")) == []


def test_result_is_drawn_on_the_agent_screen():
    """El botón está en la pantalla del agente: antes solo se redibujaba en Ajustes y quedaba «Probando…» para siempre."""
    js = (Path(__file__).resolve().parent.parent / "public" / "js" / "team.js").read_text()
    body = js[js.index("  ocTested(m) {"):]
    assert "screen.kind" not in body[:body.index("\n  }")]
