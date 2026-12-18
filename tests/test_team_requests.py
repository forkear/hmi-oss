"""Solicitudes de alta/baja (las aprueba el usuario), novedades para Aurora y cambios en el tablero."""

import asyncio
import json
import time

import pytest

from hmi import team_actions as A
from hmi import team_cli
from hmi import team_requests as R
from hmi.team_actions import TeamError


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "requests_dir", lambda: tmp_path / "reqs")
    monkeypatch.setattr(R, "_news_path", lambda: tmp_path / "news.json")
    monkeypatch.setattr(R, "_snapshot_path", lambda: tmp_path / "watch.json")
    people = {"dev"}
    monkeypatch.setattr(A, "existing_profiles", lambda: set(people))
    calls = []

    async def create(name, role, description="", soul=""):
        calls.append(("create", name, role, description))
        people.add(name)
        return {"name": name, "role": role}

    async def delete(name, remove_workspace, running):
        if running:
            raise TeamError(f"{name} está trabajando")
        calls.append(("delete", name, remove_workspace))
        people.discard(name)
        return {"name": name}

    async def assign(agent, title, body, opencode_model="", parent="", created_by="hmi", project=""):
        calls.append(("assign", agent, title, created_by))
        return {"id": "t_abc123", "agent": agent, "title": title, "project": project or None}

    monkeypatch.setattr(A, "create_agent", create)
    monkeypatch.setattr(A, "delete_agent", delete)
    monkeypatch.setattr(A, "assign_task", assign)
    monkeypatch.setattr(team_cli, "assign_task", assign)
    return {"tmp": tmp_path, "calls": calls, "people": people}


def run(c):
    return asyncio.run(c)


def test_alta_is_only_a_request_until_approved(env):
    r = R.submit("alta", "Maria", role="custom", description="Revisa código", task_title="Revisar", task_body="El sokoban")
    assert r["name"] == "maria" and r["status"] == "pending"
    assert env["calls"] == []                                  # nada se creó todavía
    assert [x["id"] for x in R.pending()] == [r["id"]]
    done = run(R.resolve(r["id"], True))
    assert done["status"] == "done"
    assert env["calls"] == [("create", "maria", "custom", "Revisa código"), ("assign", "maria", "Revisar", "principal")]
    assert R.pending() == []
    news = R.take_news()
    assert len(news) == 1 and "maria se sumó" in news[0] and "t_abc123" in news[0]
    assert R.take_news() == []                                 # se cuentan una sola vez


def test_rejected_request_does_nothing(env):
    r = R.submit("baja", "dev")
    out = run(R.resolve(r["id"], False))
    assert out["status"] == "rejected" and env["calls"] == []
    assert "rechazó" in R.take_news()[0]
    with pytest.raises(TeamError):                             # no se puede resolver dos veces
        run(R.resolve(r["id"], True))


def test_baja_refused_while_working_is_recorded_as_failed(env):
    r = R.submit("baja", "dev", remove_workspace=True)
    with pytest.raises(TeamError):
        run(R.resolve(r["id"], True, busy=True))
    assert R.get(r["id"])["status"] == "failed"
    assert "dev" in env["people"]


@pytest.mark.parametrize("kind,name,data", [
    ("alta", "dev", {"role": "dev"}),                          # ya existe
    ("alta", "maria", {"role": "jefe"}),                       # rol desconocido
    ("alta", "maria", {"role": "custom"}),                     # custom sin descripción
    ("alta", "maria", {"role": "dev", "task_title": "x"}),     # tarea sin pedido
    ("alta", "default", {"role": "dev"}),                      # reservado
    ("baja", "nadie", {}),                                     # no existe
    ("borrar", "dev", {}),                                     # tipo desconocido
])
def test_invalid_requests(env, kind, name, data):
    with pytest.raises(TeamError):
        R.submit(kind, name, **data)


def test_duplicate_pending_request_is_refused(env):
    R.submit("alta", "maria", role="writer")
    with pytest.raises(TeamError):
        R.submit("alta", "maria", role="writer")


def test_old_requests_expire(env):
    r = R.submit("alta", "maria", role="writer")
    path = env["tmp"] / "reqs" / f"{r['id']}.json"
    data = json.loads(path.read_text())
    data["ts"] = time.time() - R.EXPIRE - 10
    path.write_text(json.dumps(data))
    assert R.pending() == []
    assert R.get(r["id"])["status"] == "expired"
    with pytest.raises(TeamError):
        run(R.resolve(r["id"], True))
    assert env["calls"] == []


def test_bad_ids_are_ignored(env):
    assert R.get("../../etc/passwd") is None
    assert R.get("r_../x") is None


def test_task_changes_report_transitions_once(env):
    t = lambda st: [{"id": "t_1", "status": st, "assignee": "dev", "title": "Sokoban", "summary": "Listo\n**8 niveles**", "error": ""}]  # noqa: E731
    assert R.task_changes(t("running")) == []                  # primera foto: sin avisos
    assert R.task_changes(t("running")) == []
    changed = R.task_changes(t("done"))
    assert [c["id"] for c in changed] == ["t_1"]
    assert R.change_text(changed[0]) == "dev terminó la tarea «Sokoban» (t_1): Listo 8 niveles"
    assert R.task_changes(t("done")) == []                     # una sola vez


def test_old_tasks_entering_the_window_are_not_news(env):
    import time
    now = time.time()
    task = lambda i, st, when: {"id": i, "status": st, "assignee": "dev", "title": i, "summary": "", "error": "",  # noqa: E731
                                "completed": when, "started": when - 60, "created": when - 120}
    assert R.task_changes([task("t_new1", "running", now)]) == []                      # primera foto
    # se archivaron otras y entró una vieja (terminada hace días) + aparece una nueva recién terminada
    changed = R.task_changes([task("t_new1", "running", now), task("t_old1", "done", now - 3 * 86400),
                              task("t_new2", "done", now - 30)])
    assert [c["id"] for c in changed] == ["t_new2"]


def test_news_context_is_hidden_block(env):
    assert R.news_context([]) == ""
    R.add_news("dev terminó la tarea «X» (t_1)")
    ctx = R.news_context(R.take_news())
    assert ctx.startswith("[Novedades del equipo") and "dev terminó" in ctx and ctx.endswith("]")


def test_cli_alta_and_tarea(env, capsys):
    assert team_cli.main(["alta", "maria", "--rol", "writer"]) == 0
    out = capsys.readouterr().out
    assert "NO está hecha" in out and env["calls"] == []
    assert team_cli.main(["tarea", "dev", "--titulo", "Más niveles", "--pedido", "Agregá 3"]) == 0
    assert env["calls"] == [("assign", "dev", "Más niveles", "principal")]
    assert team_cli.main(["baja", "nadie"]) == 1
    assert "No se pudo" in capsys.readouterr().err
