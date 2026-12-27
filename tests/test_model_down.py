"""Un modelo deja de atender a mitad de la tarea: se reconoce, se dice por qué y sigue otro."""

import dataclasses
import sys
import threading
import time
from pathlib import Path

import pytest

from hmi import model_down as D, nodes, opencode_bridge, proposals, sandbox, services, team, usage, worker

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
    monkeypatch.setattr(services, "settings", D.settings)
    monkeypatch.setattr(usage, "settings", D.settings)
    monkeypatch.setattr(usage, "sync", lambda force=False: None)
    monkeypatch.setattr(services, "_spent", (0.0, {}))
    monkeypatch.setattr(services, "_left", {})
    monkeypatch.setattr(team, "_auth", lambda: {})
    monkeypatch.setattr(D, "_ask", lambda model: None)                       # ningún test sale a internet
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
    monkeypatch.setattr(worker, "model_for", lambda agent, body="": FREE)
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
    from hmi import model_log
    now = model_log.report("orion", 0)["items"][0]                           # y queda en su seguimiento
    assert (now["kind"], now["model"], now["task"], now["side"]) == ("quota", LOCAL, "t_1", True) and now["why"]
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


def test_silence_is_picked_up_and_then_changes_model(house, monkeypatch, tmp_path):
    monkeypatch.setattr(worker, "model_for", lambda agent, body="": FREE)
    used = []

    def fake(work, model, message, session="", give_up=None, **k):
        used.append((model, session))
        if model == FREE:
            job.silent = True                                                # lo cortó _watch_loops
            return {"session": "s1", "text": [], "tools": [("read", "completed")], "errors": [], "timed_out": False, "code": 137}
        Path(work, "b.py").write_text("y = 1\n")
        return {"session": "s1", "text": ["hecho"], "tools": [], "errors": [], "timed_out": False}
    job, go = _run(monkeypatch, tmp_path, fake)
    assert go()["ok"] and used == [(FREE, ""), (FREE, "s1"), (LOCAL, "s1")]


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
    assert t["model"] == LOCAL and t["node"] == house.url and "sin cupo" in t["instead"]
    house.info["qwen"]["context"] = 8192
    assert worker.pick(ready) == []                                          # sin cupo ni reemplazo: espera en la cola
    monkeypatch.setattr(worker, "model_for", lambda a, body="": LOCAL)
    assert worker.pick(ready) == [] and "8K" in worker.held["t"]["text"]    # con poco contexto: espera, y se ve por qué
    assert worker.held["t"]["needs"] and "8K" in worker.doing("t", "ready")["text"]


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


def _says(monkeypatch, code, text="", **headers):
    monkeypatch.setattr(D, "_ask", lambda model: (code, D._wait({k.replace("_", "-"): v for k, v in headers.items()}, text), text))


def test_the_service_says_when_it_comes_back(house, monkeypatch):
    _says(monkeypatch, 429, "Free usage limit reached", retry_after="4400")
    v = D.verdict(FREE, "quota")
    assert v["kind"] == "quota" and abs(v["until"] - time.time() - 4400) < 5 and "cupo gratis" in v["why"] and "cerca de las" in v["why"]
    D.mark(FREE, **v)
    assert abs(D.down("opencode/mimo-free")["until"] - v["until"]) < 1


@pytest.mark.parametrize("model, code, text, headers, kind", [
    ("openai/gpt", 429, "Rate limit reached. Please try again in 6.2s.", {}, "brief"),
    ("openai/gpt", 429, '{"error":{"type":"insufficient_quota","message":"check your plan and billing details"}}', {}, "balance"),
    ("google/gemini", 429, 'check your plan and billing details "retryDelay": "34s"', {}, "brief"),
    ("anthropic/claude", 429, "rate_limit_error", {"retry_after": "40"}, "brief"),
    ("anthropic/claude", 400, "Your credit balance is too low", {}, "balance"),
    ("deepseek/chat", 402, "Insufficient Balance", {}, "balance"),
    ("deepseek/chat", 401, "nope", {}, "key"),
    ("groq/x", 429, "Rate limit reached. Please try again in 1h2m3s", {}, "quota"),
    ("groq/x", 200, "hola", {}, "brief"),
])
def test_each_service_in_its_own_words(house, monkeypatch, model, code, text, headers, kind):
    _says(monkeypatch, code, text, **headers)
    assert D.verdict(model, "quota")["kind"] == kind


def test_waits_in_every_format():
    from email.utils import formatdate
    assert D._wait({"retry-after-ms": "1500"}, "") == 1.5 and D._wait({}, "try again in 1h2m3s") == 3723
    assert D._wait({}, "try again in 250ms") == 0.25 and D._wait({}, "sin datos") is None
    assert 50 < D._wait({"retry-after": formatdate(time.time() + 60, usegmt=True)}, "") <= 60


