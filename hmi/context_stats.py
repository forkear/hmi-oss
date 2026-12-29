"""Cómo anduvieron las tareas con cada contexto de OpenCode, y cuál conviene (Más → Servidores → un modelo).

Por cada ejecución de una tarea del kanban: quién, cuánto tardó, cómo terminó (al primer intento, bloqueada,
cortada por bucle, falló), hasta dónde llegó la conversación de OpenCode (el pedido más grande de las sesiones que
corrió en esa carpeta durante la ejecución) y qué contexto estaba elegido en ese momento (context_limits guarda la
fecha de cada cambio).

Todo en solo lectura: kanban.db y la base de OpenCode.
"""

from __future__ import annotations

import json
import logging
import math
import re
import sqlite3
import statistics
import time
from pathlib import Path

from . import context_limits
from .config import settings

log = logging.getLogger("hmi.context_stats")

DAYS = 90
ENOUGH = 8                              # tareas para poder comparar
TRY = (32, 48, 64, 80, 96, 128, 192, 256)      # K
_cache: dict = {"at": 0.0, "key": None, "rows": []}


def _ro(path: Path) -> sqlite3.Connection | None:
    if not path.is_file():
        return None
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=3)
        con.row_factory = sqlite3.Row
        return con
    except sqlite3.Error:
        return None


def _opencode_dbs() -> list[Path]:
    from . import sandbox
    return [p for p in (sandbox.opencode_data_dir() / "opencode.db", Path.home() / ".local/share/opencode/opencode.db")
            if p.is_file()]


def outcome_of(status: str, outcome: str, text: str) -> str:
    if re.search("Detenida automáticamente|Stopped automatically", text or ""):
        return "bucle"
    if outcome == "completed" or status == "done":
        return "ok"
    if status == "blocked" or outcome == "blocked":
        return "bloqueada"
    if status in ("running", "claimed"):
        return "en curso"
    return "falló"            # timed_out, crashed, gave_up, reclaimed…


def _opencode_peak(cons: list[sqlite3.Connection], workdir: str, start: float, end: float) -> tuple[int | None, str]:
    """El pedido más grande que le llegó a OpenCode en esa carpeta durante la ejecución, y con qué modelo."""
    if not workdir:
        return None, ""
    best, model = 0, ""
    for con in cons:
        try:
            rows = con.execute(
                "SELECT m.data FROM message m JOIN session s ON s.id = m.session_id "
                "WHERE s.directory = ? AND m.time_created BETWEEN ? AND ?",
                (workdir, int(start * 1000), int(end * 1000))).fetchall()
        except sqlite3.Error:
            continue
        for (data,) in rows:
            try:
                d = json.loads(data)
            except ValueError:
                continue
            if d.get("role") != "assistant":
                continue
            tk = d.get("tokens") or {}
            n = int(tk.get("input") or 0) + int((tk.get("cache") or {}).get("read") or 0)
            if n > best:
                best = n
                model = f"{d.get('providerID') or ''}/{d.get('modelID') or ''}".strip("/")
    return (best or None), model


