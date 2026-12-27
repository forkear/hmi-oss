"""Trabajador de la HMI (OpenCode directo): elegir tareas, armar el pedido, vueltas de verificación."""

import json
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
    assert not res["ok"] and len(n) == worker.SAME_WAY and "FALLÓ" in res["reason"]        # siempre lo mismo: no insiste hasta el final


def test_cut_answer_thinks_less_instead_of_repeating(monkeypatch, tmp_path):
    """El modelo gasta toda la respuesta pensando y no escribe nada: pedirle lo mismo da lo mismo."""
    from hmi import effort, opencode_bridge
    asked, levels = [], []

    def fake_run(work, model, message, **k):
        asked.append(message)
        levels.append(json.loads(k["extra_env"]["OPENCODE_CONFIG_CONTENT"]).get("provider", {}).get("p", {}).get("models", {}).get("m", {}).get("options"))
        if len(asked) < 3:
            return {"session": "s1", "text": [], "tools": [], "finish": "length", "errors": [], "timed_out": False, "code": 0}
        (Path(work) / "plano.svg").write_text("<svg/>")
        return {"session": "s1", "text": ["listo"], "finish": "stop", "errors": [], "timed_out": False, "code": 0}

    monkeypatch.setattr(effort, "known", lambda m: {"levels": {"off": {"think": 0}, "low": {"think": 1}, "high": {"think": 9}}, "default": "high"})
    monkeypatch.setattr(effort, "chosen", lambda a: "")
    monkeypatch.setattr(opencode_bridge, "run_opencode", fake_run)
    monkeypatch.setattr(worker, "verify", lambda *a: (True, []))
    monkeypatch.setattr(worker, "agent_card", lambda a: {"name": a, "description": "", "soul": "", "role": "dev"})
    monkeypatch.setattr(worker, "model_for", lambda *a: "p/m")
    monkeypatch.setattr(worker, "_watch_loops", lambda *a: None)
    job = worker.Job(task="t", agent="nova", node="")
    res = worker.run_task(job, {"id": "t", "title": "x", "workspace": str(tmp_path)})
    assert res["ok"] and levels == [None, {"think": 1}, {"think": 0}]          # normal → poco → sin pensar
    assert asked[1] == asked[2] == worker.CUT_SHORT and job.think == "off" and len(job.said) == 2


def test_less_thinking_never_offers_an_unknown_level(monkeypatch):
    from hmi import effort
    monkeypatch.setattr(effort, "chosen", lambda a: "")
    monkeypatch.setattr(effort, "known", lambda m: {"levels": {}, "default": ""})
    assert effort.less("nova", "p/m") == ""
    monkeypatch.setattr(effort, "known", lambda m: {"levels": {"off": {}}, "default": ""})
    assert effort.less("nova", "p/m") == "off" and effort.less("nova", "p/m", "off") == ""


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


def test_the_same_state_everywhere(monkeypatch):
    """Lista, detalle y mapa dicen lo mismo: antes una que esperaba lugar figuraba «trabada» en uno y «trabajando» en otro."""
    from hmi import nodes, pulse
    monkeypatch.setattr(nodes, "find", lambda url: None)
    worker.jobs.clear()
    a, b = worker.Job(task="t_a", agent="nova", node="casa"), worker.Job(task="t_b", agent="orion", node="casa", waiting=True)
    worker.jobs.update(t_a=a, t_b=b)
    now = worker.doing("t_b", "running")
    assert now["kind"] == "wait" and "Nova" in now["text"]
    assert pulse.classify(10_000, {"started": 1, "now": now}) == "espera"           # por más que lleve horas
    a.step = "check"
    assert pulse.classify(10_000, {"started": 1, "now": worker.doing("t_a", "running")}) == "ok"
    a.step = "work"
    assert pulse.classify(10_000, {"started": 1, "now": worker.doing("t_a", "running")}) == "trabado"
    assert worker.doing("t_a", "done") is None
    worker.jobs.clear()


