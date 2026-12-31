"""Con qué programan los agentes. La HMI habla siempre igual («hacé esto en esta carpeta, con este modelo») y cada herramienta
tiene su adaptador en esta carpeta: cómo recibe un trabajo, qué va haciendo y qué sabe hacer.

Para sumar otra: un archivo con una clase que herede de Coder, y anotarla en `_all`. El trabajador (worker.py), el avance en
vivo (live.py), Estado (pulse.py) y la pantalla del agente la toman de acá. Lo que se comprueba después de programar
(opencode_bridge.verify) es de la HMI y vale para todas.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

DEFAULT = "opencode"


@dataclass
class Run:
    """Un pedido para el que programa."""
    workdir: str
    model: str                                   # "proveedor/modelo", como lo elige la persona
    message: str
    session: str = ""                            # para seguir la misma conversación, si la herramienta sabe
    title: str = ""
    timeout: float = 20 * 60
    read_only: bool = False
    name: str = ""                               # el contenedor: con él se lo puede cortar
    env: dict = field(default_factory=dict)      # lo que devolvió setup()
    variant: str = ""
    give_up: Callable[[str], bool] | None = None
    read: Path | None = None                     # las skills de la tarea, solo de lectura


class Coder:
    id = ""
    label = ""
    url = ""
    can: frozenset[str] = frozenset()
    # tools    usa las herramientas de la HMI (captura, mirar imágenes, base de datos)
    # skills   lee las skills de la tarea
    # plan     sabe trabajar sin escribir
    # effort   se le elige cuánto piensa
    # online   usa modelos de internet, con su cuenta

    def available(self) -> bool:
        raise NotImplementedError

    def usable(self, model: str) -> str:
        """Por qué no puede usar ese modelo, o vacío."""
        return ""

    def setup(self, workdir: str, key: str, *, thinks: dict | None = None, skilled: dict | None = None) -> dict:
        """Lo que necesita en el entorno para esta tarea. key: la clave de la tarea para las herramientas de la HMI."""
        return {}

    def run(self, r: Run) -> dict:
        """Trabaja y espera. {"session", "text": [...], "tools": [(cuál, cómo le fue)], "finish", "errors": [...], "code",
        "timed_out", "seconds", "stderr"}. finish = "length" si la respuesta se cortó por larga."""
        raise NotImplementedError

    def steps(self, workspace: str | None, since: float | None, after: int) -> tuple[list[dict], int]:
        """Lo que fue haciendo en esa carpeta después de `after` (la marca que devolvió la vez anterior)."""
        return [], after

    def last(self, workspace: str | None) -> float:
        """Cuándo dio señales por última vez en esa carpeta (0 = nunca)."""
        return 0.0


def _all() -> dict[str, Coder]:
    from .opencode import OpenCode
    return {c.id: c for c in (OpenCode(),)}


def get(which: str = "") -> Coder:
    """El adaptador; si ese ya no está en esta versión, el de siempre."""
    known = _all()
    return known.get(which) or known[DEFAULT]


def listing() -> list[Coder]:
    return list(_all().values())


def of(agent: str) -> Coder:
    """Con cuál programa ese agente."""
    return get(DEFAULT)
