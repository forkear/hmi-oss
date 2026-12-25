"""Planes del agente principal: con qué cuenta, dependencias y trabajo en paralelo sin pisarse."""
import subprocess

import pytest

from hmi import planning as P
from hmi import worker
from hmi.team_actions import TeamError


def task(key, agent="nova", after=(), **kw):
    return {"clave": key, "agente": agent, "titulo": f"Hacer {key}", "pedido": f"pedido {key}", "despues_de": list(after), **kw}


PLAN = [task("cierre", after=["a", "b"]), task("base"), task("a", after=["base"], toca="api/"), task("b", "iris", ["base"], toca="web/")]


def test_waves_and_who_works_alongside():
    tasks = P._clean(PLAN)
    assert P.order(tasks) == [["base"], ["a", "b"], ["cierre"]]
    by = {t["key"]: t for t in tasks}
    assert [t["key"] for t in P.alongside("a", by)] == ["b"] and P.alongside("cierre", by) == []
    text = P.body_of(by["a"], by)
    assert "iris: Hacer b (toca: web/)" in text and "Hacer cierre" in text and "Tu parte: api/" in text


@pytest.mark.parametrize("bad, why", [
    ([task("a", after=["b"]), task("b", after=["a"])], "círculo"),
    ([task("a", after=["z"])], "no es otra tarea"),
    ([task("a"), task("a")], "repetidas"),
    ([{"clave": "a", "agente": "nova"}], "falta"),
    ([], "al menos una"),
    ("texto", "al menos una"),
])
def test_bad_plans_are_refused(bad, why):
    with pytest.raises(TeamError, match=why):
        P.order(P._clean(bad))


@pytest.fixture
def quiet(tmp_path, monkeypatch):
    """Sin equipo ni servidores de verdad: solo el plan."""
    monkeypatch.setattr(P, "_file", lambda: tmp_path / "plans.json")
    monkeypatch.setattr(P, "check", lambda *a: [])
    monkeypatch.setattr(P, "joining", lambda *a: [])
    monkeypatch.setattr(P, "agents", lambda: [{"name": n, "model": f"nube/{n}", "reads": n == "lee", "problem": "", "outside": n == "leo"}
                                              for n in ("iris", "leo", "lee", "nova")])
    monkeypatch.setattr(P, "notes", lambda *a: ([], []))


def pid_of(text):
    return text.split()[1]


@pytest.mark.asyncio
async def test_a_plan_starts_as_shown_once_and_resumes(quiet, monkeypatch):
    from hmi import team_actions as A
    made, fail = [], [True]

    async def assign(agent, title, body, model, parents, created_by, project):
        if title == "Hacer cierre" and fail[0]:
            raise TeamError("se cayó")
        made.append((title, parents, body))
        return {"id": f"t_{title[6:]}00"}
    monkeypatch.setattr(A, "assign_task", assign)
    said = await P.propose("demo", PLAN, "ruta /api/x")
    assert not made and "NO arrancó" in said and "agregó la HMI" not in said
    with pytest.raises(TeamError, match="3 de 4"):
        await P.start(pid_of(said))
    fail[0] = False
    await P.start(pid_of(said))                                    # sigue donde se cortó, sin repetir
    assert [m[0] for m in made] == ["Hacer base", "Hacer a", "Hacer b", "Hacer cierre"]
    assert made[-1][1] == ["t_a00", "t_b00"] and all("ruta /api/x" in m[2] for m in made)
    with pytest.raises(TeamError, match="no hay un plan"):
        await P.start(pid_of(said))


