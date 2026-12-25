"""Con qué modelo trabajó cada agente y por qué cambió (Equipo → agente → Seguimiento).

Se anota solo cuando algo cambia, en la base del consumo (tabla `modelo`): `chosen` es el que tiene elegido y `model`
con el que trabaja; si son distintos, otro lo está reemplazando. `kind` dice por qué:
  start   como estaba cuando se empezó a anotar
  choice · asked · spread · default   lo cambió una persona: ella misma, por el agente principal, con «repartir» o al
          cambiar el predeterminado (`who`: su usuario, si se sabe)
  task    la tarea pide un modelo propio
  quota · limit · balance · key · context · down   el elegido no atiende (model_down.py); `why`, con sus palabras
  back    volvió al elegido
  none    no había con qué seguir: la tarea paró
De antes de que esto existiera queda el consumo, que dice qué modelo contestó pero no el motivo (kind "past").
"""

from __future__ import annotations

import logging
import sqlite3
import time

from . import usage

log = logging.getLogger("hmi.model_log")

HUMAN = ("choice", "asked", "spread", "default")
MOST = 200                    # cambios que viajan a la pantalla

_SCHEMA = """
CREATE TABLE IF NOT EXISTS modelo (id INTEGER PRIMARY KEY, at REAL NOT NULL, agent TEXT NOT NULL, chosen TEXT NOT NULL,
  model TEXT NOT NULL, kind TEXT NOT NULL, why TEXT NOT NULL, task TEXT NOT NULL, who TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS modelo_agente ON modelo (agent, at);
"""


def _last(con, agent: str) -> dict | None:
    r = con.execute("SELECT * FROM modelo WHERE agent = ? ORDER BY id DESC LIMIT 1", (agent,)).fetchone()
    return dict(r) if r else None


def _write(agent: str, decide) -> None:
    """Anota lo que devuelva decide(lo último anotado); None = no cambió nada. Sin historial se trabaja igual."""
    try:
        with usage._lock, usage._db() as con:
            con.executescript(_SCHEMA)
            new = decide(_last(con, agent))
            if new:
                row = {"why": "", "task": "", "who": "", **new}
                con.execute("INSERT INTO modelo (at, agent, chosen, model, kind, why, task, who) VALUES (?,?,?,?,?,?,?,?)",
                            (time.time(), agent, row["chosen"], row["model"], row["kind"], row["why"][:400], row["task"], row["who"]))
    except (sqlite3.Error, OSError) as e:
        log.warning("no pude anotar el modelo de %s: %s", agent, e)


def seed(agent: str, chosen: str) -> None:
    """El punto de partida, si todavía no hay nada anotado."""
    if chosen:
        _write(agent, lambda last: None if last else {"chosen": chosen, "model": chosen, "kind": "start"})


def chose(agent: str, before: str, after: str, how: str = "choice", who: str = "") -> None:
    """Alguien le cambió el modelo. Vale desde su próxima tarea."""
    if not after or before == after:
        return
    if before:
        seed(agent, before)
    _write(agent, lambda last: {"chosen": after, "model": after, "kind": how, "who": who})


def started(agent: str, task: str, own: str, wanted: str, model: str, kind: str = "", why: str = "") -> None:
    """Empieza una tarea con `model`. own: el elegido del agente; wanted: el que pide la tarea (casi siempre, el mismo)."""
    def decide(last: dict | None) -> dict | None:
        if last and last["model"] == model and last["chosen"] == own and last["kind"] != "none":
            return None
        row = {"chosen": own, "model": model, "task": task}
        if model != wanted:
            return {**row, "kind": kind or "down", "why": why}
        if model != own:
            return {**row, "kind": "task"}
        if last is None:
            return {**row, "kind": "start"}
        return {**row, "kind": "back" if last["chosen"] == own else "choice"}      # lo cambiaron por fuera de la app
    _write(agent, decide)


def switched(agent: str, task: str, own: str, model: str, kind: str, why: str) -> None:
    """A mitad de una tarea siguió con `model`."""
    _write(agent, lambda last: {"chosen": own, "model": model, "kind": kind or "down", "why": why, "task": task})


def stopped(agent: str, task: str, own: str, model: str, why: str) -> None:
    """No hay con qué seguir. Reintentarla y que pase lo mismo no es un cambio nuevo."""
    def decide(last: dict | None) -> dict | None:
        if last and (last["kind"], last["task"], last["model"], last["why"]) == ("none", task, model, why[:400]):
            return None
        return {"chosen": own, "model": model, "kind": "none", "why": why, "task": task}
    _write(agent, decide)


