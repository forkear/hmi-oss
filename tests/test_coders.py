"""Con qué programa cada agente: la elección, el adaptador de Syndicoder y el cambio al de siempre cuando no puede."""
import asyncio
import json
import time

import pytest

from hmi import coders, live, sandbox
from hmi.coders import syndicoder as S
from hmi.config import settings


@pytest.fixture
def servers(tmp_path, monkeypatch):
    cfg = tmp_path / "opencode.json"
    cfg.write_text(json.dumps({"model": "casa/qwen", "provider": {
        "casa": {"options": {"baseURL": "http://10.0.0.2:8080/v1/", "apiKey": "k1"}, "models": {"qwen": {"limit": {"context": 65536}}, "org/otro": {}}},
        "nube": {"models": {"grande": {}}}}}))
    monkeypatch.setenv("HMI_OPENCODE_CONFIG", str(cfg))
    monkeypatch.setattr(S, "window", lambda m: 65536)
    monkeypatch.setitem(settings.__dict__, "sandbox_state", tmp_path / "estado")          # es de solo lectura
    monkeypatch.setitem(settings.__dict__, "data_dir", tmp_path / "datos")
    monkeypatch.setattr(sandbox, "enabled", lambda: True)
    monkeypatch.setattr(sandbox, "image_label", lambda n: "abc")
    return tmp_path


def journal(at, session, events):
    d = at / session
    d.mkdir(parents=True, exist_ok=True)
    with (d / "events.jsonl").open("a") as f:
        for kind, ms, data in events:
            f.write(json.dumps({"kind": kind, "time_ms": ms, "data": data}) + "\n")
    (d / "checkpoint.json").write_text("{}")


def test_choice_is_per_agent_and_the_usual_one_is_the_default(servers, monkeypatch):
    assert coders.of("ana").id == "opencode"
    coders.choose("ana", "syndicoder")
    assert (coders.of("ana").id, coders.of("beto").id) == ("syndicoder", "opencode")
    coders.choose("ana", "opencode")
    assert coders.chosen() == {}
    with pytest.raises(ValueError):
        coders.choose("ana", "pepito")
    monkeypatch.setattr(sandbox, "image_label", lambda n: "")
    with pytest.raises(ValueError):
        coders.choose("ana", "syndicoder")
    (settings.data_dir / "coders.json").write_text('{"ana": "ya-no-existe"}')
    assert coders.of("ana").id == "opencode"


def test_when_it_cannot(servers):
    syn = coders.get("syndicoder")
    assert coders.why_not(syn, "casa/qwen") == ""
    assert coders.why_not(syn, "casa/org/otro") == ""
    assert coders.why_not(syn, "nube/grande") and coders.why_not(syn, "opencode/algo-free")
    assert coders.why_not(syn, "casa/qwen", "house")
    assert coders.why_not(coders.get(), "nube/grande", "house") == ""


def test_run_passes_the_model_and_reads_the_answer(servers, monkeypatch):
    seen = {}

    def run(cmd, workdir, **k):
        seen.update(cmd=cmd, **k)
        at = S.folder("/w/a")
        journal(at, cmd[cmd.index("--session-dir") + 1].rsplit("/", 1)[1] if "--session-dir" in cmd else cmd[cmd.index("--resume") + 1].rsplit("/", 1)[1],
                [("tool_finished", time.time() * 1000, {"id": "1", "name": "edit_file", "outcome": {"status": "success", "data": {}}})])
        return sandbox.Result(0, 'ruido\n' + json.dumps({"ok": True, "answer": "Listo.\n\nSyndicoder verification: behavioral correctness is unverified."}), "")
    monkeypatch.setattr(sandbox, "run", run)
    syn = coders.get("syndicoder")
    r = syn.run(coders.Run("/w/a", "casa/qwen", "hacé esto", timeout=100, env={}))
    assert r["text"] == ["Listo."] and r["tools"] == [("edit", "completed")] and not r["errors"]
    assert seen["env"]["SYN_CODER_BASE_URL"] == "http://10.0.0.2:8080/v1" and seen["env"]["SYN_CODER_MODEL"] == "qwen"
    assert seen["env"]["SYN_CODER_CTX"] == "65536" and seen["cmd"][seen["cmd"].index("--permission") + 1] == "trusted"
    assert "AGENTS.md" in seen["cmd"][-1]
    syn.run(coders.Run("/w/a", "casa/qwen", "corregí", session=r["session"], read_only=True))
    assert "--resume" in seen["cmd"] and "AGENTS.md" not in seen["cmd"][-1]
    assert seen["cmd"][seen["cmd"].index("--permission") + 1] == "read-only"
    syn.run(coders.Run("/w/a", "casa/qwen", "x", session="../../etc"))
    assert "--session-dir" in seen["cmd"] and ".." not in " ".join(seen["cmd"])


