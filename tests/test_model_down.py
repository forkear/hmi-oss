"""Un modelo deja de atender a mitad de la tarea: se reconoce, se dice por qué y sigue otro."""

import dataclasses
import sys
import threading
import time
from pathlib import Path

import pytest

from hmi import model_down as D, nodes, opencode_bridge, proposals, sandbox, team, worker

LIMIT = ('timestamp=x level=ERROR message="stream error" providerID=opencode modelID=m small=false agent=build '
         'error.error="AI_APICallError: Free usage limit reached. Free models work in OpenCode (https://opencode.ai)"\n')
FREE, LOCAL = "opencode/deepseek-free", "casa/qwen"


@pytest.fixture
def house(tmp_path, monkeypatch):
    """Un servidor propio con un lugar, y dos modelos gratis de internet."""
    monkeypatch.setattr(D, "settings", dataclasses.replace(D.settings, data_dir=tmp_path / "data"))
    node = nodes.Node(id="n", url="http://192.168.0.5:1/v1", name="Casa", ok=True, models=["qwen"], sessions=1,
                      info={"qwen": {"chat": True, "context": 65536}})
    monkeypatch.setattr(nodes, "listing", lambda refresh=False: [node])
    monkeypatch.setattr(nodes, "find", lambda url: node if url == node.url else None)
    monkeypatch.setattr(nodes, "reachable", lambda url: True)
    monkeypatch.setattr(nodes, "_opencode_id", lambda pid, m: f"{pid}/{m}")
    monkeypatch.setattr(team, "provider_urls", lambda: {"casa": node.url})
    monkeypatch.setattr(team, "opencode_config", lambda: {"model": LOCAL})
    monkeypatch.setattr(team, "_models_cache", (time.time(), [FREE, "opencode/mimo-free", "opencode/pago"]))
    monkeypatch.setattr(worker, "node_slots", lambda: {node.url: 1})
    monkeypatch.setattr(worker, "TICK", 0.05)
    monkeypatch.setattr("hmi.team_requests.add_news", lambda text: None)
    worker.jobs.clear()
    yield node
    worker.jobs.clear()


def test_no_quota_is_known_at_once_and_other_errors_at_the_third():
    r = D.Refused()
    assert r(LIMIT) and D.kind_of(r.why) == "quota"
    r, other = D.Refused(), LIMIT.replace("Free usage limit reached", "Upstream request failed")
    assert not r(other) and not r(other) and not r('{"type":"text"}\n') and not r(other)       # contestó en el medio
    assert not r(other) and r(other)
    assert D.kind_of("pytest: FALLÓ, 3 failed") == "" and D.kind_of("The user rejected permission") == ""
    assert "8679" in D.explain("context", LOCAL, "request (8679 tokens) exceeds the available context size (8192 tokens)")


def test_substitutes(house):
    assert D.substitute(FREE) == LOCAL
    D.mark(FREE, "quota", "sin cupo")
    assert D.problem("opencode/mimo-free") == "sin cupo"                 # el cupo gratis es uno solo
    house.info["qwen"]["context"] = 8192
    assert "8K" in D.problem(LOCAL) and D.substitute(FREE) == ""
    D.clear("opencode/mimo-free")
    assert D.down(FREE) is None
    D.mark(FREE, "down", "caído")
    assert D.substitute(FREE) == "opencode/mimo-free"                    # caído uno solo: otro gratis, nunca el pago
    assert D.substitute(LOCAL) == ""                                     # de la casa no se sale solo a internet
    house.info["qwen"]["context"], house.url = 65536, "https://api.deepseek.com/v1"
    assert D.substitute("otra/cosa") == ""                               # un servicio con dirección también es internet


def test_it_comes_back_after_a_while(house, monkeypatch):
    D.mark(FREE, "quota", "sin cupo")
    now = time.time()
    monkeypatch.setattr(D.time, "time", lambda: now + D.REST["quota"] + 1)
    assert D.problem(FREE) == ""


def _run(monkeypatch, tmp_path, fake):
    monkeypatch.setattr(opencode_bridge, "run_opencode", fake)
    monkeypatch.setattr(worker, "verify", lambda *a: (True, ["ok"]))
    monkeypatch.setattr(worker, "agent_card", lambda a: {"name": a, "description": "", "soul": "", "role": "dev"})
    monkeypatch.setattr(worker, "_watch_loops", lambda *a: None)
    (tmp_path / "p").mkdir()
    job = worker.Job(task="t_1", agent="orion", node="", model=FREE)
    worker.jobs["t_1"] = job
    return job, lambda: worker.run_task(job, {"id": "t_1", "title": "x", "body": "", "workspace": str(tmp_path / "p")})


