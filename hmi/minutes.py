"""Minutas de las reuniones del equipo: lo que queda de cada reunión para que la siguiente no repita lo mismo.

Se guarda la fecha, los participantes, lo que dijo cada uno, una minuta corta, qué tareas se repasaron (con el
estado que tenían) y cada propuesta con su decisión (aprobada → tarea, descartada, sin decidir).
Un archivo por tema: data/meetings/<proyecto>.json, o _equipo.json para las reuniones de todo el equipo.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
from pathlib import Path

from .i18n import T
from .config import settings

TEAM_KEY = "_equipo"
KEEP = 200                    # reuniones por tema: es la historia del proyecto, y son textos chicos
_lock = threading.Lock()


def _dir() -> Path:
    d = settings.data_dir / "meetings"
    d.mkdir(parents=True, exist_ok=True)
    return d


def key_for(project: str) -> str:
    k = project or TEAM_KEY
    if not re.fullmatch(r"[a-z0-9_][a-z0-9_-]{0,59}", k):
        raise ValueError(T("tema inválido"))
    return k


def _path(project: str) -> Path:
    return _dir() / f"{key_for(project)}.json"


def load(project: str) -> list[dict]:
    try:
        data = json.loads(_path(project).read_text())
    except (OSError, ValueError):
        return []
    return data.get("minutes", []) if isinstance(data, dict) else []


def _save(project: str, minutes: list[dict]) -> None:
    path = _path(project)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".min-")
    with os.fdopen(fd, "w") as f:
        json.dump({"minutes": minutes[-KEEP:]}, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def add(project: str, minute: dict) -> None:
    with _lock:
        ms = [m for m in load(project) if m.get("id") != minute.get("id")]
        ms.append(minute)
        _save(project, ms)


def decide(project: str, minute_id: str, n: int, status: str, task: str | None = None, agent: str = "", **more) -> bool:
    """Guarda la decisión sobre una propuesta (de esta reunión o de una anterior)."""
    with _lock:
        ms = load(project)
        for m in ms:
            if m.get("id") != minute_id:
                continue
            for p in m.get("proposals", []):
                if p.get("n") == n:
                    p.update(status=status, decided=time.time(), **{k: v for k, v in more.items() if v})
                    if task:
                        p["task"] = task
                    if agent:
                        p["agent"] = agent
                    _save(project, ms)
                    return True
    return False


def forget(project: str) -> None:
    with _lock:
        try:
            _path(project).unlink()
        except FileNotFoundError:
            pass


def listing(project: str) -> list[dict]:
    """Para la pantalla: de la más nueva a la más vieja."""
    return list(reversed(load(project)))


def _lead(summary: str) -> str:
    """La primera frase de la minuta, para reconocer la reunión en la lista."""
    first = next((ln for ln in (summary or "").splitlines() if ln.strip()), "")
    first = re.sub(r"^[\s\-*•#]+", "", first).strip()
    return first if len(first) <= 160 else first[:159].rsplit(" ", 1)[0] + "…"


def _tally(m: dict, states: dict[str, dict]) -> dict:
    """Cómo quedaron sus propuestas, y cuántas de las aprobadas ya están hechas."""
    ps = m.get("proposals") or []
    out = {st: sum(p.get("status") == st for p in ps) for st in ("approved", "discarded", "pending")}
    done = sum(states.get(p.get("task") or "", {}).get("status") == "done" for p in ps if p.get("status") == "approved")
    return {"total": len(ps), **out, "done": done}


def heads(project: str) -> list[dict]:
    """La lista de reuniones, de la más nueva a la más vieja: lo justo para reconocer cada una (la charla va aparte)."""
    from . import team
    ms = load(project)
    states = team.brief([p["task"] for m in ms for p in m.get("proposals") or [] if p.get("task")])
    return [{"id": m.get("id"), "date": m.get("date"), "auto": bool(m.get("auto")), "participants": m.get("participants") or [],
             "lead": _lead(m.get("summary") or ""), "tally": _tally(m, states), "talk": bool(m.get("lines"))} for m in reversed(ms)]


def view(project: str, minute_id: str) -> dict:
    """Una reunión entera, con cómo están hoy sus tareas y cuáles son la anterior y la siguiente."""
    from . import team
    ms = load(project)
    i = next((i for i, m in enumerate(ms) if m.get("id") == minute_id), None)
    if i is None:
        return {"minute": None}
    m = ms[i]
    states = team.brief([*(p["task"] for p in m.get("proposals") or [] if p.get("task")), *(m.get("covered") or {})])
    near = lambda k: {"id": ms[k].get("id"), "date": ms[k].get("date")} if 0 <= k < len(ms) else None  # noqa: E731
    return {"minute": {**m, "tally": _tally(m, states)}, "tasks": states, "prev": near(i - 1), "next": near(i + 1)}


# ------------------------------------------------------------ lo que sabe la próxima reunión

def covered(minutes: list[dict]) -> dict[str, str]:
    """Tareas ya repasadas en reuniones anteriores → el estado que tenían la última vez."""
    out: dict[str, str] = {}
    for m in minutes:
        out.update(m.get("covered") or {})
    return out


def new_tasks(tasks: list[dict], seen: dict[str, str]) -> list[dict]:
    """Lo que hay para contar: tareas que no se repasaron o que cambiaron de estado desde entonces."""
    return [t for t in tasks if seen.get(t["id"]) != t.get("status")]


def carried(minutes: list[dict]) -> list[dict]:
    """Propuestas que quedaron sin decidir (pasan a la próxima reunión, sin volver a votarse)."""
    out = []
    for m in minutes:
        for p in m.get("proposals", []):
            if p.get("status") == "pending":
                out.append({**p, "from": m["id"], "from_date": m.get("date"), "orig_n": p.get("n")})
    return out


def _day(ts: float | None) -> str:
    from .meeting import today
    return today(ts) if ts else "?"


def history_text(minutes: list[dict], task_status: dict[str, str]) -> str:
    """Contexto para los agentes: la última minuta y qué pasó con lo que ya se propuso."""
    if not minutes:
        return ""
    last = minutes[-1]
    STATUS = {"done": "hecha", "running": "en curso", "claimed": "en curso", "ready": "en cola", "todo": "en cola",
              "blocked": "bloqueada", "review": "a revisar", "archived": "archivada"}
    approved, discarded = [], []
    for m in minutes:
        for p in m.get("proposals", []):
            if p.get("status") == "approved":
                st = STATUS.get(task_status.get(p.get("task") or ""), "sin datos")
                approved.append(f"- {p['title']} (aprobada el {_day(p.get('decided') or m.get('date'))}, la hace "
                                f"{p.get('agent')}, tarea {st})")
            elif p.get("status") == "discarded":
                discarded.append(f"- {p['title']}")
    parts = [f"Ya hubo {len(minutes)} {'reunión' if len(minutes) == 1 else 'reuniones'} sobre esto. "
             f"Minuta de la última ({_day(last.get('date'))}):\n{last.get('summary') or '(sin minuta)'}"]
    if approved:
        parts.append("Propuestas que el usuario aprobó (se convirtieron en tareas):\n" + "\n".join(approved[-12:]))
    if discarded:
        parts.append("Propuestas que el usuario DESCARTÓ (no las vuelvas a proponer, ni parecidas):\n" + "\n".join(discarded[-15:]))
    return "\n\n".join(parts)
