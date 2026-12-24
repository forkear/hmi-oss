"""Los nombres de los agentes: el principal (el de Hermes, con quien se charla) y los del equipo, que trabajan por tareas."""

from __future__ import annotations

MAIN = "default"


def names() -> list[str]:
    from .team_actions import existing_profiles
    return [MAIN] + sorted(existing_profiles())


def exists(name: str) -> bool:
    return name == MAIN or name in names()


def label(name: str) -> str:
    from .identity import main_label
    return main_label() if name == MAIN else name[:1].upper() + name[1:]