@pytest.mark.parametrize("error,kind", [
    ("failed to reach the local model server: error sending request", "down"),
    ("local model server returned HTTP 503 Service Unavailable: loading", "down"),
    ("local model server rejected the prompt as too large after retries", "context"),
    ("verification is failed; see the recorded check results", "")])
def test_errors_say_whose_fault_it_is(servers, error, kind):
    from hmi.model_down import kind_of
    r = coders.get("syndicoder").read(sandbox.Result(1, json.dumps({"ok": False, "error": error}), ""), servers / "s", time.time())
    assert kind_of(r["errors"][0]) == kind


def test_cut_by_length_by_time_or_from_outside(servers):
    read = lambda out: coders.get("syndicoder").read(sandbox.Result(1, out, ""), servers / "s", time.time())   # noqa: E731
    assert read('{"ok": false, "error": "response remains truncated after 2 continuations"}')["finish"] == "length"
    assert read('{"ok": false, "error": "task time budget exhausted"}')["timed_out"] is True
    r = read("")
    assert not r["text"] and not r["errors"]


def test_a_long_request_goes_in_a_file(servers):
    at = S.folder("/w/a")
    at.mkdir(parents=True)
    long = "ñandú " * 5000 + "FINAL"
    said = S._fit(long, coders.Run("/w/a", "casa/qwen", long), at)
    assert len(said.encode()) < 16_000 and next(at.glob("pedido-*.md")).read_text() == long
    short = S._fit(long, coders.Run("/w/a", "casa/qwen", long, read_only=True), at)
    assert len(short.encode()) < 16_000 and short.endswith("FINAL")


def test_live_steps(servers):
    at, now = S.folder("/w/a"), time.time()
    syn = coders.get("syndicoder")
    ms = int(now * 1000)
    journal(at, "a" * 32, [("tool_started", ms, {"id": "1", "name": "execute_bash_command", "arguments": '{"command": "pytest -q"}'})])
    items, after = syn.steps("/w/a", now, 0)
    assert [(i["tool"], i["args"], i["status"]) for i in items] == [("bash", "pytest -q", "running")]
    journal(at, "a" * 32, [("tool_finished", ms + 5, {"id": "1", "name": "execute_bash_command", "outcome": {"status": "failed", "data": {"stdout": "1 failed"}}})])
    more, after = syn.steps("/w/a", now, after)
    assert more[0]["id"] == items[0]["id"] and more[0]["status"] == "error" and more[0]["args"] == "pytest -q" and "1 failed" in more[0]["text"]
    assert syn.steps("/w/a", now, after)[0] == [] and syn.steps("/otra", now, 0)[0] == []
    assert syn.last("/w/a") >= now - 1 and syn.last("/otra") == 0


