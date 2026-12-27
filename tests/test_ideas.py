"""Reunión de ideas: propone proyectos, nunca los aprueba sola y, al aprobar uno, lo deja andando con todo puesto."""

import asyncio
import json

import pytest

from hmi import ideas, meeting, meeting_live, meeting_schedule, members, minutes, project_memory, projects, rumbo, team, team_actions, team_requests
from hmi.config import settings

TEAM = [{"id": "dev", "name": "Dev", "main": False, "description": "programa"},
        {"id": "maria", "name": "Maria", "main": False, "description": "investiga"}]
MAIN = {"id": "default", "name": "Aurora", "main": True, "description": ""}
PLAN = {"kind": "static", "objetivo": "Un juego de estrategia para el celular.", "prioridades": "- Que se pueda jugar una partida",
        "fuera": "- Jugar en línea", "terminado": "- Se gana y se pierde", "team": ["dev", "nadie"],
        "tasks": [{"agent": "dev", "title": "Primera partida", "body": "Armá el tablero."},
                  {"agent": "maria", "title": "Probarlo", "body": "Jugá tres partidas."}]}


@pytest.fixture
def place(tmp_path, monkeypatch, request):
    old = settings.data_dir
    object.__setattr__(settings, "data_dir", tmp_path / "data")          # es de solo lectura
    request.addfinalizer(lambda: object.__setattr__(settings, "data_dir", old))
    root = tmp_path / "proyectos"
    root.mkdir()
    monkeypatch.setattr(projects, "root", lambda: root)
    monkeypatch.setattr(ideas, "_team", lambda: TEAM)
    monkeypatch.setattr(members, "_subagents", lambda: ["dev", "maria"])
    monkeypatch.setattr(team, "tasks", lambda *a, **k: [])
    monkeypatch.setattr(project_memory, "project_created", lambda *a: True)
    news = []
    monkeypatch.setattr(team_requests, "add_news", lambda t: news.append(t))
    sent = []

    async def assign(agent, title, body, **kw):
        sent.append({"agent": agent, "title": title, **kw})
        return {"id": f"t{len(sent)}"}
    monkeypatch.setattr(team_actions, "assign_task", assign)
    return {"news": news, "tasks": sent}


def _idea(**kw):
    return {"n": 0, "by": "dev", "by_name": "Dev", "title": "Reino de bolsillo", "body": "Un juego de estrategia.", "for": "la familia",
            "why": "hay muchos de plataformas", "based": "tres juegos iguales", "size": "chico", "votes": [], "objections": [], "status": "pending", **kw}


def _meet(monkeypatch, replies=None):
    said = []

    async def fake(messages, max_tokens=500, temperature=0.7):
        ask, who = messages[-1]["content"], messages[0]["content"][4:].split(".")[0]
        if "Proponé UN proyecto" in ask:
            return json.dumps({"say": "Propongo algo.", "idea": {"name": f"Idea de {who}", "what": "Algo útil.", "for": "vos", "why": "falta", "based": "x", "size": "enorme"}})
        if "Puntuá" in ask:
            return json.dumps({"votes": [{"n": n, "score": 4} for n in range(4)]})
        if "plan completo" in ask:
            return json.dumps(PLAN)
        return "Una frase de cinco palabras. " * 50
    monkeypatch.setattr(meeting, "complete", fake)
    mt, ctx = ideas.prepare([MAIN, *TEAM], ["le gusta el ajedrez"])

    async def say(line):
        said.append(line)

    async def emit(ev):
        pass
    asyncio.run(ideas.run(mt, ctx, emit, say))
    return mt, ctx, said


def test_a_short_meeting_that_decides_nothing(place, monkeypatch):
    mt, ctx, said = _meet(monkeypatch)
    assert mt.phase == "done", mt.error
    assert [l["phase"] for l in said] == ["opening", "ideas", "ideas", "closing"]              # sin ronda de reportes
    assert len(said[0]["text"].split()) <= ideas.WORDS["opening"] + 1
    assert {p["status"] for p in mt.proposals} == {"pending"} and not place["tasks"] and not projects.listing()
    p = mt.proposals[0]
    assert p["plan"]["fuera"] and p["plan"]["terminado"] and "planning" not in p and p["size"] == "mediano"
    assert "ajedrez" in ctx and "NO lo cites" in ctx
    assert "ajedrez" not in json.dumps(meeting_live.minute_of(mt))                               # lo de cada persona no queda guardado
    saved = meeting_live.minute_of(mt)
    assert saved["kind"] == "ideas" and saved["proposals"][0]["plan"]["objetivo"]


