"""Liberar espacio desde la app (Más → Actualizaciones) y avisar cuando el disco se llena.

Lo que se borra lo decide el guardián de Docker (docker_guard.py, `/hmi/cleanup`): imágenes viejas de la HMI y la caché de
construcción. Proyectos, charlas, respaldos e imágenes de otros programas no entran."""

from __future__ import annotations

import asyncio
import logging
import os
import shutil

import httpx

from .config import settings
from .i18n import T

log = logging.getLogger("hmi.cleanup")

FULL, CALM = 90, 87            # % para avisar, y para volver a poder avisar
EVERY = 30 * 60


class CleanupError(Exception):
    pass


def disk() -> dict:
    """Como lo cuenta `df`: lo reservado para el sistema no figura como libre."""
    d = shutil.disk_usage(settings.data_dir)
    return {"used": round(100 * d.used / (d.used + d.free)), "free": d.free}


async def _ask(method: str) -> dict:
    host = os.environ.get("DOCKER_HOST", "")
    if not settings.stack or not host.startswith("unix://"):
        raise CleanupError(T("en esta instalación se limpia desde la máquina: ./hmictl limpiar --cache"))
    try:
        async with httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=host.removeprefix("unix://")), timeout=600) as c:
            r = await c.request(method, "http://docker/hmi/cleanup")
    except httpx.HTTPError as e:
        raise CleanupError(T("Docker no responde ({0})", type(e).__name__)) from None
    if r.status_code != 200:
        raise CleanupError(T("ya se está limpiando") if "ya se" in r.text else T("Docker no lo permitió"))
    return r.json()


async def check() -> dict:
    return {**await _ask("GET"), "free": disk()["free"]}


async def run() -> dict:
    """Lo liberado es lo que creció el espacio libre, no lo que Docker dice que borró: comparten partes."""
    was = disk()["free"]
    out = await _ask("POST")
    now = disk()["free"]
    log.info("limpieza: %s, libre %d -> %d", out, was, now)
    return {**out, "freed": max(0, now - was), "free": now}


def due() -> dict | None:
    """El disco, si hay que avisar: una sola vez, hasta que baje. La marca queda en un archivo para no repetir al reiniciar."""
    mark, d = settings.data_dir / "disk-warned", disk()
    if d["used"] >= FULL and not mark.exists():
        mark.touch()
        return d
    if d["used"] < CALM:
        mark.unlink(missing_ok=True)
    return None


async def loop() -> None:
    from . import push
    from .runtime import hub
    from .users import allowed
    while True:
        try:
            if d := await asyncio.to_thread(due):
                title, body = T("El disco se está llenando"), T("Está al {0} %: quedan {1} GB. En Más → Servidores → HMI podés liberar espacio.",
                                                                d["used"], round(d["free"] / 1e9))
                # con la app abierta el teléfono no muestra el aviso: va también adentro
                await asyncio.gather(*(c.send({"type": "disk_full", "title": title, "text": body})
                                       for room in hub.rooms.values() for c in list(room.clients) if allowed(c.role, "system_clean")))
                await push.notify_all(title, body, {"kind": "system"}, need="system_clean")
        except Exception as e:  # noqa: BLE001 — un aviso que falla no puede cortar los que siguen
            log.warning("aviso de disco: %s", e)
        await asyncio.sleep(EVERY)
