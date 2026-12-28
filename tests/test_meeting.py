"""Reunión del equipo: lo que devuelve el modelo se valida, las propuestas se ordenan por votos y la reunión
corre de punta a punta sin herramientas ni Hermes (modelo falso)."""

import asyncio
import json

import pytest

from hmi import meeting as M
from hmi import meeting_live as L
from hmi.meeting import Meeting

IDS = ["dev", "maria"]


def test_parse_ideas_keeps_valid_ones():
    raw = ('<think>mmm</think>{"say": "**Maria**, coincido. Propongo dos cosas.", "ideas": ['
           '{"title": "Agregar tests.", "body": "Escribí tests del juego.", "agent": "Dev"},'
           '{"title": "", "body": "sin título"},'
           '{"title": "Revisar CSP", "body": "Revisá la CSP.", "agent": "nadie"},'
           '{"title": "Tercera", "body": "sobra"}]}')
    said, ideas = M.parse_ideas(raw, "maria", IDS)
    assert said == "Maria, coincido. Propongo dos cosas."
    assert [(i["title"], i["agent"]) for i in ideas] == [("Agregar tests", "dev")]  # la vacía no cuenta y el tope es 2


def test_parse_ideas_without_json_uses_the_text():
    said, ideas = M.parse_ideas("No tengo nada nuevo para sumar.", "dev", IDS)
    assert said == "No tengo nada nuevo para sumar." and ideas == []


def test_votes_ignore_own_and_out_of_range():
    props = [{"by": "dev"}, {"by": "maria"}]
    raw = json.dumps({"votes": [{"n": 0, "score": 9}, {"n": 1, "score": 4, "why": "sirve"}, {"n": 0, "score": 2},
                                {"n": 7, "score": 3}, {"n": "x", "score": 3}]})
    assert M.parse_votes(raw, props, "dev") == {1: {"score": 4, "why": "sirve"}}
    assert M.parse_votes(raw, props, "maria") == {0: {"score": 2, "why": ""}}


def test_rank_by_average_then_order():
    props = [{"n": 0, "votes": [{"score": 3}]}, {"n": 1, "votes": [{"score": 5}, {"score": 4}]},
             {"n": 2, "votes": []}, {"n": 3, "votes": [{"score": 3}]}]
    assert [(p["n"], p["score"]) for p in M.rank(props)] == [(1, 4.5), (0, 3.0), (3, 3.0), (2, 0)]


def test_ideas_prompt_lists_what_others_proposed():
    p = M.ideas_prompt("Dev: hola", [{"title": "Agregar tests", "by_name": "Dev"}])
    assert "0. Agregar tests (de Dev)" in p and "No las repitas" in p and "reparo" in p
    assert "No las repitas" not in M.ideas_prompt("Dev: hola", [])


def test_sentences_join_short_ones():
    assert L.sentences("Sí. Estoy de acuerdo con Dev en todo. ¿Y vos?") == ["Sí. Estoy de acuerdo con Dev en todo.", "¿Y vos?"]


def _people():
    return [{"id": "default", "name": "Aurora", "main": True, "description": "coordina"},
            {"id": "dev", "name": "Dev", "description": "programa"},
            {"id": "maria", "name": "Maria", "description": "revisa"}]


