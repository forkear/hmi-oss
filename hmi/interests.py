"""«¿Qué te gustaría hacer?»: de lo que le interesa a la persona sale su primer equipo, con los roles que hacen falta.

Siempre hay alguien que programa: casi todo termina en un proyecto. Lo ofrece la bienvenida, y una tarjeta en el inicio
mientras no haya ningún agente (también si se dieron de baja todos), hasta que alguien diga «Ahora no».
"""

from __future__ import annotations

import logging
import re
import unicodedata

from .config import settings
from .i18n import T

log = logging.getLogger("hmi.interests")

# lo que se elige → (quién lo hace, cómo queda anotado en lo que se sabe de la persona)
INTERESTS = {
    "apps": ("dev", "aplicaciones y páginas web"),
    "games": ("dev", "juegos"),
    "tools": ("dev", "programas y herramientas"),
    "houses": ("architect", "planos de casas"),
    "pieces": ("designer", "diseños y piezas 3D"),
    "research": ("research", "investigar temas"),
    "writing": ("writer", "escribir textos"),
    "security": ("security", "seguridad informática"),
}
NAMES = {"dev": ("nova", "atlas"), "architect": ("iris", "plano"), "designer": ("milo", "cubo"), "research": ("lince", "orion"),
         "writer": ("luna", "pluma"), "security": ("vigia", "escudo")}


def _mark():
    return settings.data_dir / "equipo-despues"


def later() -> None:
    _mark().touch()


def offer() -> dict | None:
    """El nombre que se propone para cada rol, si todavía no hay nadie en el equipo ni se dijo «Ahora no»."""
    from .team_actions import existing_profiles
    return None if _mark().exists() or existing_profiles() else names()


def names() -> dict[str, str]:
    from .team_actions import _lead_name, existing_profiles
    taken = {*existing_profiles(), _lead_name().lower()}
    return {role: next((n for n in options if n not in taken), options[-1] + "-2") for role, options in NAMES.items()}


def roles(chosen: list[str]) -> list[str]:
    return list(dict.fromkeys(["dev", *(INTERESTS[c][0] for c in chosen if c in INTERESTS)]))


def clean_name(text: str) -> str:
    """«Sofía Paz» → «sofia-paz»: la persona escribe un nombre, no un identificador."""
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:24].strip("-")


async def start(user: str, chosen: list[str], wanted: dict[str, str]) -> list[dict]:
    """Da de alta a los que faltan para lo que eligió. Primero revisa todos los nombres: o se suman todos, o ninguno."""
    from . import people
    from .team_actions import TeamError, agent_role, check_name, create_agent, existing_profiles
    chosen = [c for c in INTERESTS if c in chosen]
    have, suggested = existing_profiles(), names()
    covered = {agent_role(n) for n in have}
    plan: dict[str, str] = {}
    for role in roles(chosen):
        if role in covered:
            continue
        name = check_name(clean_name(str(wanted.get(role) or "")) or suggested[role])
        if name in have or name in plan.values():
            raise TeamError(T("ya hay alguien que se llama {0}: poné otro nombre", name.capitalize()))
        plan[role] = name
    made = [await create_agent(name, role) for role, name in plan.items()]
    if chosen:
        try:
            people.add(user, T("Le interesa: {0}", ", ".join(T(INTERESTS[c][1]) for c in chosen)), by="bienvenida")
        except (people.PeopleError, OSError) as e:           # ya estaba anotado: el equipo igual quedó
            log.info("intereses de %s: %s", user, e)
    return made