def test_the_best_three_and_one_that_is_different():
    v = lambda s: [{"by": "x", "name": "X", "score": s, "why": ""}]  # noqa: E731
    props = [_idea(n=i, title=f"I{i}", votes=v(s), different=i == 4) for i, s in enumerate([5, 5, 4, 4, 3])]
    assert [p["n"] for p in ideas.pick(props)] == [0, 1, 4]
    assert ideas.pick([_idea(votes=v(1))]) == []                                                # si nada vale la pena, nada


def test_approving_leaves_the_project_running_by_itself(place):
    r = asyncio.run(ideas.launch(_idea(plan=PLAN)))
    slug = r["project"]
    got = rumbo.read(slug)
    assert all(got[k] for k in ("objetivo", "prioridades", "fuera", "terminado"))
    auto = meeting_schedule.get(slug)
    assert auto["enabled"] and auto["mode"] == "libre" and auto["top"] == 3
    assert set(members.of(slug)) >= {"dev", "maria"}
    assert [(t["agent"], t["parent"], t["project"]) for t in place["tasks"]] == [("dev", "", slug), ("maria", "t1", slug)]
    assert "Reino de bolsillo" in place["news"][0]
    again = asyncio.run(ideas.launch(_idea(plan=PLAN)))                                         # mismo nombre: no pisa el que hay
    assert again["project"] != slug and projects.exists(slug)


def test_nothing_half_made_is_left_behind(place, monkeypatch):
    def broken(*a, **k):
        raise rumbo.RumboError("no se pudo")
    monkeypatch.setattr(rumbo, "write", broken)
    with pytest.raises(meeting.MeetingError):
        asyncio.run(ideas.launch(_idea(plan=PLAN)))
    assert not projects.listing() and not place["tasks"]


def test_a_plan_is_complete_even_if_the_model_forgets():
    plan = ideas.parse_plan("cualquier cosa", _idea(), ["dev", "maria"])
    assert all(plan[k] for k in ("kind", "objetivo", "prioridades", "fuera", "terminado", "team", "tasks"))
    assert plan["tasks"][0]["agent"] == "dev"


class _Client:
    user = "ana"

    def __init__(self):
        self.got = []

    async def send(self, m):
        self.got.append(m)


def _saved(monkeypatch):
    mt = meeting.Meeting(id="r1", project=ideas.KEY, project_name="Ideas", people=[MAIN, *TEAM], kind="ideas", phase="done", proposals=[_idea(plan=PLAN)])
    minutes.add(ideas.KEY, meeting_live.minute_of(mt))

    async def quiet(*a, **k):
        pass
    monkeypatch.setattr(meeting_live.hub, "broadcast", quiet)
    monkeypatch.setattr(meeting_live.hub, "broadcast_all", quiet)
    monkeypatch.setattr(team, "message", lambda: {})


def test_deciding_later_from_the_saved_meeting(place, monkeypatch):
    _saved(monkeypatch)

    async def twice():
        await asyncio.gather(*(meeting_live.decide_saved(_Client(), ideas.KEY, "r1", 0, "approve") for _ in range(2)))
    asyncio.run(twice())
    p = minutes.load(ideas.KEY)[0]["proposals"][0]
    assert p["status"] == "approved" and projects.exists(p["made"])
    assert len(projects.listing()) == 1                                                         # dos toques, un solo proyecto


def test_a_discard_keeps_its_reason_for_next_time(place, monkeypatch):
    _saved(monkeypatch)
    asyncio.run(meeting_live.decide_saved(_Client(), ideas.KEY, "r1", 0, "discard", reason="ya tenemos juegos"))
    assert "se DESCARTÓ, porque ya tenemos juegos" in ideas.past_text(minutes.load(ideas.KEY))
    assert not projects.listing()


def test_if_the_project_cannot_be_created_the_idea_waits(place, monkeypatch):
    _saved(monkeypatch)

    def broken(*a, **k):
        raise projects.ProjectError("no hay lugar")
    monkeypatch.setattr(projects, "create", broken)
    c = _Client()
    asyncio.run(meeting_live.decide_saved(c, ideas.KEY, "r1", 0, "approve"))
    assert minutes.load(ideas.KEY)[0]["proposals"][0]["status"] == "pending"
    assert any("no hay lugar" in str(m) for m in c.got)


def test_the_general_guideline(place):
    assert not any(ideas.guideline().values())
    ideas.set_guideline({"quienes": "Una familia", "evitar": "- redes", "otra": "x"})
    assert ideas.guideline() == {"quienes": "Una familia", "interesa": "", "evitar": "- redes"}
    assert "Una familia" in ideas.brief([], [], [], [])
