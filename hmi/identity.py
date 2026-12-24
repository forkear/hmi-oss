"""Nombres: la app se llama HMI; el agente principal se llama como diga Hermes.

El nombre del agente principal es el `display_name` del perfil principal de Hermes (`<HERMES_HOME>/profile.yaml`,
el mismo campo que escribe `hermes profile rename default <Nombre>`). Si no tiene, la HMI lo muestra como
"Aurora" y le pide al agente que lo acuerde en la conversación y lo guarde con `equipo nombre "<Nombre>"`.
"""

from __future__ import annotations

import logging
import os
import re
import tempfile
from pathlib import Path

import yaml

from .i18n import T
from .config import settings

log = logging.getLogger("hmi")

APP_NAME = "HMI"
FALLBACK = "Aurora"          # lo que se muestra mientras el agente principal no tiene nombre
MAX_LEN = 64                    # el mismo límite que Hermes

_cache: tuple[float, str] | None = None


def _path(home: Path | None = None) -> Path:
    return (home or settings.hermes_home) / "profile.yaml"


def _read(path: Path) -> dict:
    try:
        data = yaml.safe_load(path.read_text()) or {}
    except (OSError, yaml.YAMLError):
        return {}
    return data if isinstance(data, dict) else {}


def main_name(home: Path | None = None) -> str:
    """El nombre del agente principal, o "" si todavía no tiene. Se relee solo si el archivo cambió."""
    global _cache
    path = _path(home)
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return ""
    if home is None and _cache and _cache[0] == mtime:
        return _cache[1]
    name = str(_read(path).get("display_name") or "").strip()[:MAX_LEN]
    if home is None:
        _cache = (mtime, name)
    return name


def main_label(home: Path | None = None) -> str:
    return main_name(home) or FALLBACK


def clean(name: str) -> str:
    name = " ".join(str(name or "").split())
    if not name:
        raise ValueError(T("el nombre no puede estar vacío"))
    if len(name) > MAX_LEN:
        raise ValueError(T("el nombre es muy largo (máximo {0} caracteres)", MAX_LEN))
    if any(c in name for c in "[]{}<>`\\"):
        raise ValueError(T("el nombre no puede llevar corchetes, llaves ni barras"))
    return name


def set_main_name(name: str, home: Path | None = None) -> str:
    """Guarda el nombre en el profile.yaml del perfil principal (escritura atómica; el resto del archivo
    queda igual). Devuelve el nombre guardado."""
    global _cache
    name = clean(name)
    path = _path(home)
    data = _read(path)
    old = str(data.get("display_name") or "").strip() or FALLBACK
    data["display_name"] = name
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".profile.", suffix=".yaml")
    try:
        with os.fdopen(fd, "w") as f:
            yaml.safe_dump(data, f, allow_unicode=True, sort_keys=False)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    _rename_soul(path.parent / "SOUL.md", old, name)
    if home is None:
        _cache = None
    log.info("identidad: el agente principal ahora se llama %s", name)
    return name


def _rename_soul(path: Path, old: str, new: str) -> None:
    """Sus instrucciones (SOUL.md) también lo nombran: si quedara el anterior, se presentaría con el nombre viejo."""
    try:
        text = path.read_text()
        fresh = re.sub(rf"(?<!\w){re.escape(old)}(?!\w)", lambda _: new, text)
        if old != new and fresh != text:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(fresh)
            tmp.chmod(path.stat().st_mode & 0o777)
            tmp.replace(path)
    except OSError as e:
        log.warning("identidad: no pude actualizar las instrucciones: %s", e)


def prompt_note(home: Path | None = None) -> str:
    """Lo que el agente principal necesita saber de su nombre en este canal."""
    name = main_name(home)
    if name:
        return (f"En la HMI te llamás {name}. Si el usuario te pide cambiar de nombre, guardalo con "
                "`equipo nombre \"<Nombre>\"` (la app se actualiza sola).\n")
    return ("Todavía no tenés nombre en la HMI (la app te muestra como \"Aurora\"). En esta conversación, "
            "con naturalidad, preguntale al usuario cómo quiere llamarte (o proponé un nombre). Cuando lo acuerden, "
            "guardalo con `equipo nombre \"<Nombre>\"`: la app se actualiza sola.\n")