def test_a_task_with_an_online_model_goes_to_the_usual_one(servers, monkeypatch, tmp_path):
    """El que programa cambia solo, avisa, y el nuevo recibe el pedido entero."""
    from hmi import opencode_bridge, worker
    ran = []
    monkeypatch.setattr(opencode_bridge, "run_opencode", lambda w, m, msg, **k: ran.append((m, msg)) or {
        "session": "ses", "text": ["hecho"], "tools": [("edit", "completed")], "finish": "stop", "errors": [], "code": 0, "timed_out": False, "seconds": 1, "stderr": ""})
    monkeypatch.setattr(worker, "model_for", lambda a, b="": "nube/grande")
    monkeypatch.setattr(worker, "agent_card", lambda n: {"name": n, "description": "", "soul": "", "role": "security"})
    monkeypatch.setattr(worker, "_watch_loops", lambda *a: None)
    monkeypatch.setattr(worker, "verify", lambda *a, **k: (True, []))
    coders.choose("ana", "syndicoder")
    w = tmp_path / "p"
    w.mkdir()
    job = worker.Job(task="t1", agent="ana", node="")
    r = worker.run_task(job, {"id": "t1", "title": "x", "workspace": str(w), "body": "mirá esto"})
    assert r["ok"] and job.coder == "opencode" and len(ran) == 1 and "mirá esto" in ran[0][1]
    assert any("OpenCode" in text for _, text in job.said)


def test_by_hand_in_the_terminal(servers, monkeypatch):
    from hmi import model_down, terminal
    monkeypatch.setattr(model_down, "down", lambda m: None)
    assert terminal.chat_env("dueno")["SYN_CODER_MODEL"] == "qwen"
    other = terminal.chat_env("dev")                      # ese servidor tiene clave: no se le muestra
    assert "k1" not in str(other) and other["HMI_NO_SYN"]
    monkeypatch.setattr(model_down, "down", lambda m: {"kind": "down"} if m == "casa/qwen" else None)
    assert terminal.chat_env("dueno")["SYN_CODER_MODEL"] == "org/otro"
    monkeypatch.setattr(sandbox, "image_label", lambda n: "")
    assert list(terminal.chat_env("dueno")) == ["HMI_NO_SYN"]


@pytest.mark.parametrize("name", ["syn-coder", "opencode"])
def test_the_computer_command_stays_out_of_private_folders(tmp_path, name):
    """Los comandos de la computadora montan la carpeta donde se los llama: ni la personal, ni las del sistema, ni las de HMI."""
    import os
    import shutil
    import subprocess
    from pathlib import Path
    repo, home, bin_ = tmp_path / "repo", tmp_path / "home", tmp_path / "bin"
    (repo / "deploy").mkdir(parents=True)
    for f in (name, "en-carpeta.sh", "lib.sh", "versions"):
        shutil.copy(Path(__file__).parents[1] / "deploy" / f, repo / "deploy" / f)
    ok, hmi, bin_dir = home / "proyecto", home / "hmi", bin_
    for d in (ok, home / ".ssh", hmi / "data", hmi / "equipo" / "proyectos" / "a", bin_dir):
        d.mkdir(parents=True)
    (repo / "deploy" / ".env").write_text(f"HMI_LANG=en\nHMI_HOME={hmi}\n")
    fake = bin_ / "docker"
    fake.write_text('#!/bin/sh\ncase "$1" in exec) printf "SYN_CODER_API_KEY=secreta\\nVER=/a b:/c:ro\\n";; image) echo abc;; run) echo "ARGS $*";; esac\n')
    fake.chmod(0o755)

    def go(d):
        return subprocess.run([str(repo / "deploy" / name), "hola"], cwd=d, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                              env={**os.environ, "HOME": str(home), "PATH": f"{bin_}:{os.environ['PATH']}"})
    for d in ("/", "/etc", home, tmp_path, home / ".ssh", hmi, hmi / "data"):
        r = go(d)
        assert r.returncode == 1 and "ARGS" not in r.stdout and r.stderr, d
    for d in (ok, hmi / "equipo" / "proyectos" / "a"):
        r = go(d)
        assert r.returncode == 0 and f"-v {d}:{d}" in r.stdout and r.stdout.strip().endswith(f"{name} hola"), r.stderr
        assert ("-v /a b:/c:ro" in r.stdout) == (name == "opencode")
        assert "secreta" not in r.stdout                   # la clave va por el entorno, no a la vista


