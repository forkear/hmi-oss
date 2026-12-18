"""Flujos automáticos: qué paso sigue cuando una tarea de un proyecto termina o se traba."""

from hmi import flows as F

FLOW = {"review": "maria", "fix": True, "retry": True, "rounds": 2}


def task(status="done", summary="", **kw):
    return {"id": "t_aaaa1", "title": "Hacer login", "assignee": "dev", "status": status, "summary": summary, **kw}


def test_work_done_goes_to_review():
    step = F.plan(task(), FLOW, None)
    assert step["do"] == "review" and step["agent"] == "maria" and step["round"] == 1 and step["worker"] == "dev"


def test_review_ok_and_changes():
    chain = {"kind": "review", "root": "t_aaaa1", "round": 1, "worker": "dev", "title": "Hacer login"}
    ok = F.plan(task(summary="Todo bien.\nVEREDICTO: APROBADO", assignee="maria"), FLOW, chain)
    assert ok["do"] == "approved"
    fix = F.plan(task(summary="1. falta validar\nVEREDICTO: CAMBIOS", assignee="maria"), FLOW, chain)
    assert fix["do"] == "fix" and fix["agent"] == "dev" and fix["round"] == 2 and "falta validar" in fix["issues"]
    # en la última vuelta ya no corrige: avisa
    last = F.plan(task(summary="VEREDICTO: CAMBIOS", assignee="maria"), FLOW, {**chain, "round": 2})
    assert last["do"] == "stop"
    assert F.plan(task(summary="me parece bien", assignee="maria"), FLOW, chain)["do"] == "no_verdict"


def test_fix_done_is_reviewed_again():
    chain = {"kind": "fix", "root": "t_aaaa1", "round": 2, "worker": "dev", "title": "Hacer login"}
    step = F.plan(task(), FLOW, chain)
    assert step["do"] == "review" and step["round"] == 2 and step["root"] == "t_aaaa1"


def test_blocked_retries_until_max():
    step = F.plan(task("blocked", error="ModuleNotFoundError"), FLOW, None)
    assert step["do"] == "retry" and step["agent"] == "dev" and "ModuleNotFound" in step["error"]
    again = F.plan(task("blocked"), FLOW, {"kind": "retry", "root": "t_aaaa1", "round": 2, "worker": "dev", "title": "x"})
    assert again["do"] == "stop"


def test_no_flow_no_action():
    assert F.plan(task(), {"review": "", "fix": False, "retry": False, "rounds": 2}, None) is None
    assert F.plan(task("blocked"), {**FLOW, "retry": False}, None) is None
    assert F.plan(task(), {**FLOW, "review": ""}, None) is None          # solo reintentos


def test_verdict_takes_last_and_original_request():
    assert F.verdict("VEREDICTO: CAMBIOS ... al final VEREDICTO: **APROBADO**") == "ok"
    assert F.original_request("Proyecto: X. Carpeta…\n- a\n- b\n\nHacé el login") == "Hacé el login"
    title, body = F.review_task({"title": "Hacer login", "round": 1}, task(summary="listo"), "Hacé el login")
    assert title == "Revisar: Hacer login" and "VEREDICTO: APROBADO" in body and "t_aaaa1" in body


def test_flow_settings_in_git_config(tmp_path, monkeypatch):
    from pathlib import Path
    from hmi import projects as P
    from hmi import team_actions as A
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(A, "existing_profiles", lambda: {"maria", "dev"})
    P.create("Con flujo")
    assert not F.active(F.get_flow("con-flujo"))
    f = F.set_flow("con-flujo", "maria", True, True, 3)
    assert f == {"review": "maria", "fix": True, "retry": True, "rounds": 3}
    assert F.set_flow("con-flujo", "", True, False, 2) == {"review": "", "fix": False, "retry": False, "rounds": 2}
