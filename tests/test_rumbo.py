"""Rumbo: lo cambia el usuario (a mano o aprobando lo que redactó el agente principal), con historia y motivo."""

import asyncio
from pathlib import Path

import pytest

from hmi import meeting as M
from hmi import meeting_live as L
from hmi import projects, rumbo
from hmi import team_requests as TR
from hmi.team_actions import TeamError


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    from hmi import meeting_schedule
    monkeypatch.setattr(meeting_schedule, "_path", lambda: tmp_path / "meeting-schedules.json")
    monkeypatch.setattr(TR, "requests_dir", lambda: _mk(tmp_path / "reqs"))
    monkeypatch.setattr(TR, "add_news", lambda text: None)
    return tmp_path


def _mk(p):
    p.mkdir(parents=True, exist_ok=True)
    return p


def test_write_commits_with_motive_and_history(home):
    projects.create("Clima", "App del clima de Valle Azul.")
    rumbo.write("clima", {"objetivo": "App del clima de Valle Azul.", "fuera": "- nada nuevo sin pedirlo"}, "primer rumbo")
    rumbo.write("clima", {"objetivo": "App del clima y la pesca en la costa.", "fuera": "- nada nuevo sin pedirlo"}, "ahora también pesca")
    h = rumbo.history("clima")
    assert [x["motivo"] for x in h[:2]] == ["ahora también pesca", "primer rumbo"]
    assert h[-1]["subject"] == "Proyecto creado"
    assert rumbo.read("clima")["objetivo"] == "App del clima y la pesca en la costa."
    assert projects.detail("clima")["rumbo_history"][0]["motivo"] == "ahora también pesca"


def test_change_request_is_applied_only_when_approved(home):
    projects.create("Clima", "App del clima de Valle Azul.")
    with pytest.raises(TeamError):
        TR.submit("rumbo", "clima", objetivo="App del clima de Valle Azul.", motivo="nada")           # no cambia nada
    with pytest.raises(TeamError):
        TR.submit("rumbo", "clima", objetivo="App de pesca.")                                      # sin motivo
    r = TR.submit("rumbo", "clima", objetivo="App del clima y la pesca.", motivo="el usuario quiere sumar pesca")
    assert r["before"]["objetivo"] == "App del clima de Valle Azul." and r["after"]["objetivo"] == "App del clima y la pesca."
    assert rumbo.read("clima")["objetivo"] == "App del clima de Valle Azul."                          # todavía no
    with pytest.raises(TeamError):
        TR.submit("rumbo", "clima", fuera="- x", motivo="otro cambio")                              # ya hay uno pendiente
    assert TR.describe(r) == "Cambiar el rumbo de «Clima»"
    asyncio.run(TR.resolve(r["id"], True))
    assert rumbo.read("clima")["objetivo"] == "App del clima y la pesca."
    assert rumbo.history("clima")[0]["motivo"] == "el usuario quiere sumar pesca"


def test_rejected_change_leaves_rumbo(home):
    projects.create("Clima", "App del clima de Valle Azul.")
    r = TR.submit("rumbo", "clima", terminado="- 5 ciudades", motivo="dijo cuándo está listo")
    asyncio.run(TR.resolve(r["id"], False))
    assert rumbo.read("clima")["terminado"] == ""


def test_minutes_prompt_only_flags_user_approvals():
    p = M.minutes_prompt("Dev: hola", [], ["Agregar pesca"])
    assert "Agregar pesca" in p and "'Rumbo: …'" in p and "no propongas cambiar el rumbo" in p
    assert "Rumbo:" not in M.minutes_prompt("Dev: hola", [], [])


def test_auto_meetings_need_a_complete_rumbo(home, monkeypatch):
    projects.create("Clima", "App del clima de Valle Azul.")
    sent = []

    class C:
        async def send(self, m):
            sent.append(m)

    async def status(client, slug):
        pass
    monkeypatch.setattr(L, "send_schedule", status)
    cfg = {"enabled": True, "times": ["08:00"], "days": [0], "top": 3, "min_score": 3.5, "cap": 6}
    asyncio.run(L.set_schedule(C(), "clima", cfg))
    assert sent and "Fuera de alcance" in sent[0]["message"]
    from hmi import meeting_schedule as S
    assert not S.get("clima")["enabled"]
    rumbo.write("clima", {"objetivo": "App del clima de Valle Azul.", "terminado": "- 5 ciudades"})
    asyncio.run(L.set_schedule(C(), "clima", cfg))
    assert S.get("clima")["enabled"]