def test_full_meeting_with_fake_model(monkeypatch):
    calls = []

    async def fake(messages, max_tokens=500, temperature=0.7):
        who = messages[0]["content"].split(".")[0]          # "Sos Dev"
        ask = messages[-1]["content"]
        calls.append((who, ask[:20]))
        if "Ronda de ideas" in ask:
            return json.dumps({"say": f"{who[4:]}: tengo una idea.",
                               "ideas": [{"title": f"Idea de {who[4:]}", "body": "Hacer algo útil.", "agent": "dev"}]})
        if "Puntuá" in ask:
            return json.dumps({"votes": [{"n": 0, "score": 5, "why": "buena"}, {"n": 1, "score": 2}]})
        return "Hola, esto es lo que hice."

    monkeypatch.setattr(M, "complete", fake)
    monkeypatch.setattr(M, "persona", lambda agent, home=None: "")
    mt = Meeting(id="t", project="", project_name="", people=_people())
    said, events = [], []

    async def say(line):
        said.append(line)

    async def emit(ev):
        events.append(ev)

    asyncio.run(M.run(mt, [], None, emit, say))
    assert mt.phase == "done"
    assert [l["phase"] for l in said] == ["opening", "reports", "reports", "ideas", "ideas", "closing"]
    assert said[3]["text"] == "tengo una idea."                       # sin el "Dev:" del principio
    assert [p["title"] for p in mt.proposals] == ["Idea de Dev", "Idea de Maria"]
    # cada uno vota las de los demás: la de Dev la votan Aurora y Maria (5 y 5); la de Maria, Aurora (2) y Dev (2)
    ranked = M.rank(list(mt.proposals))
    assert [(p["title"], p["score"], len(p["votes"])) for p in ranked] == [("Idea de Dev", 5.0, 2), ("Idea de Maria", 2.0, 2)]
    assert len(calls) == M.plan_turns(2) + 3 + 1                    # 6 intervenciones + 3 votaciones + la minuta
    assert mt.summary == "Hola, esto es lo que hice."
    assert mt.covered == {}
    assert any(e.get("phase") == "votes" for e in events)


def test_model_error_ends_the_meeting(monkeypatch):
    async def broken(*a, **k):
        raise M.MeetingError("el modelo principal no responde")

    monkeypatch.setattr(M, "complete", broken)
    mt = Meeting(id="t", project="", project_name="", people=_people())
    events = []

    async def emit(ev):
        events.append(ev)

    async def say(line):
        pass

    asyncio.run(M.run(mt, [], None, emit, say))
    assert mt.phase == "error" and "no responde" in mt.error
    assert events[-1] == {"type": "meeting_phase", "id": "t", "phase": "error", "error": "el modelo principal no responde"}


class FakeClient:
    tts = False

    def __init__(self):
        self.sent = []

    async def send(self, msg):
        self.sent.append(msg)


@pytest.fixture
def live_meeting(monkeypatch):
    mt = Meeting(id="m1", project="clima", project_name="Clima", people=_people())
    mt.phase = "done"
    mt.proposals = [{"n": 0, "by": "dev", "by_name": "Dev", "title": "Tests", "body": "Escribí tests.", "agent": "dev",
                     "votes": [], "status": "pending"},
                    {"n": 1, "by": "maria", "by_name": "Maria", "title": "CSP", "body": "Agregá CSP.", "agent": "dev",
                     "votes": [], "status": "pending"}]
    monkeypatch.setattr(L, "current", mt)
    sent = []

    async def broadcast(msg):
        sent.append(msg)

    monkeypatch.setattr(L.hub, "broadcast", broadcast)
    monkeypatch.setattr(L.team, "team", lambda: {"profiles": [], "tasks": []})
    return mt, sent


def test_approve_creates_task_in_the_project(live_meeting, monkeypatch):
    mt, sent = live_meeting
    made = []

    async def assign(agent, title, body, opencode_model="", parent="", created_by="hmi", project=""):
        made.append((agent, title, body, created_by, project))
        return {"id": "t_1", "agent": agent, "title": title, "project": project}

    monkeypatch.setattr(L.team_actions, "assign_task", assign)
    c = FakeClient()
    asyncio.run(L.proposal(c, 0, "approve", {"agent": "maria"}))
    agent, title, body, by, project = made[0]
    assert (agent, title, by, project) == ("maria", "Tests", "reunion", "clima")
    assert body.startswith("Escribí tests.\n") and "«CSP» (todavía sin aprobar)" in body          # sabe qué más se propuso: no lo hace también
    assert mt.proposals[0]["status"] == "approved" and mt.proposals[0]["task"] == "t_1"
    asyncio.run(L.proposal(c, 0, "approve"))                         # dos veces no crea otra
    assert len(made) == 1
    asyncio.run(L.proposal(c, 1, "discard"))
    assert mt.proposals[1]["status"] == "discarded"
    assert sent[-1]["type"] == "meeting_proposals"