@pytest.mark.asyncio
async def test_parallel_parts_must_fit_together(quiet):
    ab = [task("a", toca="api/, x.py"), task("b", "leo", toca="web/, x.py/")]
    said = await P.propose("demo", ab)
    assert "acordado" in said and "tocan lo mismo (x.py)" in said and "p_" not in said        # todo junto, de una vez
    ab = [task("a", toca="api/, NOTAS.md"), task("b", "leo", toca="web/, NOTAS.md")]
    said = await P.propose("demo", ab, "ruta /x")
    plan = P._drafts()[pid_of(said)]
    assert plan["tasks"][-1]["after"] == ["a", "b"] and plan["tasks"][-1]["agent"] == "nova"       # escribe, participó y es de la red
    said = await P.propose("demo", ab, separate=True)
    assert len(P._drafts()[pid_of(said)]["tasks"]) == 2
    done = await P.propose("demo", [*ab, task("fin", after=["a", "b"])], "ruta /x")
    assert "agregó la HMI" not in done and "p_" in done
    said = await P.propose("demo", [task("a"), task("b")])
    assert len(P._drafts()[pid_of(said)]["tasks"]) == 2                    # todo de un agente: nada que acordar ni unir
    assert "p_" in await P.propose("demo", [task("a"), task("b", after=["a"])], "nada")          # en cadena no hace falta


@pytest.mark.asyncio
async def test_code_goes_to_the_internet_only_if_the_person_set_it(quiet, monkeypatch):
    from hmi import team
    monkeypatch.setattr(team, "provider_urls", lambda: {"local": "http://a/v1", "nube": "https://8.8.8.8/v1"})

    async def pick(m):
        return m
    assert "internet" in await P.propose("demo", [task("a", modelo="nube/grande")], pick_model=pick)
    assert "p_" in await P.propose("demo", [task("a", "leo", modelo="nube/leo")], pick_model=pick)      # el que ya usa


@pytest.mark.asyncio
async def test_approving_the_plan_brings_its_agents_to_the_project(quiet, monkeypatch):
    from hmi import members
    from hmi import team_actions as A
    crew = {"nova"}
    monkeypatch.setattr(P, "joining", lambda project, tasks: sorted({t["agent"] for t in tasks} - crew))
    monkeypatch.setattr(members, "change", lambda slug, add: crew.update(add))

    async def assign(agent, *a, **k):
        assert agent in crew
        return {"id": "t_0000"}
    monkeypatch.setattr(A, "assign_task", assign)
    said = await P.propose("demo", [task("a", "iris")])
    assert "iris todavía no trabaja" in said and crew == {"nova"}            # proponer no cambia nada
    await P.start(pid_of(said))
    assert crew == {"nova", "iris"}


def test_notes_say_who_queues_and_what_leaves_the_network(monkeypatch):
    from hmi import nodes
    base = {"problem": "", "reads": False}
    monkeypatch.setattr(P, "agents", lambda: [{**base, "name": n, "url": u, "outside": not u} for n, u in
                                              (("nova", "http://a/v1"), ("iris", "http://a/v1"), ("leo", ""))])
    monkeypatch.setattr(nodes, "find", lambda u: None)
    monkeypatch.setattr(worker, "node_slots", lambda: {"http://a/v1": 1})
    tasks = P._clean([task("a"), task("b", "iris")])
    fix, tell = P.notes(tasks, P.order(tasks))
    assert "fila" in fix[0] and "leo" in fix[0] and not tell
    tasks = P._clean([task("a"), task("b", "leo")])
    fix, tell = P.notes(tasks, P.order(tasks))
    assert not fix and "leo" in tell[0]


def test_resources_counts_what_really_fits(monkeypatch):
    from hmi import nodes
    base = {"role": "dev", "does": "Programa", "model": "x/m", "problem": "", "reads": False, "outside": False, "record": "", "now": 0, "queued": 0}
    monkeypatch.setattr(P, "agents", lambda: [
        {**base, "name": "a", "url": "http://a/v1", "server": "Gpu"}, {**base, "name": "b", "url": "http://a/v1", "server": "Gpu"},
        {**base, "name": "c", "url": "", "server": "internet", "outside": True}])
    monkeypatch.setattr(nodes, "listing", lambda: [nodes.Node(id="a", url="http://a/v1", name="Gpu", ok=True, models=["/m/Qwen-9B.gguf"])])
    monkeypatch.setattr(nodes, "find", lambda u: None)
    monkeypatch.setattr(worker, "node_slots", lambda: {"http://a/v1": 1})
    monkeypatch.setattr(worker, "running_by_node", lambda: {})
    text = P.resources()
    assert "modelos para trabajar: Qwen-9B" in text
    assert "hasta 2 a la vez" in text and "los demás esperan turno" in text and "sale de la red" in text