def test_live_view_follows_the_branch(home, monkeypatch):
    import sqlite3
    import time

    from hmi import live
    db = home / "oc.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE session (id TEXT, directory TEXT, time_updated INTEGER)")
    monkeypatch.setattr(live, "opencode_db", lambda: db)
    worker.jobs.clear()
    assert live.work_folder("t_1", "/p/demo", 5) == "/p/demo"
    con.execute("INSERT INTO session VALUES ('s', '/p/.ramas/demo--t_1', ?)", (int(time.time() * 1000),))
    con.commit()
    assert live.work_folder("t_1", "/p/demo", 5) == "/p/.ramas/demo--t_1"


@pytest.mark.asyncio
async def test_a_failed_task_goes_back_to_the_queue_by_itself(home, monkeypatch):
    from hmi import team_actions
    did = []

    async def hermes(*args):
        did.append(args[1])
        return ""
    monkeypatch.setattr(team_actions, "run_hermes", hermes)
    job, task, bad = worker.Job(task="t_1", agent="nova", node=""), {"id": "t_1"}, {"ok": False, "reason": "fallan los tests", "report": []}
    for n in (1, 2):
        assert await worker._again(job, task, bad, True)
        assert worker._tries()["t_1"]["n"] == n and f"{n + 1} de 3" in worker.doing("t_1", "ready")["text"]
    assert did == ["reclaim", "comment"] * 2
    assert not await worker._again(job, task, bad, True)                               # a la tercera, que decida una persona
    await worker._finish(job, task, {**bad, "branched": True})
    assert did[-1] == "block" and worker._tries()["t_1"] == {"n": 0, "waits": 0, "why": "fallan los tests", "branch": True, "fresh": False, "think": ""}
    for _ in range(worker.MODEL_WAITS):                                                  # sin modelo no gasta intentos
        assert await worker._again(job, task, {**bad, "wait": True}, True)
    assert worker._tries()["t_1"]["n"] == 0 and not await worker._again(job, task, {**bad, "wait": True}, True)
    job.halted = True
    worker._set_try("t_1", None)
    assert not await worker._again(job, task, bad, True)                               # la detuvo una persona


def test_a_retry_goes_on_from_what_was_done(tmp_path, monkeypatch):
    import subprocess
    from hmi import projects
    monkeypatch.setattr(projects, "root", lambda: tmp_path)
    base = tmp_path / "demo"
    base.mkdir()
    git = lambda path, *a, check=True: subprocess.run(  # noqa: E731
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(path), *a], capture_output=True, text=True, check=check).stdout
    monkeypatch.setattr(worker, "_git", git)
    git(base, "init", "-q", "-b", "main")
    (base / "a.txt").write_text("uno\n")
    git(base, "add", "-A"), git(base, "commit", "-qm", "inicio")
    task = {"id": "t_1", "title": "Agregar b"}
    wt = worker.open_branch(base, "t_1")
    (wt / "b.txt").write_text("a medias\n")
    worker.close_branch(base, wt, task, "nova", False)
    assert not wt.exists() and not (base / "b.txt").exists()                           # no entra al proyecto…
    wt = worker.open_branch(base, "t_1", resume=True)
    assert (wt / "b.txt").read_text() == "a medias\n"                                  # …y no se pierde
    assert worker.close_branch(base, wt, task, "nova", True) == "" and (base / "b.txt").exists()
    (base / "c.txt").write_text("x")
    assert worker._left_in(base) == ["c.txt"]


def test_silent_run_is_cut_and_picked_up(monkeypatch, tmp_path):
    from hmi import live, sandbox
    monkeypatch.setattr(worker, "SILENT", 0)
    monkeypatch.setattr(live, "opencode_steps", lambda *a: ([], 0))
    killed = []
    monkeypatch.setattr(sandbox, "kill", killed.append)
    job = worker.Job(task="t", agent="nova", node="", container="c", step="work")
    ticks = iter([False, False, True])
    job.stop = type("S", (), {"wait": lambda self, s: next(ticks), "is_set": lambda self: False})()
    worker._watch_loops(job, str(tmp_path))
    assert job.silent and killed == ["c"]
    # con un comando en marcha no es silencio
    monkeypatch.setattr(live, "opencode_steps", lambda *a: ([{"id": "1", "kind": "call", "status": "running", "tool": "bash", "args": "pytest"}], 0))
    job.silent, ticks = False, iter([False, False, True])
    worker._watch_loops(job, str(tmp_path))
    assert not job.silent and killed == ["c"]


