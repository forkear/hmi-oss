"""Orden de la casa, sola y sin molestar: el historial interno de OpenCode y la memoria de las voces.

OpenCode anota cada cambio de cada mensaje en su tabla `event` y no la limpia nunca: a la semana son cientos de MB. Retoma
las sesiones con `message` y `part`, y numera con `event_sequence`: esas no se tocan."""

from __future__ import annotations

import asyncio
import ctypes
import gc
import logging
import shutil
import sqlite3
import time

from .config import settings

log = logging.getLogger("hmi.tidy")

EVERY = 120
OLD = 86400                    # sesiones sin movimiento desde hace un día
DAILY = 20 * 3600
WORTH = 50 * 1024 * 1024       # achicar el archivo recién cuando hay esto para recuperar
busy = False                   # el trabajador no arranca tareas mientras tanto


def prune(path, now: float | None = None) -> tuple[int, int]:
    """(anotaciones borradas, bytes recuperados)."""
    if not path.is_file():
        return 0, 0
    con = sqlite3.connect(path, timeout=5, isolation_level=None)
    try:
        cols = {t: {r[1] for r in con.execute(f"PRAGMA table_info({t})")} for t in ("event", "event_sequence", "session", "message", "part")}
        if not (all(cols.values()) and "aggregate_id" in cols["event"] and "time_updated" in cols["session"]):
            return 0, 0                      # otra versión de OpenCode, con otro formato: no se toca
        old = [r[0] for r in con.execute("SELECT id FROM session WHERE time_updated < ?", (((now or time.time()) - OLD) * 1000,))]
        gone = sum(con.execute("DELETE FROM event WHERE aggregate_id = ?", (s,)).rowcount for s in old)      # de a una: no traba la base
        page, free = (con.execute(f"PRAGMA {p}").fetchone()[0] for p in ("page_size", "freelist_count"))
        size = path.stat().st_size
        if page * free < WORTH or shutil.disk_usage(path.parent).free < 2 * size:
            return gone, 0
        con.execute("VACUUM")
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        return gone, max(0, size - path.stat().st_size)
    finally:
        con.close()


async def history() -> None:
    """Una vez por día, y solo si no hay nadie trabajando."""
    global busy
    from . import versions, worker
    mark = settings.data_dir / "tidy-last"
    if mark.exists() and time.time() - mark.stat().st_mtime < DAILY or worker.jobs or versions.busy:
        return
    busy = True
    try:
        if await asyncio.to_thread(versions.running):
            return
        gone, freed = await asyncio.to_thread(prune, versions._db())
        await asyncio.to_thread(mark.touch)
        if gone or freed:
            log.info("historial de OpenCode: %d anotaciones viejas borradas, %d MB recuperados", gone, freed // 10**6)
    finally:
        busy = False


async def voices() -> None:
    """Suelta los modelos de voz que nadie usa y le devuelve esa memoria al sistema."""
    from .runtime import stt, tts
    if any([await tts.rest(), await stt.rest_local()]):
        await asyncio.to_thread(_give_back)


def _give_back() -> None:
    gc.collect()
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):        # no es glibc
        pass


async def loop() -> None:
    while True:
        await asyncio.sleep(EVERY)
        for step in (voices, history):
            try:
                await step()
            except Exception as e:  # noqa: BLE001 — es limpieza: si falla, se intenta después
                log.warning("%s: %s", step.__name__, e)
