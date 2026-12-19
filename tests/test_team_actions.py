"""Acciones del panel Equipo: qué comandos de Hermes se ejecutan, en qué orden y con qué resguardos."""

import asyncio
import json
from pathlib import Path

import pytest

from hmi import team_actions as A
from hmi.team_actions import TeamError


@pytest.fixture
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    hermes = home / ".hermes"
    (hermes / "profiles").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(A, "profile_dir", lambda name: hermes / "profiles" / name)
    monkeypatch.setattr(A, "existing_profiles", lambda: {p.name for p in (hermes / "profiles").iterdir()})
    monkeypatch.setattr(A, "trash_dir", lambda: tmp_path / "trash")
    calls = []

    async def fake(*args, timeout=120):
        calls.append(list(args))
        if args[:2] == ("profile", "create"):        # como --clone: trae la memoria de Aurora
            p = hermes / "profiles" / args[2]
            (p / "memories").mkdir(parents=True)
            (p / "memories" / "MEMORY.md").write_text("Wallet EVM de Aurora: 0xABCD...")
            (p / "lancedb").mkdir()
            (p / "profile.yaml").write_text("description: x\n")
        if args[:2] == ("profile", "export"):
            Path(args[args.index("-o") + 1]).write_bytes(b"tar")
        if args[:2] == ("profile", "delete"):
            import shutil
            shutil.rmtree(hermes / "profiles" / args[-1])
        if args[:2] == ("kanban", "create"):
            return 'Creada\n{"id": "t_abc123", "status": "ready"}'
        return "ok"

    monkeypatch.setattr(A, "run_hermes", fake)
    return {"home": home, "hermes": hermes, "calls": calls, "trash": tmp_path / "trash"}


def run(c):
    return asyncio.run(c)


@pytest.mark.parametrize("bad", ["", "a", "1dev", "dev dos", "default", "principal", "x" * 30, "dev;rm"])
def test_names_are_validated(bad):
    with pytest.raises(TeamError):
        A.check_name(bad)


def test_names_are_normalized():
    assert A.check_name(" Dev2 ") == "dev2"


def test_create_agent_replaces_cloned_memory(env):
    r = run(A.create_agent("investigador", "research", engine="hermes"))
    p = env["hermes"] / "profiles" / "investigador"
    assert r["name"] == "investigador"
    assert ["profile", "create", "investigador", "--clone", "--no-alias"] in env["calls"]
    assert env["calls"][-2][:3] == ["profile", "describe", "investigador"]
    assert env["calls"][-1] == ["-p", "investigador", "config", "set", "terminal.timeout", "1500"]
    assert "0xABCD" not in (p / "memories" / "MEMORY.md").read_text()          # sin la memoria de Aurora
    assert not (p / "lancedb").exists()
    soul = (p / "SOUL.md").read_text()
    assert "investigador" in soul and "{name}" not in soul and "MEDIA:" in soul
    assert (env["home"] / "equipo" / "investigador").is_dir()
    with pytest.raises(TeamError, match="ya existe"):
        run(A.create_agent("investigador", "research", engine="hermes"))


def test_delete_exports_before_deleting(env):
    run(A.create_agent("dev2", "dev", engine="hermes"))
    work = env["home"] / "equipo" / "dev2"
    (work / "algo.txt").write_text("x")
    env["calls"].clear()
    with pytest.raises(TeamError, match="trabajando"):
        run(A.delete_agent("dev2", True, running=True))
    assert env["calls"] == []                                                   # no tocó nada
    r = run(A.delete_agent("dev2", True, running=False))
    kinds = [c[:2] for c in env["calls"]]
    assert kinds == [["profile", "export"], ["profile", "delete"]]              # primero la copia
    assert not (env["hermes"] / "profiles" / "dev2").exists() and not work.exists()
    listing = A.trash_listing()
    assert listing[0]["name"] == "dev2" and listing[0]["workspace"]
    assert (env["trash"] / listing[0]["workspace"] / "algo.txt").exists()       # la carpeta no se borró
    env["calls"].clear()
    run(A.restore_agent(r["trash"]))
    assert env["calls"][0][:2] == ["profile", "import"] and (work / "algo.txt").exists()
    assert A.trash_listing() == []
    assert list(env["trash"].glob("*.tar.gz")) == []                           # restaurado: sin copia vieja


