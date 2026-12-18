"""Equilibrio de las propuestas de las reuniones: tipo, revisiones que caben, parecidas y prioridades."""

import asyncio
import json

from hmi import meeting as M
from hmi import proposals as P
from hmi.meeting import Meeting


def test_classify_by_title_first():
    assert P.classify("Crear mapa con OpenStreetMap") == "feature"
    assert P.classify("Auditar SSRF y validación de las URLs externas") == "security"
    assert P.classify("Auditar integración MercadoLibre en scraper") == "quality"     # revisar algo que no es de seguridad
    assert P.classify("Suite de tests de integración para el scraper") == "quality"
    assert P.classify("Actualizar NOTAS.md con el avance de la auditoría") == "quality"
    assert P.classify("Integrar ArgenProp o documentar si no está disponible") == "feature"
    # lo que dice el agente solo desempata: una auditoría no pasa a ser funcionalidad por decirlo
    assert P.classify("Auditoría de seguridad del login", hint="funcionalidad") == "security"
    assert P.classify("Exportar los avisos a CSV", hint="calidad") == "quality"


def test_reviews_quota_and_priorities():
    assert P.is_review("Re-auditar el scraper") and P.is_review("Revisar código nuevo") and not P.is_review("Crear mapa")
    assert P.review_quota({"prioridades": "Que se vea bien en el celular"}) == 1
    assert P.review_quota({"prioridades": "Seguridad antes de publicarlo"}) == 2
    assert P.has_priorities({"prioridades": "x"}) and not P.has_priorities({"prioridades": " "}) and not P.has_priorities(None)


def test_similar_titles():
    assert P.likeness("Auditar seguridad del scraper: integración MercadoLibre",
                      "Auditar integración MercadoLibre en scraper") >= P.SIMILAR
    assert P.likeness("Crear mapa con OpenStreetMap", "Crear scraper de inmobiliarias") < P.SIMILAR
    hit = P.similar_to("Tests de integración del scraper", [{"title": "Rediseñar filtro", "where": "tarea reciente"},
                                                            {"title": "Suite de tests de integración para el scraper",
                                                             "where": "tarea reciente", "id": "t_1"}])
    assert hit and hit["id"] == "t_1"


def test_new_code_since_last_meeting():
    hist = [{"ts": 200, "subject": "t_aa11bb: Auditar SSRF (darkbit, hecha)"},
            {"ts": 50, "subject": "t_cc22dd: Crear mapa (dev, hecha)"}]
    assert P.new_code_since(hist, 0)                       # primera reunión
    assert not P.new_code_since(hist, 100)                 # después solo hubo una auditoría
    hist.append({"ts": 300, "subject": "t_ee33ff: Agregar filtro por precio (dev, hecha)"})
    assert P.new_code_since(hist, 100)


def _people():
    return [{"id": "default", "name": "Aurora", "main": True, "description": "coordina"},
            {"id": "dev", "name": "Dev", "description": "programa"},
            {"id": "darkbit", "name": "Darkbit", "description": "seguridad"}]


def _run(monkeypatch, ideas_by_agent, **mt_kw):
    asks = []

    async def fake(messages, max_tokens=500, temperature=0.7):
        who = messages[0]["content"].split(".")[0][4:]
        ask = messages[-1]["content"]
        asks.append((who, ask))
        if "Ronda de ideas" in ask:
            return json.dumps({"say": "Propongo esto.", "ideas": ideas_by_agent.get(who, [])})
        if "Puntuá" in ask:
            return json.dumps({"votes": []})
        return "Hola."

    monkeypatch.setattr(M, "complete", fake)
    monkeypatch.setattr(M, "persona", lambda agent, home=None: "")
    mt = Meeting(id="t", project="demo", project_name="Demo", people=_people(), **mt_kw)

    async def noop(x):
        pass

    asyncio.run(M.run(mt, [], None, noop, noop))
    return mt, asks


def test_only_one_review_per_meeting_and_kinds(monkeypatch):
    ideas = {"Dev": [{"title": "Agregar filtro por precio", "body": "Hacelo.", "kind": "funcionalidad"},
                     {"title": "Revisar el código del filtro", "body": "Revisalo.", "kind": "calidad"}],
             "Darkbit": [{"title": "Auditar SSRF del scraper", "body": "Auditá.", "kind": "seguridad"}]}
    mt, asks = _run(monkeypatch, ideas)
    titles = [p["title"] for p in mt.proposals]
    assert titles == ["Agregar filtro por precio", "Revisar el código del filtro"]
    assert [x["title"] for x in mt.dropped] == ["Auditar SSRF del scraper"]
    assert mt.proposals[0]["kind"] == "feature" and mt.proposals[1]["kind"] == "quality"
    darkbit_ideas = next(a for w, a in asks if w == "Darkbit" and "Ronda de ideas" in a)
    assert "NO propongas otra" in darkbit_ideas                      # se le avisó antes, además del filtro


def test_no_new_code_no_reviews_and_similar_marked(monkeypatch):
    ideas = {"Dev": [{"title": "Suite de tests de integración para el scraper", "body": "Tests.", "kind": "calidad"}],
             "Darkbit": [{"title": "Re-auditar el scraper", "body": "Otra vez.", "kind": "seguridad"}]}
    mt, asks = _run(monkeypatch, ideas, new_code=False,
                    recent=[{"id": "t_1", "title": "Tests de integración del scraper"}])
    assert [x["title"] for x in mt.dropped] == ["Re-auditar el scraper"] and "código nuevo" in mt.dropped[0]["why"]
    assert mt.proposals[0]["similar"]["where"] == "tarea reciente"


def test_without_priorities_the_main_agent_asks(monkeypatch):
    mt, asks = _run(monkeypatch, {}, priorities=False)
    opening = next(a for w, a in asks if w == "Aurora" and "Abrí la reunión" in a)
    assert "no tiene prioridades" in opening
    assert mt.snapshot()["priorities"] is False
