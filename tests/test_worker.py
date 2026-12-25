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


def test_old_agents_are_adopted(home, monkeypatch):
    """Los de cuando cada agente era un perfil de Hermes pasan solos al arrancar, sin perder nada."""
    from hmi import team_actions as A
    monkeypatch.setattr(A, "settings", crew.settings)
    monkeypatch.setattr(A, "_lead_name", lambda: "Aurora")
    old = ("Sos **nova**, desarrollador. Recibís tareas por el kanban de Hermes.\n- El código, con `equipo programar`.\n\n"
           "<!-- hmi:opencode -->\n## Modelo para programar\nusá siempre `-m local/qwen` (…)\n<!-- /hmi:opencode -->\n")
    for name, soul in (("nova", old), ("lola", "Sos Lola y hablás en verso. Buscás fuentes.")):
        prof = home / "hermes" / "profiles" / name
        prof.mkdir()
        (prof / "config.yaml").write_text("model: {base_url: http://x/v1, default: m}\n")
        (prof / "profile.yaml").write_text("description: Programa cosas\n" if name == "nova" else "description: Investiga\n")
        (prof / "SOUL.md").write_text(soul)
        (prof / "state.db").write_text("x")
    assert A.adopt_old_agents() == ["lola", "nova"]
    assert crew.names() == {"nova", "lola"} and A.hermes_profiles() == set()
    assert (home / "hermes" / "profiles-archivados" / "nova" / "state.db").exists()      # lo de Hermes queda archivado
    text = (crew.dir_of("nova") / "SOUL.md").read_text()
    assert "equipo programar" not in text and "Programás vos" in text                    # las instrucciones de ahora…
    assert A.agent_opencode("nova") == "local/qwen" and A.stored_role("nova") == "dev"      # …con su modelo y su rol
    assert (crew.dir_of("nova") / "SOUL-anterior.md").read_text() == old
    assert "en verso" in (crew.dir_of("lola") / "SOUL.md").read_text()                     # las propias no se tocan
    assert A.stored_role("lola") == "research"
    assert A.adopt_old_agents() == []                                                     # una sola vez


def test_pick_respects_agent_and_server_slots(monkeypatch):
    from hmi import nodes
    worker.jobs.clear()
    monkeypatch.setattr(worker, "node_slots", lambda: {"http://a/v1": 1, "http://b/v1": 2})
    monkeypatch.setattr(worker, "running_by_node", lambda: {})
    where = {"nova": "http://a/v1", "dev": "http://a/v1", "iris": "http://b/v1"}
    monkeypatch.setattr(nodes, "place", lambda a, body="": {"url": where[a], "id": "x/m", "chosen": "x/m", "why": ""})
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
    assert r["role"] == "dev" and crew.is_crew("orion")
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
