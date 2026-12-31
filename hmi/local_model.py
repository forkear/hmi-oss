"""El modelo que HMI puede poner en esta misma máquina: cómo va, cuál elegir y con qué opciones. Lo baja y lo corre deploy/modelo.sh."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
import time
import urllib.request
from pathlib import Path

from . import model_shop as shop
from .config import settings
from .i18n import T

log = logging.getLogger("hmi.local_model")

SITUATIONS = ("no", "disponible", "falta", "preparando", "bajando", "comprobando", "esperando", "cargando", "listo", "fallo")


def state() -> dict:
    """{status, message, model, gpu, done, total, active, notice}. `active` = el que está contestando, aunque se baje otro. status "" = no se sabe (una HMI vieja, o la máquina no tiene placa)."""
    out = {"status": "", "message": "", "model": "", "gpu": "", "done": 0, "total": 0, "when": 0, "active": "", "notice": ""}
    if not settings.stack:
        return out
    raw: dict[str, str] = {}
    for name in ("placa", "estado"):
        try:
            with open(settings.hermes_home.parent / "modelo" / name, encoding="utf-8", errors="replace") as f:
                raw.update(ln.split("=", 1) for ln in f.read(4000).splitlines() if "=" in ln)
        except OSError:
            pass
    if raw.get("situacion") not in SITUATIONS or raw["situacion"] == "no":
        return out

    def num(k: str) -> int:
        v = raw.get(k, "")[:16]
        return int(v) if v.isdecimal() else 0
    out.update(status=raw["situacion"], model=raw.get("modelo", "")[:80], gpu=raw.get("placa", "")[:80], done=num("hecho"), total=num("total"), when=num("cuando"))
    out["active"] = raw.get("activo", "")[:100]
    reason, _, failed = raw.get("aviso", "")[:300].partition("|")
    if reason:
        out["notice"] = T("{0} no arrancó, así que volví al que andaba. {1}", failed, _explain("fallo", reason))
    out["message"] = _explain(out["status"], raw.get("mensaje", "")[:300])
    if out["status"] == "preparando" and time.time() - out["when"] > 3600:
        out.update(status="fallo", message=T("La instalación del modelo quedó a mitad de camino."))
    return out


def _explain(status: str, m: str) -> str:
    code, _, rest = m.partition(" ")
    if status == "esperando":
        return T("Se cortó internet: sigue solo cuando vuelva.")
    if status == "falta":
        return T("Falta el controlador de la placa. En la máquina: {0}", "sudo deploy/instalar-placa.sh")
    if status != "fallo":
        return ""
    a = rest.split()
    if code == "disco" and len(a) == 2:
        return T("No hay lugar en el disco: hacen falta {0} GB y hay {1}.", *a)
    if code == "origen":
        return T("El sitio de donde se baja el modelo no lo entregó ({0}).", rest)
    if code == "memoria":
        return T("No le alcanzó la memoria: elegí una versión más chica, o charlas más cortas.")
    if code == "familia":
        return T("Esta versión de llama.cpp todavía no conoce ese modelo.")
    if code == "parametro":
        return T("llama.cpp no aceptó «{0}».", rest)
    if code == "arranque":
        return T("El modelo se bajó pero no arranca. El detalle: ./hmictl modelo logs")
    return m or T("No se pudo instalar el modelo.")


# ---------------------------------------------------------------- elegir

SHARED = "https://raw.githubusercontent.com/forkear/hmi-oss/main/hmi/modelos.json"      # la lista al día, sin esperar a actualizar HMI
_shelf: dict = {"when": 0.0, "items": []}
_found: dict[str, dict] = {}                 # lo último que se buscó: lo que se elige sale de acá, no de lo que mande la pantalla
_lock = threading.Lock()


def folder() -> Path:
    return settings.hermes_home.parent / "modelo"


def _json(name: str) -> dict | None:
    try:
        d = json.loads((folder() / name).read_text())
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def machine() -> dict:
    """{gpu, memory, ram, disk} en bytes: con qué se cuenta."""
    raw = {}
    try:
        raw = dict(ln.split("=", 1) for ln in (folder() / "placa").read_text(errors="replace")[:4000].splitlines() if "=" in ln)
    except OSError:
        pass
    mem = re.search(r"^MemTotal:\s+(\d+)", Path("/proc/meminfo").read_text(), re.M)
    try:
        free = shutil.disk_usage(folder()).free
    except OSError:
        free = 0
    v = raw.get("memoria", "")
    return {"gpu": raw.get("placa", "")[:80], "memory": int(v) * 1048576 if v.isdecimal() else 0, "ram": int(mem[1]) * 1024 if mem else 0, "disk": free}


def items() -> list[dict]:
    """La lista: la que vino con esta versión o, si hay internet, la publicada."""
    with _lock:
        if time.time() - _shelf["when"] > 6 * 3600:
            got = []
            try:
                with urllib.request.urlopen(urllib.request.Request(SHARED, headers={"User-Agent": "hmi"}), timeout=6) as r:
                    got = shop.valid(json.loads(r.read(3_000_000)))
            except (OSError, ValueError) as e:
                log.info("la lista de modelos publicada no llegó: %r", e)
            _shelf.update(when=time.time() - (0 if got else 5.5 * 3600), items=got or shop.shelf())
        return _shelf["items"]


def _say(e: shop.ShopError) -> str:
    d = e.data
    return {
        "enlace": lambda: T("Pegá la dirección de un modelo de huggingface.co, o su nombre: autor/modelo."),
        "no_esta": lambda: T("Ese modelo no existe en Hugging Face. Fijate que la dirección esté completa."),
        "privado": lambda: T("Ese modelo pide una cuenta para bajarlo. Buscá uno abierto."),
        "no_gguf": lambda: T("Ahí no hay archivos GGUF, que son los que usa llama.cpp. Buscá el mismo modelo con «GGUF» en el nombre."),
        "internet": lambda: T("No pude llegar a Hugging Face. Fijate si hay internet y probá de nuevo."),
        "sitio": lambda: T("Hugging Face no contestó bien. Probá en un rato."),
        "version": lambda: T("Esa versión ya no está: buscá el modelo de nuevo."),
        "comillas": lambda: T("Hay comillas sin cerrar en los parámetros."),
        "parametro": lambda: T("«{0}» no es un parámetro: empiezan con - o --.", *d),
        "reservado": lambda: T("«{0}» lo maneja HMI: sacalo de los parámetros.", *d),
        "opcion": lambda: T("Falta un número en «{0}».", *d),
        "rango": lambda: T("«{0}» tiene que estar entre {1} y {2}.", *d),
    }.get(e.code, lambda: T("No se pudo."))()


class LocalError(ValueError):
    pass


def _rated(info: dict, m: dict) -> dict:
    """Para la pantalla: sin direcciones ni sumas de comprobación."""
    r = shop.rate(info, m["memory"], m["ram"])
    pick = lambda v: {**{k: v[k] for k in ("version", "size", "need", "fits", "options")}, "load": sum(f["size"] for f in v["files"]) - v.get("disk", 0)}   # noqa: E731
    return {**{k: r.get(k) for k in ("repo", "name", "context", "kv", "moe", "vision", "tools", "license", "best", "known", "short", "want")},
            "eyes": info["eyes"]["size"] if info.get("eyes") else 0, "about": info.get("about"), "variants": [pick(v) for v in r["variants"]]}


def _saved() -> list[dict]:
    """Los que ya están bajados, cada versión con el lugar que ocupa. El que se usa no se puede borrar."""
    using = {f["name"] for n in ("plan.json", "activo.json", "pedido.json") if (p := _json(n)) for f in p.get("files") or []}
    groups: dict[str, dict] = {}
    for f in sorted(folder().glob("*--*/*.gguf")):
        name = str(f.relative_to(folder()))
        if f.is_symlink() or f.parent.is_symlink() or f.name.lower().startswith("mmproj"):
            continue
        g = groups.setdefault(shop.SHARD.sub("", name[:-5]), {"size": 0, "using": False, "files": []})
        g["size"] += f.stat().st_size
        g["using"] = g["using"] or name in using
        g["files"].append(f)
    return [{"id": k, "name": k.rpartition("/")[2], **g} for k, g in groups.items()]


def screen() -> dict:
    """Todo para la pantalla del modelo de esta máquina."""
    m, st = machine(), state()
    out = {"state": st, "machine": m, "saved": [{k: x[k] for k in ("id", "name", "size", "using")} for x in _saved()] if st["status"] else [], "items": [], "pick": None, "current": None}
    if not st["status"] or not m["memory"]:
        return out
    known = items()
    best = shop.recommend(m["memory"], m["ram"], known)
    out["items"] = [_rated(i, m) for i in known]
    out["pick"] = {"repo": best[0]["repo"], "version": best[1]} if best else None
    p = _json("activo.json") or (_json("plan.json") if st["status"] not in ("disponible", "falta") else None)
    if p and p.get("info"):
        out["current"] = {"info": _rated(p["info"], m), "version": p["version"], "options": p["options"]}
    return out


def find(text: str) -> dict:
    """Uno de Hugging Face, calificado para esta placa."""
    try:
        info = shop.look(text[:500])
    except shop.ShopError as e:
        raise LocalError(_say(e)) from None
    if len(_found) > 20:
        _found.clear()
    _found[info["repo"]] = info
    return _rated(info, machine())


def _info(repo: str) -> dict:
    p = _json("activo.json") or _json("plan.json")
    for i in [_found.get(repo), *items(), (p or {}).get("info")]:
        if i and i["repo"] == repo:
            return i
    raise shop.ShopError("version")


def order(repo: str, version: str, options: dict | None) -> bool:
    """Deja pedido ese modelo con esas opciones. True: hace falta que la máquina prepare el servidor (la primera vez)."""
    m, st = machine(), state()
    if st["status"] in ("", "falta") or not m["memory"]:
        raise LocalError(T("esta máquina no tiene una placa lista para eso"))
    try:
        p = _json("activo.json")
        info = p["info"] if p and p.get("info") and p["info"]["repo"] == repo and p["version"] == version else _info(repo)
        v = next((v for v in info["variants"] if v["version"] == version), None)
        if v is None:
            raise shop.ShopError("version")
        if info["arch"] not in shop.archs():
            raise LocalError(T("Esta versión de llama.cpp todavía no conoce ese modelo."))
        o = shop.clean(options, info) if options is not None else shop.suggest(info, v, m["memory"], m["ram"])
        plan = shop.plan(info, version, o)
    except shop.ShopError as e:
        raise LocalError(_say(e)) from None
    missing = sum(f["size"] for f in plan["files"] if not (folder() / f["name"]).exists())
    if missing and missing + 10e9 > m["disk"]:
        raise LocalError(T("No hay lugar en el disco: hacen falta {0} GB y hay {1}.", round((missing + 10e9) / 1e9), round(m["disk"] / 1e9)))
    tmp = folder() / f".pedido.{os.getpid()}"
    tmp.write_text(json.dumps(plan, indent=1))
    tmp.replace(folder() / "pedido.json")
    log.info("modelo de esta máquina: pedido %s %s", plan["model"], version)
    return st["status"] in ("disponible", "fallo", "preparando")


def remove(name: str) -> None:
    one = next((x for x in _saved() if x["id"] == name), None)
    if not one:
        raise LocalError(T("Ese modelo ya no está."))
    if one["using"]:
        raise LocalError(T("Ese es el que se está usando: elegí otro antes de borrarlo."))
    for f in one["files"]:
        f.unlink(missing_ok=True)
    home = one["files"][0].parent
    if not any(not f.name.lower().startswith("mmproj") for f in home.glob("*")):         # no quedó otra versión: lo de ver fotos tampoco hace falta
        shutil.rmtree(home)
    log.info("modelo de esta máquina: borré %s", name)
