"""Mérito de los subagentes: cuánto confía el usuario en el trabajo de cada uno, y cuánto pesa su voto.

De dónde sale (data/merit.json, una lista de eventos):
  - elogio del usuario (+3): lo anota el agente principal con `equipo merito AGENTE --tarea ID --motivo "…"` cuando el usuario
    dice que algo quedó bien (y le confirma a quién se lo da). Es lo que más pesa.
  - crítica del usuario (-2): `equipo merito AGENTE --negativo …`, cuando algo quedó mal o hubo que deshacerlo.
  - propuesta aprobada por el usuario en una reunión (+1). Las que aprueba la reunión automática no cuentan:
    si no, el mérito se votaría a sí mismo.
  - tarea terminada al primer intento (+0,2) y tarea frenada por bucle (-1): las anota la HMI sola.
  El puntaje se calcula con la tabla POINTS vigente (no con la de cuando se anotó): ajustarla vale para la historia.

Cada evento pierde la mitad de su peso cada HALF_LIFE días (cuenta más lo reciente). El peso del voto en las
reuniones va de 0,75 a 1,5: alcanza para desempatar a favor de quien viene haciendo bien las cosas, pero nadie
decide solo. Los agentes no ven su propio mérito (no tiene que volverse un objetivo en sí mismo).
"""

from __future__ import annotations

import json
import math
import re
import threading
import time
from pathlib import Path

from .config import settings

# Lo que dice el usuario pesa mucho más que lo automático: terminar al primer intento es lo esperable y hay
# agentes con muchas tareas chicas (si valiera 1, el que más tareas tiene llegaría al máximo solo por cantidad).
POINTS = {"elogio": 3.0, "critica": -2.0, "propuesta": 1.0, "primer_intento": 0.2, "bucle": -1.0}
LABELS = {"elogio": "elogio tuyo", "critica": "crítica tuya", "propuesta": "propuesta aprobada",
          "primer_intento": "tarea al primer intento", "bucle": "frenado por bucle"}
HALF_LIFE = 30          # días
W_MIN, W_MAX = 0.75, 1.5
SCALE = 12.0            # mérito que lleva el peso de 1 a 1,5 (o a 0,75 con la mitad hacia abajo)
MAX_EVENTS = 3000
_lock = threading.Lock()


def _path() -> Path:
    return settings.data_dir / "merit.json"


def _load() -> dict:
    try:
        data = json.loads(_path().read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(data: dict) -> None:
    data["events"] = data.get("events", [])[-MAX_EVENTS:]
    data["seen"] = data.get("seen", [])[-MAX_EVENTS:]
    tmp = _path().with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False))
    tmp.replace(_path())


def add(agent: str, kind: str, task: str = "", note: str = "", key: str = "", ts: float | None = None) -> dict | None:
    """Anota un evento. `key` evita anotarlo dos veces (por ejemplo "primer_intento:t_xxx")."""
    if kind not in POINTS or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,40}", agent or "") or agent == "default":
        return None
    with _lock:
        data = _load()
        if key and key in data.get("seen", []):
            return None
        ev = {"ts": int(ts or time.time()), "agent": agent, "kind": kind, "points": POINTS[kind],
              "task": task or "", "note": re.sub(r"\s+", " ", note or "").strip()[:200]}
        data.setdefault("events", []).append(ev)
        if key:
            data.setdefault("seen", []).append(key)
        _save(data)
    return ev


def _decay(ts: float, now: float) -> float:
    return math.pow(0.5, max(0.0, now - ts) / 86400 / HALF_LIFE)


def score(agent: str, now: float | None = None, events: list | None = None) -> float:
    now = now or time.time()
    evs = events if events is not None else _load().get("events", [])
    return round(sum(POINTS.get(e.get("kind"), 0.0) * _decay(e["ts"], now) for e in evs if e.get("agent") == agent), 2)


def weight_for(s: float) -> float:
    w = 1 + s / SCALE * (W_MAX - 1) if s >= 0 else 1 + s / SCALE * (1 - W_MIN) * 2
    return round(min(W_MAX, max(W_MIN, w)), 2)


def weight(agent: str) -> float:
    """Peso del voto en las reuniones. El agente principal (y quien no tiene historia) vota con 1."""
    if not agent or agent == "default":
        return 1.0
    return weight_for(score(agent))


def summary(agent: str, recent: int = 5) -> dict:
    events = _load().get("events", [])
    s = score(agent, events=events)
    mine = [e for e in events if e.get("agent") == agent]
    return {"score": s, "weight": weight_for(s), "praise": sum(e["kind"] == "elogio" for e in mine),
            "recent": [{**e, "points": POINTS.get(e["kind"], 0.0), "label": LABELS.get(e["kind"], e["kind"])}
                       for e in reversed(mine[-recent:])]}


def sweep(tasks: list[dict]) -> list[dict]:
    """Anota lo que se ve en el tablero: tareas terminadas al primer intento. Devuelve lo anotado."""
    out = []
    for t in tasks:
        if t.get("status") == "done" and t.get("assignee") and (t.get("runs") or 0) == 1 and not t.get("error"):
            ev = add(t["assignee"], "primer_intento", t["id"], t.get("title", ""), key=f"primer_intento:{t['id']}",
                     ts=t.get("completed"))
            if ev:
                out.append(ev)
    return out


# ------------------------------------------------------------ nivel (lo que se ve, estilo juego)
# El nivel es experiencia acumulada: solo sube, no se olvida con el tiempo ni resta. Es aparte del mérito (que sí
# decae y es lo que pesa en las votaciones). Cuenta el trabajo hecho y, sobre todo, lo que el usuario valoró.
XP = {"tarea": 10, "primer_intento": 5, "propuesta": 15, "elogio": 40}
LEVEL_STEP = 25          # para llegar al nivel L hacen falta 25·L·(L−1) puntos: 50, 150, 300, 500, 750…


def xp_for(level: int) -> int:
    return LEVEL_STEP * level * (level - 1)


def counts(agent: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for e in _load().get("events", []):
        if e.get("agent") == agent:
            out[e["kind"]] = out.get(e["kind"], 0) + 1
    return out


def level(done: int, kinds: dict[str, int]) -> dict:
    """Experiencia (tareas terminadas + lo anotado) → nivel, y cuánto falta para el siguiente."""
    xp = done * XP["tarea"] + sum(n * XP.get(k, 0) for k, n in kinds.items())
    lv = 1
    while xp >= xp_for(lv + 1):
        lv += 1
    return {"level": lv, "xp": xp, "from": xp_for(lv), "to": xp_for(lv + 1)}