def test_account_troubles_reach_all_its_models(house):
    D.mark("openai/gpt", "balance", "sin saldo")
    assert D.down("openai/otro") and not D.down("deepseek/chat")
    D.clear("openai/otro")
    D.mark("openai/gpt", "quota", "límite")
    assert D.down("openai/gpt") and not D.down("openai/otro")                 # los límites suelen ser por modelo
    D.mark("opencode/pago", "balance", "sin saldo")
    assert not D.down(FREE)


def test_the_key_goes_only_to_its_own_service(house, monkeypatch):
    monkeypatch.undo()
    sent = []
    monkeypatch.setattr(team, "provider_urls", lambda: {"casa": "http://192.168.0.5:1/v1"})
    monkeypatch.setattr(team, "_auth", lambda: {"openai": {"key": "sk-o"}, "anthropic": {"key": "sk-a"}})

    def post(url, json, headers, timeout):
        sent.append((url, headers))
        return D.httpx.Response(200, text="ok")
    monkeypatch.setattr(D.httpx, "post", post)
    for m in ("openai/gpt", "anthropic/claude", "deepseek/chat", "casa/qwen", FREE):
        D._ask(m)
    assert [u for u, _ in sent] == ["https://api.openai.com/v1/chat/completions", "https://api.anthropic.com/v1/messages",
                                    "https://opencode.ai/zen/v1/chat/completions"]          # sin clave o de la casa: no se pregunta
    assert "sk-o" in str(sent[0][1]) and "sk-a" in str(sent[1][1]) and "sk-" not in str(sent[2][1])


def test_a_short_limit_waits_and_keeps_the_same_model(house, monkeypatch, tmp_path):
    used = []
    monkeypatch.setattr(D, "verdict", lambda *a: {"kind": "brief", "why": "", "until": time.time() + 0.1})

    def fake(work, model, message, session="", give_up=None, **k):
        used.append(model)
        if len(used) == 1:
            [give_up(LIMIT) for _ in range(3)]
            return {"session": "s", "text": [], "tools": [], "errors": [], "timed_out": False}
        Path(work, "a.py").write_text("x = 1\n")
        return {"session": "s", "text": ["hecho"], "tools": [], "errors": [], "timed_out": False}
    job, go = _run(monkeypatch, tmp_path, fake)
    assert go()["ok"] and used == [FREE, FREE] and D.down(FREE) is None and "esperar" in job.said[0][1]


def test_no_credit_warns_people_once(house, monkeypatch):
    told = []
    monkeypatch.setattr(worker, "_tell_people", lambda *a: told.append(a))
    v = {"kind": "balance", "why": "sin saldo", "until": time.time() + 60}
    for t in "ab":
        assert worker._change_model(worker.Job(task=t, agent=t, node="", model="deepseek/chat"), v, set()) == LOCAL
    assert len(told) == 1 and "sin saldo" in told[0][1]


# ---------------------------------------------------------------- gasto, saldo y tope de cada servicio

def _spend(model, tokens, usd=0.0, ago=0):
    with usage._db() as con:
        usage._put(con, id=f"{model}{tokens}{ago}", at=int(time.time() - ago), kind="task", model=model, input=tokens - 10, cached=9999, output=10, cost=usd)
    services._spent = (0.0, {})


def test_spent_today_per_service_without_the_house(house):
    _spend(FREE, 1000)
    _spend("opencode/mimo-free", 500)
    _spend("deepseek/chat", 300, 0.25)
    _spend(LOCAL, 7000)
    _spend(FREE, 90_000, ago=40 * 86400)
    by = services.spent()
    assert by[services.FREE]["today"]["tokens"] == 1500 and by["deepseek"]["today"] == {"tokens": 300, "usd": 0.25}
    assert set(by) == {services.FREE, "deepseek"}


def test_daily_cap_moves_agents_and_lifts_when_raised(house, monkeypatch):
    _spend(FREE, 1000)
    assert D.problem(FREE) == ""
    services.set_limit(services.FREE, "tokens", 1000)
    assert "tope" in D.problem(FREE) and "1.000 tokens" in D.problem(FREE) and D.problem(LOCAL) == ""
    assert D.substitute(FREE) == LOCAL
    v = services.over(FREE)
    assert 0 < v["until"] - time.time() <= 86400 + 3600
    D.mark(FREE, **v)
    services.set_limit(services.FREE, "tokens", 5000)
    assert D.problem(FREE) == ""                                             # subirlo vale enseguida
    services.set_limit(services.FREE, "tokens", 0)
    assert services.limits() == {}
    for bad in (("nada", "tokens", 5), (services.FREE, "pesos", 5), (services.FREE, "usd", "x"), (services.FREE, "usd", "nan"), (services.FREE, "usd", -1)):
        with pytest.raises(services.ServiceError):
            services.set_limit(*bad)


def test_cap_reached_while_working(house, monkeypatch, tmp_path):
    used = []

    def fake(work, model, message, session="", **k):
        used.append(model)
        Path(work, f"{len(used)}.py").write_text("x = 1\n")
        if len(used) == 1:
            worker.jobs["t_1"].cut = {"kind": "limit", "why": "llegó al tope", "until": time.time() + 60}
            return {"session": "s", "text": ["empecé"], "tools": [], "errors": [], "timed_out": False, "code": 137}
        return {"session": "s", "text": ["hecho"], "tools": [], "errors": [], "timed_out": False, "code": 0}
    job, go = _run(monkeypatch, tmp_path, fake)
    assert go()["ok"] and used == [FREE, LOCAL] and "tope" in job.said[0][1]


