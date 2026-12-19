"""Configurar charlando: el agente principal guarda el rumbo y las reuniones con lo que el usuario dice."""

from argparse import Namespace
from pathlib import Path

import pytest

from hmi import meeting_schedule as S
from hmi import projects, rumbo
from hmi import team_cli as C
from hmi import team_requests as TR
from hmi.team_actions import TeamError


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    from hmi import meeting_schedule
    monkeypatch.setattr(meeting_schedule, "_path", lambda: tmp_path / "meeting-schedules.json")
    monkeypatch.setattr(TR, "add_news", lambda text: None)
    import hmi.project_memory as PM
    monkeypatch.setattr(PM, "project_created", lambda *a, **k: None)
    import hmi.members as Mb
    import hmi.team_actions as TA
    monkeypatch.setattr(TA, "existing_profiles", lambda: {"dev"})          # nunca los perfiles reales
    monkeypatch.setattr(Mb, "_path", lambda: tmp_path / "project-members.json")
    return tmp_path


def ns(**kw):
    base = {"objetivo": None, "prioridades": None, "fuera": None, "terminado": None, "motivo": "",
            "horarios": None, "dias": None, "aprobar": None, "puntaje": None, "sin_trabajo": False, "prender": False, "apagar": False}
    return Namespace(**{**base, **kw})


def test_project_created_with_its_rumbo(home):
    C.cmd_proyecto_nuevo(Namespace(nombre="Mareas", descripcion="App de mareas para pescadores.", tipo="static",
                                   prioridades=None, fuera="- nada de cuentas de usuario", terminado="- 3 puertos"))
    r = rumbo.read("mareas")
    assert r["fuera"] == "- nada de cuentas de usuario" and r["terminado"] == "- 3 puertos"
    assert rumbo.history("mareas")[0]["motivo"].startswith("rumbo inicial")


def test_rumbo_change_applies_now_and_undoes(home):
    projects.create("Clima", "App del clima de Valle Azul.")
    out = C.cmd_rumbo_cambio(ns(slug="clima", fuera="- sin publicidad", motivo="el usuario no quiere publicidad"))
    assert "Fuera de alcance: - sin publicidad" in out and rumbo.read("clima")["fuera"] == "- sin publicidad"
    assert "Eso ya está así" in C.cmd_rumbo_cambio(ns(slug="clima", fuera="- sin publicidad", motivo="lo mismo otra vez"))
    with pytest.raises(TeamError):
        C.cmd_rumbo_cambio(ns(slug="clima", fuera="- x"))                       # sin motivo
    C.cmd_rumbo_deshacer(Namespace(slug="clima"))
    assert rumbo.read("clima")["fuera"] == ""
    assert rumbo.history("clima")[0]["motivo"].startswith("Se deshizo un cambio")


def test_undo_twice_goes_two_steps_back(home):
    projects.create("Clima", "App del clima de Valle Azul.")
    C.cmd_rumbo_cambio(ns(slug="clima", fuera="- A", motivo="primer límite"))
    C.cmd_rumbo_cambio(ns(slug="clima", fuera="- B", motivo="segundo límite"))
    C.cmd_rumbo_deshacer(Namespace(slug="clima"))
    assert rumbo.read("clima")["fuera"] == "- A"
    C.cmd_rumbo_deshacer(Namespace(slug="clima"))
    assert rumbo.read("clima")["fuera"] == ""                                   # dos pasos atrás, no va y viene
    with pytest.raises(TeamError, match="no tiene cambios"):
        C.cmd_rumbo_deshacer(Namespace(slug="clima"))


def test_a_subagent_with_a_task_cannot_change_rumbo_or_meetings(home, monkeypatch):
    projects.create("Clima", "App del clima de Valle Azul.")
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_123")
    for call in (lambda: C.cmd_rumbo_cambio(ns(slug="clima", fuera="- nada", motivo="me molesta el límite")),
                 lambda: C.cmd_rumbo_deshacer(Namespace(slug="clima")),
                 lambda: C.cmd_reuniones(ns(slug="clima", apagar=True))):
        with pytest.raises(TeamError, match="solo el agente principal"):
            call()
    assert "Reuniones automáticas de clima" in C.cmd_reuniones(ns(slug="clima"))   # mirar sí puede
    assert "Rumbo de clima" in C.cmd_rumbo(Namespace(slug="clima"))


def test_meetings_from_chat_need_limits_first(home):
    projects.create("Clima", "App del clima de Valle Azul.")
    with pytest.raises(TeamError, match="fuera de alcance"):
        C.cmd_reuniones(ns(slug="clima", dias="lun,mie,vie", horarios="9:00"))
    rumbo.write("clima", {"objetivo": "App del clima de Valle Azul.", "terminado": "- 5 ciudades"})
    out = C.cmd_reuniones(ns(slug="clima", dias="lun,mie,vie", horarios="9:00", aprobar=2))
    cfg = S.get("clima")
    assert cfg["enabled"] and cfg["days"] == [0, 2, 4] and cfg["times"] == ["09:00"] and cfg["top"] == 2
    assert "lun, mié, vie a las 09:00" in out
    C.cmd_reuniones(ns(slug="clima", apagar=True))
    assert not S.get("clima")["enabled"]
    assert "apagadas" in C.cmd_reuniones(ns(slug="clima"))
