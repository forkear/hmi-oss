"""Trabajador de la HMI (OpenCode directo): elegir tareas, armar el pedido, vueltas de verificación."""

import dataclasses
from pathlib import Path

import pytest

from hmi import crew, worker


@pytest.fixture
def home(tmp_path, monkeypatch):
    s = dataclasses.replace(crew.settings, data_dir=tmp_path / "data", hermes_home=tmp_path / "hermes")
    for mod in (crew, worker):
        monkeypatch.setattr(mod, "settings", s)
    (tmp_path / "hermes" / "profiles").mkdir(parents=True)
    return tmp_path


def test_move_between_engines(home):
    prof = home / "hermes" / "profiles" / "nova"
    prof.mkdir()
    (prof / "config.yaml").write_text("model: {base_url: http://x/v1, default: m}\n")
    (prof / "SOUL.md").write_text("Sos Nova.")
    (prof / "state.db").write_text("x")
    crew.to_opencode("nova")
    assert crew.is_crew("nova") and not prof.exists()
    assert (crew.dir_of("nova") / "SOUL.md").read_text() == "Sos Nova."
    assert not (crew.dir_of("nova") / "state.db").exists()           # lo de Hermes queda archivado
    crew.to_hermes("nova")
    assert prof.is_dir() and (prof / "state.db").exists() and not crew.is_crew("nova")


def test_pick_respects_agent_and_server_slots(monkeypatch):
    from hmi import nodes
    worker.jobs.clear()
    monkeypatch.setattr(worker, "node_slots", lambda: {"http://a/v1": 1, "http://b/v1": 2})
    monkeypatch.setattr(worker, "running_by_node", lambda: {})
    where = {"nova": "http://a/v1", "dev": "http://a/v1", "iris": "http://b/v1"}
    monkeypatch.setattr(nodes, "agent_node", lambda a: {"url": where[a], "model": "m"})
    ready = [{"id": "t1", "assignee": "nova", "title": "a"}, {"id": "t2", "assignee": "nova", "title": "b"},
             {"id": "t3", "assignee": "dev", "title": "c"}, {"id": "t4", "assignee": "iris", "title": "d"}]
    got = [t["id"] for t in worker.pick(ready)]
    assert got == ["t1", "t4"]          # nova una sola a la vez; el servidor A tiene un solo lugar; B atiende a iris


def test_prompt_has_persona_parents_comments_and_rules():
    card = {"name": "nova", "description": "Programadora.", "soul": "Prolija.", "role": "dev"}
    task = {"id": "t_1", "title": "Juego", "body": "Hacé el juego.",
            "parents": [{"title": "Diseño", "status": "done", "summary": "Paleta oscura"}],
            "comments": [{"author": "usuario", "body": "Más grande el botón"}]}
    p = worker.build_prompt(task, card)
    assert "Sos Nova" in p and "Paleta oscura" in p and "Más grande el botón" in p and "NOTAS.md" in p
    assert "INFORME" in worker.build_prompt(task, {**card, "role": "security"})


def test_rounds_until_verification_passes(monkeypatch, tmp_path):
    from hmi import opencode_bridge
    calls = []

    def fake_run(work, model, message, session="", **k):
        calls.append(message)
        (Path(work) / "index.html").write_text(f"<p>{len(calls)}</p>")
        return {"session": "s1", "text": [f"hecho {len(calls)}"], "errors": [], "timed_out": False, "code": 0}

    results = iter([(False, ["sintaxis de app.js: FALLÓ\nboom"]), (True, ["sintaxis ok"])])
    monkeypatch.setattr(opencode_bridge, "run_opencode", fake_run)
    monkeypatch.setattr(worker, "verify", lambda *a: next(results))
    monkeypatch.setattr(worker, "agent_card", lambda a: {"name": a, "description": "", "soul": "", "role": "dev"})
    monkeypatch.setattr(worker, "model_for", lambda *a: "p/m")
    monkeypatch.setattr(worker, "_watch_loops", lambda *a: None)
    job = worker.Job(task="t_1", agent="nova", node="http://a/v1")
    res = worker.run_task(job, {"id": "t_1", "title": "x", "body": "y", "workspace": str(tmp_path)})
    assert res["ok"] and len(calls) == 2 and "boom" in calls[1] and res["summary"] == "hecho 2"


def test_gives_up_after_max_rounds(monkeypatch, tmp_path):
    from hmi import opencode_bridge
    n = []

    def fake_run(work, *a, **k):
        n.append(1)
        (Path(work) / "a.js").write_text(str(len(n)))
        return {"session": "s1", "text": ["x"], "errors": [], "timed_out": False, "code": 0}

    monkeypatch.setattr(opencode_bridge, "run_opencode", fake_run)
    monkeypatch.setattr(worker, "verify", lambda *a: (False, ["a.js: FALLÓ"]))
    monkeypatch.setattr(worker, "agent_card", lambda a: {"name": a, "description": "", "soul": "", "role": "dev"})
    monkeypatch.setattr(worker, "model_for", lambda *a: "p/m")
    monkeypatch.setattr(worker, "_watch_loops", lambda *a: None)
    res = worker.run_task(worker.Job(task="t", agent="nova", node=""), {"id": "t", "title": "x", "workspace": str(tmp_path)})
    assert not res["ok"] and len(n) == worker.MAX_ROUNDS + 1 and "FALLÓ" in res["reason"]


