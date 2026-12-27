"""Las reuniones guardadas: mirarlas, escucharlas y decidir lo pendiente, sin abrir la sala."""

import asyncio
import sqlite3

import pytest

from hmi import meeting_live as L
from hmi import minutes as N
from hmi import team
from hmi.meeting import Meeting
from hmi.runtime import Client, hub
from hmi.users import allowed


class Dev(Client):
    def __init__(self, user="ana"):
        super().__init__(ws=None, user=user, device="d1", tts=False)
        self.sent = []

    async def send(self, m):
        self.sent.append(m)

    def last(self, kind):
        return next(m for m in reversed(self.sent) if m["type"] == kind)


def minute(mid, date, **more):
    return {"id": mid, "date": date, "project": "clima", "participants": ["Aurora", "Nova"], "summary": "- Nova: terminó el mapa.\n- Quedan 2 ideas.",
            "covered": {"t1": "running"}, "lines": [{"agent": "nova", "name": "Nova", "phase": "reports", "text": "Terminé el mapa de la ciudad. Ahora sigo con el menú."}],
            "proposals": [{"n": 0, "title": "Modo oscuro", "body": "b", "agent": "nova", "status": "approved", "task": "t1"},
                          {"n": 3, "title": "Más ciudades", "body": "c", "agent": "nova", "status": "pending"}], **more}


@pytest.fixture
def past(monkeypatch):
    monkeypatch.setattr(hub, "rooms", {})
    monkeypatch.setattr(L, "current", None)
    monkeypatch.setattr(L, "_deciding", set())
    monkeypatch.setattr(team, "brief", lambda ids, home=None: {"t1": {"title": "Modo oscuro", "status": "done"}} if "t1" in ids else {})
    monkeypatch.setattr(team, "message", lambda: {"type": "team"})
    monkeypatch.setattr(team, "tasks", lambda *a: [])
    N.forget("clima")
    for i, m in enumerate(("m1", "m2", "m3")):
        N.add("clima", minute(m, 1797400000 + i, auto=i == 1))
    c = Dev()
    hub.room(c.user).clients.add(c)
    yield c
    N.forget("clima")


def test_the_list_is_light_and_says_how_each_one_ended(past):
    heads = N.heads("clima")
    assert [m["id"] for m in heads] == ["m3", "m2", "m1"] and heads[1]["auto"]
    assert heads[0]["lead"] == "Nova: terminó el mapa."
    assert heads[0]["tally"] == {"total": 2, "approved": 1, "discarded": 0, "pending": 1, "done": 1}
    assert "lines" not in heads[0] and "summary" not in heads[0]


def test_looking_at_one_does_not_open_the_room(past):
    asyncio.run(L.handle(past, "meeting_view", {"project": "clima", "id": "m2"}))
    v = past.last("meeting_view")
    assert v["prev"]["id"] == "m1" and v["next"]["id"] == "m3" and v["tasks"]["t1"]["status"] == "done"
    assert v["minute"]["lines"][0]["spans"] == ["Terminé el mapa de la ciudad.", "Ahora sigo con el menú."]
    assert L.current is None and [m["type"] for m in past.sent] == ["meeting_view"]
    asyncio.run(L.handle(past, "meeting_view", {"project": "clima", "id": "otra"}))
    assert past.last("meeting_view")["minute"] is None


def test_text_that_sounds_different_is_marked_whole():
    text = "Mirá https://ejemplo.com/mapa y contame."
    assert L._spans(text) == [text]


def test_the_voice_goes_only_to_who_asked(past, monkeypatch):
    async def audio(agent, text):
        return ["QUJD"], [text]
    monkeypatch.setattr(L, "_voice_audio", audio)
    other = Dev("beto")
    hub.room("beto").clients.add(other)
    asyncio.run(L.handle(past, "meeting_say", {"project": "clima", "id": "m1", "n": 0}))
    assert past.last("meeting_clip")["audio"] == ["QUJD"] and not other.sent
    asyncio.run(L.handle(past, "meeting_say", {"project": "clima", "id": "m1", "n": 9}))
    assert past.last("meeting_clip")["audio"] == []


def test_deciding_later_creates_one_task_and_stays_in_its_minute(past, monkeypatch):
    made = []

    async def assign(agent, title, body, **kw):
        made.append((agent, title, kw["project"]))
        await asyncio.sleep(0)
        return {"id": "t9", "agent": agent}
    monkeypatch.setattr(L.team_actions, "assign_task", assign)
    msg = {"project": "clima", "id": "m1", "n": 3, "action": "approve", "agent": "orion"}

    async def twice():
        await asyncio.gather(*(L.handle(past, "meeting_decide", msg) for _ in range(2)))
    asyncio.run(twice())
    asyncio.run(L.handle(past, "meeting_decide", msg))                 # ya decidida: no se repite
    assert made == [("orion", "Más ciudades", "clima")]
    p = next(m for m in N.load("clima") if m["id"] == "m1")["proposals"][1]
    assert (p["status"], p["task"], p["agent"]) == ("approved", "t9", "orion")
    assert next(m for m in N.load("clima") if m["id"] == "m2")["proposals"][1]["status"] == "pending"
    assert past.last("meeting_changed")["id"] == "m1" and L.current is None


def test_if_the_open_meeting_carries_it_it_is_decided_there_too(past, monkeypatch):
    mt = Meeting(id="m4", project="clima", project_name="Clima", people=[])
    mt.proposals = [{"n": 0, "title": "Más ciudades", "body": "c", "agent": "nova", "status": "pending", "carried": True, "from": "m1", "orig_n": 3}]
    monkeypatch.setattr(L, "current", mt)
    asyncio.run(L.handle(past, "meeting_decide", {"project": "clima", "id": "m1", "n": 3, "action": "discard"}))
    assert mt.proposals[0]["status"] == "discarded"
    assert next(m for m in N.load("clima") if m["id"] == "m1")["proposals"][1]["status"] == "discarded"


def test_who_may_do_what():
    assert all(allowed("observador", k) for k in ("meeting_view", "meeting_say", "meeting_minutes"))
    assert allowed("lider", "meeting_decide") and not allowed("dev", "meeting_decide")


def test_brief_includes_archived_tasks(tmp_path):
    con = sqlite3.connect(tmp_path / "kanban.db")
    con.execute("CREATE TABLE tasks (id TEXT, title TEXT, status TEXT, completed_at INTEGER)")
    con.executemany("INSERT INTO tasks VALUES (?,?,?,?)", [("a", "Una", "running", None), ("b", "Dos", "archived", 5), ("c", "Tres", "archived", None)])
    con.commit()
    con.close()
    out = team.brief(["a", "b", "c", "no"], tmp_path)
    assert {k: v["status"] for k, v in out.items()} == {"a": "running", "b": "done", "c": "archived"}
    assert team.brief([], tmp_path) == {}
