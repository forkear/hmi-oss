"""Reuniones automáticas: cuándo tocan, esperar al equipo libre, saltear sin novedades, aprobar con topes, reposo."""

import asyncio
import json
from datetime import datetime

import pytest

from hmi import meeting as M
from hmi import meeting_live as L
from hmi import meeting_schedule as S
from hmi import minutes as N
from hmi import rumbo as R

CFG = {"enabled": True, "mode": "horario", "times": ["08:00", "12:00"], "days": [0, 1, 2, 3, 4], "top": 3, "min_score": 3.5}
THU = datetime(2026, 12, 17, 12, 0, 30)          # jueves


def test_due_only_after_seen_and_on_chosen_days():
    assert S.due({**CFG, "last_seen": "2026-12-17T11:59:30"}, THU) == ("2026-12-17 12:00", [])
    assert S.due({**CFG, "last_seen": "2026-12-17T12:00:10"}, THU) == (None, [])
    sat = datetime(2026, 12, 19, 8, 0, 30)
    assert S.due({**CFG, "last_seen": "2026-12-19T07:59:00"}, sat) == (None, [])
    # recién prendido (sin last_seen): no recupera horarios viejos
    assert S.due(CFG, datetime(2026, 12, 17, 9, 0)) == (None, [])


def test_pending_waits_any_time_and_slots_merge():
    cfg = {**CFG, "pending": "2026-12-17 08:00", "last_seen": "2026-12-17T12:00:30"}
    assert S.due(cfg, datetime(2026, 12, 17, 15, 0)) == ("2026-12-17 08:00", [])


def test_server_off_late_slots_are_skipped():
    slot, missed = S.due({**CFG, "last_seen": "2026-12-17T07:00:00"}, datetime(2026, 12, 17, 13, 0))
    assert slot == "2026-12-17 12:00" and missed == ["2026-12-17 08:00"]
    slot, missed = S.due({**CFG, "last_seen": "2026-12-17T07:00:00"}, datetime(2026, 12, 17, 16, 0))
    assert slot is None and missed == ["2026-12-17 08:00", "2026-12-17 12:00"]


def test_next_slot_skips_weekend():
    assert S.next_slot(CFG, datetime(2026, 12, 18, 13, 0)) == "2026-12-21 08:00"     # viernes tarde → lunes


def test_clean_config():
    c = S.clean_config({"enabled": True, "times": ["8:00", "08:00", "25:00", "12:30"], "days": [1, "3", 9], "top": 9, "min_score": 3.7, "cap": "6"})
    assert c == {"enabled": True, "mode": "horario", "times": ["08:00", "12:30"], "days": [1, 3], "top": 5, "min_score": 3.7}
    assert [S.clean_config({"min_score": v})["min_score"] for v in (0, 1, "2.25", 9)] == [1.0, 1.0, 2.2, 5.0]
    with pytest.raises(ValueError):
        S.clean_config({"enabled": True, "times": [], "days": [1]})
    # cuando no hay trabajo: no hacen falta horarios, pero alguna propuesta tiene que aprobarse sola
    assert S.clean_config({"enabled": True, "mode": "libre", "times": [], "days": [], "top": 2})["mode"] == "libre"
    with pytest.raises(ValueError):
        S.clean_config({"enabled": True, "mode": "libre", "top": 0})


def test_changed_since():
    past = [{"date": 1000, "covered": {"t1": "done"}, "proposals": [{"decided": 900}]}]
    assert S.changed_since([], [], [])
    assert not S.changed_since(past, [{"id": "t1", "status": "done"}], [{"ts": 500, "subject": "x"}])
    assert S.changed_since(past, [{"id": "t2", "status": "ready"}], [])
    assert S.changed_since(past, [], [{"ts": 1500, "subject": "Arreglo"}])
    assert S.changed_since(past, [], [{"ts": 1500, "subject": "Rumbo del proyecto"}])   # un rumbo nuevo despierta al proyecto
    assert S.changed_since([{**past[0], "proposals": [{"decided": 2000}]}], [], [])


def test_pick_auto_respects_score_and_top():
    ranked = [{"n": i, "score": s, "status": "pending"} for i, s in enumerate([4.7, 4.0, 3.7, 3.5, 3.0])]
    ranked.insert(1, {"n": 9, "score": 5, "status": "pending", "carried": True})
    assert [p["n"] for p in S.pick_auto(ranked, 3, 3.5)] == [0, 1, 2]
    assert [p["n"] for p in S.pick_auto(ranked, 1, 3.5)] == [0]
    assert S.pick_auto(ranked, 3, 4.8) == []
    assert S.is_empty(0, ranked[2:], 4.8) and not S.is_empty(1, [], 4.8) and not S.is_empty(0, ranked, 3.5)


