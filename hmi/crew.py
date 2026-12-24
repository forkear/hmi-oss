"""Los agentes del equipo: cada uno es una ficha, y sus tareas las corre la HMI con OpenCode (worker.py).

La ficha vive en data/crew/<nombre>/: profile.yaml (descripción), config.yaml (servidor y con qué mira imágenes) y
SOUL.md (sus instrucciones y el modelo con que programa). No está en la carpeta de perfiles de Hermes: su despachador
saltea a los asignados que no son perfiles suyos y los deja para un trabajador de afuera, que acá es la HMI. De Hermes
son el agente principal y el tablero de tareas.
"""

from __future__ import annotations

import logging
import shutil
import time
from pathlib import Path

from .i18n import T
from .config import settings

log = logging.getLogger("hmi.crew")

_KEEP = ("profile.yaml", "config.yaml", "SOUL.md", "effort.json")      # lo que define al agente; lo demás de Hermes queda archivado


class CrewError(Exception):
    pass


def root() -> Path:
    return settings.data_dir / "crew"


def dir_of(name: str) -> Path:
    return root() / name


def names() -> set[str]:
    r = root()
    if not r.is_dir():
        return set()
    return {p.name for p in r.iterdir() if p.is_dir() and not p.name.startswith(".") and (p / "config.yaml").is_file()}


def is_crew(name: str) -> bool:
    return bool(name) and (dir_of(name) / "config.yaml").is_file()


def _hermes_dir(name: str) -> Path:
    return settings.hermes_home / "profiles" / name


def adopt(name: str) -> None:
    """Trae al equipo a un agente de cuando cada uno era un perfil de Hermes: su ficha pasa acá y la carpeta de Hermes
    queda archivada (no se borra: ahí está el detalle de sus tareas viejas y de lo que consumió)."""
    src, dst = _hermes_dir(name), dir_of(name)
    dst.mkdir(parents=True, exist_ok=True)
    for f in _KEEP:
        if (src / f).is_file():
            shutil.copy2(src / f, dst / f)
    archive = settings.hermes_home / "profiles-archivados"
    archive.mkdir(parents=True, exist_ok=True)
    target = archive / name
    if target.exists():
        target.replace(archive / f"{name}-{int(time.time())}")
    src.replace(target)                        # Hermes deja de verlo como perfil: sus tareas las toma la HMI
    log.info("crew: %s pasa a OpenCode directo (perfil de Hermes archivado en %s)", name, target)


def create(name: str, description: str, soul: str, model_cfg: dict) -> Path:
    """La ficha de un agente nuevo."""
    import yaml
    d = dir_of(name)
    if d.exists() :
        raise CrewError(T("ya existe «{0}»", name))
    d.mkdir(parents=True)
    (d / "profile.yaml").write_text(yaml.safe_dump({"description": description[:200]}, allow_unicode=True))
    (d / "config.yaml").write_text(yaml.safe_dump({"model": dict(model_cfg)}, allow_unicode=True, sort_keys=False))
    (d / "config.yaml").chmod(0o600)
    (d / "SOUL.md").write_text(soul.strip() + "\n")
    return d


def remove(name: str) -> None:
    if is_crew(name):
        shutil.rmtree(dir_of(name))