# ---------------------------------------------------------------- dos ramas del mismo proyecto

@pytest.fixture
def repo(tmp_path, monkeypatch):
    from hmi import projects
    monkeypatch.setattr(projects, "root", lambda: tmp_path)
    base = tmp_path / "demo"
    base.mkdir()
    for f, t in (("NOTAS.md", "# Notas\n"), ("app.txt", "uno\n")):
        (base / f).write_text(t)
    for a in (("init", "-q", "-b", "main"), ("add", "-A"), ("commit", "-qm", "inicio")):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=base, check=True, capture_output=True)
    return base


def both(repo, change):
    a, b = worker.open_branch(repo, "t_aaaa"), worker.open_branch(repo, "t_bbbb")
    for wt, who in ((a, "a"), (b, "b")):
        change(wt, who)
    assert worker.close_branch(repo, a, {"id": "t_aaaa", "title": "A"}, "nova", True) == ""
    return b


def test_parallel_notes_never_clash(repo):
    b = both(repo, lambda wt, who: (wt / "NOTAS.md").write_text(f"# Notas\n- hizo {who}\n"))
    assert worker.bring_changes(repo, b, {"id": "t_bbbb", "title": "B"}, "iris") == []
    assert worker.close_branch(repo, b, {"id": "t_bbbb", "title": "B"}, "iris", True) == ""
    text = (repo / "NOTAS.md").read_text()
    assert "hizo a" in text and "hizo b" in text


@pytest.mark.parametrize("solved", [True, False])
def test_a_clash_goes_back_to_its_agent(repo, monkeypatch, solved):
    b = both(repo, lambda wt, who: (wt / "app.txt").write_text(who + "\n"))
    asked = []

    def run(job, t):
        asked.append(t["body"])
        assert "<<<<<<<" in (b / "app.txt").read_text()
        if solved:
            (b / "app.txt").write_text("a\nb\n")
        return {"ok": True, "summary": "junté", "report": [], "reason": ""}
    monkeypatch.setattr(worker, "run_task", run)
    t = {"id": "t_bbbb", "title": "B", "body": "lo original"}
    res = worker._join(worker.Job("t_bbbb", "iris", ""), t, repo, b, {"ok": True, "summary": "hecho", "report": [], "reason": ""})
    assert "app.txt" in asked[0] and "lo original" in asked[0] and res["ok"] is solved
    worker.close_branch(repo, b, t, "iris", res["ok"])
    assert (repo / "app.txt").read_text() == ("a\nb\n" if solved else "a\n")          # nunca entran marcas al proyecto


def test_main_agent_learns_to_plan_without_losing_changes(tmp_path):
    from hmi import stack_init as S
    f = tmp_path / "hermes" / "SOUL.md"
    f.parent.mkdir()
    f.write_text(S.SOUL.format(name="Sofía", equipo="equipo").replace(S.SOUL_PLAN, "") + "- Algo mío.\n")
    assert S.soul(tmp_path, "Sofía") and not S.soul(tmp_path, "Sofía")
    text = f.read_text()
    assert text.count("plan_proponer") == 1 and "Algo mío" in text and "Sos Sofía" in text


@pytest.mark.parametrize("url, out", [("http://192.168.1.5:1/v1", False), ("http://gpu:1/v1", False), ("http://x.lan/v1", False),
                                      ("https://8.8.8.8/v1", True), ("https://api.nube.com/v1", True), ("https://ia.micasa.com/v1", False)])
