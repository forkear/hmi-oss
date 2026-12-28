"""Un proyecto contado con palabras → una ficha válida para revisar. No crea nada."""

import asyncio
import json

import pytest

from hmi import project_draft as D, task_draft

TEAM = [{"id": "nova", "role": "dev", "description": "programa"}, {"id": "iris", "role": "vision", "description": "mira"}, {"id": "lara", "role": "writer", "description": "escribe"}]
OK = {"name": "«Gastos de casa»", "kind": "flask", "objetivo": "Anotar gastos entre cuatro.", "prioridades": ["Cargar un gasto", "- Ver el total"],
      "fuera": "", "terminado": "- Los cuatro cargan gastos", "team": ["Nova", "nadie", "iris", "nova"]}


def test_a_complete_card():
    d = D.parse(f"<think>mm</think>```json\n{json.dumps(OK)}\n```", "gastos", TEAM)
    assert d["name"] == "Gastos de casa" and d["kind"] == "flask" and d["members"] == ["nova", "iris"]
    assert d["prioridades"] == "- Cargar un gasto\n- Ver el total" and d["fuera"] == ""


def test_unknown_type_is_guessed_and_someone_always_programs():
    d = D.parse(json.dumps({**OK, "kind": "cohete", "team": ["iris"]}), "una app en Django para gastos", TEAM)
    assert d["kind"] == "django" and d["members"] == ["nova", "iris"]
    assert D.parse(json.dumps({**OK, "kind": "docs", "team": ["lara"]}), "un informe", TEAM)["members"] == ["lara"]
    assert D.parse(json.dumps(OK), "gastos", [])["members"] == []


@pytest.mark.parametrize("raw", ["", "no sé", "{roto", '{"name": "x"}', "[1]"])
def test_garbage_is_an_error(raw):
    with pytest.raises(task_draft.DraftError):
        D.parse(raw, "algo", TEAM)


def test_the_prompt_says_who_there_is_and_which_names_are_taken(monkeypatch):
    seen = []

    async def fake(prompt):
        seen.append(prompt)
        return json.dumps(OK)
    monkeypatch.setattr(task_draft, "_complete", fake)
    asyncio.run(D.draft("una app de gastos {rara}", TEAM, ["Tindy"]))
    assert "nova" in seen[0] and "Tindy" in seen[0] and "static" in seen[0] and "{rara}" in seen[0]