def runs(days: int = DAYS) -> list[dict]:
    """Las ejecuciones de los últimos `days` días, con su resultado y su contexto. Cacheado 2 min."""
    kb = settings.hermes_home / "kanban.db"
    try:
        key = (kb.stat().st_mtime, days)
    except OSError:
        return []
    if _cache["key"] == key and time.time() - _cache["at"] < 120:
        return _cache["rows"]
    con = _ro(kb)
    if con is None:
        return []
    since = time.time() - days * 86400
    oc = [c for c in (_ro(p) for p in _opencode_dbs()) if c is not None]
    out = []
    try:
        rows = con.execute(
            "SELECT r.id, r.task_id, r.profile, r.status, r.outcome, r.started_at, r.ended_at, r.summary, r.error, "
            "t.title, t.workspace_kind, t.workspace_path FROM task_runs r JOIN tasks t ON t.id = r.task_id "
            "WHERE r.started_at >= ? ORDER BY r.id", (since,)).fetchall()
        for r in rows:
            start = float(r["started_at"] or 0)
            end = float(r["ended_at"] or time.time())
            work = r["workspace_path"] if r["workspace_kind"] == "dir" else ""
            oc_peak, oc_model = _opencode_peak(oc, work, start, end)
            out.append({
                "run": r["id"], "task": r["task_id"], "title": r["title"], "agent": r["profile"],
                "started": int(start), "minutes": round((end - start) / 60, 1),
                "result": outcome_of(r["status"] or "", r["outcome"] or "", f"{r['summary'] or ''} {r['error'] or ''}"),
                "opencode_peak": oc_peak, "opencode_model": oc_model,
                "opencode_limit": context_limits.value_at("opencode", oc_model, start) if oc_model else None,
                "server": context_limits.server_at(start),
                # la pausó una persona o la cortó un reinicio: no dice nada del modelo
                "cut": (r["outcome"] or r["status"] or "") in ("reclaimed", "scheduled"),
            })
    except sqlite3.Error as e:
        log.warning("estadísticas: %s", e)
    finally:
        con.close()
        for c in oc:
            c.close()
    _cache.update(at=time.time(), key=key, rows=out)
    return out


def _sure(ok: int, n: int) -> float:
    """Cuántas salen bien, tirando para abajo si son pocas (límite inferior de Wilson): 3 de 3 no le gana a 90 de 100."""
    if not n:
        return 0.0
    p, z = ok / n, 1.0
    return (p + z * z / (2 * n) - z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))) / (1 + z * z / n)


def advice(days: int = DAYS) -> dict[str, dict]:
    """Por modelo de OpenCode: cómo le fue con cada contexto, cuál conviene y cuál falta probar.

    {modelo: {"now", "tried": [{"value", "runs", "ok", "loops", "minutes", "peak", "current", "best", "few"}],
              "best": contexto que mejor anduvo (None si todavía no se puede decir), "next": uno para probar}}"""
    note = context_limits.server_at(time.time())
    # si se anotó un cambio en el servidor (cuantización, temperatura…), lo de antes ya no compara
    rows = [r for r in runs(days) if r["result"] != "en curso" and not r["cut"] and r["opencode_model"] and r["server"] == note]
    out = {}
    for m in context_limits.opencode_models():
        own = m["original"] or m["server"]
        now = m["value"] or own
        groups: dict[int, list[dict]] = {}
        for r in rows:
            if r["opencode_model"] == m["model"] and (r["opencode_limit"] or own):
                groups.setdefault(r["opencode_limit"] or own, []).append(r)
        tried = []
        for value, rs in sorted(groups.items()):
            peaks = [r["opencode_peak"] for r in rs if r["opencode_peak"]]
            tried.append({"value": value, "runs": len(rs), "ok": sum(r["result"] == "ok" for r in rs),
                          "loops": sum(r["result"] == "bucle" for r in rs), "minutes": round(statistics.median(r["minutes"] for r in rs), 1),
                          "peak": int(statistics.median(peaks)) if peaks else None, "current": value == now, "few": len(rs) < ENOUGH})
        usable = [t for t in tried if not t["few"] and t["value"] <= m["max"]]
        best = max(usable, key=lambda t: (round(_sure(t["ok"], t["runs"]), 2), -t["minutes"]), default=None)
        for t in tried:
            t["best"] = t is best
        out[m["model"]] = {"now": now, "tried": tried, "best": best["value"] if best else None, "enough": ENOUGH,
                           "next": _next(best, {t["value"] for t in usable}, m["max"])}
    return out


def _next(best: dict | None, done: set[int], top: int) -> int | None:
    """Otro contexto para probar: el vecino del mejor. Si se traba, primero uno más chico; si anda bien, uno más grande."""
    if not best:
        return None
    grid = [k * 1024 for k in TRY if k * 1024 <= top and all(abs(k * 1024 - d) > d / 8 for d in done)]
    less = max((g for g in grid if g < best["value"]), default=None)
    more = min((g for g in grid if g > best["value"]), default=None)
    return (less or more) if best["ok"] < 0.9 * best["runs"] else (more or less)
