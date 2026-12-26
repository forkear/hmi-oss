"""Lo pedido contra lo planeado y lo hecho (el modelo va simulado)."""

import asyncio
import json
import subprocess

import pytest

from hmi import asked, house, house_plan, llm, planning, worker

A = lambda n, **k: {"nombre": n, **k}      # noqa: E731
SEA = {"vista": True}
BEACH = {"ventanales": True, "maqueta": False, "vista_hacia": "este", "plantas": [
    {"nombre": "Planta baja", "ambientes": [A("Living comedor", tamano="muy grande", ventanal=True, **SEA), A("Cocina", costado="derecha"), A("Galería", tipo="exterior", largo=3)]},
    {"nombre": "Planta alta", "ambientes": [A("Dormitorio principal", **SEA), A("Baño en suite", suite_de="Dormitorio principal"), A("Dormitorio 2", **SEA), A("Dormitorio 3", **SEA),
                                            A("Baño"), A("Balcón", tipo="exterior", largo=3)]}]}


@pytest.fixture
def answers(monkeypatch):
    said, asks = [], []

    async def fake(messages, *a, **k):
        asks.append(messages)
        return said.pop(0)
    monkeypatch.setattr(llm, "complete", fake)
    return said, asks


def test_a_beach_house_faces_the_sea(tmp_path):
    house_plan.write(tmp_path, BEACH)
    h, bad, warn = house.load(tmp_path)
    assert not bad and not h.model and h.north == 90
    low, up = h.floors
    rooms = {r.key: r for f in h.floors for r in f.rooms}
    assert all(house_plan.looks(up, rooms[k]) for k in ("dormitorio principal", "dormitorio 2", "dormitorio 3"))
    assert house_plan.looks(low, rooms["living comedor"]) and house_plan.on_side(low, rooms["cocina"], "W")
    w, d = house.clear(low, rooms["living comedor"])
    assert w * d > 45 and "balcon" in rooms
    told = "\n".join(house.facts(tmp_path))
    assert "Maqueta 3D: no" in told and "Se entra a la casa por" in told and "Techada" in told


def test_doubtful_claims_are_dropped(answers):
    said, asks = answers
    said += ["- falta el botón verde\n- no se ve linda", "1. el botón es azul: VALE\n2. es de gusto: NO"]
    assert asyncio.run(asked.short_of("Login", "botón azul")) == ["falta el botón verde"]
    said += ["NADA"]
    assert asyncio.run(asked.short_of("Login", "botón verde")) == [] and len(asks) == 3


def test_what_they_dont_want_is_found_without_the_model():
    said = "- una casa de dos plantas\n- No, no quiero, por ahora, la maqueta 3D, sólo los planos"
    assert "maqueta" in asked.refused(said, "Planos 2D en PDF")[0]
    assert asked.refused(said, "Planos, sin maqueta") == [] and asked.refused("- quiero un living grande", "x") == []


def test_no_model_never_stops_the_work(monkeypatch):
    async def down(*a, **k):
        raise llm.LLMError("no responde")
    monkeypatch.setattr(llm, "complete", down)
    assert asyncio.run(asked.short_of("x", "y")) == [] and asyncio.run(asked.goal("ana", "x")) == ""


def test_words_are_of_one_person_and_one_chat():
    asked._heard.clear()
    asked.hear("ana", "s1", "quiero una casa")
    asked.hear("leo", "s2", "otra cosa")
    asked.hear("ana", "s1", "sin maqueta")
    assert asked.words("ana") == "- quiero una casa\n- sin maqueta"
    asked.hear("ana", "s3", "hola")
    assert asked.words("ana") == "- hola"
    asked.settled("ana")
    assert asked.words("ana") == "" and asked.words("leo") == "- otra cosa"


def test_work_is_what_changed(tmp_path):
    git = lambda *a: subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=x", "-c", "user.email=x@x", *a], check=True, capture_output=True)      # noqa: E731
    git("init", "-q")
    (tmp_path / "a.txt").write_text("uno\n")
    git("add", "."), git("commit", "-qm", "x")
    (tmp_path / "a.txt").write_text("dos\n")
    (tmp_path / "b.txt").write_text("nuevo\n")
    (tmp_path / "secreto").symlink_to("/etc/hostname")
    text = asked.work(tmp_path, ["a.txt", "b.txt", "secreto"], "")
    assert "+dos" in text and "nuevo" in text and "secreto" not in text
    (tmp_path / "b.txt").write_text("x" * (asked.MAX_WORK + 1))
    assert asked.work(tmp_path, ["b.txt"], "") == ""


