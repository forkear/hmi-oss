"""Reuniones automáticas: el equipo se reúne solo, sin pantalla ni voz; queda la minuta y las mejores
propuestas se aprueban solas.

Dos modos:
- "horario": a las horas y días elegidos (reglas de abajo).
- "libre" (cuando no haya trabajo): apenas el proyecto se queda sin tareas para hacer y nadie trabaja, el
  equipo se reúne, vota, las mejores pasan a ser tareas, trabajan, y así hasta terminar el proyecto. Si una
  reunión no deja ninguna tarea nueva: sin propuestas, el proyecto queda terminado; con propuestas que no
  llegaron al puntaje, queda en reposo esperando tu decisión. Nunca se repite en bucle.

Sin tope de tareas por día: las frena el puntaje mínimo y "cuántas se aprueban solas" por reunión.

Reglas del modo horario:
- Un horario "toca" cuando pasa su hora en un día elegido. Si el equipo está ocupado (tareas trabajando en
  cualquier proyecto, el agente principal respondiendo u otra reunión), queda esperando y arranca apenas se
  libera, aunque tarde horas. Varios horarios esperando son una sola reunión.
- Si el servidor estaba apagado a esa hora, el horario se hace al volver solo si pasaron menos de 3 h.
- Antes de usar el modelo: si desde la última reunión no cambió nada (tareas, commits, decisiones), se saltea.
- Se aprueban solas las `top` mejores con puntaje ≥ `min_score`.
- Dos reuniones vacías seguidas (nada nuevo que contar y ninguna propuesta que llegue al mínimo) → "en reposo":
  no hay más reuniones hasta que algo cambie (entonces se despierta sola). "Apagada" la decide solo el usuario.

Configuración y estado en data/meeting-schedules.json (lo escribe la pantalla de Ajustes de cada proyecto).
"""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import json
import logging
import os
import re
import tempfile
import threading
import time
from datetime import datetime, timedelta

from .i18n import T
from .config import settings

log = logging.getLogger("hmi.meeting")

LATE = 3 * 3600                     # un horario perdido con el servidor apagado: se hace si pasaron menos de 3 h
EMPTY_TO_REST = 2
IDLE_WAIT = 120                     # modo libre: el proyecto lleva 2 min sin trabajo (deja que los flujos encolen lo suyo)
MODES = ("horario", "libre")
DEFAULTS = {"enabled": False, "mode": "horario", "times": ["08:00", "12:00"], "days": [0, 1, 2, 3, 4], "top": 3, "min_score": 3.5}
# tareas del proyecto que todavía son trabajo por hacer (las bloqueadas esperan a una persona: no cuentan)
TODO = ("running", "claimed", "ready", "todo", "triage", "review", "scheduled")
_lock = threading.Lock()
_TIME = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def _path():
    return settings.data_dir / "meeting-schedules.json"