def test_delete_permanent_leaves_nothing(env):
    run(A.create_agent("dev3", "dev", engine="hermes"))
    work = env["home"] / "equipo" / "dev3"
    (work / "algo.txt").write_text("x")
    env["calls"].clear()
    run(A.delete_agent("dev3", True, running=False, permanent=True))
    assert [c[:2] for c in env["calls"]] == [["profile", "delete"]]             # sin exportar copia
    assert not (env["hermes"] / "profiles" / "dev3").exists() and not work.exists()
    assert A.trash_listing() == []
    assert not env["trash"].exists() or [f.name for f in env["trash"].iterdir()] == ["index.json"]


def test_purge_trash_removes_copy_and_folder(env):
    run(A.create_agent("dev4", "dev", engine="hermes"))
    r = run(A.delete_agent("dev4", True, running=False))
    assert len(list(env["trash"].iterdir())) == 3                              # index + copia + carpeta
    A.purge_trash(r["trash"])
    assert A.trash_listing() == []
    assert [f.name for f in env["trash"].iterdir()] == ["index.json"]
    with pytest.raises(TeamError, match="papelera"):
        A.purge_trash(r["trash"])


def test_delete_refuses_unknown_or_main(env):
    with pytest.raises(TeamError):
        run(A.delete_agent("default", False, running=False))
    with pytest.raises(TeamError, match="no existe"):
        run(A.delete_agent("fantasma", False, running=False))


def test_assign_task(env, monkeypatch):
    run(A.create_agent("dev2", "dev", engine="hermes"))
    env["calls"].clear()

    async def models(refresh=False):
        return ["local/Qwen", "opencode/glm-free"]

    monkeypatch.setattr("hmi.team.opencode_models", models)
    r = run(A.assign_task("dev2", "Ordenar fotos por fecha", "Hacé un script", "opencode/glm-free"))
    args = env["calls"][0]
    assert r["id"] == "t_abc123" and args[:3] == ["kanban", "create", "Ordenar fotos por fecha"]
    assert args[args.index("--assignee") + 1] == "dev2"
    ws = args[args.index("--workspace") + 1]
    assert ws.startswith("dir:") and "/equipo/dev2/ordenar-fotos-por-fecha-" in ws and Path(ws[4:]).is_dir()
    body = args[args.index("--body") + 1]
    assert "Modelo de OpenCode elegido para esta tarea: opencode/glm-free" in body and "programar" in body
    assert args[args.index("--max-retries") + 1] == "2"
    with pytest.raises(TeamError, match="modelo"):
        run(A.assign_task("dev2", "Otra", "algo", "inventado/x"))
    with pytest.raises(TeamError):
        run(A.assign_task("nadie", "Otra", "algo"))
    with pytest.raises(TeamError):
        run(A.assign_task("dev2", "Otra", "algo", parent="t_x; rm"))


def test_task_actions(env):
    run(A.task_action("t_abc123", "approve"))
    run(A.task_action("t_abc123", "changes", "falta el README"))
    run(A.task_action("t_abc123", "comment", "bien"))
    run(A.task_action("t_abc123", "unblock"))
    run(A.task_action("t_abc123", "archive"))
    assert [c[:2] for c in env["calls"]] == [["kanban", "complete"], ["kanban", "request-changes"],
                                             ["kanban", "comment"], ["kanban", "unblock"], ["kanban", "archive"]]
    with pytest.raises(TeamError):
        run(A.task_action("t_abc123", "changes", ""))
    with pytest.raises(TeamError):
        run(A.task_action("../etc", "approve"))
    with pytest.raises(TeamError):
        run(A.task_action("t_abc123", "borrar-todo"))


def test_slug():
    assert A.slug("Ordenar fotos — por fecha (año)") == "ordenar-fotos-por-fecha-ano"
    assert A.slug("!!!") == "tarea"
    assert json.dumps(A.ROLES["dev"]["label"])


def test_stop_kills_only_kanban_workers(tmp_path):
    import subprocess
    import sys
    import time as _t
    # un "agente" falso con un hijo (como OpenCode)
    code = "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); time.sleep(60)"
    worker = subprocess.Popen([sys.executable, "-c", code, "kanban_worker_client"])
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    _t.sleep(0.8)
    kids = subprocess.run(["ps", "-o", "pid=", "--ppid", str(worker.pid)], capture_output=True, text=True).stdout.split()
    assert kids
    try:
        assert A._kill_worker(other.pid) is False and other.poll() is None      # no es un agente: no se toca
        assert A._kill_worker(worker.pid) is True
        worker.wait(5)
        _t.sleep(0.3)
        assert all(not Path(f"/proc/{k}").exists() or "zombie" in Path(f"/proc/{k}/status").read_text().lower() for k in kids)
        assert A._kill_worker(None) is False
    finally:
        other.kill()
        worker.kill()


