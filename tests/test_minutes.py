"""Minutas: lo que queda de cada reunión para que la siguiente no hable de lo mismo."""

import asyncio
import json

from hmi import meeting as M
from hmi import meeting_live as L
from hmi import minutes as N
from hmi.meeting import Meeting


def _minute(mid="m1", date=1797400000, covered=None, props=None):
    return {"id": mid, "date": date, "project": "clima", "participants": ["Aurora", "Dev"], "summary": "- Dev: hizo X",
            "covered": covered or {}, "proposals": props or []}


def test_store_decide_and_forget():
    N.forget("clima")
    N.add("clima", _minute(props=[{"n": 0, "title": "Tests", "status": "pending"}]))
    assert [m["id"] for m in N.listing("clima")] == ["m1"]
    assert N.decide("clima", "m1", 0, "approved", "t_9", "dev")
    p = N.load("clima")[0]["proposals"][0]
    assert p["status"] == "approved" and p["task"] == "t_9" and p["agent"] == "dev" and p["decided"]
    assert not N.decide("clima", "nada", 0, "discarded")
    N.forget("clima")
    assert N.load("clima") == []


def test_team_key_and_bad_names():
    assert N.key_for("") == "_equipo"
    import pytest
    with pytest.raises(ValueError):
        N.key_for("../etc")


def test_only_new_or_changed_tasks_are_reported():
    past = [_minute(covered={"t1": "done", "t2": "running"})]
    tasks = [{"id": "t1", "status": "done"}, {"id": "t2", "status": "done"}, {"id": "t3", "status": "ready"}]
    assert [t["id"] for t in N.new_tasks(tasks, N.covered(past))] == ["t2", "t3"]


def test_history_mentions_decisions():
    past = [_minute(props=[{"n": 0, "title": "Agregar tests", "status": "approved", "task": "t5", "agent": "dev"},
                           {"n": 1, "title": "Reescribir en Rust", "status": "discarded"},
                           {"n": 2, "title": "CSP", "status": "pending"}])]
    txt = N.history_text(past, {"t5": "running"})
    assert "Agregar tests (aprobada" in txt and "tarea en curso" in txt
    assert "DESCARTÓ" in txt and "Reescribir en Rust" in txt
    assert "- Dev: hizo X" in txt
    assert N.history_text([], {}) == ""
    assert [c["title"] for c in N.carried(past)] == ["CSP"]


def test_carried_proposals_are_not_voted_again():
    props = [{"by": "maria", "carried": True}, {"by": "maria"}]
    raw = json.dumps({"votes": [{"n": 0, "score": 5}, {"n": 1, "score": 4}]})
    assert M.parse_votes(raw, props, "dev") == {1: {"score": 4, "why": ""}}
    assert "0." not in M.vote_prompt([{"by": "maria", "by_name": "Maria", "title": "A", "body": "b", "carried": True},
                                      {"by": "maria", "by_name": "Maria", "title": "B", "body": "c"}], "dev", ["dev"])


def test_followup_meeting_prompts(monkeypatch):
    asks = []

    async def fake(messages, max_tokens=500, temperature=0.7):
        asks.append((messages[0]["content"], messages[-1]["content"]))
        return "Nada nuevo."

    monkeypatch.setattr(M, "complete", fake)
    monkeypatch.setattr(M, "persona", lambda agent, home=None: "")
    people = [{"id": "default", "name": "Aurora", "main": True}, {"id": "dev", "name": "Dev"}]
    mt = Meeting(id="x", project="", project_name="", people=people, history="Ya hubo 1 reunión sobre esto.")
    mt.proposals.append({"n": 0, "by": "dev", "by_name": "Dev", "title": "CSP", "body": "b", "votes": [{"score": 4}],
                         "status": "pending", "carried": True})

    async def nop(_):
        pass

    asyncio.run(M.run(mt, [], None, nop, nop))
    system, opening = asks[0]
    assert "Ya hubo 1 reunión" in system and "reunión anterior" in opening
    # sin tareas nuevas, nadie reporta: después de abrir van directo a las ideas
    assert "directo a las ideas" in opening
    assert "Ronda de ideas" in asks[1][1] and "(nada nuevo desde la última reunión)" in asks[1][0]
    assert "SOLO lo nuevo" in M.report_prompt("x", since=True)
    assert "de una reunión anterior" in asks[1][1]                 # la ronda de ideas sabe lo que espera decisión
    assert not any("Puntuá" in a[1] for a in asks)                  # nada nuevo que votar


def test_minute_keeps_only_this_meetings_proposals():
    mt = Meeting(id="m2", project="clima", project_name="Clima", people=[{"id": "default", "name": "Aurora", "main": True}])
    mt.summary, mt.covered = "- todo bien", {"t1": "done"}
    mt.proposals = [{"n": 0, "by": "dev", "by_name": "Dev", "title": "Vieja", "body": "", "votes": [], "status": "pending",
                     "carried": True, "from": "m1", "orig_n": 3},
                    {"n": 1, "by": "dev", "by_name": "Dev", "title": "Nueva", "body": "b", "agent": "dev", "status": "pending",
                     "votes": [{"by": "default", "name": "Aurora", "score": 4, "why": "sí"}]}]
    m = L.minute_of(mt)
    assert [p["title"] for p in m["proposals"]] == ["Nueva"] and m["proposals"][0]["score"] == 4.0
    assert m["covered"] == {"t1": "done"} and m["summary"] == "- todo bien"


def test_decision_on_carried_goes_to_its_own_minute(monkeypatch):
    calls = []
    monkeypatch.setattr(L.minutes, "decide", lambda *a: calls.append(a))
    mt = Meeting(id="m2", project="clima", project_name="Clima", people=[])
    L._persist(mt, {"carried": True, "from": "m1", "orig_n": 3, "status": "discarded"})
    L._persist(mt, {"n": 1, "status": "approved", "task": "t_1", "agent": "dev"})      # todavía no se guardó: nada
    mt.saved = True
    L._persist(mt, {"n": 1, "status": "approved", "task": "t_1", "agent": "dev"})
    assert calls == [("clima", "m1", 3, "discarded", None, ""), ("clima", "m2", 1, "approved", "t_1", "dev")]