def test_work_never_leaves_the_network(monkeypatch):
    from hmi import nodes, system, team
    monkeypatch.setattr(system, "models", lambda: {"main": {"url": "https://api.example.com/v1", "model": "m"}})
    monkeypatch.setattr(nodes, "outside", lambda u: "example.com" in u)
    monkeypatch.setattr(team, "provider_urls", lambda: {"casa": "http://192.168.0.5/v1", "nube": "https://x.example.com/v1"})
    assert not asked._stays_home("casa/m") and asked._stays_home("nube/m")


def _run(monkeypatch, tmp_path, lacks):
    from hmi import opencode_bridge
    calls = []

    def fake_run(work, model, message, **k):
        calls.append(message)
        (tmp_path / "a.js").write_text(str(len(calls)))
        return {"session": "s1", "text": [f"hecho {len(calls)}"], "errors": [], "timed_out": False, "code": 0}
    monkeypatch.setattr(opencode_bridge, "run_opencode", fake_run)
    monkeypatch.setattr(worker, "verify", lambda *a: (True, ["ok"]))
    monkeypatch.setattr(worker, "agent_card", lambda a: {"name": a, "description": "", "soul": "", "role": "dev"})
    monkeypatch.setattr(worker, "model_for", lambda *a: "p/m")
    monkeypatch.setattr(worker, "_watch_loops", lambda *a: None)
    monkeypatch.setattr(asked, "unmet", lambda *a: lacks.pop(0))
    return worker.run_task(worker.Job(task="t", agent="nova", node=""), {"id": "t", "title": "x", "body": "y", "workspace": str(tmp_path)}), calls


def test_what_is_missing_is_asked_once_more(monkeypatch, tmp_path):
    res, calls = _run(monkeypatch, tmp_path, [["falta el balcón"], []])
    assert res["ok"] and len(calls) == 2 and "falta el balcón" in calls[1] and res["summary"] == "hecho 2"


def test_what_is_still_missing_is_told(monkeypatch, tmp_path):
    res, calls = _run(monkeypatch, tmp_path, [["falta el balcón"], ["falta el balcón"]])
    assert res["ok"] and len(calls) == 2 and "falta el balcón" in res["summary"]


def test_first_goal_is_saved_only_when_empty(monkeypatch):
    from hmi import rumbo
    now, saved = {"objetivo": rumbo.EMPTY}, []

    async def goal(user, plan):
        return "Una casa de playa de dos plantas, sin maqueta."
    monkeypatch.setattr(asked, "goal", goal)
    monkeypatch.setattr(rumbo, "read", lambda s: dict(now))
    monkeypatch.setattr(rumbo, "write", lambda s, r, m="": saved.append(r["objetivo"]))
    asyncio.run(planning._set_goal("casa", "ana", "observador", "plan"))
    assert not saved
    asyncio.run(planning._set_goal("casa", "ana", "dueno", "plan"))
    assert saved == ["Una casa de playa de dos plantas, sin maqueta."]
    now["objetivo"] = "Otro"
    asyncio.run(planning._set_goal("casa", "ana", "dueno", "plan"))
    assert len(saved) == 1


def test_said_direction_without_saving_is_caught():
    from hmi.turn import empty_promise
    assert empty_promise("la casa tiene dos plantas", "Perfecto. Te armo el rumbo del proyecto:\n\nCasa…\n¿Lo empezamos?", False)
    assert not empty_promise("hola", "¿Querés que definamos el rumbo?", False)
    assert not empty_promise("x", "Te armo el rumbo del proyecto", True)


def test_a_guessed_note_is_not_kept(answers, monkeypatch, tmp_path):
    import dataclasses
    from hmi import people
    monkeypatch.setattr(people, "settings", dataclasses.replace(people.settings, data_dir=tmp_path))
    answers[0].append("- Le encanta hacer laster (doxxing) en guardias\n- Prefiere (siempre) respuestas cortas")
    assert asyncio.run(people.learn("ana", "me encanta hacer laster en guardias y siempre respuestas cortas")) == ["Prefiere (siempre) respuestas cortas"]
    assert people.forget("ana", 0, "Prefiere (siempre) respuestas cortas") and people.notes("ana") == [] and json.dumps(people.notes("ana")) == "[]"
