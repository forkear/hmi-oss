"""El estado del equipo, armado por código, para el agente principal.

Las charlas se llenaban porque el estado del trabajo vivía en la conversación: la coordinadora tenía que recordar qué
proyectos hay, quién hace qué y qué espera una decisión. Acá se arma eso de la base (el tablero y los proyectos) y se
le pasa al empezar cada charla y cada vez que cambia. Así no hace falta recordarlo, y es siempre lo cierto.
"""

from __future__ import annotations

import hashlib
import logging

log = logging.getLogger("hmi.brief")

MAX_PROJECTS = 8
MAX_WAITING = 6

WAITS = {"review": "espera revisión", "blocked": "bloqueada", "triage": "trabada (apartada)"}


def build() -> str:
    from . import crew, projects, team, team_requests
    data = team.team()
    tasks = data.get("tasks") or []
    people = [p for p in data.get("profiles") or [] if not p.get("main")]
    lines = []
    if people:
        def state(p):
            if p.get("current"):
                return f"trabajando en «{p['current']['title'][:50]}»"
            q = sum(1 for t in tasks if t.get("assignee") == p["id"] and t.get("status") in ("ready", "todo"))
            return f"{q} en cola" if q else "libre"
        lines.append("Agentes: " + "; ".join(
            f"{p['id']} ({p.get('class') or 'custom'}{', OpenCode directo' if crew.is_crew(p['id']) else ''}) {state(p)}"
            for p in people))
    else:
        lines.append("Agentes: ninguno todavía (en el equipo estás solo vos). Los roles que existen no son agentes.")
    plist = [p for p in (data.get("projects") or projects.listing()) if not p.get("archived")]
    rows = []
    for p in plist[:MAX_PROJECTS]:
        mine = [t for t in tasks if t.get("project") == p["slug"]]
        run = [t for t in mine if t.get("status") in ("running", "claimed")]
        queued = sum(1 for t in mine if t.get("status") in ("ready", "todo", "scheduled"))
        wait = sum(1 for t in mine if t.get("status") in WAITS)
        bits = [f"{len(run)} trabajando" if run else "", f"{queued} en cola" if queued else "",
                f"{wait} esperan decisión" if wait else "", "TERMINADO" if p.get("finished") else ""]
        rows.append(f"- {p['name']} ({p['slug']}): " + (", ".join(b for b in bits if b) or "sin tareas abiertas"))
    if rows:
        lines.append("Proyectos:\n" + "\n".join(rows) + (f"\n- y {len(plist) - MAX_PROJECTS} más" if len(plist) > MAX_PROJECTS else ""))
    waiting = [t for t in tasks if t.get("status") in WAITS][:MAX_WAITING]
    if waiting:
        lines.append("Esperan una decisión:\n" + "\n".join(
            f"- {t['id']} «{t['title'][:60]}» ({t.get('assignee')}, {WAITS[t['status']]})" for t in waiting))
    reqs = team_requests.pending()
    if reqs:
        lines.append("Pedidos tuyos esperando aprobación: " + "; ".join(team_requests.describe(r)[:60] for r in reqs[:4]))
    return "[Estado del equipo ahora (armado por la HMI: vale más que lo que recuerdes de la charla):\n" + "\n".join(lines) + "]\n"


_shown: dict[str, str] = {}


def context_for(session_id: str) -> str:
    """El estado, la primera vez en cada charla y cuando cambió."""
    try:
        text = build()
    except Exception as e:  # noqa: BLE001 — sin resumen igual se charla
        log.warning("resumen del equipo: %s", e)
        return ""
    mark = hashlib.sha1(text.encode()).hexdigest()
    if not text or _shown.get(session_id) == mark:
        return ""
    _shown[session_id] = mark
    return text
