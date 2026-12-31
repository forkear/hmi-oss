"""Las copias de seguridad en otro disco: dónde, cada cuánto y cuántas. Se maneja desde Más → Backups.

La app no toca el disco: deja en HMI_HOME/copias lo que se eligió y le pide el trabajo al servicio de la máquina
(app_update.ask → deploy/copias.sh, que escribe con hmi/backup_box.py). Acá está cuándo toca y cómo se cuenta.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import time
from pathlib import Path

from . import app_update, backup_box as box
from .config import settings
from .i18n import T

EVERY, KEEP = (1, 2, 7, 30), (3, 7, 14, 30)
WINDOW = 5                                                     # horas desde la elegida: después molestaría, se espera a la noche siguiente
RETRY = 3600
STUCK = 5400
BUSY = ("copiando", "recuperando", "mirando")


class BackupError(Exception):
    pass


def folder() -> Path:
    return settings.hermes_home.parent / "copias"


def _lines(name: str) -> dict:
    p = folder() / name
    try:
        text = "" if p.is_symlink() else p.read_text(encoding="utf-8", errors="replace")[:8000]
    except OSError:
        return {}
    return dict(ln.split("=", 1) for ln in text.splitlines() if "=" in ln)


def _json(name: str) -> dict:
    p = folder() / name
    try:
        d = {} if p.is_symlink() else json.loads(p.read_text(encoding="utf-8", errors="replace")[:4_000_000])
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def _write(name: str, text: str) -> None:
    d = folder()
    if d.is_symlink():
        raise BackupError(T("No se pudo."))
    d.mkdir(mode=0o700, exist_ok=True)
    tmp = d / f".{name}.{os.getpid()}"
    tmp.unlink(missing_ok=True)
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
        f.write(text)
    tmp.replace(d / name)


def _int(v, default: int = 0) -> int:
    return int(v) if str(v).isdecimal() else default


# ---------------------------------------------------------------- lo elegido

def config() -> dict:
    c = _lines("config")
    every, hour, keep = _int(c.get("cada"), 1), _int(c.get("hora"), 3), _int(c.get("guardar"), 7)
    return {"on": c.get("activa") == "1", "place": c.get("lugar", ""), "name": c.get("nombre", "")[:80], "every": every if every in EVERY else 1,
            "hour": hour if hour < 24 else 3, "keep": keep if keep in KEEP else 7, "since": _int(c.get("desde"))}


def key(make: bool = False) -> str:
    try:
        k = "" if (folder() / "clave").is_symlink() else box.clean_key((folder() / "clave").read_text()[:100])
    except OSError:
        k = ""
    if not k and make:
        k = box.new_key()
        _write("clave", k + "\n")
    return k


def save(msg: dict) -> None:
    c = config()
    place = str(msg.get("place", c["place"]))
    if place != c["place"] or not place:
        p = next((x for x in places() if x["id"] == place), None)
        if not p:
            raise BackupError(T("Ese disco ya no está. Enchufalo y elegilo de nuevo."))
        c.update(place=p["id"], name=re.sub(r"[\r\n=]", " ", p["name"]))
    for k, valid in (("every", EVERY), ("keep", KEEP), ("hour", range(24))):
        if k in msg:
            if type(msg[k]) is not int or msg[k] not in valid:
                raise BackupError(T("No se pudo."))
            c[k] = msg[k]
    on = msg.get("on", c["on"]) is True
    since = int(time.time()) if on and not c["on"] else c["since"]
    key(make=True)
    _write("config", f"activa={int(on)}\nlugar={c['place']}\nnombre={c['name']}\ncada={c['every']}\nhora={c['hour']}\nguardar={c['keep']}\ndesde={since}\n")


def places() -> list[dict]:
    return [{k: p[k] for k in ("id", "kind", "name", "model", "size", "free")} for p in box.places(_json("discos.json"))]


# ---------------------------------------------------------------- cómo va

def why(code: str, detail: str = "") -> str:
    return {
        "sin_disco": T("No encontré el disco. Fijate que esté enchufado."),
        "montar": T("No pude abrir el disco: puede estar dañado, o haberse sacado sin expulsar."),
        "escribir": T("No pude escribir en el disco: puede estar lleno, protegido o dañado."),
        "lleno": T("No hay lugar en el disco para otra copia. Usá uno más grande, o guardá menos copias."),
        "lleno_aca": T("No hay lugar en esta máquina para abrir la copia."),
        "danada": T("La copia no se pudo leer bien: está dañada."),
        "clave": T("Esa no es la clave de esta copia."),
        "sin_clave": T("Falta la clave de recuperación. Volvé a elegir el disco."),
        "ocupada": T("Hay agentes trabajando. Se vuelve a probar en un rato."),
        "infra": T("No pude copiar las aplicaciones de Infra."),
        "no_esta": T("Esa copia ya no está."),
        "otra_carpeta": T("Esa copia es de una HMI instalada en {0}. Para recuperarla, instalá HMI en esa misma carpeta.", detail),
        "restaurar": T("No pude poner los datos de la copia. Los de antes siguen guardados en la máquina."),
        "respaldo": T("No pude juntar los datos de HMI: {0}", detail),
        "sin_servicio": T("El servicio de esta máquina no contesta. Corré ./instalar una vez."),
    }.get(code, T("Algo falló al hacer el backup."))


def _asked() -> str:
    """El pedido que todavía nadie tomó."""
    a = app_update._asked()
    return a[0] if a and a[0].startswith("copia") else ""


def state() -> dict:
    s, now = _lines("estado"), time.time()
    out = {"status": s.get("situacion", ""), "what": s.get("que", ""), "when": _int(s.get("cuando")), "step": s.get("paso", ""), "message": "", "detail": s.get("detalle", "")}
    if out["status"] in BUSY and now - out["when"] > STUCK:
        out.update(status="fallo", step="interno")
    if out["status"] == "fallo":
        out["message"] = why(out["step"], out["detail"])
    asked = _asked()
    if asked and asked != "copia-lugares":
        out.update(status={"copia": "copiando", "copia-ver": "mirando"}.get(asked, "recuperando"), step="", message="")
    return out


def running() -> bool:
    return state()["status"] in ("copiando", "recuperando")


def last() -> dict:
    u = _lines("ultimo")
    return {"when": _int(u.get("cuando")), "bytes": _int(u.get("bytes")), "free": _int(u.get("free")), "copies": _int(u.get("copies")),
            "infra": u.get("infra") == "1", "missed": u.get("mal", "").split()[:20]} if u else {}


def next_at(c: dict, done: int, now: float) -> float:
    """Cuándo toca la próxima. Sin ninguna todavía, la primera noche."""
    at = lambda day: dt.datetime.combine(day, dt.time(c["hour"])).timestamp()       # noqa: E731
    if done:
        return at(dt.date.fromtimestamp(done) + dt.timedelta(days=c["every"]))
    first = dt.datetime.fromtimestamp(c["since"] or now)
    return at(first.date() + dt.timedelta(days=int(first.hour >= c["hour"])))


def due(now: float, watching: bool) -> bool:
    """¿Ahora? A la hora elegida. Si la máquina estaba apagada a esa hora y ya pasó más de un día, cuando nadie la esté usando."""
    c, s = config(), state()
    if not c["on"] or not c["place"] or s["status"] in BUSY or _asked():
        return False
    if s["status"] == "fallo" and s["what"] == "hacer" and now - s["when"] < RETRY:
        return False
    t = next_at(c, last().get("when", 0), now)
    if now < t:
        return False
    return (dt.datetime.fromtimestamp(now).hour - c["hour"]) % 24 < WINDOW or (now - t > 86400 and not watching)


def late(now: float) -> bool:
    c = config()
    return c["on"] and now - next_at(c, last().get("when", 0), now) > 86400


def to_tell(now: float) -> str:
    """Lo que hay que avisar: falló y no fue porque los agentes estaban trabajando, o hace más de un día que tendría que estar."""
    s = state()
    if config()["on"] and s["status"] == "fallo" and s["what"] == "hacer" and s["step"] != "ocupada":
        return s["message"]
    return T("Hace días que no se puede hacer. Abrí Más → Backups.") if late(now) and s["status"] not in BUSY else ""


def seen_at() -> float:
    try:
        return (folder() / "discos.json").stat().st_mtime
    except OSError:
        return 0


def screen() -> dict:
    from . import casa
    c, now = config(), time.time()
    hay = _json("hay.json").get("copies")
    return {"config": c, "state": state(), "last": last(), "next": next_at(c, last().get("when", 0), now) if c["on"] else 0, "late": late(now), "places": places(),
            "key": key(), "service": app_update.state()["available"], "far": [casa.label(d) for d in casa.houses() if not casa._local(d)],
            "found": hay if isinstance(hay, list) else []}


# ---------------------------------------------------------------- pedir

def look(place: str) -> None:
    """Qué copias tiene ese disco."""
    if place not in [p["id"] for p in places()]:
        raise BackupError(T("Ese disco ya no está. Enchufalo y elegilo de nuevo."))
    (folder() / "hay.json").unlink(missing_ok=True)
    _write("pedido", f"lugar={place}\n")
    app_update.ask("copia-ver")


def recover(place: str, which: str, typed: str) -> None:
    k = box.clean_key(typed)
    if not k:
        raise BackupError(T("Esa clave está incompleta: son 24 letras y números."))
    if place not in [p["id"] for p in places()] or which not in [c.get("id") for c in _json("hay.json").get("copies") or []]:
        raise BackupError(T("Esa copia ya no está."))
    _write("pedido", f"lugar={place}\ncual={which}\n")
    _write("clave-pedido", k + "\n")
    app_update.ask("copia-recuperar")