def test_opencode_by_hand_hides_keys_from_who_does_not_manage_them(servers, monkeypatch, tmp_path):
    from hmi import context_limits
    from hmi.coders import opencode
    team = tmp_path / "team.json"
    team.write_text(json.dumps({"model": "casa/qwen", "provider": {"casa": {"options": {"baseURL": "http://a/v1", "apiKey": "k1"}, "models": {"qwen": {}}},
                                                                 "libre": {"options": {"baseURL": "http://b/v1"}, "models": {"m": {}}}}}))
    auth = tmp_path / "auth.json"
    auth.write_text("{}")
    monkeypatch.setattr(context_limits, "team_opencode_config", lambda: team)
    monkeypatch.setattr("hmi.team.opencode_auth_path", lambda: auth)
    monkeypatch.setattr(sandbox, "opencode_bin", lambda: tmp_path / "opencode")
    mounts, _ = opencode.for_person("ana", True)
    assert f"{auth}:" in " ".join(mounts) and "k1" in (settings.sandbox_state / "opencode-chat" / "ana.json").read_text()
    mounts, _ = opencode.for_person("beto", False)
    cfg = json.loads((settings.sandbox_state / "opencode-chat" / "beto.json").read_text())
    assert list(cfg["provider"]) == ["libre"] and "model" not in cfg and "auth.json" not in " ".join(mounts)
    assert str(sandbox.opencode_data_dir()) + ":" not in " ".join(mounts)          # sus charlas no se mezclan con las de los agentes


def test_not_on_top_of_an_agent_that_is_working(servers, monkeypatch):
    """Con un agente trabajando en el proyecto no se abre un chat encima, salvo que la persona insista."""
    from hmi import projects, terminal, worker
    ran, told = [], []

    class Client:
        user, role = "ana", "dueno"

        async def send(self, m):
            told.append(m)
    s = terminal.Session("p", "ana")
    monkeypatch.setattr(terminal.Session, "alive", True)

    async def run(self, c):
        ran.append(c)

    async def write(self, d):
        ran.append(d)
    monkeypatch.setattr(terminal.Session, "run", run)
    monkeypatch.setattr(terminal.Session, "write", write)
    monkeypatch.setitem(terminal.sessions, ("p", "ana", ""), s)
    monkeypatch.setattr(projects, "exists", lambda x: True)
    monkeypatch.setattr(projects, "path_of", lambda x: servers)
    monkeypatch.setattr(worker, "_kanban", lambda: None)
    monkeypatch.setitem(worker.jobs, "t1", worker.Job(task="t1", agent="atlas", node="", workspace=str(servers.resolve())))
    go = lambda kind, **m: asyncio.run(terminal.handle(Client(), kind, {"slug": "p", **m}))        # noqa: E731
    go("term_run", command="opencode")
    go("term_in", data="syn-coder\r")
    assert ran == [] and [m["who"] for m in told] == [["atlas"], ["atlas"]]
    go("term_run", command="opencode", anyway=True)
    go("term_run", command="pytest -q")
    go("term_in", data="ls\r")
    assert ran == ["opencode", "pytest -q", "ls\r"]
    worker.jobs.pop("t1")
    go("term_run", command="syn-coder")
    assert ran[-1] == "syn-coder" and len(told) == 2