def test_stop_task_blocks_first(env, monkeypatch):
    monkeypatch.setattr(A, "_worker_pid", lambda task_id: None)
    msg = run(A.stop_task("t_abc123", "pará"))
    assert env["calls"][-1] == ["kanban", "block", "t_abc123", "pará", "--kind", "needs_input"]
    assert msg.startswith("Tarea detenida")
    assert run(A.task_action("t_abc123", "stop", "")).startswith("Tarea detenida")


def test_unblock_releases_triage(env, monkeypatch):
    """Una tarea que Hermes apartó a "sin clasificar" (dos bloqueos por lo mismo) vuelve a la cola con
    "Desbloquear": `kanban unblock` no la mueve, así que se usa la función de Hermes que la pasa a todo."""
    import sys
    monkeypatch.setattr(A, "task_status", lambda task_id: "triage")
    runtime = json.dumps([sys.executable, "-I", "-c", "import os, sys, runpy; runpy.run_module('x')"])

    async def fake(*args, timeout=120):
        env["calls"].append(list(args))
        return runtime if args[0] == "--print-runtime-command" else "ok"

    monkeypatch.setattr(A, "run_hermes", fake)
    monkeypatch.setattr(A, "_RELEASE", "print('ok' if sys.argv[1] == 't_abc123' else 'no')")
    msg = run(A.task_action("t_abc123", "unblock", "probá con equipo revisar"))
    assert msg.startswith("Vuelve a la cola")
    assert ["kanban", "comment", "--author", "usuario", "t_abc123", "probá con equipo revisar"] in env["calls"]
    assert not any(c[:2] == ["kanban", "unblock"] for c in env["calls"])

    monkeypatch.setattr(A, "_RELEASE", "print('no')")
    with pytest.raises(A.TeamError):
        run(A.task_action("t_abc123", "unblock"))


def test_analysis_tasks_get_review_rule_first(env, monkeypatch):
    monkeypatch.setattr(A, "agent_role", lambda name: {"sec": "security"}.get(name, ""))
    assert A.is_analysis("dev", "Revisar código nuevo")
    assert A.is_analysis("dev", "Auditar SSRF del scraper")
    assert A.is_analysis("sec", "Seguridad del login")
    assert not A.is_analysis("sec", "Aplicar correcciones críticas de la auditoría")
    assert not A.is_analysis("dev", "Agregar modo oscuro")
    rules = A.task_rules("sec", "Auditar SSRF", Path("/w"))
    assert rules.index(A.ANALYSIS_MARK) < rules.index("equipo programar")
    assert A.ANALYSIS_MARK not in A.task_rules("dev", "Agregar modo oscuro", Path("/w"))


def test_ensure_rules_backfills_old_tasks(env, monkeypatch):
    monkeypatch.setattr(A, "agent_role", lambda name: "")
    task = {"title": "Auditar SSRF", "body": "Pedido viejo sin reglas", "assignee": "darkbit",
            "workspace_kind": "dir", "workspace_path": "/w/p"}
    monkeypatch.setattr(A, "_raw_task", lambda task_id: task)
    assert run(A.ensure_rules("t_abc123"))
    edit = next(c for c in env["calls"] if c[:2] == ["kanban", "edit"])
    body = edit[edit.index("--body") + 1]
    assert body.startswith("Pedido viejo sin reglas") and A.ANALYSIS_MARK in body and "equipo programar" in body
    task["body"] = body                                     # ya las tiene: no la vuelve a tocar
    assert not run(A.ensure_rules("t_abc123"))


def test_hermes_is_always_the_hmi_one(monkeypatch):
    """La CLI de Hermes siempre recibe el HERMES_HOME de la HMI (nunca el ~/.hermes de la máquina, que puede ser el
    agente personal de alguien), y el valor por defecto tampoco es ese."""
    import asyncio as aio
    from pathlib import Path as P
    from hmi import config
    assert config.HERMES_HOME != P.home() / ".hermes"
    seen = {}

    class Proc:
        returncode = 0

        async def communicate(self):
            return b"ok", b""

    async def fake_exec(*args, env=None, **kw):
        seen["env"] = env
        return Proc()

    monkeypatch.setattr(A, "hermes_bin", lambda: "/bin/true")
    monkeypatch.setattr(aio, "create_subprocess_exec", fake_exec)
    assert asyncio.run(A.run_hermes("kanban", "list")) == "ok"
    assert seen["env"]["HERMES_HOME"] == str(A.settings.hermes_home)
