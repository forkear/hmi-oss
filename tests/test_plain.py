"""Los motivos reales por los que se trabaron tareas, dichos en simple."""

import json

import pytest

from hmi import plain, team_requests

REAL = [
    ("No pude terminarla: no cambió ningún archivo", "nothing"),
    ("No pude terminarla: OpenCode tardó más de 25 min", "time"),
    ("No pude terminarla: se quedó sin tiempo: 25 min", "time"),
    ("Lo intenté 2 veces y no salió: OpenCode dio error: Upstream request failed: Model is unavailable.", "model"),
    ('No pude terminarla: OpenCode dio error: {"message":"Engine protocol predict request returned 400: {\\"error\\":{\\"code\\":400,\\"message\\":\\"request (8679 tokens) exceeds the available context size (8192 tokens)', "context"),
    ("No pude terminarla: el pedido ocupa unos 109 mil tokens y el modelo está cargado con 66 mil, y no hay otro modelo para seguir.", "context"),
    ("Detenida automáticamente: el agente repitió 11 veces lo mismo (terminal: cat captura.png) sin avanzar.", "loop"),
    ("No pude terminarla: se cortó porque repetía lo mismo (edit: pruebas.js)", "loop"),
    ("No pude terminarla: pytest: FALLÓ /x/.venv/bin/python: No module named pytest; sintaxis de app.js: ok", "missing"),
    ("No pude terminarla: pytest: FALLÓ ImportError while loading conftest", "tests"),
    ('No pude terminarla: OpenCode no llegó a trabajar: docker: Error response from daemon: Conflict. The container name is already in use', "place"),
    ("I tried 2 times and it didn't work: it clashed with another task in a.py and couldn't be combined automatically", "clash"),
    ("I couldn't finish it: the service rejects the account's key, and there is no other model to continue.", "key"),
    # lo que cuenta una persona o el propio agente ya está dicho en palabras: no se toca
    ("Detenida por el usuario desde el HMI.", ""), ("vision_analyze falla con \"Connection error\" en todas las capturas.", ""), ("", ""),
]


@pytest.mark.parametrize("reason,kind", REAL)
def test_real_reasons(reason, kind):
    assert plain.kind_of(reason) == kind
    said = plain.explain(reason)
    assert bool(said) == bool(kind)
    if said:
        assert said["what"] and said["do"] and "OpenCode" not in json.dumps(said)


def test_people_get_it_simple_and_the_main_agent_gets_it_all():
    why = "No pude terminarla: se quedó sin tiempo: 25 min"
    t = {"id": "t_1", "title": "x", "assignee": "nova", "status": "blocked", "summary": why, "plain": plain.explain(why)}
    assert "25 min" in team_requests.change_text(t) and "25 min" not in team_requests.change_text(t, True)
    assert t["plain"]["what"] in team_requests.change_text(t, True)