def test_rumbo_parse_render_roundtrip():
    base = "# Clima\n\nApp del clima.\n\n## Para el equipo\n- no tocar\n"
    r = {"objetivo": "App del clima de Valle Azul.", "prioridades": "", "fuera": "- nada nuevo sin pedirlo", "terminado": "- 5 ciudades"}
    t = R.render(base, r)
    assert "## Rumbo\n### Fuera de alcance\n- nada nuevo sin pedirlo" in t and t.endswith("## Para el equipo\n- no tocar\n")
    assert R.parse(t) == r
    assert R.render(t, r) == t
    assert R.render(t, {"objetivo": "App del clima."}) == base             # vaciar el rumbo deja el archivo como estaba
    assert "Fuera de alcance: - nada nuevo" in R.text_for_agents(r)


def test_run_auto_approves_best_saves_and_rests(monkeypatch, tmp_path):
    slug = "proyecto-auto"
    N.forget(slug)
    S.update(slug, **CFG, state="active", empty=1, history=[])
    people = [{"id": "default", "name": "Aurora", "main": True}, {"id": "dev", "name": "Dev"}, {"id": "maria", "name": "Maria"}]

    async def prepare(project, selected=None, auto=False):
        mt = M.Meeting(id="a1", project=project, project_name="Auto", people=people, auto=auto)
        return mt, [], None

    async def fake(messages, max_tokens=500, temperature=0.7):
        ask = messages[-1]["content"]
        who = messages[0]["content"].split(".")[0][4:]
        if "Ronda de ideas" in ask:
            ideas = [{"title": f"{who} idea {i}", "body": "hacer", "agent": "dev"} for i in range(2)]
            return json.dumps({"say": "ideas", "ideas": ideas})
        if "Puntuá" in ask:      # todas 4 salvo la segunda de cada uno (2)
            return json.dumps({"votes": [{"n": i, "score": 4 if i % 2 == 0 else 2} for i in range(4)]})
        return "nada nuevo"

    made, news = [], []

    async def assign(agent, title, body, opencode_model="", parent="", created_by="hmi", project=""):
        made.append((title, created_by, project))
        return {"id": f"t{len(made)}", "agent": agent, "title": title, "project": project}

    async def broadcast(msg):
        pass

    monkeypatch.setattr(L.projects, "exists", lambda s: s == slug)
    monkeypatch.setattr(L, "prepare", prepare)
    monkeypatch.setattr(M, "complete", fake)
    monkeypatch.setattr(M, "persona", lambda a, home=None: "")
    monkeypatch.setattr(L.team_actions, "assign_task", assign)
    monkeypatch.setattr(L.hub, "broadcast", broadcast)
    monkeypatch.setattr(L.team, "team", lambda: {})
    import hmi.team_requests as TR
    monkeypatch.setattr(TR, "add_news", news.append)

    asyncio.run(L.run_auto(slug, "2026-12-17 08:00"))
    assert [m[1:] for m in made] == [("reunion-auto", slug)] * 2          # solo las dos con 4 (las de 2 no llegan a 3,5)
    minute = N.load(slug)[-1]
    assert minute["auto"] and sum(p["status"] == "approved" and p["auto"] for p in minute["proposals"]) == 2
    cfg = S.get(slug)
    assert cfg["empty"] == 0 and cfg["state"] == "active"
    assert "2 tareas creadas" in cfg["history"][-1]["text"]
    assert news and "se crearon 2 tareas" in news[0]
    assert L.current is None
    N.forget(slug)


