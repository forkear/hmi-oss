"""Quién trabaja en cada proyecto: el usuario suma o saca subagentes a mano (desde la ficha del proyecto, al
crearlo, o pidiéndoselo al agente principal). Nunca cambia solo.

Qué cambia según el equipo de un proyecto:
  - las reuniones del proyecto (también las automáticas) solo invitan a sus miembros;
  - las tareas del proyecto solo se le asignan a sus miembros.
Sacar a alguien no corta lo que ya está haciendo: sus tareas en curso terminan.

Se guarda en data/project-members.json (no en el repo del proyecto, que los agentes pueden escribir).
Un proyecto que todavía no tiene equipo guardado (creado antes de esto) arranca con quienes ya trabajaron en él;
si nadie trabajó, con todos los subagentes. Ese primer equipo se guarda y de ahí en más lo decide el usuario.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path

from .i18n import T
from .config import settings

log = logging.getLogger("hmi.members")
_lock = threading.Lock()


class MembersError(Exception):
    pass


def _path() -> Path:
    return settings.data_dir / "project-members.json"


def _load() -> dict[str, list[str]]:
    try:
        data = json.loads(_path().read_text())
    except (OSError, ValueError):
        return {}
    return {k: [str(x) for x in v] for k, v in data.items() if isinstance(v, list)} if isinstance(data, dict) else {}


def _save(data: dict[str, list[str]]) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False, sort_keys=True))
    os.replace(tmp, p)


def _subagents() -> list[str]:
    from .team_actions import existing_profiles
    return sorted(existing_profiles())


def _worked_on(slug: str) -> list[str]:
    """Subagentes que tuvieron tareas en el proyecto (para el equipo inicial de los proyectos viejos)."""
    import sqlite3
    from . import projects
    path = str(projects.path_of(slug))
    try:
        con = sqlite3.connect(f"file:{settings.hermes_home / 'kanban.db'}?mode=ro", uri=True, timeout=3)
        rows = con.execute("SELECT DISTINCT assignee FROM tasks WHERE workspace_path = ? OR workspace_path LIKE ?",
                           (path, path + "/%")).fetchall()
        con.close()
    except sqlite3.Error:
        return []
    return [r[0] for r in rows if r[0]]


def of(slug: str) -> list[str]:
    """Los miembros del proyecto (ids de subagentes que existen hoy)."""
    alive = set(_subagents())
    with _lock:
        data = _load()
        if slug not in data:
            first = [a for a in _worked_on(slug) if a in alive] or sorted(alive)
            data[slug] = sorted(set(first))
            _save(data)
            log.info("equipo: %s arranca con %s", slug, ", ".join(data[slug]) or "nadie")
        return [a for a in data[slug] if a in alive]


def is_member(slug: str, agent: str) -> bool:
    return agent in of(slug)


def set_members(slug: str, agents: list[str]) -> list[str]:
    alive = set(_subagents())
    bad = [a for a in agents if a not in alive]
    if bad:
        raise MembersError(T("no existe el subagente «{0}»", bad[0]))
    with _lock:
        data = _load()
        data[slug] = sorted(set(agents))
        _save(data)
    log.info("equipo: %s ahora con %s", slug, ", ".join(data[slug]) or "nadie")
    return data[slug]


def change(slug: str, add: list[str] | None = None, remove: list[str] | None = None) -> list[str]:
    cur = set(of(slug))
    return set_members(slug, sorted((cur | set(add or [])) - set(remove or [])))


def forget_agent(agent: str) -> None:
    """Un subagente dado de baja sale de todos los proyectos."""
    with _lock:
        data = _load()
        if any(agent in v for v in data.values()):
            _save({k: [a for a in v if a != agent] for k, v in data.items()})


def forget_project(slug: str) -> None:
    with _lock:
        data = _load()
        if data.pop(slug, None) is not None:
            _save(data)


def projects_of(agent: str, slugs: list[str]) -> list[str]:
    return [s for s in slugs if agent in of(s)]
