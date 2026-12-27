"""Rendimiento del equipo: cómo le fue a cada agente con sus tareas y qué convendría hacer.

Sale del libro de consumo (usage.py), que guarda cada ejecución aunque después se borre la tarea. No hay un puntaje
único a propósito: programar y revisar no se miden igual, así que solo se comparan agentes del mismo rol, y con pocas
tareas (`few`) no se compara."""

from __future__ import annotations

import statistics
import time

from . import usage

ENOUGH = usage.ENOUGH        # tareas para que una comparación diga algo
NEW = 7                      # días: a un agente recién creado no se le reclama que no trabajó
IDLE = 14                    # días sin una tarea
LOADED = 3                   # tareas listas esperando al mismo agente
GAP = 15                     # puntos de diferencia para que valga la pena decirlo
QUEUED = ("ready", "todo")


def agents(runs, start: int = 0) -> dict[str, dict]:
    """Por agente, desde `start`. `runs`: todas las ejecuciones en orden (hacen falta las viejas para saber cuál fue la primera)."""
    first: dict[str, str] = {}
    out: dict[str, dict] = {}
    for r in runs:
        if not r["agent"] or not r["result"] or r["result"] == "en curso":     # «»: la cortó una persona o un reinicio
            continue
        a = out.setdefault(r["agent"], {"done": set(), "tried": 0, "first": 0, "stuck": 0, "minutes": [], "last": 0, "ever": 0})
        ok, end = r["result"] == "ok", r["ended"] or r["started"]
        is_first = first.setdefault(r["task"], r["id"]) == r["id"]
        a["last"] = max(a["last"], end)
        a["ever"] += ok
        if end < start:
            continue
        a["tried"] += is_first
        a["first"] += is_first and ok
        a["stuck"] += not ok
        if ok:
            a["done"].add(r["task"])
            if r["ended"]:
                a["minutes"].append((r["ended"] - r["started"]) / 60)
    for a in out.values():
        a["done"] = len(a["done"])
        a["minutes"] = round(statistics.median(a["minutes"]), 1) if a["minutes"] else None
        a["few"] = a["tried"] < ENOUGH
    return out


def _rate(a: dict | None) -> int | None:
    return round(100 * a["first"] / a["tried"]) if a and not a["few"] else None


def advice(people: list[dict], tasks: list[dict], stats: dict[str, dict], ages: dict[str, float], now: float) -> list[dict]:
    """Qué convendría mirar, lo más urgente primero: [{"kind", "agent", …}]. El texto lo pone la pantalla."""
    crew = [p for p in people if not p.get("main")]
    queue = {p["id"]: sum(t["assignee"] == p["id"] and t["status"] in QUEUED and not t.get("waits") and not t.get("paused") for t in tasks) for p in crew}
    open_ = {t["assignee"] for t in tasks if t["status"] not in ("done", "archived")}
    out = []
    for p in crew:
        runs = p.get("runs") or {}
        if runs.get("state") == "bad":
            out.append({"kind": "model_bad", "agent": p["id"], "why": runs.get("note") or ""})
        elif runs.get("state") == "sub":
            out.append({"kind": "model_sub", "agent": p["id"], "wants": runs.get("wants") or "", "model": runs.get("model") or "", "why": runs.get("why") or ""})
    for p in crew:
        if queue[p["id"]] >= LOADED:
            free = [q for q in crew if q["id"] != p["id"] and q["class"] == p["class"] and q["class"] != "custom" and q["id"] not in open_
                    and (q.get("runs") or {}).get("state") != "bad"]
            if free:
                out.append({"kind": "loaded", "agent": p["id"], "n": queue[p["id"]], "to": free[0]["id"]})
    for p in crew:
        mine = _rate(stats.get(p["id"]))
        peers = [(r, q["id"]) for q in crew if q["class"] == p["class"] and q["class"] != "custom" and q["id"] != p["id"]
                 and (r := _rate(stats.get(q["id"]))) is not None]
        if mine is not None and peers and max(peers)[0] - mine >= GAP:
            best, who = max(peers)
            out.append({"kind": "peer", "agent": p["id"], "rate": mine, "to": who, "best": best})
    for p in crew:
        last = (stats.get(p["id"]) or {}).get("last") or 0
        if p["id"] in open_ or p.get("current"):
            continue
        if not last and ages.get(p["id"], 0) >= NEW:
            out.append({"kind": "never", "agent": p["id"]})
        elif last and now - last >= IDLE * 86400:
            out.append({"kind": "idle", "agent": p["id"], "days": int((now - last) // 86400)})
    return out


def _age(name: str) -> float:
    """Días desde que existe (el archivo más viejo de su ficha)."""
    from .team_actions import profile_dir
    try:
        times = [f.stat().st_mtime for f in profile_dir(name).iterdir() if f.is_file()]
    except OSError:
        return 0
    return (time.time() - min(times)) / 86400 if times else 0


def report(team: dict, days: int = 30, tz: int = 0) -> dict:
    """Lo que muestran Rendimiento (en el período) y Consejos (siempre con los últimos 30 días)."""
    usage.sync()
    now = time.time()
    with usage._lock, usage._db() as con:
        runs = [dict(r) for r in con.execute("SELECT * FROM corrida ORDER BY started").fetchall()]
    start = int(now) - days * 86400 if days else 0
    finished: dict[str, int] = {}                       # cada tarea cuenta una vez, el día en que quedó hecha
    for r in runs:
        if r["result"] == "ok":
            finished[r["task"]] = r["ended"] or r["started"]
    rows = [{"at": at, "input": 1, "output": 0} for at in finished.values() if at >= start]
    series = usage._series(rows, tz, days, min((r["started"] for r in runs), default=0))
    ids = [p["id"] for p in team["profiles"] if not p.get("main")]
    return {"days": days, "agents": agents(runs, start), "done": len(rows),
            "series": {"step": series["step"], "points": [{"day": p["day"], "n": p["input"]} for p in series["points"]]},
            "advice": advice(team["profiles"], team["tasks"], agents(runs, int(now) - 30 * 86400), {i: _age(i) for i in ids}, now)}