# ---------------------------------------------------------------- lectura

def _past(rows: list[dict], before: float) -> list[dict]:
    """Los tramos de antes de anotar los cambios, por el modelo que contestó cada pedido."""
    out: list[dict] = []
    for r in rows:
        if r["at"] >= before:
            break
        if not out or out[-1]["model"] != r["model"]:
            out.append({"at": r["at"], "chosen": "", "model": r["model"], "kind": "past", "why": "", "task": r["task"], "who": ""})
    return out


def report(agent: str, days: int = 30) -> dict:
    """{"items": del más nuevo al más viejo, "models": lo que usó cada uno en el período, "order": sus colores}."""
    from . import nodes, team
    usage.sync()
    now = time.time()
    since = now - days * 86400 if days else 0
    with usage._lock, usage._db() as con:
        con.executescript(_SCHEMA)
        noted = [dict(r) for r in con.execute("SELECT * FROM modelo WHERE agent = ? ORDER BY id", (agent,))]
        used = [dict(r) for r in con.execute("SELECT at, model, task, input + output AS tokens, calls FROM uso "
                                             "WHERE agent = ? AND kind = 'task' ORDER BY at", (agent,))]
        titles = {r["task"]: r["title"] for r in con.execute("SELECT task, title FROM corrida WHERE agent = ?", (agent,))}
    steps = _past(used, int(noted[0]["at"]) if noted else now + 1) + noted
    if len(steps) > len(noted) and noted and noted[0]["kind"] == "start" and steps[len(steps) - len(noted) - 1]["model"] == noted[0]["model"]:
        # venía con el mismo: no es un cambio, pero desde acá se sabe cuál tiene elegido
        steps[len(steps) - len(noted) - 1]["chosen"] = noted[0]["chosen"]
        steps.pop(len(steps) - len(noted))
    i = 0
    for k, s in enumerate(steps):
        s["until"] = steps[k + 1]["at"] if k + 1 < len(steps) else None
        s["calls"] = s["tokens"] = 0
        end = int(s["until"]) if s["until"] is not None else now + 60           # el consumo se guarda en segundos enteros
        while i < len(used) and used[i]["at"] < end:
            if used[i]["model"] == s["model"]:
                s["calls"] += used[i]["calls"]
                s["tokens"] += used[i]["tokens"]
            i += 1
    order: list[str] = []                      # el color sigue al modelo, sin importar el período
    for m in [r["model"] for r in used] + [s["model"] for s in steps]:
        if m not in order:
            order.append(m)
    urls, servers = team.provider_urls(), usage._server_names()

    def place(model: str) -> dict:
        pid = model.partition("/")[0]
        local = bool(urls.get(pid)) and not nodes.outside(urls[pid])
        return {"name": nodes.short_model(model), "local": local, "server": servers.get(pid, "") if pid in urls else ""}
    totals: dict[str, dict] = {}
    for r in used:
        if r["at"] >= since:
            t = totals.setdefault(r["model"], {"calls": 0, "tokens": 0})
            t["calls"] += r["calls"]
            t["tokens"] += r["tokens"]
    shown = [s for s in steps if s["until"] is None or s["until"] >= since][-MOST:]
    names = _people()
    items = [{"at": int(s["at"]), "until": int(s["until"]) if s["until"] else None, "kind": s["kind"], "why": s["why"], "model": s["model"],
              "side": bool(s["chosen"]) and s["model"] != s["chosen"], "chosen": nodes.short_model(s["chosen"]) if s["chosen"] else "",
              "task": s["task"], "title": titles.get(s["task"], ""), "who": names.get(s["who"], s["who"]),
              "calls": s["calls"], "tokens": s["tokens"], **place(s["model"])} for s in reversed(shown)]
    return {"agent": agent, "days": days, "order": order, "items": items, "since": int(noted[0]["at"]) if noted else None,
            "models": sorted(({"model": m, **t, **place(m)} for m, t in totals.items()), key=lambda t: -t["calls"])}


def _people() -> dict[str, str]:
    from .runtime import users
    try:
        return {u["username"]: u.get("name") or u["username"] for u in users.listing()}
    except Exception:  # noqa: BLE001 — sin nombres se muestra el usuario
        return {}