def test_what_is_left_only_where_the_service_says_it(house, monkeypatch):
    monkeypatch.setattr(team, "_auth", lambda: {k: {"key": f"sk-{k}"} for k in ("deepseek", "openrouter", "openai")})
    asked = []

    def get(url, headers, timeout):
        asked.append((url, headers["Authorization"]))
        body = ({"is_available": True, "balance_infos": [{"currency": "USD", "total_balance": "12.50"}]} if "deepseek" in url
                else {"data": {"limit": 10, "limit_remaining": 3.2, "usage": 6.8}})
        return D.httpx.Response(200, json=body)
    monkeypatch.setattr(services.httpx, "get", get)
    assert "US$ 12.50" in services.left("deepseek") and "3.20" in services.left("openrouter") and services.left("openai") == ""
    services.left("deepseek")
    assert asked == [("https://api.deepseek.com/user/balance", "Bearer sk-deepseek"), ("https://openrouter.ai/api/v1/key", "Bearer sk-openrouter")]
    names = {s["id"]: s for s in services.listing()}
    assert set(names) == {services.FREE, "deepseek", "openrouter", "openai"} and "sk-" not in str(names)
    monkeypatch.setattr(services.httpx, "get", lambda *a, **k: D.httpx.Response(200, text="<html>"))
    assert services.left("deepseek", refresh=True) == "" and D.problem("deepseek/chat") == ""
    monkeypatch.setattr(services.httpx, "get", lambda *a, **k: D.httpx.Response(401, text="no"))
    assert services.left("deepseek", refresh=True) == "" and "clave" in D.problem("deepseek/chat")


def test_only_the_owner_sets_caps():
    from hmi import users
    assert users.required("service_limit") == "dueno" and users.required("services") == "observador"


def test_team_shows_what_each_agent_runs_on(house, monkeypatch):
    chosen = {"nova": LOCAL, "orion": FREE}
    monkeypatch.setattr(worker, "model_for", lambda a, body="": chosen[a])
    run = lambda a: team.runs_on({"id": a, "main": False})          # noqa: E731
    assert run("nova") == {"model": "qwen", "local": True, "server": "Casa", "state": "ok", "note": ""}
    assert run("orion")["state"] == "ok" and not run("orion")["local"] and run("orion")["note"] == "con cupo"
    _spend(FREE, 500)
    services.set_limit(services.FREE, "tokens", 1000)
    assert "50%" in run("orion")["note"]
    D.mark(FREE, "quota", "sin cupo")
    r = run("orion")
    assert r["state"] == "sub" and r["local"] and r["model"] == "qwen" and "deepseek-free" in r["note"] and "sin cupo" in r["note"]
    assert "deepseek-free" in r["wants"] and r["why"] == "sin cupo" and r["id"] == LOCAL
    house.ok = False
    assert run("orion")["state"] == "bad" and run("orion")["note"] == "sin cupo" and run("nova")["state"] == "bad"


def test_a_model_that_was_removed_is_known_before_starting(house):
    other = f"{LOCAL.partition('/')[0]}/sacado"
    assert D.problem(other) == ""                                            # llama.cpp atiende con cualquier nombre
    house.kind = "lmstudio"
    assert "Casa" in D.problem(other) and D.problem(LOCAL) == ""


def test_a_request_that_does_not_fit_never_starts_nor_blames_the_model(house, monkeypatch, tmp_path):
    from hmi import opencode_bridge
    ran = []
    monkeypatch.setattr(opencode_bridge, "run_opencode", lambda *a, **k: ran.append(1))
    monkeypatch.setattr(worker, "agent_card", lambda a: {"name": a, "description": "", "soul": "", "role": "dev"})
    monkeypatch.setattr(worker, "model_for", lambda *a: LOCAL)
    monkeypatch.setattr(worker, "_watch_loops", lambda *a: None)
    monkeypatch.setattr(team, "_models_cache", (time.time(), []))
    monkeypatch.setattr(worker, "build_prompt", lambda t, c: "x" * 400_000)
    res = worker.run_task(worker.Job(task="t", agent="nova", node=house.url), {"id": "t", "title": "x", "workspace": str(tmp_path)})
    assert not ran and not res["ok"] and res["final"] and "109 mil" in res["reason"]
    assert D.down(LOCAL) is None and D.too_big(LOCAL, "corto") == ""


def test_the_server_is_checked_again_right_before_taking_the_task(house, monkeypatch):
    asked = []
    job = worker.Job(task="t", agent="nova", node=house.url, model=LOCAL)

    def fresh(url, age=15):
        asked.append(url)
        house.ok = len(asked) == 1
    monkeypatch.setattr(nodes, "fresh", fresh)
    assert worker._model_ready(job) and not worker._model_ready(job) and len(asked) == 2