def _stage(monkeypatch, run):
    from hmi import opencode_bridge
    monkeypatch.setattr(opencode_bridge, "run_opencode", run)
    monkeypatch.setattr(worker, "agent_card", lambda a: {"name": a, "description": "", "soul": "", "role": "dev"})
    monkeypatch.setattr(worker, "model_for", lambda *a: "p/m")
    monkeypatch.setattr(worker, "_watch_loops", lambda *a: None)


def test_different_problems_get_every_round_and_the_same_one_another_way(monkeypatch, tmp_path):
    asked, checks = [], iter([["a.js: FALLÓ, 3 failed in 1.2s"], ["a.js: FALLÓ, 3 failed in 9.9s"], ["b.js: FALLÓ"], ["c.js: FALLÓ"]])

    def run(work, model, message, **k):
        asked.append(message)
        (Path(work) / "a.js").write_text(str(len(asked)))
        return {"session": "s1", "text": ["x"], "errors": [], "timed_out": False, "code": 0}
    _stage(monkeypatch, run)
    monkeypatch.setattr(worker, "verify", lambda *a: (False, next(checks)))
    res = worker.run_task(worker.Job(task="t", agent="nova", node=""), {"id": "t", "title": "x", "workspace": str(tmp_path)})
    assert len(asked) == worker.MAX_ROUNDS + 1 and not res["ok"] and "c.js" in res["sig"]
    assert [worker.OTHER_WAY in m for m in asked] == [False, False, True, False]         # los segundos no lo hacen distinto


def test_out_of_time_twice_stops_and_asks_for_smaller_steps(monkeypatch, tmp_path):
    asked = []

    def run(work, model, message, **k):
        asked.append(message)
        return {"session": "s1", "text": ["x"], "errors": [], "timed_out": True, "code": -9}
    _stage(monkeypatch, run)
    res = worker.run_task(worker.Job(task="t", agent="nova", node=""), {"id": "t", "title": "x", "workspace": str(tmp_path)})
    assert not res["ok"] and len(asked) == 2 and asked[1] == worker.OUT_OF_TIME and "25 min" in res["reason"]


def test_moving_means_writing_or_doing_new_things():
    now, old = 10_000, 10_000 - worker.MOVING - 1
    look = lambda at, *names: [(at, ("read", n)) for n in names]  # noqa: E731
    assert worker._moving([(now - 5, ("edit", "a.js"))], now) and worker._moving(look(now - 5, "a", "b", "c"), now)
    assert not worker._moving([], now) and not worker._moving([(old, ("edit", "a.js"))], now)
    assert not worker._moving(look(old, "a", "b", "c") + look(now - 5, "a", "b", "c"), now)          # da vueltas sobre lo mismo


@pytest.mark.asyncio
async def test_the_same_failure_twice_goes_to_a_person_and_a_big_request_at_once(home, monkeypatch):
    from hmi import team_actions

    async def hermes(*args):
        return ""
    monkeypatch.setattr(team_actions, "run_hermes", hermes)
    job, task = worker.Job(task="t_9", agent="nova", node=""), {"id": "t_9"}
    bad = {"ok": False, "reason": "fallan 3 tests", "report": [], "sig": "fallan # tests"}
    assert await worker._again(job, task, bad, True) and not await worker._again(job, task, bad, True)
    assert await worker._again(job, task, {**bad, "sig": "otra cosa"}, True)
    worker._set_try("t_9", None)
    assert not await worker._again(job, task, {**bad, "final": True}, True)