def test_create_direct_agent(home, monkeypatch):
    import asyncio
    from hmi import team_actions as A
    (home / "hermes" / "config.yaml").write_text("model: {provider: custom, base_url: http://gpu/v1, default: qwen, api_key: k}\n")
    monkeypatch.setattr(A, "settings", crew.settings)
    monkeypatch.setattr(A, "team_root", lambda: home / "equipo")
    monkeypatch.setattr(A, "store_role", lambda *a: None)
    r = asyncio.run(A.create_agent("orion", "dev"))
    assert r["engine"] == "opencode" and crew.is_crew("orion")
    soul = (crew.dir_of("orion") / "SOUL.md").read_text()
    assert "Orion" in soul and "equipo programar" not in soul
    assert "base_url: http://gpu/v1" in (crew.dir_of("orion") / "config.yaml").read_text()


def test_branch_merges_into_project(tmp_path, monkeypatch):
    import subprocess
    from hmi import projects
    monkeypatch.setattr(projects, "root", lambda: tmp_path)
    base = tmp_path / "demo"
    base.mkdir()
    g = lambda *a, cwd=base: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=cwd, check=True, capture_output=True)  # noqa: E731
    g("init", "-q", "-b", "main")
    (base / "a.txt").write_text("uno\n")
    g("add", "-A"); g("commit", "-qm", "inicio")
    monkeypatch.setattr(worker, "_git", lambda path, *args, check=True: subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(path), *args], capture_output=True, text=True,
        check=check).stdout)
    wt = worker.open_branch(base, "t_1")
    (wt / "b.txt").write_text("dos\n")
    assert worker.close_branch(base, wt, {"id": "t_1", "title": "Agregar b"}, "nova", True) == ""
    assert (base / "b.txt").read_text() == "dos\n" and not wt.exists()


def test_orphans_reclaims_only_runs_from_before_the_restart(monkeypatch, tmp_path):
    import asyncio
    import sqlite3
    from hmi import team_actions
    db = tmp_path / "kanban.db"
    con = sqlite3.connect(db)
    con.executescript("CREATE TABLE tasks (id TEXT, assignee TEXT, status TEXT);"
                      "CREATE TABLE task_runs (id INTEGER PRIMARY KEY, task_id TEXT, started_at REAL);"
                      "INSERT INTO tasks VALUES ('old','nova','running'),('new','nova','running'),('mine','orion','running');"
                      "INSERT INTO task_runs (task_id, started_at) VALUES ('old',100),('new',100),('new',300),('mine',100);")
    con.commit()
    con.close()
    monkeypatch.setattr(worker, "_kanban", lambda: (lambda c: (setattr(c, "row_factory", sqlite3.Row), c)[1])(sqlite3.connect(db)))
    monkeypatch.setattr(worker, "hermes_started", lambda: 200.0)
    monkeypatch.setattr(crew, "names", lambda: {"orion"})
    done = []

    async def fake(*args, **k):
        done.append(args)
        return ""

    monkeypatch.setattr(team_actions, "run_hermes", fake)
    asyncio.run(worker.orphans())
    assert done == [("kanban", "reclaim", "old")]


def test_engine_all(monkeypatch):
    import asyncio
    from hmi import team_actions as A
    monkeypatch.setattr(A, "hermes_profiles", lambda: {"nova", "iris"})
    calls = []

    async def fake(name, engine):
        if name == "iris":
            raise A.TeamError("iris está trabajando")
        calls.append((name, engine))
        return "ok"

    monkeypatch.setattr(A, "set_engine", fake)
    out = asyncio.run(A.set_engine_all("opencode"))
    assert calls == [("nova", "opencode")] and "nova" in out and "iris" in out


@pytest.mark.asyncio
async def test_al_reiniciar_se_corta_el_contenedor_de_antes_y_vuelve_a_la_cola(home, monkeypatch):
    """Seguía vivo con el mismo nombre: el reintento chocaba con él y la tarea quedaba bloqueada."""
    import sqlite3

    from hmi import sandbox, team_actions
    worker.jobs.clear()
    con = sqlite3.connect(home / "hermes" / "kanban.db")
    con.execute("CREATE TABLE tasks (id TEXT, assignee TEXT, status TEXT)")
    con.executemany("INSERT INTO tasks VALUES (?, ?, ?)", [("t_0d23b912", "nova", "running"), ("t_11112222", "nova", "done"),
                                                          ("t_33334444", "otro", "running")])
    con.commit()
    con.close()
    did = []
    monkeypatch.setattr(crew, "names", lambda: {"nova"})
    monkeypatch.setattr(sandbox, "kill", lambda name: did.append(name))

    async def hermes(*args):
        did.append(args)
        return ""
    monkeypatch.setattr(team_actions, "run_hermes", hermes)
    await worker.recover()
    assert did == [worker.container_name("nova", "t_0d23b912"), ("kanban", "reclaim", "t_0d23b912")]
