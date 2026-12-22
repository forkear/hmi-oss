"""Cómo anduvieron las tareas con cada memoria de trabajo (contexto): las estadísticas de "Ajustes del equipo".

Por cada ejecución de una tarea del kanban: quién, cuánto tardó, cómo terminó (al primer intento, bloqueada,
cortada por bucle, falló), hasta dónde llegó la conversación del subagente (tokens del último pedido de su sesión
de Hermes) y la de OpenCode (el pedido más grande de las sesiones que corrió en esa carpeta durante la ejecución),
y qué memoria estaba elegida en ese momento (context_limits guarda la fecha de cada cambio).

Todo en solo lectura: kanban.db, el state.db de cada perfil y la base de OpenCode.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import statistics
import time
from pathlib import Path

from . import context_limits
from .config import settings

log = logging.getLogger("hmi.context_stats")

DAYS = 30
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


def _agent_peak(profile: str, session: str) -> int | None:
    con = _ro(settings.hermes_home / "profiles" / profile / "state.db")
    if con is None or not session:
        return None
    try:
        r = con.execute("SELECT model, model_config FROM sessions WHERE id = ?", (session,)).fetchone()
        if not r:
            return None
        anchor = (json.loads(r["model_config"] or "{}") or {}).get("_usage_anchor") or {}
        return int(anchor.get("prompt_tokens") or 0) or None
    except (sqlite3.Error, ValueError):
        return None
    finally:
        con.close()


def _agent_model(profile: str, session: str) -> str:
    """Nodo + modelo con que trabajó el subagente en esa sesión (la clave de la memoria de trabajo, nodes.key_for)."""
    con = _ro(settings.hermes_home / "profiles" / profile / "state.db")
    if con is None or not session:
        return ""
    try:
        r = con.execute("SELECT model, model_config FROM sessions WHERE id = ?", (session,)).fetchone()
        if not r or not r["model"]:
            return ""
        route = (json.loads(r["model_config"] or "{}") or {}).get("_context_route") or {}
        from .nodes import key_for
        return key_for(str(route.get("base_url") or ""), str(r["model"]))
    except (sqlite3.Error, ValueError):
        return ""
    finally:
        con.close()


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
            "r.metadata, t.title, t.workspace_kind, t.workspace_path FROM task_runs r JOIN tasks t ON t.id = r.task_id "
            "WHERE r.started_at >= ? ORDER BY r.id", (since,)).fetchall()
        for r in rows:
            meta = {}
            try:
                meta = json.loads(r["metadata"] or "{}") or {}
            except ValueError:
                pass
            session = meta.get("worker_session_id") or ""
            if not session:
                ev = con.execute("SELECT payload FROM task_events WHERE task_id = ? AND run_id = ? AND kind = 'owner_admitted' "
                                 "ORDER BY id DESC LIMIT 1", (r["task_id"], r["id"])).fetchone()
                try:
                    session = ((json.loads(ev["payload"]) or {}).get("session_id") or "") if ev else ""
                except (ValueError, TypeError):
                    session = ""
            start = float(r["started_at"] or 0)
            end = float(r["ended_at"] or time.time())
            work = r["workspace_path"] if r["workspace_kind"] == "dir" else ""
            oc_peak, oc_model = _opencode_peak(oc, work, start, end)
            model = _agent_model(r["profile"] or "", session)
            out.append({
                "run": r["id"], "task": r["task_id"], "title": r["title"], "agent": r["profile"],
                "started": int(start), "minutes": round((end - start) / 60, 1),
                "result": outcome_of(r["status"] or "", r["outcome"] or "", f"{r['summary'] or ''} {r['error'] or ''}"),
                "agent_peak": _agent_peak(r["profile"] or "", session), "agent_model": model,
                "agent_limit": context_limits.value_at("agents", model, start) if model else None,
                "opencode_peak": oc_peak, "opencode_model": oc_model,
                "opencode_limit": context_limits.value_at("opencode", oc_model, start) if oc_model else None,
                "server": context_limits.server_at(start),
            })
    except sqlite3.Error as e:
        log.warning("estadísticas: %s", e)
    finally:
        con.close()
        for c in oc:
            c.close()
    _cache.update(at=time.time(), key=key, rows=out)
    return out


def _median(xs: list) -> int | None:
    xs = [x for x in xs if x]
    return int(statistics.median(xs)) if xs else None


def _config_at(history: list[dict], ts: float) -> dict:
    """La configuración completa que regía en ese momento: memoria por modelo (subagentes y OpenCode) y la última nota
    del servidor. Lo que nunca se tocó no aparece (usa lo del modelo)."""
    cfg = {"agents": {}, "opencode": {}, "server": ""}
    for h in history:
        if h["at"] > ts:
            break
        if h.get("kind") == "server":
            cfg["server"] = h.get("note") or "cambio en el servidor"
        elif h.get("kind") in ("agents", "opencode"):
            if h.get("value"):
                cfg[h["kind"]][h["model"]] = h["value"]
            else:
                cfg[h["kind"]].pop(h["model"], None)
    return cfg


def _k(n) -> str:
    return f"{round(n / 1024)}K" if n else "—"


def config_label(cfg: dict) -> dict:
    """Textos cortos de una configuración: {"agents", "opencode", "server"}."""
    def one(d: dict) -> str:
        vals = sorted(set(d.values()))
        return " / ".join(_k(v) for v in vals) if vals else "la del modelo"
    return {"agents": one(cfg["agents"]), "opencode": one(cfg["opencode"]), "server": cfg["server"] or "como venía"}


def summary(days: int = DAYS) -> list[dict]:
    """Períodos de configuración, del más nuevo al más viejo. Cada cambio (slider o servidor) abre uno; cada tarea
    cuenta en el período en que empezó. El primero es el actual ("current"). Períodos vacíos y sin cambios reales
    respecto del anterior se juntan."""
    history = sorted(context_limits.load()["history"], key=lambda h: h["at"])
    since = time.time() - days * 86400
    cuts = [h["at"] for h in history]
    # períodos: [inicio, fin) con su configuración; se funden los que quedaron con la misma configuración
    periods: list[dict] = []
    starts = [0] + cuts
    for i, start in enumerate(starts):
        cfg = _config_at(history, start)
        end = starts[i + 1] if i + 1 < len(starts) else None
        if periods and periods[-1]["config"] == cfg:
            periods[-1]["until"] = end
            continue
        periods.append({"config": cfg, "since": start, "until": end})
    all_runs = [r for r in runs(days) if r["result"] != "en curso"]
    out = []
    for i, per in enumerate(periods):
        rs = [r for r in all_runs if r["started"] >= per["since"] and (per["until"] is None or r["started"] < per["until"])]
        current = i == len(periods) - 1
        if not rs and not current:
            continue
        n = len(rs)
        out.append({
            "current": current, "label": config_label(per["config"]),
            "since": max(per["since"], int(since)) if per["since"] else (min(r["started"] for r in rs) if rs else None),
            "until": per["until"], "runs": n,
            "ok": sum(r["result"] == "ok" for r in rs), "loops": sum(r["result"] == "bucle" for r in rs),
            "blocked": sum(r["result"] == "bloqueada" for r in rs), "failed": sum(r["result"] == "falló" for r in rs),
            "minutes": round(statistics.mean(r["minutes"] for r in rs), 1) if rs else None,
            "agent_peak": _median([r["agent_peak"] for r in rs]),
            "opencode_peak": _median([r["opencode_peak"] for r in rs]),
            # una marca por ejecución, en orden, para la tira de colores
            "timeline": [{"r": r["result"], "a": r["agent"], "t": r["title"][:80], "m": r["minutes"], "at": r["started"]}
                         for r in rs][-150:],
        })
    out.reverse()
    return out


def by_node(days: int = DAYS) -> list[dict]:
    """Cómo anduvieron las tareas en cada servidor + modelo: para comparar hardware (más tareas primero)."""
    from .nodes import listing, node_id, short_model
    names = {node_id(n.url): n.name for n in listing()}
    groups: dict[str, list[dict]] = {}
    for r in runs(days):
        if r["result"] == "en curso" or not r.get("agent_model"):
            continue
        groups.setdefault(r["agent_model"], []).append(r)
    out = []
    for key, rs in groups.items():
        node, _, model = key.partition("::") if "::" in key else ("", "", key)
        n = len(rs)
        out.append({"key": key, "node": names.get(node, node or "?"), "model": short_model(model), "runs": n,
                    "ok": sum(r["result"] == "ok" for r in rs), "loops": sum(r["result"] == "bucle" for r in rs),
                    "minutes": round(statistics.mean(r["minutes"] for r in rs), 1),
                    "agents": sorted({r["agent"] for r in rs})})
    return sorted(out, key=lambda g: -g["runs"])
