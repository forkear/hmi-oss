"""Con quién habla la HMI: el agente principal (perfil principal de Hermes) o un subagente del equipo.

Hermes sirve cada perfil en su propia ruta (`gateway.multiplex_profiles`): el principal en
http://…:8642/ y un subagente en http://…:8642/p/<nombre>/, cada uno con su propia clave
(API_SERVER_KEY en el .env del perfil; la HMI la genera la primera vez que hace falta).

Cada agente tiene en la HMI su conversación actual y su voz de Piper (state.json).
"""

from __future__ import annotations

import logging
import os
import re
import secrets
from pathlib import Path

from .config import settings

log = logging.getLogger("hmi")

MAIN = "default"
_KEY_LINE = re.compile(r"^\s*API_SERVER_KEY\s*=\s*(.+?)\s*$", re.M)


def profile_dir(name: str) -> Path:
    from .team_actions import profile_dir as pd
    return pd(name)


def names() -> list[str]:
    from .team_actions import existing_profiles
    return [MAIN] + sorted(existing_profiles())


def exists(name: str) -> bool:
    return name == MAIN or name in names()


def label(name: str) -> str:
    from .identity import main_label
    return main_label() if name == MAIN else name[:1].upper() + name[1:]


def url_for(name: str) -> str:
    return settings.hermes_url if name == MAIN else f"{settings.hermes_url}/p/{name}"


def key_for(name: str) -> str:
    """La clave de la API para ese perfil. Si el subagente no tiene, se la crea (y Hermes la toma sin
    reiniciar: la lee del .env del perfil en cada pedido)."""
    if name == MAIN:
        return settings.hermes_key
    env = profile_dir(name) / ".env"
    try:
        text = env.read_text()
    except FileNotFoundError:
        text = ""
    m = _KEY_LINE.search(text)
    if m and len(m.group(1).strip("'\"")) >= 16:
        return m.group(1).strip("'\"")
    key = secrets.token_urlsafe(32)
    env.parent.mkdir(parents=True, exist_ok=True)
    with open(env, "a") as f:
        f.write(f"{'' if not text or text.endswith(chr(10)) else chr(10)}"
                f"\n# Clave de la API para la HMI (/p/{name}/); la generó la HMI\nAPI_SERVER_KEY={key}\n")
    os.chmod(env, 0o600)
    log.info("agentes: clave de la API creada para %s", name)
    return key


def listing(current: str) -> list[dict]:
    from .team import profiles
    out = []
    for p in profiles():
        out.append({"id": p["id"], "name": label(p["id"]), "description": p["description"],
                    "current": p["id"] == current, "main": p["id"] == MAIN})
    return out
