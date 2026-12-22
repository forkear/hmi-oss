"""Agentes que trabajan con OpenCode directo (sin un Hermes en el medio).

Un subagente de Hermes era un modelo que le daba órdenes a OpenCode, que es otro modelo: dos ciclos que se podían
trabar, dos instrucciones que se podían ignorar y unos 6K de contexto gastados antes de empezar. Un agente de este
tipo es solo su ficha (la misma forma que un perfil de Hermes: profile.yaml, config.yaml con el servidor y el modelo,
SOUL.md con su personalidad) y sus tareas las corre la HMI con OpenCode (worker.py).

Viven en data/crew/<nombre>/ y no en la carpeta de perfiles de Hermes: su despachador saltea a los asignados que no
son perfiles suyos (los deja para un trabajador de afuera, que acá es la HMI). Pasar un agente de un motor al otro es
mover su carpeta (to_opencode / to_hermes), sin perder su nombre, rol, voz, equipo ni tareas.
"""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

from .i18n import T
from .config import settings

log = logging.getLogger("hmi.crew")

ENGINE_HERMES, ENGINE_OPENCODE = "hermes", "opencode"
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


def engine(name: str) -> str:
    return ENGINE_OPENCODE if is_crew(name) else ENGINE_HERMES


def _hermes_dir(name: str) -> Path:
    return settings.hermes_home / "profiles" / name


def to_opencode(name: str) -> str:
    """Pasa un subagente de Hermes a OpenCode directo. Su carpeta de Hermes queda archivada (no se borra)."""
    src = _hermes_dir(name)
    if is_crew(name):
        return T("{0} ya trabaja con OpenCode directo.", name)
    if not (src / "config.yaml").is_file():
        raise CrewError(T("no existe el subagente «{0}»", name))
    dst = dir_of(name)
    dst.mkdir(parents=True, exist_ok=True)
    for f in _KEEP:
        if (src / f).is_file():
            shutil.copy2(src / f, dst / f)
    archive = settings.hermes_home / "profiles-archivados"
    archive.mkdir(parents=True, exist_ok=True)
    target = archive / name
    if target.exists():
        shutil.rmtree(target)
    src.replace(target)                        # Hermes deja de verlo como perfil: sus tareas las toma la HMI
    log.info("crew: %s pasa a OpenCode directo (perfil de Hermes archivado en %s)", name, target)
    return T("{0} ahora trabaja con OpenCode directo.", name)


def to_hermes(name: str) -> str:
    """Vuelta atrás: el perfil archivado vuelve a Hermes, con la ficha actual (modelo, personalidad)."""
    if not is_crew(name):
        return T("{0} ya trabaja con Hermes.", name)
    archived = settings.hermes_home / "profiles-archivados" / name
    if not archived.is_dir():
        raise CrewError(T("no está el perfil de Hermes de {0} para volver (se creó con OpenCode directo)", name))
    dst = _hermes_dir(name)
    if dst.exists():
        raise CrewError(T("ya hay un perfil de Hermes llamado {0}", name))
    archived.replace(dst)
    for f in _KEEP:
        if (dir_of(name) / f).is_file():
            shutil.copy2(dir_of(name) / f, dst / f)
    shutil.rmtree(dir_of(name))
    log.info("crew: %s vuelve a Hermes", name)
    return T("{0} vuelve a trabajar con Hermes.", name)


def create(name: str, description: str, soul: str, model_cfg: dict) -> Path:
    """Agente nuevo con OpenCode directo: su ficha y el servidor/modelo con que piensa."""
    import yaml
    d = dir_of(name)
    if d.exists() or _hermes_dir(name).exists():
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
