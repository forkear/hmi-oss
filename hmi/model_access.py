"""A qué servidores de modelos de la red local llegan los contenedores de los agentes.

Salen por un proxy que corta la red local (sandbox/proxy), salvo los servidores de modelos. Acá se escribe esa lista, en
HMI_HOME/sandbox/proxy/modelos: el proxy la relee solo, así que sumar un servidor desde la app alcanza para que lo usen.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from .config import settings

log = logging.getLogger("hmi.model_access")


def _path() -> Path:
    return settings.hermes_home.parent / "sandbox" / "proxy" / "modelos"


def listed() -> list[str]:
    try:
        return _path().read_text().split() if settings.stack else []
    except OSError:
        return []


def sync() -> bool:
    """La pone al día con los que están configurados. Devuelve si cambió."""
    if not settings.stack:
        return False
    from .sandbox_setup import model_hosts
    now = sorted(model_hosts(keep=listed()))
    p = _path()
    if now == listed() or not p.parent.is_dir():
        return False
    tmp = p.with_name(f".modelos.{os.getpid()}")
    tmp.write_text("".join(f"{x}\n" for x in now))
    tmp.chmod(0o644)
    tmp.replace(p)
    log.info("los agentes llegan a: %s", ", ".join(now) or "ninguno de la red local")
    return True
