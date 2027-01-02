"""La máquina: cuánto lugar queda, qué hay para actualizar y si hay que reiniciar. La usan HMI y la casa, cada una para la suya.

Ninguna de las dos maneja la máquina. Leen lo que un servicio de root (deploy/servidor.sh) anota en `<carpeta>/servidor/estado`,
y lo único que pueden hacer es dejarle una de cuatro palabras en `<carpeta>/servidor/pedido`.
"""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

from . import medir

ORDENES = ("mirar", "actualizar", "reiniciar", "automaticas")
SITUACIONES = ("bien", "trabajando", "reiniciando", "fallo")
VIEJO = 2 * 86400                                              # anota cada 6 horas: si hace más que no escribe, no está
TOMAR = 60                                                     # lo que puede tardar en tomar un pedido
TOPE = 7200


def _ahora(carpeta: Path) -> dict:
    """Lo que se mide en el momento, sin permiso de nadie. En un contenedor, /proc da la memoria de la máquina entera."""
    d = shutil.disk_usage(carpeta)
    out = {"disco": d.total, "libre": d.free, "uso": medir.status()}
    try:
        m = {k: int(v.split()[0]) * 1024 for k, v in (ln.split(":", 1) for ln in Path("/proc/meminfo").read_text().splitlines())}
        out.update(memoria=m["MemTotal"], memoria_libre=m["MemAvailable"])
        out["prendida"] = int(float(Path("/proc/uptime").read_text().split()[0]))
    except (OSError, KeyError, ValueError, IndexError):
        pass
    return out


def estado(carpeta: Path) -> dict:
    out = {**_ahora(carpeta), "servicio": False, "situacion": "", "mensaje": "", "cuando": 0, "sistema": "", "pendientes": 0, "seguridad": 0,
           "reiniciar": False, "automaticas": False, "apt": False,
           "avance": 0, "detalle": False, "paquetes": [], "instalados": [], "instalado_cuando": 0}
    d = carpeta / "servidor"
    try:
        with open(d / "estado", encoding="utf-8", errors="replace") as f:
            lineas = f.read(200_000).splitlines()
    except OSError:
        return out
    for ln in lineas:
        k, _, v = ln.partition("=")
        if k == "situacion" and v in SITUACIONES:
            out[k] = v
        elif k in ("cuando", "pendientes", "seguridad", "avance", "instalado_cuando") and v.isdecimal():
            out[k] = int(v[:12])
        elif k in ("reiniciar", "automaticas", "apt", "detalle"):
            out[k] = v == "1"
        elif k in ("sistema", "mensaje"):
            out[k] = v[:300]
        elif k in ("paquete", "instalado"):
            p = [x[:100] for x in (v.split("|") + [""] * 5)[:5]]
            if p[0] and len(out[k + "s"]) < 300:
                out[k + "s"].append({"nombre": p[0], "de": p[1], "a": p[2], "seguridad": p[3] == "1", "que": p[4]})
    out["avance"] = min(100, out["avance"])
    t = time.time()
    out["servicio"] = bool(out["situacion"]) and t - out["cuando"] < VIEJO
    try:
        pedido, desde = (d / "pedido").read_text()[:16].strip(), (d / "pedido").stat().st_mtime
    except (OSError, ValueError):
        pedido = ""
    if pedido and t - desde > TOMAR:                           # nadie lo tomó
        out["servicio"] = False
    elif pedido:
        out.update(situacion="reiniciando" if pedido == "reiniciar" else "trabajando", mensaje="", avance=0)
    elif out["situacion"] == "reiniciando" and out.get("prendida", 0) < t - out["cuando"]:
        out["situacion"] = "bien"                              # ya volvió
    elif out["situacion"] == "trabajando" and t - out["cuando"] > TOPE:
        out["situacion"] = "fallo"
    return out


def pedir(carpeta: Path, orden: str) -> str:
    """Deja la palabra. Devuelve "" o por qué no: orden, sin_servicio, ocupado."""
    if orden not in ORDENES:
        return "orden"
    e = estado(carpeta)
    if not e["servicio"]:
        return "sin_servicio"
    if e["situacion"] in ("trabajando", "reiniciando"):
        return "ocupado"
    d = carpeta / "servidor"
    tmp = d / f".pedido.{os.getpid()}"
    tmp.write_text(orden + "\n")
    tmp.replace(d / "pedido")
    return ""
