"""Cuánto falta para que arranque una tarea que espera, según lo que suelen tardar las de cada agente.

Es una idea, no una promesa: se redondea de a 5 minutos, y cuando no hay de dónde sacarla no se dice nada."""

from __future__ import annotations

import logging
import math
import time

from .i18n import T

log = logging.getLogger("hmi")

FEW = 5                         # con menos tareas terminadas que estas, vale lo que tarda el equipo en general
DAYS = 60
LONG = 90                       # de ahí en más, decir los minutos es prometer de más
_known: tuple[float, dict] = (0.0, {})


def usual() -> dict[str, tuple[float, float]]:
    """{agente: (lo que suele tardar, lo que tarda cuando tarda)} en minutos; "" = el equipo entero."""
    global _known
    if time.time() - _known[0] < 300:
        return _known[1]
    from . import usage
    took: dict[str, list[float]] = {}
    try:
        with usage._db() as con:
            for agent, start, end in con.execute("SELECT agent, started, ended FROM corrida WHERE result = 'ok' AND ended IS NOT NULL AND started > ?",
                                                 (int(time.time()) - DAYS * 86400,)):
                for k in (agent, ""):
                    took.setdefault(k, []).append((end - start) / 60)
    except Exception:  # noqa: BLE001 — sin historial no se estima
        log.exception("espera: no pude leer cuánto tardan las tareas")
    out = {k: (sorted(v)[len(v) // 2], sorted(v)[int(len(v) * 0.8)]) for k, v in took.items() if len(v) >= FEW}
    _known = (time.time(), out)
    return out


def left(times: tuple[float, float] | None, since: float, now: float) -> float | None:
    """Minutos que le quedan a la que está trabajando (None = ya pasó lo habitual: no se puede saber)."""
    if not times:
        return None
    gone = (now - since) / 60
    return next((t - gone for t in times if t > gone), None)


def starts(ready: list[dict], waiting: dict[str, dict], working: list[dict], now: float, times: dict | None = None) -> dict[str, float]:
    """{tarea: minutos hasta que arranque} de las que esperan, en el orden de la cola.
    waiting: {tarea: {"by": "agent" | "place" | "", "url"}}; working: [{"agent", "node", "started"}]."""
    times = usual() if times is None else times
    of = lambda a: times.get(a) or times.get("")  # noqa: E731
    free: dict[str, float | None] = {}                   # cuándo se libera cada agente
    room: dict[str, list[float | None]] = {}             # y cada lugar de cada servidor
    for j in working:
        free[j["agent"]] = left(of(j["agent"]), j["started"], now)
        room.setdefault(j["node"], []).append(free[j["agent"]])
    out = {}
    for t in ready:
        a, w = t["assignee"], waiting.get(t["id"])
        typical = of(a)
        if w is None:                                    # arranca ya
            free[a] = typical[0] if typical else None
            continue
        if not w.get("by"):                              # espera algo que no depende del tiempo (su modelo)
            continue
        if w["by"] == "agent":
            at = free.get(a)
        else:
            places = sorted((x for x in room.get(w.get("url") or "", []) if x is not None))
            at = max(places[0], free.get(a) or 0) if places else None
            if places:                                   # el que sigue en la fila espera al próximo lugar
                room[w["url"]].remove(places[0])
                room[w["url"]].append(at + typical[0] if typical else None)
        if at is not None:
            out[t["id"]] = at
        free[a] = at + typical[0] if at is not None and typical else None
    return out


def text(minutes: float | None) -> str:
    if minutes is None:
        return ""
    if minutes > LONG:
        return T("falta más de una hora y media")
    return T("arranca en unos {0} min", max(5, math.ceil(minutes / 5) * 5))
