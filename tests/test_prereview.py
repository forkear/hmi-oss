"""Revisión previa de las tareas de análisis y detección de relecturas."""

import asyncio
import json

import pytest

from hmi import live
from hmi import prereview as PR
from hmi import team_actions as A


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(PR, "_path", lambda: tmp_path / "prereview.json")
    monkeypatch.setattr(PR, "_running", None)
    tasks = {"t_aaa111": {"title": "Auditar SSRF del scraper", "body": "Revisá las URLs.\n\n## Regla obligatoria: x\nno leas",
                          "assignee": "darkbit", "workspace_kind": "dir", "workspace_path": "/w/p"},
             "t_bbb222": {"title": "Agregar modo oscuro", "body": "…", "assignee": "dev",
                          "workspace_kind": "dir", "workspace_path": "/w/p"}}
    monkeypatch.setattr(A, "_raw_task", lambda task_id: tasks.get(task_id))
    monkeypatch.setattr(A, "agent_role", lambda name: "security" if name == "darkbit" else "dev")
    calls = []

    async def fake_hermes(*args, timeout=120):
        calls.append(list(args))
        return "ok"

    monkeypatch.setattr(A, "run_hermes", fake_hermes)
    status = {"t_aaa111": "blocked"}
    monkeypatch.setattr(A, "task_status", lambda task_id: status.get(task_id))
    released = []

    async def fake_release(task_id, note=""):
        released.append(task_id)
        return "ok"

    monkeypatch.setattr(A, "release_triage", fake_release)
    return {"tasks": tasks, "calls": calls, "status": status, "released": released}


def test_prompt_drops_the_agent_rules():
    p = PR.prompt_for("Auditar SSRF", "Revisá las URLs.\n\n## Regla obligatoria: es una tarea de análisis\nno leas a mano")
    assert "Revisá las URLs." in p and "Regla obligatoria" not in p and "archivo:línea" in p


def test_needed_only_for_analysis_without_a_review(env):
    assert PR.needed("t_aaa111")
    assert not PR.needed("t_bbb222")            # programar: no
    assert not PR.needed("t_zzz999")            # no existe
    PR.enqueue("t_aaa111", "unblock")
    assert not PR.needed("t_aaa111")            # ya está en espera
    assert PR.active() == {"t_aaa111": "waiting"}


def _task(id_, status, waits=0):
    return {"id": id_, "status": status, "waits": waits}


def test_tick_waits_for_an_idle_team_and_for_parents(env, monkeypatch):
    started = []

    async def fake_run(task_id, notify):
        started.append(task_id)

    monkeypatch.setattr(PR, "_run", fake_run)
    PR.enqueue("t_aaa111", "unblock")

    async def go(tasks):
        await PR.tick(tasks)
        await asyncio.sleep(0)

    asyncio.run(go([_task("t_aaa111", "blocked"), _task("t_x", "running")]))
    assert started == []                                           # alguien trabaja: espera
    asyncio.run(go([_task("t_aaa111", "blocked", waits=1)]))
    assert started == []                                           # espera a otra tarea: el código puede cambiar
    asyncio.run(go([_task("t_aaa111", "blocked")]))
    assert started == ["t_aaa111"] and PR.state("t_aaa111")["state"] == "running"


def test_run_leaves_the_report_and_releases(env, monkeypatch):
    from hmi import opencode_bridge as OB
    seen = {}

    def fake_review(prompt, task_id, workdir, new):
        seen.update(prompt=prompt, task=task_id, new=new)
        return "REVISIÓN DE OPENCODE: terminó.\nINFORME:\n1. utils.py:12 — sin allowlist (alta)"

    monkeypatch.setattr(OB, "review", fake_review)
    notes = []

    async def notify(task_id, title, ok, release):
        notes.append((task_id, ok))

    PR.enqueue("t_aaa111", "unblock")
    asyncio.run(PR._run("t_aaa111", notify))
    assert seen["task"] == "t_aaa111" and seen["new"] is True
    comment = next(c for c in env["calls"] if c[:2] == ["kanban", "comment"])
    assert comment[-1].startswith(PR.COMMENT_HEAD) and "utils.py:12" in comment[-1]
    edit = next(c for c in env["calls"] if c[:2] == ["kanban", "edit"])
    assert PR.MARK in edit[-1]
    assert ["kanban", "unblock", "t_aaa111", "--reason", "Revisión previa lista: el informe está en los comentarios."] in env["calls"]
    assert PR.state("t_aaa111")["state"] == "done" and notes == [("t_aaa111", True)]
    assert not PR.needed("t_aaa111")


def test_run_releases_even_if_review_fails(env, monkeypatch):
    from hmi import opencode_bridge as OB

    def boom(*a, **k):
        raise OB.BridgeError("OpenCode no respondió")

    monkeypatch.setattr(OB, "review", boom)
    env["status"]["t_aaa111"] = "triage"
    PR.enqueue("t_aaa111", "triage")
    asyncio.run(PR._run("t_aaa111", None))
    assert PR.state("t_aaa111")["state"] == "error"
    assert env["released"] == ["t_aaa111"]                        # por definir → vuelve a la cola igual


def test_unblock_of_an_analysis_task_goes_through_prereview(env, monkeypatch):
    async def no_rules(task_id):
        return None

    monkeypatch.setattr(A, "try_ensure_rules", no_rules)
    msg = asyncio.run(A.task_action("t_aaa111", "unblock", "fijate el SSRF"))
    assert "OpenCode" in msg
    assert PR.state("t_aaa111")["state"] == "waiting"
    assert not any(c[:2] == ["kanban", "unblock"] for c in env["calls"])     # todavía no: después de la revisión


def _seq(cmds):
    """Llamadas de la más nueva a la más vieja, como las arma loop_info."""
    out = []
    for c in reversed(cmds):
        raw = json.dumps({"command": c}) if not c.startswith("read:") else json.dumps({"path": c[5:]})
        out.append(("read_file" if c.startswith("read:") else "terminal", raw[:600], raw))
    return out


def test_reread_detects_the_long_cycle():
    lap = [f"cd /p && sed -n '{i * 50},{i * 50 + 49}p' scraper.py" for i in range(8)] + ["read:/p/utils.py"]
    assert live.find_reread(_seq(lap)) is None                                  # una vuelta: normal
    assert live.find_reread(_seq(lap * 2))[1] == 2                              # dos: aviso
    found = live.find_reread(_seq(lap * 3))
    assert found and found[1] >= live.REREAD_STOP                               # tres: se detiene


def test_reread_ignores_varied_work_and_writes():
    varied = [f"cd /p && sed -n '{i},{i + 9}p' a.py" for i in range(40)]
    assert live.find_reread(_seq(varied)) is None
    writes = ["cd /p && cat > x.py <<EOF\nprint(1)\nEOF"] * 10
    assert live.find_reread(_seq(writes)) is None                               # escribir no es releer
