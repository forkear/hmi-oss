"""Flujos automáticos por proyecto: revisar lo que se termina, corregir lo que la revisión objeta y
reintentar lo que se traba, sin que nadie tenga que pedirlo.

Se configura en la ficha del proyecto (Ajustes → Flujo automático) y se guarda en su .git/config
(sección [hmi "flow"]). El vigía del equipo (app.py) llama a `plan()` con cada tarea que cambió de
estado y ejecuta lo que devuelve. Cada tarea creada por un flujo queda anotada en data/flows.json
(cadena, vuelta, a quién revisa) para saber qué sigue y cortar el bucle al llegar al máximo.

  trabajo ── terminó ──▶ revisión ── APROBADO ──▶ listo
     ▲                       │
     └── corrección ◀── CAMBIOS (hasta N vueltas)
  trabajo ── se trabó ──▶ reintento (arreglar el error), también hasta N vueltas
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path

from .i18n import T
from .config import settings

MAX_ROUNDS = 5
VERDICT = re.compile(r"VERE?DICTO?\s*:\s*\**\s*(APROBAD[OA]|APPROVED|CAMBIOS|CHANGES)", re.I)
_lock = threading.Lock()


# ---------------------------------------------------------------- configuración (por proyecto)

def get_flow(slug: str) -> dict:
    from .projects import _cfg, path_of
    path = path_of(slug)
    rounds = _cfg(path, "flow.rounds")
    return {"review": _cfg(path, "flow.review"), "fix": _cfg(path, "flow.fix") == "true",
            "retry": _cfg(path, "flow.retry") == "true",
            "rounds": max(1, min(MAX_ROUNDS, int(rounds))) if rounds.isdigit() else 2}


def set_flow(slug: str, review: str, fix: bool, retry: bool, rounds: int) -> dict:
    from .projects import ProjectError, _set_cfg, exists, path_of
    from .team_actions import NAME, existing_profiles
    if not exists(slug):
        raise ProjectError(T("ese proyecto ya no existe"))
    review = (review or "").strip().lower()
    if review and (not NAME.match(review) or review not in existing_profiles()):
        raise ProjectError(T("ese agente revisor no existe"))
    from .members import is_member
    if review and not is_member(slug, review):
        raise ProjectError(T("{0} no está en el equipo del proyecto: sumalo primero", review))
    path = path_of(slug)
    _set_cfg(path, "flow.review", review or None)
    _set_cfg(path, "flow.fix", "true" if fix and review else None)
    _set_cfg(path, "flow.retry", "true" if retry else None)
    _set_cfg(path, "flow.rounds", str(max(1, min(MAX_ROUNDS, int(rounds or 2)))))
    return get_flow(slug)


def active(flow: dict) -> bool:
    return bool(flow.get("review") or flow.get("retry"))


# ---------------------------------------------------------------- cadenas (qué tarea nació de cuál)

def _path() -> Path:
    return settings.data_dir / "flows.json"


def chains() -> dict:
    try:
        return json.loads(_path().read_text())
    except (OSError, ValueError):
        return {}


def record(task_id: str, info: dict) -> None:
    with _lock:
        data = chains()
        data[task_id] = info
        if len(data) > 2000:                         # lo más viejo se olvida
            data = dict(list(data.items())[-1500:])
        tmp = _path().with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False))
        tmp.replace(_path())


def verdict(summary: str) -> str | None:
    """"ok", "changes" o None si la revisión no dio veredicto (se toma el último que aparezca)."""
    found = VERDICT.findall(summary or "")
    if not found:
        return None
    return "changes" if found[-1].upper() in ("CAMBIOS", "CHANGES") else "ok"


# ---------------------------------------------------------------- qué hacer cuando cambia una tarea

def plan(task: dict, flow: dict, chain: dict | None) -> dict | None:
    """Decide el próximo paso para una tarea que acaba de quedar `done` o `blocked`.
    `chain`: lo anotado de esa tarea (None = tarea común, la vuelta 1 de su cadena).
    Devuelve {"do": "review"|"fix"|"retry"|"approved"|"stop"|"no_verdict", ...} o None."""
    if not flow or not active(flow):
        return None
    info = chain or {"kind": "work", "root": task["id"], "round": 1, "worker": task["assignee"],
                     "title": task["title"]}
    kind, rnd = info.get("kind", "work"), int(info.get("round", 1))
    base = {"root": info.get("root", task["id"]), "worker": info.get("worker", task["assignee"]),
            "title": info.get("title", task["title"]), "round": rnd}
    status = task.get("status")
    if status == "done":
        if kind in ("work", "fix", "retry"):
            return {"do": "review", "agent": flow["review"], "of": task["id"], **base} if flow.get("review") else None
        if kind == "review":
            v = verdict(task.get("summary", ""))
            if v == "ok":
                return {"do": "approved", **base}
            if v is None:
                return {"do": "no_verdict", **base}
            if flow.get("fix") and rnd < flow["rounds"]:
                return {"do": "fix", "agent": base["worker"], "issues": task.get("summary", ""), "of": task["id"],
                        **{**base, "round": rnd + 1}}
            return {"do": "stop", "reason": T("la revisión pide cambios y se llegó al máximo de vueltas")
                    if flow.get("fix") else T("la revisión pide cambios (corregir automáticamente está apagado)"), **base}
    if status == "blocked" and kind in ("work", "fix", "retry") and flow.get("retry"):
        if rnd < flow["rounds"]:
            return {"do": "retry", "agent": task["assignee"], "error": task.get("error") or task.get("summary", ""),
                    "of": task["id"], **{**base, "round": rnd + 1}}
        return {"do": "stop", "reason": T("se volvió a trabar y se llegó al máximo de vueltas"), **base}
    return None


# ---------------------------------------------------------------- textos de las tareas que crea un flujo

def _clean(text: str, n: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= n else text[: n - 1] + "…"


def review_task(step: dict, task: dict, request: str) -> tuple[str, str]:
    title = f"Revisar: {step['title']}"[:140]
    body = (
        f"Revisión automática (flujo del proyecto, vuelta {step['round']}). {task['assignee']} terminó la tarea "
        f"{task['id']} «{task['title']}» en este proyecto.\n\n"
        f"Pedido original:\n---\n{_clean(request, 2500)}\n---\n\n"
        f"Resumen de quien la hizo:\n---\n{_clean(task.get('summary', ''), 1500)}\n---\n\n"
        "Qué hacer:\n"
        f"1. Mirá qué cambió: `git log --oneline -5` y `git show` del commit que empieza con «{task['id']}:» "
        "(si no hay commit todavía, `git status` y `git diff`).\n"
        "2. Probalo de verdad: corré los tests o la app, y verificá que cumple TODO el pedido original.\n"
        "3. No modifiques el código: solo revisá.\n"
        "4. Terminá tu resumen con una de estas líneas, exacta:\n"
        "VEREDICTO: APROBADO\n"
        "VEREDICTO: CAMBIOS\n"
        "Si pedís cambios, antes del veredicto poné la lista concreta de lo que hay que corregir (archivo, qué "
        "falla y cómo se nota)."
    )
    return title, body


def fix_task(step: dict, request: str) -> tuple[str, str]:
    title = f"Corregir: {step['title']}"[:140]
    body = (
        f"Corrección automática (flujo del proyecto, vuelta {step['round']}). La revisión de «{step['title']}» "
        "pidió cambios.\n\n"
        f"Lo que encontró la revisión:\n---\n{_clean(step.get('issues', ''), 3000)}\n---\n\n"
        f"Pedido original:\n---\n{_clean(request, 2500)}\n---\n\n"
        "Corregí cada punto sobre los archivos que ya están, probá que funcione y contá en el resumen qué "
        "cambiaste por cada punto."
    )
    return title, body


def retry_task(step: dict, request: str) -> tuple[str, str]:
    title = f"Reintentar: {step['title']}"[:140]
    body = (
        f"Reintento automático (flujo del proyecto, vuelta {step['round']}). La tarea «{step['title']}» se trabó "
        "con este error:\n---\n"
        f"{_clean(step.get('error', ''), 2500)}\n---\n\n"
        f"Pedido original:\n---\n{_clean(request, 2500)}\n---\n\n"
        "Averiguá la causa, arreglala y terminá el pedido. Si el problema no se puede resolver desde acá "
        "(falta un permiso, una clave o una decisión del usuario), decilo claro en el resumen y bloqueá la tarea."
    )
    return title, body


def original_request(body: str) -> str:
    """El pedido sin el encabezado de proyecto que agrega projects.task_preamble."""
    body = body or ""
    if body.startswith("Proyecto:") and "\n\n" in body:
        return body.split("\n\n", 1)[1]
    return body