def test_approve_error_is_reported(live_meeting, monkeypatch):
    mt, _ = live_meeting

    async def assign(*a, **k):
        raise L.team_actions.TeamError("ese subagente no existe")

    monkeypatch.setattr(L.team_actions, "assign_task", assign)
    c = FakeClient()
    asyncio.run(L.proposal(c, 0, "approve"))
    assert c.sent == [{"type": "meeting_error", "message": "No se creó la tarea «Tests»: ese subagente no existe"}]
    assert mt.proposals[0]["status"] == "pending" and mt.proposals[0]["agent"] == "dev"



def test_votes_know_out_of_scope_is_worth_one():
    p = M.vote_prompt([{"by": "dev", "by_name": "Dev", "title": "A", "body": "b"}], "maria", ["dev", "maria"])
    assert "'Fuera de alcance'" in p and "vale 1" in p


def test_ungrounded_catches_invented_files_numbers_and_ids():
    facts = "Hoy es 17/12/2026. - «Auditar SSRF» (blocked), 2 intentos. Entregó: revisé scraper.py, 3 hallazgos."
    said = "Revisé scraper.py y encontré 12 fallas en auth.py, una CWE-79 en la tarea t_abcdef12. Tuve 2 intentos y 3 hallazgos."
    assert M.ungrounded(said, facts) == ["12", "auth.py", "CWE-79", "t_abcdef12"]
    assert M.ungrounded("Quedé bloqueada en la auditoría.", facts) == []
    assert M.drop_sentences("Hice esto. Toqué auth.py. Listo.", ["auth.py"]) == "Hice esto. Listo."


def test_report_with_invented_facts_is_rewritten(monkeypatch):
    asked = []

    async def fake(messages, max_tokens=500, temperature=0.7):
        ask = messages[-1]["content"]
        asked.append((ask, temperature))
        if "NO están en tus hechos" in ask:
            return "Revisé lo que tenía asignado y quedó bloqueado."
        if "Te toca" in ask and "Sos Maria" in messages[0]["content"]:
            return "Encontré 14 vulnerabilidades críticas en login.py."
        if "Ronda de ideas" in ask:
            return json.dumps({"say": "Nada por ahora.", "ideas": []})
        return "Hola."

    monkeypatch.setattr(M, "complete", fake)
    monkeypatch.setattr(M, "persona", lambda agent, home=None: "")
    mt = Meeting(id="t", project="", project_name="", people=_people())
    said = []

    async def say(line):
        said.append(line)

    async def emit(ev):
        pass

    asyncio.run(M.run(mt, [], None, emit, say))
    maria = [l["text"] for l in said if l["agent"] == "maria" and l["phase"] == "reports"]
    assert maria == ["Revisé lo que tenía asignado y quedó bloqueado."]
    assert all(t <= 0.3 for a, t in asked if "Te toca" in a)        # reportes con temperatura baja


def test_report_still_inventing_loses_those_sentences(monkeypatch):
    async def fake(messages, max_tokens=500, temperature=0.7):
        ask = messages[-1]["content"]
        if "Ronda de ideas" in ask:
            return json.dumps({"say": "Nada.", "ideas": []})
        if "Te toca" in ask or "NO están en tus hechos" in ask:
            return "Estuve revisando. Encontré un problema en login.py."
        return "Hola."

    monkeypatch.setattr(M, "complete", fake)
    monkeypatch.setattr(M, "persona", lambda agent, home=None: "")
    mt = Meeting(id="t", project="", project_name="", people=_people())
    said = []

    async def say(line):
        said.append(line)

    async def emit(ev):
        pass

    asyncio.run(M.run(mt, [], None, emit, say))
    assert {l["text"] for l in said if l["phase"] == "reports"} == {"Estuve revisando."}


def test_approve_shows_at_once_then_creates(live_meeting, monkeypatch):
    """La propuesta se ve aprobada antes de que Hermes termine de crear la tarea."""
    mt, sent = live_meeting
    seen = []

    async def assign(agent, title, body, **k):
        seen.append([p["status"] for p in sent[-1]["proposals"] if p["n"] == 0])
        return {"id": "t_9", "agent": agent, "title": title, "project": "clima"}

    monkeypatch.setattr(L.team_actions, "assign_task", assign)
    asyncio.run(L.proposal(FakeClient(), 0, "approve"))
    assert seen == [["approved"]] and mt.proposals[0]["task"] == "t_9"


