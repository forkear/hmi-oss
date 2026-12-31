"""Con qué programan los agentes. La HMI habla siempre igual («hacé esto en esta carpeta, con este modelo») y cada herramienta
tiene su adaptador en esta carpeta: cómo recibe un trabajo, qué va haciendo y qué sabe hacer.

Para sumar otra: un archivo con una clase que herede de Coder, y anotarla en `_all`. El trabajador (worker.py), el avance en
vivo (live.py), Estado (pulse.py) y la pantalla del agente la toman de acá. Lo que se comprueba después de programar
(opencode_bridge.verify) es de la HMI y vale para todas.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from ..i18n import T

DEFAULT = "opencode"
_lock = threading.Lock()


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
    command = ""                     # cómo se lo abre en la terminal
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
    from .syndicoder import Syndicoder
    return {c.id: c for c in (OpenCode(), Syndicoder())}


def get(which: str = "") -> Coder:
    """El adaptador; si ese ya no está en esta versión, el de siempre."""
    known = _all()
    return known.get(which) or known[DEFAULT]


def listing() -> list[Coder]:
    return list(_all().values())


def of(agent: str) -> Coder:
    """Con cuál programa ese agente."""
    return get(chosen().get(agent, ""))


def _path() -> Path:
    from ..config import settings
    return settings.data_dir / "coders.json"


def chosen() -> dict[str, str]:
    """{agente: herramienta} de los que no usan la de siempre."""
    try:
        d = json.loads(_path().read_text())
    except (OSError, ValueError):
        return {}
    return {str(k): str(v) for k, v in d.items()} if isinstance(d, dict) else {}


def choose(agent: str, which: str) -> Coder:
    """Elige con cuál programa ese agente. El modelo que tenga elegido no cambia."""
    from ..auth import _write_private
    coder = _all().get(which)
    if not coder:
        raise ValueError(T("esa herramienta no existe"))
    if which != DEFAULT and not coder.available():
        raise ValueError(T("{0} no está instalado: actualizá la HMI", coder.label))
    with _lock:
        d = chosen()
        d.pop(agent, None)
        if which != DEFAULT:
            d[agent] = which
        _write_private(_path(), d)
    return coder


def why_not(coder: Coder, model: str, kind: str = "") -> str:
    """Por qué esa herramienta no puede con este trabajo, o vacío. Si no puede, lo hace la de siempre."""
    if coder.id == DEFAULT:
        return ""
    if kind == "house" and "tools" not in coder.can:
        return T("{0} no usa las herramientas de planos", coder.label)
    if not coder.available():
        return T("{0} no está instalado", coder.label)
    return coder.usable(model)
