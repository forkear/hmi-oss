"""Cómo se reparte el trabajo entre los servidores de modelos cuando no alcanza el lugar.

Una regla para cualquier instalación, con lo que haya:
  - un servidor con varias sesiones: la que se guarda para la charla se presta cuando hace un rato que nadie charla;
  - varios servidores: si el del agente está lleno, la tarea va a otro propio que esté libre y tenga el mismo modelo (con
    otro modelo, solo si la persona lo permite);
  - un servidor con una sesión: nada que repartir.
Un modelo de internet nunca se usa para esto: puede costar plata y saca los datos de la red."""

from __future__ import annotations

import json
import logging
import time

from .config import settings

log = logging.getLogger("hmi")

QUIET = 10 * 60                 # sin charla en este rato: se presta su lugar
DEFAULTS = {"lend": True, "other_model": False}

_last_chat = time.time()        # al arrancar no se sabe si alguien estaba charlando


def _path():
    return settings.data_dir / "sharing.json"


def options() -> dict[str, bool]:
    try:
        d = json.loads(_path().read_text())
    except (OSError, ValueError):
        d = {}
    return {k: bool(d.get(k, v)) if isinstance(d, dict) else v for k, v in DEFAULTS.items()}


def set_options(**kw) -> dict[str, bool]:
    new = {**options(), **{k: bool(v) for k, v in kw.items() if k in DEFAULTS and v is not None}}
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(new))
    tmp.replace(p)
    log.info("reparto: %s", new)
    return new


def chatting() -> None:
    """Alguien está hablando con el agente principal (al empezar y al terminar cada respuesta)."""
    global _last_chat
    _last_chat = time.time()


def idle(quiet: float = 20) -> bool:
    """Nadie está hablando con el agente principal ni hay una reunión: se puede usar su modelo para algo que no apura."""
    from . import meeting_live
    from .runtime import hub
    return time.time() - _last_chat > quiet and not hub.turn and not meeting_live.running()


def lent() -> str:
    """El servidor que ahora presta el lugar de la charla ("" = ninguno)."""
    if time.time() - _last_chat < QUIET or not options()["lend"]:
        return ""
    from . import meeting_live, nodes
    from .runtime import hub
    if hub.turn or meeting_live.running():
        return ""
    main = nodes.find(nodes._main_url())
    return main.url if main and main.ok and nodes._sessions(main) > 1 and not nodes.outside(main.url) else ""


def _others(model: str, free: dict[str, int]) -> list[tuple[bool, str]]:
    """(¿es el mismo?, modelo) de los propios que sirven para agentes, en otro servidor y con lugar ahora."""
    from . import model_down, nodes
    here = nodes.place_of(model)
    if not here["url"] or nodes.outside(here["url"]):
        return []
    now = nodes.find(here["url"])
    sees = any(nodes.same_model(m, here["model"]) for m in now.vision) if now else False
    out = []
    for mid in model_down._own(free):
        to = nodes.place_of(mid)
        if to["url"] == here["url"] or free.get(to["url"], 0) <= 0 or model_down.down(mid):
            continue
        n, twin = nodes.find(to["url"]), same(to["model"], here["model"])
        if twin or not sees or (n and any(nodes.same_model(m, to["model"]) for m in n.vision)):      # quien mira imágenes las tiene que poder mirar
            out.append((twin, mid))
    return out


def elsewhere(model: str, free: dict[str, int], pinned: bool = False) -> str:
    """Con cuál arrancar una tarea cuyo servidor está lleno ("" = que espere): el mismo modelo en otro lado o, si está
    permitido, otro. pinned: la tarea pidió ese modelo, así que solo vale el mismo."""
    found = _others(model, free)
    twin = next((mid for is_same, mid in found if is_same), "")
    return twin or (found[0][1] if found and not pinned and options()["other_model"] else "")


def another(model: str, free: dict[str, int], tried: set[str]) -> str:
    """Otro modelo para una tarea que se repite en el mismo error, si está permitido ("" = no)."""
    if not options()["other_model"]:
        return ""
    return next((mid for is_same, mid in _others(model, free) if not is_same and mid not in tried), "")


def same(a: str, b: str) -> bool:
    """¿Es el mismo modelo, aunque cada servidor lo llame un poco distinto?"""
    from .nodes import short_model
    clean = lambda m: short_model(m).lower().removesuffix(":latest")  # noqa: E731
    return clean(a) == clean(b)