def test_what_is_really_on_the_internet(monkeypatch, url, out):
    from hmi import nodes
    nodes._outside.clear()
    ip = {"api.nube.com": "1.1.1.1", "ia.micasa.com": "192.168.1.9"}
    monkeypatch.setattr(nodes.socket, "getaddrinfo", lambda h, p: [(0, 0, 0, "", (ip[h], 0))])
    assert nodes.outside(url) is out


def test_a_task_that_names_a_project_does_not_go_elsewhere(monkeypatch):
    from hmi import mcp_server as M
    from hmi import projects
    monkeypatch.setattr(projects, "listing", lambda: [{"slug": "tienda", "name": "Tienda"}])
    assert M._named_project("En el proyecto Tienda (tienda), cambiá el título") == "tienda"
    assert M._named_project("Compará precios de una tienda online") == ""


def test_two_agents_can_start_at_the_same_instant(tmp_path, monkeypatch):
    """Los dos escribían el mismo archivo temporal: uno se caía al arrancar."""
    from concurrent.futures import ThreadPoolExecutor
    from hmi import context_limits as C
    host = tmp_path / "opencode.json"
    host.write_text('{"provider": {}}')
    monkeypatch.setattr(C, "_host_opencode", lambda: host)
    monkeypatch.setattr(C, "team_opencode_path", lambda: tmp_path / "data" / "team.json")
    with ThreadPoolExecutor(16) as pool:
        assert all(pool.map(lambda _: C.write_team_opencode(), range(200)))
    assert [f.name for f in (tmp_path / "data").iterdir()] == ["team.json"]


@pytest.mark.asyncio
async def test_a_task_that_crashes_is_not_left_working(monkeypatch):
    from hmi import team
    from hmi import team_actions as A
    said = []

    async def hermes(*a, **k):
        said.append(a)
        return ""

    async def claim(_):
        raise_ = RuntimeError("x")
        monkeypatch.setattr(team, "task_detail", lambda *_: (_ for _ in ()).throw(raise_))
        return "/x"
    monkeypatch.setattr(A, "run_hermes", hermes)
    monkeypatch.setattr(worker, "_claim", claim)
    await worker._work({"id": "t_0001", "assignee": "nova", "node": "", "title": "x"})
    assert said and said[0][:3] == ("kanban", "block", "t_0001") and "t_0001" not in worker.jobs


@pytest.mark.asyncio
async def test_nothing_starts_before_the_person_sees_it(quiet, monkeypatch):
    import time
    from hmi import team_actions as A
    made = []

    async def assign(agent, *a, **k):
        made.append(agent)
        return {"id": "t_0000"}
    monkeypatch.setattr(A, "assign_task", assign)
    turn = time.time() - 1
    pid = pid_of(await P.propose("demo", [task("a")]))
    assert "NO arrancó" in await P.start(pid, turn) and not made                    # propuesto en este mismo turno
    turn = time.time()
    again = pid_of(await P.propose("demo", [task("a"), task("b", after=["a"])]))         # un ajuste del que ya vio
    away = pid_of(await P.propose("demo", [task("a", "leo")]))                     # …pero este manda código a internet
    assert "NO arrancó" in await P.start(away, turn) and not made
    assert "Arrancó" in await P.start(again, turn) and made


@pytest.mark.asyncio
@pytest.mark.parametrize("url, warns", [("http://192.168.1.5/v1", False), ("https://8.8.8.8/v1", True), ("", True)])
async def test_a_single_task_also_says_if_code_leaves(monkeypatch, url, warns):
    from hmi import mcp_server as M
    from hmi import nodes

    async def cli(argv):
        return "Tarea t_1."
    monkeypatch.setattr(M, "_text", cli)
    monkeypatch.setattr(nodes, "agent_node", lambda a, body="": {"url": url, "model": "m"})
    said = await M.t_tarea({"agente": "leo", "titulo": "x", "pedido": "y", "proyecto": "demo"})
    assert ("sale de la red" in said) is warns
