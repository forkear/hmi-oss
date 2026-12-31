"""Cómo está la máquina: memoria, procesador y temperatura. Lo usan HMI y la casa, cada una para la suya. Se lee de /proc y /sys, que desde el
contenedor muestran los de la máquina (en una VM o en Mac, los de la VM). Lo que no se puede saber no se informa."""

from __future__ import annotations

import os
import time
from pathlib import Path

PROC, SYS = Path("/proc"), Path("/sys")
CPU_CHIPS = ("coretemp", "k10temp", "zenpower", "cpu_thermal", "cpu-thermal", "soc_thermal")
CPU_ZONES = ("x86_pkg_temp", "cpu-thermal", "cpu_thermal", "soc-thermal", "soc_thermal")

SOON, LATE = 1, 60                            # s: antes no hay qué comparar; después, el promedio ya no es «ahora»
_last: tuple[int, int, float, int] | None = None          # (ocupado, total, cuándo, %) de la lectura anterior


def _read(p: Path) -> str:
    try:
        return p.read_text().strip()
    except (OSError, ValueError):
        return ""


def memory() -> dict:
    kb = {}
    for ln in _read(PROC / "meminfo").splitlines():
        k, _, v = ln.partition(":")
        if v.split() and v.split()[0].isdigit():
            kb[k] = int(v.split()[0])
    total, free = kb.get("MemTotal"), kb.get("MemAvailable")
    if not total or free is None:
        return {}
    return {"total_gb": round(total * 1024 / 1e9, 1), "used_gb": round((total - free) * 1024 / 1e9, 1),
            "used": round(100 * (total - free) / total)}


def _ticks() -> tuple[int, int] | None:
    parts = (_read(PROC / "stat").splitlines() or [""])[0].split()[1:9]
    if len(parts) < 5 or not all(p.isdigit() for p in parts):
        return None
    n = [int(p) for p in parts]
    return sum(n) - n[3] - n[4], sum(n)                    # menos «idle» y «iowait»


def cpu() -> int | None:
    """% de uso desde la consulta anterior. Si no la hay o es vieja, se mide un momento."""
    global _last
    now, at, was = _ticks(), time.monotonic(), _last
    if not now:
        return None
    if was and at - was[2] < SOON:
        return was[3]
    if not was or at - was[2] > LATE:
        time.sleep(0.2)
        was, now, at = (*now, at, 0), _ticks() or now, time.monotonic()
    gap = now[1] - was[1]
    used = max(0, min(100, round(100 * (now[0] - was[0]) / gap))) if gap > 0 else was[3]
    _last = (*now, at, used)
    return used


def temperature() -> int | None:
    """La del procesador en °C (la más alta de sus sensores), o None: las máquinas virtuales no suelen tener."""
    found = []
    for chip in sorted((SYS / "class/hwmon").glob("hwmon*")):
        if _read(chip / "name") in CPU_CHIPS:
            found += [_read(f) for f in chip.glob("temp*_input")]
    if not found:
        found = [_read(z / "temp") for z in (SYS / "class/thermal").glob("thermal_zone*") if _read(z / "type") in CPU_ZONES]
    good = [int(x) / 1000 for x in found if x.isdigit() and 1000 < int(x) < 130_000]
    return round(max(good)) if good else None


def status() -> dict:
    return {"memory": memory(), "cpu": cpu(), "temp": temperature(), "cores": os.cpu_count()}
