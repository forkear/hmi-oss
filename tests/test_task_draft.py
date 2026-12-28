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


TEAM = [{"id": "iris", "role": "vision", "description": "Revisor visual"}, {"id": "nova", "role": "dev", "description": "Programadora"},
        {"id": "orion", "role": "dev", "description": "Desarrollador"}, {"id": "lince", "role": "vision", "description": "Revisor visual"}]
GAME = [{"slug": "juego", "name": "Juego", "members": ["iris", "nova"]}]


def draft(monkeypatch, steps, text="agregá barreras", project="juego", extra=""):
    import asyncio
    seen = []

    async def fake(prompt):
        seen.append(prompt)
        return '{"steps": [' + ",".join(f'{{"agent": "{a}", "title": "T", "body": "B"}}' for a in steps) + "]" + extra + "}"
    monkeypatch.setattr(T, "_complete", fake)
    return asyncio.run(T.draft(text, TEAM, GAME, project)), seen[0]


def test_only_the_project_team_gets_the_steps(monkeypatch):
    d, prompt = draft(monkeypatch, ["orion", "nova", "lince"])
    assert [s["agent"] for s in d["steps"]] == ["nova", "nova", "iris"]          # programar a quien programa, mirar a quien mira
    assert "- orion" not in prompt and "- nova: [programa]" in prompt and "- iris: [revisa lo visual, no programa]" in prompt


def test_a_project_found_in_the_text_also_limits_the_team(monkeypatch):
    d, _ = draft(monkeypatch, ["orion"], project="", extra=', "project": "juego"')
    assert d["project"] == "juego" and d["steps"][0]["agent"] == "nova"
    d, _ = draft(monkeypatch, ["orion"], project="")
    assert d["steps"][0]["agent"] == "orion"                                        # sin proyecto, cualquiera


def test_says_who_was_named_and_is_not_in_the_project(monkeypatch):
    d, _ = draft(monkeypatch, ["nova"], text="Que Orion y Nova hagan los bordes, sin orionizar nada")
    assert d["outside"] == ["orion"]


def test_a_project_without_a_team_is_an_error(monkeypatch):
    monkeypatch.setitem(GAME[0], "members", [])
    with pytest.raises(T.DraftError):
        draft(monkeypatch, ["nova"])
