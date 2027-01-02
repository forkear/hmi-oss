"""Actualizar la HMI desde la app.

La app corre en un contenedor sin manejo de la máquina, y así tiene que seguir. Lo que hace es dejar una palabra
(las de WORDS) en HMI_HOME/actualizador/pedido; un servicio de la máquina (deploy/actualizador.sh, con el
usuario que instaló) la ve, hace lo suyo y cuenta cómo va en HMI_HOME/actualizador/estado (lo de Hermes y lo de Syndicoder, en estado-hermes y estado-syndicoder).
"""

from __future__ import annotations

import logging
import os
import re
import time
from pathlib import Path

from .i18n import T
from .config import settings

log = logging.getLogger("hmi.update")

SITUATIONS = ("al_dia", "hay", "sin_datos", "actualizando", "listo", "fallo")
STALE = 3 * 86400            # el servicio mira una vez por día: si hace más que no escribe, no está
PICKUP = 45                  # lo que puede tardar en tomar un pedido
MAX_RUN = 5400
WORDS = ("mirar", "actualizar", "hermes", "hermes-volver", "syndicoder", "syndicoder-volver", "modelo", "copia", "copia-lugares", "copia-ver", "copia-recuperar")
BAR = {"avance": "from", "hasta": "to", "dura": "secs"}       # por dónde va el paso, hasta dónde llega y lo que suele tardar
NO_BAR = {"from": 0, "to": 3, "secs": 10, "elapsed": 0}
COMMIT = re.compile(r"[0-9a-f]{40}")


VERSION = re.compile(r"v\d{1,4}\.\d{1,4}\.\d{1,4}")


class UpdateError(Exception):
    pass


def folder() -> Path:
    return settings.hermes_home.parent / "actualizador"


def _read(name: str) -> dict:
    out = {"available": False, "status": "", "message": "", "when": 0, "changes": [], "backup": "", "hermes_previous": "", "syndicoder_previous": "",
           "bar": {"from": 0, "to": 0, "secs": 0, "elapsed": 0}}
    try:
        with open(folder() / name, encoding="utf-8", errors="replace") as f:
            lines = f.read(8000).splitlines()
    except OSError:
        return out
    for ln in lines:
        k, _, v = ln.partition("=")
        if k == "situacion" and v in SITUATIONS:
            out["status"] = v
        elif k == "cuando" and v.isdigit():
            out["when"] = int(v)
        elif k == "mensaje":
            out["message"] = v[:400]
        elif k == "respaldo":
            out["backup"] = v[:60]
        elif k == "hermes_anterior" and VERSION.fullmatch(v):
            out["hermes_previous"] = v[1:]
        elif k == "syndicoder_anterior" and COMMIT.fullmatch(v):
            out["syndicoder_previous"] = v
        elif k in BAR and v.isdecimal():
            out["bar"][BAR[k]] = min(int(v[:6]), 7200 if k == "dura" else 100)
        elif k == "cambio" and len(out["changes"]) < 20:
            out["changes"].append(v[:160])
    out["bar"]["elapsed"] = max(0, int(time.time()) - out["when"])
    return out


def state() -> dict:
    """{available, status, message, when, changes, backup…}. `available`: hay un servicio que atienda."""
    out = _read("estado") if settings.stack else _read("")
    now = time.time()
    out["available"] = bool(out["status"]) and now - out["when"] < STALE
    asked = _asked()
    if asked:
        word, at = asked
        if now - at > PICKUP:            # nadie lo tomó
            out.update(status="fallo", available=False,
                       message=T("El servicio que actualiza no contesta en la máquina. Corré ./instalar una vez, o ./hmictl actualizar."))
        elif word == "actualizar":
            out.update(status="actualizando", message=T("Empezando…"), bar=dict(NO_BAR))
        elif word == "mirar":
            out["checking"] = True
    elif out["status"] == "actualizando" and now - out["when"] > MAX_RUN:
        out.update(status="fallo", message=T("La actualización quedó a mitad de camino. Mirá ./hmictl estado en la máquina."))
    return out


def tool(name: str) -> dict:
    """Cómo va (o cómo salió) la actualización de Hermes o de Syndicoder: {status, message, when, previous}."""
    out = {"status": "", "message": "", "when": 0, "previous": "", "bar": dict(NO_BAR)}
    if not settings.stack:
        return out
    d, now, asked = _read(f"estado-{name}"), time.time(), _asked()
    out.update(status=d["status"], message=d["message"], when=d["when"], previous=_read("estado")[f"{name}_previous"], bar=d["bar"])
    if asked and asked[0].startswith(name) and now - asked[1] <= PICKUP:
        out.update(status="actualizando", message=T("Empezando…"), bar=dict(NO_BAR))
    elif d["status"] == "actualizando" and now - d["when"] > MAX_RUN:
        out.update(status="fallo", message=T("La actualización quedó a mitad de camino. Mirá ./hmictl estado en la máquina."))
    return out


def hermes() -> dict:
    return tool("hermes")


def waiting() -> bool:
    """Hay un pedido que el servicio todavía no tomó."""
    return _asked() is not None


def _asked() -> tuple[str, float] | None:
    p = folder() / "pedido"
    try:
        return p.read_text()[:32].strip(), p.stat().st_mtime
    except OSError:
        return None


def ask(word: str) -> None:
    if word not in WORDS:
        raise UpdateError(T("pedido desconocido"))
    now = state()
    if not now["available"]:
        raise UpdateError(T("la máquina no tiene el servicio para actualizar desde la app: corré ./instalar una vez"))
    if "actualizando" in (now["status"], hermes()["status"], tool("syndicoder")["status"]):
        raise UpdateError(T("ya se está actualizando"))
    from . import backups
    if backups.running():
        raise UpdateError(T("se está haciendo un backup: probá en unos minutos"))
    d = folder()
    tmp = d / f".pedido.{os.getpid()}"
    d.mkdir(exist_ok=True)
    tmp.write_text(word + "\n")
    tmp.replace(d / "pedido")
    log.info("actualizador: pedido «%s»", word)