def test_objections_and_plain_agreement():
    props = [{"by": "dev", "title": "A"}, {"by": "maria", "title": "B"}]
    raw = json.dumps({"say": "x", "reparos": [{"n": 0, "why": "es caro"}, {"n": 1, "why": "la mía"}, {"n": 9, "why": "?"}]})
    assert M.parse_objections(raw, props, "maria") == [(0, "es caro")]
    assert M.only_agrees("Me parece muy buena idea lo de Dev.", [])
    assert not M.only_agrees("Buena idea lo de Dev, pero cuesta mucho para lo que da.", [])
    assert not M.only_agrees("Me parece bien.", [(0, "es caro")])
    assert not M.only_agrees("Propongo agregar tests.", [])


def test_agreeing_agent_is_asked_for_a_critique(monkeypatch):
    asked = []

    async def fake(messages, max_tokens=500, temperature=0.7):
        who, ask = messages[0]["content"].split(".")[0][4:], messages[-1]["content"]
        if ask.startswith("Solo estuviste de acuerdo"):
            asked.append(who)
            return json.dumps({"say": "Lo de Dev, ojo: es caro.", "reparos": [{"n": 0, "why": "es caro"}], "ideas": []})
        if "Ronda de ideas" in ask:
            if who == "Dev":
                return json.dumps({"say": "Propongo tests.", "ideas": [{"title": "Tests", "body": "Hacé tests.", "agent": "dev"}]})
            return json.dumps({"say": "Excelente idea la de Dev, estoy de acuerdo.", "ideas": []})
        if "Puntuá" in ask:
            assert "Reparo de Maria: es caro" in ask
            return json.dumps({"votes": [{"n": 0, "score": 3, "why": "caro"}]})
        return "Hice lo mío."

    monkeypatch.setattr(M, "complete", fake)
    monkeypatch.setattr(M, "persona", lambda agent, home=None: "")
    mt = Meeting(id="t", project="", project_name="", people=_people())

    async def nothing(x):
        pass

    asyncio.run(M.run(mt, [], None, nothing, nothing))
    assert asked == ["Maria"]
    assert mt.proposals[0]["objections"] == [{"by": "maria", "name": "Maria", "why": "es caro"}]
    assert [l["text"] for l in mt.lines if l["phase"] == "ideas"][1] == "Lo de Dev, ojo: es caro."


def test_followup_skips_agents_without_news_and_keeps_order(monkeypatch):
    async def fake(messages, max_tokens=500, temperature=0.7):
        ask = messages[-1]["content"]
        if "Ronda de ideas" in ask:
            return json.dumps({"say": "Nada por ahora.", "ideas": []})
        if ask.startswith("Abrí"):
            assert "Maria no tuvo tareas nuevas" in ask
        return "Algo."

    monkeypatch.setattr(M, "complete", fake)
    monkeypatch.setattr(M, "persona", lambda agent, home=None: "")
    mt = Meeting(id="t", project="", project_name="", people=_people(), history="Minuta anterior.")
    order = []

    async def say(line):
        await asyncio.sleep(0.01 if line["n"] == 0 else 0)          # la voz tarda: igual sale en orden
        order.append(("line", line["phase"]))

    async def emit(ev):
        order.append(("phase", ev.get("phase")))

    asyncio.run(M.run(mt, [{"id": "t_1", "assignee": "dev", "title": "X", "status": "done"}], None, emit, say))
    assert [l["agent"] for l in mt.lines if l["phase"] == "reports"] == ["dev"]
    assert order[:4] == [("phase", "opening"), ("line", "opening"), ("phase", "reports"), ("line", "reports")]
    assert order[-1] == ("phase", "done")


def test_trim_words_cuts_at_sentence_end():
    long = "Uno dos tres cuatro. " * 10
    out = M.trim_words(long.strip(), 10)
    assert out == "Uno dos tres cuatro. Uno dos tres cuatro."
    assert M.trim_words("Una sola oración larguísima " * 5, 3).startswith("Una sola")   # la primera queda siempre
    assert M.trim_words("Corto.", 10) == "Corto."