def test_tick_waits_when_busy_then_skips_without_news(monkeypatch):
    slug = "proyecto-reloj"
    S.update(slug, **CFG, state="active", empty=0, history=[], pending=None, last_seen="2026-12-17T11:59:00")
    monkeypatch.setattr(S, "team_busy", lambda: "esperando que terminen 1 tarea")
    import hmi.projects as P
    import hmi.team as T
    monkeypatch.setattr(P, "exists", lambda s: True)
    monkeypatch.setattr(P, "history", lambda s, n=20: [])
    monkeypatch.setattr(T, "tasks", lambda home=None, limit=40: [{"id": "t1", "status": "done", "project": slug}])
    monkeypatch.setattr(N, "load", lambda s: [{"date": 1, "covered": {"t1": "done"}, "proposals": []}])
    ran = []

    async def run_auto(s, slot):
        ran.append(slot)
    monkeypatch.setattr(L, "run_auto", run_auto)

    asyncio.run(S.tick(datetime(2026, 12, 17, 12, 0, 30)))
    cfg = S.get(slug)
    assert cfg["pending"] == "2026-12-17 12:00" and "1 tarea" in cfg["waiting"] and not ran
    # 12:40: el equipo se liberó, pero no pasó nada desde la última reunión → se saltea sin usar el modelo
    monkeypatch.setattr(S, "team_busy", lambda: "")
    asyncio.run(S.tick(datetime(2026, 12, 17, 12, 40)))
    cfg = S.get(slug)
    assert cfg["pending"] is None and not ran and "salteada: sin novedades" in cfg["history"][-1]["text"]
    # algo cambió (tarea nueva) → corre la reunión del horario siguiente
    monkeypatch.setattr(T, "tasks", lambda home=None, limit=40: [{"id": "t2", "status": "ready", "project": slug}])
    S.update(slug, state="resting")
    asyncio.run(S.tick(datetime(2026, 12, 18, 8, 0, 20)))
    assert ran == ["2026-12-18 08:00"] and S.get(slug)["state"] == "active"
    assert "se despertó" in S.get(slug)["history"][-1]["text"]



def test_schedule_writes_from_two_processes_do_not_lose_changes(tmp_path, monkeypatch):
    """El reloj del HMI y el comando del agente escriben el mismo archivo: con el bloqueo, no se pisan."""
    import multiprocessing as mp
    monkeypatch.setattr(S, "_path", lambda: tmp_path / "s.json")
    S.update("p", **CFG)
    ctx = mp.get_context("spawn")
    procs = [ctx.Process(target=_bump, args=(str(tmp_path / "s.json"), f"t{i}")) for i in range(4)]
    for pr in procs:
        pr.start()
    for pr in procs:
        pr.join(20)
    hist = S.get("p")["history"]
    assert sorted(h["text"] for h in hist) == sorted(f"t{i}-{j}" for i in range(4) for j in range(5))


def _bump(path, tag):
    from pathlib import Path as P
    S._path = lambda: P(path)
    for j in range(5):
        S.note("p", f"{tag}-{j}")


def test_schedule_said_in_words_is_cleaned(monkeypatch, tmp_path):
    """«de lunes a viernes a las 9 y a las 3 de la tarde» → lo que devuelve el modelo se valida antes de mostrarlo."""
    monkeypatch.setattr(S, "_path", lambda: tmp_path / "s.json")

    async def fake(messages, max_tokens=300, temperature=0.1, read_timeout=120):
        assert "INICIO" in messages[0]["content"] and "de lunes a viernes" in messages[0]["content"]
        return '{"days": [0,1,2,3,4], "times": ["9:00", "15:00", "25:00", "x"], "top": 2, "min_score": null, "cap": null}'

    import hmi.llm as llm
    monkeypatch.setattr(llm, "complete", fake)
    cfg = asyncio.run(S.draft("de lunes a viernes a las 9 y a las 3 de la tarde", "p"))
    assert cfg == {"enabled": True, "mode": "horario", "times": ["09:00", "15:00"], "days": [0, 1, 2, 3, 4], "top": 2, "min_score": 3.5}
    with pytest.raises(ValueError):
        asyncio.run(S.draft("ok", "p"))


def _free_env(monkeypatch, slug, tasks, busy=""):
    import hmi.projects as P
    import hmi.team as T
    monkeypatch.setattr(S, "team_busy", lambda: busy)
    monkeypatch.setattr(P, "exists", lambda s: True)
    monkeypatch.setattr(P, "finished", lambda s: False)
    monkeypatch.setattr(P, "history", lambda s, n=20: [])
    monkeypatch.setattr(T, "tasks", lambda home=None, limit=40: tasks)
    ran = []

    async def run_auto(s, slot):
        if s == slug:                 # el reloj revisa todos los proyectos del archivo: solo cuenta este
            ran.append(slot)
    monkeypatch.setattr(L, "run_auto", run_auto)
    return ran