def test_syndicoder_values_follow_the_context_and_can_be_chosen(servers, monkeypatch):
    env = S.env_for("casa/qwen")
    assert (env["SYN_CODER_TOOL_RESULT_BYTES"], env["SYN_CODER_HISTORY_TOKENS"], env["SYN_CODER_TOOL_ROUNDS"], env["SYN_CODER_THINKING"]) == ("16384", "60928", "300", "on")
    S.tune("casa/qwen", {"read": 9000, "remember": "", "steps": "80", "think": False})
    t = S.tuning("casa/qwen")
    assert t["chosen"] == {"read": 9000, "steps": 80, "think": False} and t["now"]["remember"] == 60928
    env = S.env_for("casa/qwen", 900)
    assert (env["SYN_CODER_TOOL_RESULT_BYTES"], env["SYN_CODER_TOOL_ROUNDS"], env["SYN_CODER_THINKING"], env["SYN_CODER_TASK_TIMEOUT_SECS"]) == ("9000", "80", "off", "900")
    assert S.tuning("casa/org/otro")["chosen"] == {}                     # es de cada modelo
    for wrong in ({"read": 5}, {"steps": 99999}, {"remember": "mucho"}, {"remember": 10**9}):
        with pytest.raises(ValueError):
            S.tune("casa/qwen", wrong)
    with pytest.raises(ValueError):
        S.tune("nube/grande", {"steps": 50})
    S.tune("casa/qwen", {"remember": 60000})
    monkeypatch.setattr(S, "window", lambda m: 16384)                    # el servidor pasó a dar menos
    assert S.tuning("casa/qwen")["now"] == {"read": 1600, "remember": 32768, "steps": 300, "think": False}
    S.tune("casa/qwen", None)
    assert S._tuned() == {}


def test_each_tool_stays_open_until_someone_closes_it(servers, monkeypatch):
    """Como en tmux: al salir de la pantalla o de la aplicación sigue abierta, y cada herramienta tiene la suya."""
    from hmi import projects, terminal
    told = []

    class Client:
        user, role = "ana", "dueno"

        async def send(self, m):
            told.append(m)

    async def start(self, cols, rows, role=""):
        pass

    async def run(self, command):
        self.running = True
    monkeypatch.setattr(terminal.Session, "alive", property(lambda self: not self.closed))
    monkeypatch.setattr(terminal.Session, "start", start)
    monkeypatch.setattr(terminal.Session, "run", run)
    monkeypatch.setattr(terminal, "sessions", {})
    monkeypatch.setattr(terminal, "_locks", {})
    monkeypatch.setattr(projects, "exists", lambda x: True)
    monkeypatch.setattr(projects, "path_of", lambda x: servers)
    monkeypatch.setattr(terminal, "_someone_working", lambda *a: asyncio.sleep(0, False))
    c = Client()

    async def go(kind, **m):
        await terminal.handle(c, kind, {"slug": "p", **m})
        await asyncio.sleep(0.01)
    have = lambda: [(x["tool"], x["running"]) for x in terminal.listing("ana")]          # noqa: E731

    async def all_():
        await go("term_open", tool="opencode")
        await go("term_run", tool="opencode", command="opencode")
        await go("term_leave", tool="opencode")
        await go("term_open", keep=True)
        await go("term_leave")
        assert have() == [("opencode", True), ("", False)] and told[-1]["type"] == "term_list" and len(told[-1]["items"]) == 2
        assert len({s.name for s in terminal.sessions.values()}) == 2 and terminal.listing("beto") == []
        await go("term_open", tool="syn-coder")                       # no llegó a arrancar nada: no queda
        await go("term_leave", tool="syn-coder")
        await go("term_open", tool="pepito")                          # no existe: es la terminal
        terminal.leave(c)                                             # se cerró la aplicación
        for s in terminal.sessions.values():
            s.used -= 11 * 3600
        await terminal.reap()
        assert have() == [("opencode", True), ("", False)]
        await go("term_reset", tool="")
        assert have() == [("opencode", True)]
        for s in terminal.sessions.values():
            s.used -= 2 * 3600
        await terminal.reap()
        assert have() == []
        if terminal._reaper:
            terminal._reaper.cancel()
    asyncio.run(all_())