@contextlib.contextmanager
def _locked():
    """Leer-modificar-escribir de a uno, también entre procesos: el reloj del HMI y el comando `equipo`
    del agente principal escriben el mismo archivo."""
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with _lock, open(p.with_suffix(".lock"), "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def load_all() -> dict:
    try:
        data = json.loads(_path().read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_all(data: dict) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".sched-")
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def get(slug: str) -> dict:
    return {**DEFAULTS, "state": "active", "empty": 0, "history": [], **(load_all().get(slug) or {})}


def update(slug: str, **changes) -> dict:
    with _locked():
        data = load_all()
        cur = {**DEFAULTS, "state": "active", "empty": 0, "history": [], **(data.get(slug) or {}), **changes}
        data[slug] = cur
        _save_all(data)
        return cur


def forget(slug: str) -> None:
    """Se borró el proyecto: otro con el mismo nombre no hereda sus reuniones automáticas."""
    with _locked():
        data = load_all()
        if data.pop(slug, None) is not None:
            _save_all(data)


def note(slug: str, text: str, kind: str = "info") -> None:
    """Una línea en el historial corto del proyecto ("08:00 · 3 tareas creadas")."""
    with _locked():
        data = load_all()
        cur = {**DEFAULTS, "state": "active", "empty": 0, "history": [], **(data.get(slug) or {})}
        cur["history"] = (cur.get("history") or [])[-29:] + [{"ts": time.time(), "kind": kind, "text": text}]
        data[slug] = cur
        _save_all(data)


def clean_config(cfg: dict) -> dict:
    """Lo que manda la pantalla → configuración válida."""
    times = sorted({t for t in (cfg.get("times") or []) if isinstance(t, str) and _TIME.match(t)})[:8]
    days = sorted({int(d) for d in (cfg.get("days") or []) if str(d).isdigit() and 0 <= int(d) <= 6})
    mode = cfg.get("mode") if cfg.get("mode") in MODES else "horario"
    try:
        top = max(0, min(5, int(cfg.get("top", DEFAULTS["top"]))))
        score = max(1.0, min(5.0, round(float(cfg.get("min_score", DEFAULTS["min_score"])), 1)))
    except (TypeError, ValueError):
        raise ValueError(T("valores inválidos")) from None
    if cfg.get("enabled") and mode == "horario" and (not times or not days):
        raise ValueError(T("elegí al menos un horario y un día"))
    if cfg.get("enabled") and mode == "libre" and top == 0:
        raise ValueError(T("cuando no hay trabajo, al menos una propuesta tiene que aprobarse sola (si no, nunca avanza)"))
    return {"enabled": bool(cfg.get("enabled")), "mode": mode, "times": times, "days": days, "top": top, "min_score": score}


# ------------------------------------------------------------ cuándo toca

def slots_between(cfg: dict, start: datetime, end: datetime) -> list[datetime]:
    """Horarios (en días elegidos) en (start, end]."""
    out = []
    day = start.date()
    while day <= end.date():
        if day.weekday() in cfg.get("days", []):
            for t in cfg.get("times", []):
                h, m = map(int, t.split(":"))
                at = datetime(day.year, day.month, day.day, h, m)
                if start < at <= end:
                    out.append(at)
        day += timedelta(days=1)
    return sorted(out)


def due(cfg: dict, now: datetime) -> tuple[str | None, list[str]]:
    """¿Toca reunión? → (horario a cumplir o None, horarios perdidos que se saltean).
    `last_seen`: hasta dónde ya se miró el reloj; `pending`: horario visto que espera al equipo libre."""
    if cfg.get("pending"):
        return cfg["pending"], []
    seen = cfg.get("last_seen")
    start = datetime.fromisoformat(seen) if seen else now - timedelta(minutes=1)
    slots = slots_between(cfg, start, now)
    if not slots:
        return None, []
    fresh = [s for s in slots if (now - s).total_seconds() <= LATE]
    missed = [s.strftime("%Y-%m-%d %H:%M") for s in slots if s not in fresh]
    return (fresh[-1].strftime("%Y-%m-%d %H:%M") if fresh else None), missed


def next_slot(cfg: dict, now: datetime) -> str | None:
    s = slots_between(cfg, now, now + timedelta(days=8))
    return s[0].strftime("%Y-%m-%d %H:%M") if s else None


# ------------------------------------------------------------ qué pasó desde la última reunión

def changed_since(minutes_list: list[dict], tasks: list[dict], commits: list[dict]) -> bool:
    """¿Hay algo nuevo para hablar? Sin reuniones previas, siempre."""
    from .minutes import covered, new_tasks
    if not minutes_list:
        return True
    last = minutes_list[-1].get("date") or 0
    if new_tasks(tasks, covered(minutes_list)):
        return True
    if any((c.get("ts") or 0) > last for c in commits):          # incluye un cambio de rumbo: dirección nueva
        return True
    return any((p.get("decided") or 0) > last for m in minutes_list for p in m.get("proposals", []))


def pick_auto(ranked: list[dict], top: int, min_score: float) -> list[dict]:
    """Las que se aprueban solas: las `top` mejores (no traídas de antes) con puntaje suficiente. Por debajo de 3
    (que el equipo pone a lo repetido o que no urge) no entran las que se parecen a otra: sería hacer lo mismo dos veces."""
    ok = [p for p in ranked if not p.get("carried") and p.get("status") == "pending" and (p.get("score") or 0) >= min_score
          and ((p.get("score") or 0) >= 3 or not p.get("similar"))]
    return ok[:max(0, top)]


def is_empty(reported: int, ranked: list[dict], min_score: float) -> bool:
    return reported == 0 and not any(not p.get("carried") and (p.get("score") or 0) >= min_score for p in ranked)


# ------------------------------------------------------------ el reloj

def team_busy() -> str:
    """Motivo por el que hay que esperar, o "" si el equipo está libre."""
    from . import meeting_live, team
    from .runtime import hub
    running = [t for t in team.tasks(None, 80) if t.get("status") in ("running", "claimed")]
    if running:
        return T("esperando que terminen {0} {1}", len(running), T("tarea") if len(running) == 1 else T("tareas"))
    if hub.turn is not None:
        return T("esperando que el agente principal termine de responder")
    if meeting_live.current and meeting_live.current.phase in ("opening", "reports", "ideas", "votes", "closing"):
        return T("esperando que termine otra reunión")
    return ""


def status(slug: str, now: datetime | None = None) -> dict:
    """Para la pantalla: configuración, estado y próxima reunión."""
    now = now or datetime.now()
    cfg = get(slug)
    out = {**cfg, "history": list(reversed(cfg.get("history") or []))[:12]}
    out["next"] = (next_slot(cfg, now) if cfg["enabled"] and cfg["state"] == "active" and cfg["mode"] == "horario"
                   else None)
    return out


def project_has_work(tasks: list[dict], slug: str) -> bool:
    return any(t.get("project") == slug and t.get("status") in TODO for t in tasks)


async def tick(now: datetime | None = None) -> None:
    """Una vuelta del reloj: revisa cada proyecto con reuniones automáticas."""
    from . import meeting_live, minutes, projects, team
    now = now or datetime.now()
    for slug, raw in list(load_all().items()):
        cfg = get(slug)
        if not cfg["enabled"]:
            continue
        if not projects.exists(slug):
            continue
        if cfg["mode"] == "libre":
            await _tick_free(slug, cfg, now)
            continue
        slot, missed = due(cfg, now)
        changes = {"last_seen": now.strftime("%Y-%m-%dT%H:%M:%S")}
        for m in missed:
            note(slug, T("{0} · salteada: el servidor estaba apagado", m[-5:]), "skip")
        if not slot:
            update(slug, **changes)
            continue
        busy = await asyncio.to_thread(team_busy)
        if busy:
            if cfg.get("pending") != slot or cfg.get("waiting") != busy:
                log.info("reunión automática de %s (%s): %s", slug, slot[-5:], busy)
            update(slug, **changes, pending=slot, waiting=busy)
            continue
        update(slug, **changes, pending=None, waiting=None)
        if await asyncio.to_thread(projects.finished, slug):
            note(slug, T("{0} · salteada: el proyecto está terminado", slot[-5:]), "skip")
            continue
        # ¿cambió algo desde la última reunión?
        past = await asyncio.to_thread(minutes.load, slug)
        tasks = [t for t in await asyncio.to_thread(team.tasks, None, 120) if t.get("project") == slug]
        commits = await asyncio.to_thread(projects.history, slug, 20)
        if not changed_since(past, tasks, commits):
            if cfg["state"] == "active":
                note(slug, T("{0} · salteada: sin novedades desde la última reunión", slot[-5:]), "skip")
            continue
        if cfg["state"] == "resting":
            update(slug, state="active", empty=0)
            note(slug, T("{0} · se despertó: hubo cambios", slot[-5:]), "wake")
        try:
            await meeting_live.run_auto(slug, slot)
        except Exception:  # noqa: BLE001 — una reunión fallida no frena el reloj
            log.exception("reunión automática de %s falló", slug)
            note(slug, T("{0} · falló la reunión", slot[-5:]), "error")


async def _tick_free(slug: str, cfg: dict, now: datetime) -> None:
    """Modo libre: reunión apenas el proyecto se queda sin trabajo (y el equipo entero está libre)."""
    from . import meeting_live, minutes, projects, team
    if cfg["state"] == "resting" or await asyncio.to_thread(projects.finished, slug):
        # en reposo: se despierta sola si algo cambió (tarea nueva, commit, una decisión tuya)
        if cfg["state"] != "resting":
            return
        past = await asyncio.to_thread(minutes.load, slug)
        tasks = [t for t in await asyncio.to_thread(team.tasks, None, 120) if t.get("project") == slug]
        commits = await asyncio.to_thread(projects.history, slug, 20)
        if not changed_since(past, tasks, commits) or project_has_work(tasks, slug):
            return
        update(slug, state="active", empty=0, idle_since=None)
        note(slug, T("{0:%H:%M} · se despertó: hubo cambios", now), "wake")
        return
    tasks = await asyncio.to_thread(team.tasks, None, 160)
    if project_has_work(tasks, slug):
        if cfg.get("idle_since"):
            update(slug, idle_since=None, waiting=None)
        return
    busy = await asyncio.to_thread(team_busy)
    if busy:
        if cfg.get("waiting") != busy:
            update(slug, waiting=busy)
        return
    since = cfg.get("idle_since")
    if not since:
        update(slug, idle_since=now.timestamp(), waiting=T("el proyecto se quedó sin trabajo: reunión en un par de minutos"))
        return
    if now.timestamp() - since < IDLE_WAIT:
        return
    update(slug, idle_since=None, waiting=None)
    try:
        await meeting_live.run_auto(slug, now.strftime("%Y-%m-%d %H:%M"))
    except Exception:  # noqa: BLE001
        log.exception("reunión automática de %s falló", slug)
        note(slug, T("{0:%H:%M} · falló la reunión", now), "error")
        update(slug, state="resting")          # que un error no la repita cada dos minutos


async def loop(interval: float = 30) -> None:
    from . import meeting_live
    while True:
        try:
            await tick()
            await meeting_live.expire_ideas()
        except Exception:  # noqa: BLE001
            log.exception("reloj de reuniones")
        await asyncio.sleep(interval)


# ------------------------------------------------------------ dicho con palabras

DRAFT_PROMPT = """Convertí lo que dice el usuario sobre las reuniones automáticas de su equipo en una configuración. Respondé SOLO con JSON válido:
{{"mode": "horario" | "libre", "days": [<días de la semana: 0 = lunes … 6 = domingo>], "times": ["HH:MM", …], "top": <cuántas propuestas se aprueban solas, 1 a 5, o null>, "min_score": <puntaje mínimo de 1 a 5, con un decimal, o null>}}
- "libre" si pide que se reúnan cuando no tengan nada que hacer, al terminar las tareas o "hasta terminar el proyecto" (entonces days y times no importan: dejá los actuales). Si da días u horas, "horario".
- Los horarios son de INICIO, en 24 h ("a las 3 de la tarde" = "15:00", "9 y media" = "09:30"). Las reuniones no tienen hora de fin: terminan cuando terminan. Un rango NO son dos reuniones: «de 9 a 18» = ["09:00"] (el 18 es hasta cuándo trabaja, no otra reunión); «a las 9 y a las 18» = ["09:00", "18:00"].
- "de lunes a viernes" = [0,1,2,3,4]; "todos los días" = [0..6]; "fines de semana" = [5,6]. Si no dice días, usá los actuales: {days}.
- Si no dice horarios, usá los actuales: {times}. Lo que no diga de top y min_score: null.

Lo que dijo: «{text}»"""


async def draft(text: str, slug: str) -> dict:
    """Lo que el usuario cuenta con sus palabras (o su voz) → configuración para revisar antes de guardar."""
    import re as _re

    from .llm import LLMError, complete
    text = (text or "").strip()
    if len(text) < 4:
        raise ValueError(T("contá qué días y a qué hora querés las reuniones"))
    cur = get(slug)
    try:
        raw = await complete([{"role": "user", "content": DRAFT_PROMPT.format(
            days=cur["days"], times=cur["times"], text=text[:1000])}], max_tokens=300, temperature=0.1)
    except LLMError as e:
        raise ValueError(str(e)) from None
    raw = _re.sub(r"<think>.*?</think>", "", raw or "", flags=_re.S)
    m = _re.search(r"\{.*\}", raw, _re.S)
    try:
        data = json.loads(m.group(0)) if m else None
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise ValueError(T("no lo entendí: probá decirlo de otra forma (por ejemplo, «de lunes a viernes a las 9»)"))
    times = []
    for t in data.get("times") or []:
        mm = _re.match(r"^\s*(\d{1,2}):(\d{2})\s*$", str(t))
        if mm and int(mm[1]) < 24 and int(mm[2]) < 60:
            times.append(f"{int(mm[1]):02d}:{mm[2]}")
    cfg = {"enabled": True, "mode": data.get("mode") if data.get("mode") in MODES else cur["mode"],
           "times": times or cur["times"], "days": data.get("days") or cur["days"],
           "top": data.get("top") if data.get("top") is not None else cur["top"],
           "min_score": data.get("min_score") if data.get("min_score") is not None else cur["min_score"]}
    return clean_config(cfg)