def test_free_mode_meets_when_the_project_runs_out_of_work(monkeypatch):
    slug = "proyecto-libre"
    S.update(slug, **{**CFG, "mode": "libre"}, state="active", empty=0, history=[], idle_since=None, waiting=None)
    t0 = datetime(2026, 12, 17, 10, 0, 0)
    # con una tarea en cola, no hay reunión
    ran = _free_env(monkeypatch, slug, [{"id": "t1", "status": "ready", "project": slug}])
    asyncio.run(S.tick(t0))
    assert not ran and not S.get(slug).get("idle_since")
    # sin trabajo (la bloqueada espera a una persona: no cuenta), pero otro proyecto trabajando → espera
    ran = _free_env(monkeypatch, slug, [{"id": "t1", "status": "done", "project": slug},
                                        {"id": "t2", "status": "blocked", "project": slug}], busy="esperando que terminen 1 tarea")
    asyncio.run(S.tick(t0))
    assert not ran and S.get(slug)["waiting"].startswith("esperando")
    # libre: primero anota desde cuándo, y a los 2 minutos se reúnen
    ran = _free_env(monkeypatch, slug, [{"id": "t1", "status": "done", "project": slug}])
    asyncio.run(S.tick(t0))
    assert not ran and S.get(slug)["idle_since"]
    asyncio.run(S.tick(datetime(2026, 12, 17, 10, 1, 0)))
    assert not ran
    asyncio.run(S.tick(datetime(2026, 12, 17, 10, 2, 30)))
    assert ran == ["2026-12-17 10:02"] and not S.get(slug)["idle_since"]


def test_free_mode_resting_does_not_loop_and_wakes_on_change(monkeypatch):
    slug = "proyecto-libre-reposo"
    S.update(slug, **{**CFG, "mode": "libre"}, state="resting", empty=0, history=[], idle_since=None)
    monkeypatch.setattr(N, "load", lambda s: [{"date": 100, "covered": {"t1": "done"}, "proposals": []}])
    ran = _free_env(monkeypatch, slug, [{"id": "t1", "status": "done", "project": slug}])
    for minute in range(0, 10, 2):                      # nada cambió: nunca se reúnen de nuevo
        asyncio.run(S.tick(datetime(2026, 12, 17, 10, minute)))
    assert not ran and S.get(slug)["state"] == "resting"
    # el usuario decidió algo y la tarea nueva ya terminó → se despierta
    ran = _free_env(monkeypatch, slug, [{"id": "t1", "status": "done", "project": slug},
                                        {"id": "t9", "status": "done", "project": slug}])
    asyncio.run(S.tick(datetime(2026, 12, 17, 11, 0)))
    assert S.get(slug)["state"] == "active" and "se despertó" in S.get(slug)["history"][-1]["text"]


def test_free_mode_meeting_without_new_tasks_rests(monkeypatch, tmp_path):
    """Una reunión del modo libre que no crea tareas deja el proyecto en reposo (si no, se repetiría cada 2 minutos)."""
    slug = "proyecto-libre-vacio"
    S.update(slug, **{**CFG, "mode": "libre"}, state="active", empty=0, history=[])
    people = [{"id": "default", "name": "Aurora", "main": True}, {"id": "dev", "name": "Dev"}]

    async def prepare(project, selected=None, auto=False):
        return M.Meeting(id="a2", project=project, project_name="Libre", people=people, auto=auto), [], None

    async def fake(messages, max_tokens=500, temperature=0.7):
        ask = messages[-1]["content"]
        if "Ronda de ideas" in ask:
            return json.dumps({"say": "ideas", "ideas": [{"title": "idea floja", "body": "x", "agent": "dev"}]})
        if "Puntuá" in ask:
            return json.dumps({"votes": [{"n": 0, "score": 2}]})
        return "nada nuevo"

    async def broadcast(msg):
        pass
    monkeypatch.setattr(L, "prepare", prepare)
    monkeypatch.setattr(M, "complete", fake)
    monkeypatch.setattr(M, "persona", lambda a, home=None: "")
    monkeypatch.setattr(L.hub, "broadcast", broadcast)
    monkeypatch.setattr(L.team, "team", lambda: {})
    monkeypatch.setattr(L, "_finished", lambda s: False)
    import hmi.team_requests as TR
    monkeypatch.setattr(TR, "add_news", lambda *a: None)
    asyncio.run(L.run_auto(slug, "2026-12-17 10:02"))
    cfg = S.get(slug)
    assert cfg["state"] == "resting" and "esperan tu decisión" in cfg["history"][-1]["text"]
    N.forget(slug)


def test_a_low_bar_lets_weak_ideas_in_but_not_repeated_ones():
    p = lambda n, score, **k: {"n": n, "score": score, "status": "pending", **k}      # noqa: E731
    ranked = [p(0, 3.2, similar={"title": "x"}), p(1, 2.0), p(2, 1.5, similar={"title": "x"}), p(3, 1.4), p(4, 1.4, carried=True)]
    assert [x["n"] for x in S.pick_auto(ranked, 5, 1)] == [0, 1, 3]
    assert [x["n"] for x in S.pick_auto(ranked, 5, 3)] == [0]
