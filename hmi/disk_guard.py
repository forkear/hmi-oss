"""Tope de disco de lo que corre en los contenedores de trabajo: la terminal, los programas, las vistas previas y los agentes.

Docker no puede limitar cuánto escribe un contenedor en la mayoría de los discos (overlay2 sobre ext4), así que se mira. Ver
cuánto queda libre no cuesta nada: recién cuando bajó bastante se mide quién fue, contando lo que el contenedor escribió adentro
(se borra con él) y los archivos nuevos en la carpeta del proyecto y en sus descargas. El que se pasó, se detiene.
Un archivo solo tampoco puede pasar el tope: eso lo frena Linux (`--ulimit fsize`, en sandbox.py).
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from .config import settings
from .i18n import T

log = logging.getLogger("hmi.disk_guard")

EVERY = 3
RESERVE = 2 * 10**9                       # con menos libre que esto, se detiene al que más escribió aunque no llegue al tope
UNITS = {"B": 1, "KB": 10**3, "MB": 10**6, "GB": 10**9, "TB": 10**12}

stopped: dict[str, str] = {}              # contenedor -> por qué, para contárselo a quien lo usaba
_last: dict[str, int] = {}


def cap() -> int:
    return int(settings.disk_cap * 10**9)


def _free() -> dict[str, int]:
    """Donde están los datos, y donde Docker guarda los contenedores (la raíz de este): pueden ser dos discos."""
    return {str(p): shutil.disk_usage(p).free for p in (settings.data_dir, Path("/")) if Path(p).exists()}


def _bytes(text: str) -> int:
    m = re.match(r"([\d.]+)\s*([kKMGT]?B)", text)
    return int(float(m[1]) * UNITS[m[2].upper()]) if m else 0


def written(folder: str, since: float) -> int:
    """Lo que ocupan los archivos creados o cambiados desde entonces. No sigue enlaces."""
    total, todo = 0, [folder]
    while todo:
        try:
            with os.scandir(todo.pop()) as it:
                for e in it:
                    try:
                        st = e.stat(follow_symlinks=False)
                        if e.is_dir(follow_symlinks=False):
                            todo.append(e.path)
                        elif st.st_ctime >= since:
                            total += st.st_blocks * 512
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def weigh() -> list[dict]:
    """Lo que escribió cada contenedor de trabajo que está andando."""
    from . import sandbox
    r = subprocess.run([sandbox._docker(), "ps", "--size", "--filter", f"label={sandbox.LABEL}", "--format",
                        '{{.Names}}|{{.Size}}|{{.Label "hmi.since"}}|{{.Label "hmi.work"}}'], capture_output=True, text=True, timeout=60)
    out, seen = [], {}
    for line in r.stdout.splitlines():
        name, size, since, work = (line.split("|", 3) + [""] * 4)[:4]
        own, start, shared = _bytes(size), float(since or 0), 0
        if work and start:
            key = (work, start)
            if key not in seen:
                seen[key] = sum(written(str(d), start) for d in (work, sandbox.libs_dir(work)))
            shared = seen[key]
        out.append({"name": name, "own": own, "total": own + shared, "since": start})
    return out


def pick(boxes: list[dict], short: bool) -> dict | None:
    """Uno por vez: el que más escribió adentro, y si es por la carpeta (la pueden compartir dos), el último que arrancó."""
    over = [b for b in boxes if b["total"] > cap()] or ([b for b in boxes if b["total"] > RESERVE / 10] if short else [])
    return max(over, key=lambda b: (b["own"] > b["total"] / 2, b["own"] if b["own"] > b["total"] / 2 else b["since"]), default=None)


def tick() -> dict | None:
    from . import sandbox
    now = _free()
    short = any(v < RESERVE for v in now.values())
    fell = any(_last.get(k, v) - v > (RESERVE / 20 if short else cap() / 5) for k, v in now.items())
    for k, v in now.items():
        _last[k] = v if fell or k not in _last else max(v, _last[k])
    if not fell:
        return None
    bad = pick(weigh(), short)
    if not bad:
        return None
    gb = f"{bad['total'] / 1e9:.1f}"
    why = T("lo detuve porque ya había ocupado {0} GB de disco (el tope es {1})", gb, f"{settings.disk_cap:g}") if bad["total"] > cap() \
        else T("lo detuve porque queda poco disco, y había ocupado {0} GB", gb)
    if len(stopped) > 200:
        stopped.clear()
    stopped[bad["name"]] = why
    log.warning("disco: %s: %s", bad["name"], why)
    sandbox.kill(bad["name"])
    return bad


async def loop() -> None:
    from . import sandbox
    if not sandbox.enabled() or settings.disk_cap <= 0:
        return
    while True:
        t = time.monotonic()
        try:
            await asyncio.to_thread(tick)
        except Exception as e:  # noqa: BLE001 — si una medición falla, la próxima vuelve a mirar
            log.warning("no pude medir el disco: %s", e)
        await asyncio.sleep(max(EVERY, 3 * (time.monotonic() - t)))        # si medir tarda, se mide menos seguido
