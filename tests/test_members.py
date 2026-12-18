"""Equipo de cada proyecto: lo decide el usuario; las tareas y reuniones del proyecto son solo para sus miembros."""

import asyncio

import pytest

from hmi import members as Mb
from hmi import team_actions as TA


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(Mb, "_path", lambda: tmp_path / "project-members.json")
    monkeypatch.setattr(TA, "existing_profiles", lambda: {"dev", "maria", "darkbit"})
    worked = {"clima": ["maria", "fantasma"], "nuevo": []}
    monkeypatch.setattr(Mb, "_worked_on", lambda slug: worked.get(slug, []))
    return tmp_path


def test_old_project_starts_with_who_worked_on_it(world):
    assert Mb.of("clima") == ["maria"]                    # el que ya no existe no cuenta
    assert Mb.of("nuevo") == ["darkbit", "dev", "maria"]  # nadie trabajó: todos (solo la primera vez)
    Mb.set_members("nuevo", ["dev"])
    assert Mb.of("nuevo") == ["dev"]


def test_add_remove_and_forget(world):
    Mb.set_members("clima", ["maria"])
    assert Mb.change("clima", add=["dev"]) == ["dev", "maria"]
    assert Mb.change("clima", remove=["maria"]) == ["dev"]
    with pytest.raises(Mb.MembersError):
        Mb.change("clima", add=["nadie"])
    Mb.forget_agent("dev")
    assert Mb.of("clima") == []
    Mb.forget_project("clima")
    assert "clima" not in Mb._load()


def test_tasks_only_for_the_crew(world, monkeypatch):
    from hmi import projects
    monkeypatch.setattr(projects, "exists", lambda slug: True)
    monkeypatch.setattr(projects, "path_of", lambda slug: world / slug)
    monkeypatch.setattr(projects, "task_preamble", lambda slug: "")
    monkeypatch.setattr(TA, "opencode_rule", lambda *a: "")
    ran = []

    async def hermes(*args, **k):
        ran.append(args)
        return '{"id": "t_1"}'

    monkeypatch.setattr(TA, "run_hermes", hermes)
    Mb.set_members("clima", ["maria"])
    with pytest.raises(TA.TeamError, match="no está en el equipo"):
        asyncio.run(TA.assign_task("dev", "Arreglar", "algo", project="clima"))
    assert not ran
    assert asyncio.run(TA.assign_task("maria", "Revisar", "algo", project="clima"))["id"] == "t_1"
    # el flujo automático sigue lo que ya estaba en marcha aunque hayan sacado a quien lo hacía
    assert asyncio.run(TA.assign_task("dev", "Corregir", "algo", project="clima", created_by="flujo"))["id"] == "t_1"


def test_meeting_of_a_project_is_with_its_crew(world, monkeypatch):
    from hmi import meeting_live as L
    monkeypatch.setattr(L.projects, "exists", lambda slug: True)
    monkeypatch.setattr(L.projects, "detail", lambda slug: {"name": "Clima"})
    monkeypatch.setattr(L.team, "tasks", lambda *a: [])
    monkeypatch.setattr(L.minutes, "load", lambda slug: [])
    monkeypatch.setattr(L.team, "profiles", lambda: [{"id": "default", "main": True}, {"id": "dev", "main": False},
                                                     {"id": "maria", "main": False}])
    monkeypatch.setattr(L.agents, "label", lambda i: i)
    Mb.set_members("clima", ["maria"])
    mt, _, _ = asyncio.run(L.prepare("clima"))
    assert [p["id"] for p in mt.people] == ["default", "maria"]
    mt, _, _ = asyncio.run(L.prepare("clima", ["dev", "maria"]))      # elegir a alguien de afuera no lo suma
    assert [p["id"] for p in mt.people] == ["default", "maria"]
    Mb.set_members("clima", [])
    with pytest.raises(L.MeetingError, match="no tiene a nadie"):
        asyncio.run(L.prepare("clima"))


def test_cli_new_project_asks_who_works(world, monkeypatch):
    from argparse import Namespace
    from hmi import team_cli as C
    made = []
    monkeypatch.setattr(C.projects, "create", lambda n, d, k: made.append(n) or {"slug": "mareas", "name": n, "path": "/x"})
    monkeypatch.setattr("hmi.project_memory.project_created", lambda *a: None)
    ns = dict(nombre="Mareas", descripcion="App.", tipo="static", prioridades=None, fuera=None, terminado=None)
    with pytest.raises(TA.TeamError, match="--equipo"):
        C.cmd_proyecto_nuevo(Namespace(**ns, equipo=None))      # con varios subagentes, hay que decir quiénes
    assert not made
    with pytest.raises(TA.TeamError, match="no existe"):
        C.cmd_proyecto_nuevo(Namespace(**ns, equipo="dev,nadie"))
    assert "Equipo: dev, maria" in C.cmd_proyecto_nuevo(Namespace(**ns, equipo="dev, maria"))
    assert Mb.of("mareas") == ["dev", "maria"]
    monkeypatch.setattr(C.projects, "exists", lambda slug: True)
    assert C.cmd_proyecto_equipo(Namespace(slug="mareas", sumar=None, quitar=None)).startswith("Equipo de mareas: dev, maria.")
