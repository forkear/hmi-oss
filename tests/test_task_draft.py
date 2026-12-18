"""Tarea dictada: el borrador que arma el modelo se valida antes de llegar al formulario."""

import pytest

from hmi import task_draft as T

AGENTS = [{"id": "atlas", "description": "Desarrollador"}, {"id": "cipher", "description": "Revisor de seguridad"}]
PROJECTS = [{"slug": "clima", "name": "Clima"}, {"slug": "turnos", "name": "Turnos"}]


def test_parse_steps_and_project():
    raw = ('<think>pienso</think>Acá va: {"steps": [{"agent": "Atlas", "title": "Modo oscuro.", "body": "Agregá modo oscuro."},'
           '{"agent": "cipher", "title": "Revisar seguridad", "body": "Revisá lo que entregó Atlas."}], "project": "clima"}')
    d = T.parse(raw, AGENTS, PROJECTS)
    assert d["project"] == "clima"
    assert [(s["agent"], s["title"]) for s in d["steps"]] == [("atlas", "Modo oscuro"), ("cipher", "Revisar seguridad")]


def test_unknown_agent_and_project_fall_back():
    d = T.parse('{"steps": [{"agent": "nadie", "title": "Algo", "body": "Hacer algo"}], "project": "inventado"}', AGENTS, PROJECTS)
    assert d["steps"][0]["agent"] == "atlas" and d["project"] == ""


def test_fixed_project_wins():
    d = T.parse('{"steps": [{"agent": "atlas", "title": "A", "body": "B"}], "project": "turnos"}', AGENTS, PROJECTS, "clima")
    assert d["project"] == "clima"


def test_garbage_is_an_error():
    with pytest.raises(T.DraftError):
        T.parse("no sé", AGENTS, PROJECTS)
    with pytest.raises(T.DraftError):
        T.parse('{"steps": [{"agent": "atlas", "title": "", "body": ""}]}', AGENTS, PROJECTS)


def test_prompt_lists_agents_and_projects():
    p = T.build_prompt("hacé tal cosa", AGENTS, PROJECTS)
    assert "- atlas: Desarrollador" in p and "clima (Clima)" in p and '"project"' in p
    p = T.build_prompt("hacé tal cosa", AGENTS, PROJECTS, "clima")
    assert "proyecto «Clima»" in p and 'clave "project"' not in p