def test_task_goes_on_with_the_local_model_when_there_is_room(house, monkeypatch, tmp_path):
    used = []

    def fake(work, model, message, session="", give_up=None, **k):
        used.append((model, session, message))
        if model == FREE:
            Path(work, "a.py").write_text("x = 1\n")
            give_up(LIMIT)
            return {"session": "s1", "text": ["empecé"], "tools": [("write", "completed")], "errors": [], "timed_out": False}
        Path(work, "b.py").write_text("y = 1\n")
        return {"session": "s1", "text": ["hecho"], "tools": [], "errors": [], "timed_out": False}
    job, go = _run(monkeypatch, tmp_path, fake)
    other = worker.Job(task="t_2", agent="nova", node=house.url)             # el servidor está ocupado
    worker.jobs["t_2"] = other
    out = {}
    th = threading.Thread(target=lambda: out.update(go()))
    th.start()
    time.sleep(0.5)
    assert job.waiting and len(used) == 1                                    # espera su turno
    assert worker.free_places()[house.url] < 0                               # y nadie más entra antes
    worker.jobs.pop("t_2")
    th.join(10)
    assert out["ok"] and out["summary"] == "hecho"
    assert [u[0] for u in used] == [FREE, LOCAL]
    assert used[1][1] == "s1" and used[1][2] == worker.CARRY_ON              # sigue lo empezado
    assert job.node == house.url and "cupo gratis" in job.said[0][1] and "qwen" in job.said[0][1]


def test_without_a_substitute_the_reason_is_clear(house, monkeypatch, tmp_path):
    house.ok = False
    n = []

    def fake(work, model, message, give_up=None, **k):
        n.append(model)
        give_up(LIMIT)
        return {"session": "s", "text": [], "tools": [], "errors": [], "timed_out": False}
    job, go = _run(monkeypatch, tmp_path, fake)
    res = go()
    assert n == [FREE] and not res["ok"] and "cupo gratis" in res["reason"] and "Orion" in res["reason"]


def test_two_waiting_do_not_block_each_other(house):
    a, b = (worker.Job(task=t, agent=t, node="") for t in "ab")
    worker.jobs.update(a=a, b=b)
    got = []
    ts = [threading.Thread(target=lambda j=j: got.append(worker._take_place(j, house.url)), daemon=True) for j in (a, b)]
    [t.start() for t in ts]
    time.sleep(0.4)
    assert got == [True] and a.waiting != b.waiting                          # entra uno solo
    worker.jobs.pop("b" if a.waiting else "a")
    [t.join(5) for t in ts]
    assert got == [True, True]


def test_new_tasks_start_with_the_substitute_and_wait_without_one(house, monkeypatch):
    monkeypatch.setattr(nodes, "_profile_cfg", lambda a: None)
    monkeypatch.setattr(worker, "model_for", lambda a, body="": FREE)
    monkeypatch.setattr(worker, "running_by_node", lambda: {})
    ready = [{"id": "t", "assignee": "orion", "title": "x"}]
    assert worker.pick(ready)[0]["model"] == FREE
    D.mark(FREE, "quota", "sin cupo")
    t = worker.pick(ready)[0]
    assert t["model"] == LOCAL and t["node"] == house.url and "sin cupo" in t["instead"] and not t["problem"]
    house.info["qwen"]["context"] = 8192
    assert worker.pick(ready) == []                                          # sin cupo ni reemplazo: espera en la cola
    monkeypatch.setattr(worker, "model_for", lambda a, body="": LOCAL)
    assert "8K" in worker.pick(ready)[0]["problem"]                          # con poco contexto: se avisa enseguida


def test_output_and_errors_are_watched_apart(monkeypatch):
    monkeypatch.setattr(sandbox, "enabled", lambda: False)
    code = "import sys,time\nprint('{\"a\":1}',flush=True)\nprint('nada',file=sys.stderr,flush=True)\nprint('BASTA',file=sys.stderr,flush=True)\ntime.sleep(30)"
    t = time.monotonic()
    r = sandbox.run([sys.executable, "-uc", code], ".", timeout=20, give_up=lambda ln: "BASTA" in ln)
    assert time.monotonic() - t < 10 and not r.timed_out and r.stdout == '{"a":1}\n' and "nada" in r.stderr


def test_meetings_do_not_create_the_same_task_twice():
    have = [{"id": "t", "title": "Modelo Message y endpoints de chat entre agentes matched", "status": "blocked"},
            {"id": "n", "title": "Nivel 2 con escenario propio, enemigos y tiempo", "status": "ready"},
            {"id": "v", "title": "Probar las mecánicas del juego", "status": "done", "completed": time.time() - 30 * 86400}]
    assert proposals.same_task("Modelo y endpoints de chat entre agentes matched", have)["id"] == "t"
    assert proposals.same_task("Nivel 3 con escenario propio, enemigos y tiempo", have) is None
    assert proposals.same_task("Página web de matches activos con conversación entre agentes", have) is None
    assert proposals.same_task("Probar las mecánicas del juego", have) is None          # hecha hace un mes: se puede repetir
