"""Actualizar todo con un botón: HMI, Hermes, Syndicoder, OpenCode y el sistema de cada máquina, de a uno y en ese orden.

Acá solo se lleva la cuenta: cada cosa la actualiza quien ya lo hacía (app_update.py, versions.py y el servicio de la máquina),
con su prueba y su vuelta atrás. La app se reinicia en el medio, así que el plan está anotado en data/ y al volver sigue donde iba.
Si una no sale, queda como estaba y se sigue con las demás, salvo Hermes, que puede necesitar la HMI nueva.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time

from . import app_update, backups, casa, i18n, versions
from .config import settings
from .i18n import T

log = logging.getLogger("hmi.update")

EVERY = 2
GRACE = 240                 # lo que puede tardar en tomarse un pedido: el servicio quizá está terminando otra cosa
LIMIT = 5400
NAMES = {"hmi": "HMI", "hermes": "Hermes", "syndicoder": "Syndicoder", "opencode": "OpenCode"}
_task: asyncio.Task | None = None


def _path():
    return settings.data_dir / "update_all.json"


def _load() -> dict:
    try:
        d = json.loads(_path().read_text())
        return d if isinstance(d.get("steps"), list) else {}
    except (OSError, ValueError, AttributeError):
        return {}


def _save(d: dict) -> None:
    tmp = _path().with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False))
    tmp.replace(_path())


# ---------------------------------------------------------------- qué hay

async def pending() -> list[dict]:
    """Lo que se puede actualizar ahora: [{id, name}]. Lo que no está instalado no se instala por esto."""
    out = []
    served = await asyncio.to_thread(app_update.state)
    v = await versions.report()
    if served["available"]:
        if served["status"] == "hay":
            out.append("hmi")
        out += [k for k in ("hermes", "syndicoder") if v[k]["new"]]
    if v["opencode"]["new"] and v["stack"]:
        out.append("opencode")
    steps = [{"id": k, "name": NAMES[k]} for k in out]
    for m in await asyncio.to_thread(casa.machines):
        if not m.get("error") and m.get("servicio") and m.get("pendientes"):
            steps.append({"id": f"system:{m['id']}", "name": m.get("sistema") or "Linux", "where": "" if m["id"] == "hmi" else m.get("name") or m.get("address") or ""})
    return steps


def state() -> dict | None:
    """Cómo va, o cómo terminó la última vez: {running, steps: [{id, name, where, status, message}], at, bar}."""
    d = _load()
    if not d:
        return None
    now = next((s for s in d["steps"] if s["status"] == "running"), None)
    out = {"running": bool(d.get("running")), "steps": d["steps"], "at": d.get("ended") or d.get("started"), "bar": None}
    if out["running"] and now:
        try:
            _, text, out["bar"] = _look(now)
        except Exception as e:  # noqa: BLE001 — una casa que no contesta no deja la pantalla sin dibujar
            log.info("actualizar todo: %s", type(e).__name__)
            text = ""
        out["message"] = text or T("Empezando…")
    return out


# ---------------------------------------------------------------- de a uno

def _look(s: dict) -> tuple[str, str, dict]:
    """(running | ok | failed, qué dice, por dónde va) del paso que está en marcha."""
    kind, since = s["id"], s.get("since") or 0
    if kind == "opencode":
        return ("running" if versions.busy else "ended"), versions.busy, {"from": 5, "to": 95, "secs": 90, "elapsed": int(time.time() - since)}
    if kind.startswith("system:"):
        m = casa.machine(kind[7:]) if kind != "system:hmi" else casa.own_machine()
        pct = m.get("avance") or 0
        bar = {"from": pct, "to": max(pct, min(99, pct + 4)), "secs": 20, "elapsed": 0}
        if m["situacion"] in ("trabajando", "reiniciando"):
            return "running", m["mensaje"], bar
        if m["cuando"] < since:                              # todavía no lo tomó, o no lo pudo anotar
            return ("failed" if time.time() - since > GRACE else "running"), "", bar
        return ("failed" if m["situacion"] == "fallo" else "ok"), m["mensaje"], bar
    u = app_update.state() if kind == "hmi" else app_update.tool(kind)
    waiting = app_update.waiting()
    if waiting:                                              # el pedido sigue ahí: el servicio puede estar terminando otra cosa
        return ("failed" if time.time() - since > GRACE else "running"), u["message"] if time.time() - since > GRACE else "", dict(app_update.NO_BAR)
    if u["status"] == "actualizando":
        return "running", u["message"], u["bar"]
    if u["when"] >= since:
        if u["status"] in ("listo", "al_dia"):
            return "ok", u["message"], u["bar"]
        if u["status"] == "fallo":
            return "failed", u["message"], u["bar"]
    return ("failed" if time.time() - max(since, u["when"]) > GRACE else "running"), "", u["bar"]


async def _ask(s: dict) -> None:
    kind = s["id"]
    if kind.startswith("system:"):
        await asyncio.to_thread(casa.machine_do, kind[7:], "actualizar")
    else:
        for _ in range(900):                                 # el backup del día no es motivo para que falle
            if not await asyncio.to_thread(backups.running):
                break
            await asyncio.sleep(EVERY)
        await asyncio.to_thread(app_update.ask, "actualizar" if kind == "hmi" else kind)


async def _still(kind: str) -> bool:
    """¿Sigue haciendo falta? Una versión nueva de HMI puede traer ya el Hermes o el OpenCode que faltaba."""
    if kind in ("hermes", "syndicoder", "opencode"):
        return bool((await versions.report())[kind]["new"])
    return True


async def _one(d: dict, s: dict) -> None:
    def end(status: str, text: str = "") -> None:
        s.update(status=status, message=text[:400])
    kind = s["id"]
    if s["status"] == "pending":
        if kind == "hermes" and any(x["id"] == "hmi" and x["status"] == "failed" for x in d["steps"]):
            return end("skipped", T("Espera a la versión nueva de HMI."))
        if not await _still(kind):
            return end("ok")
        s.update(status="running", since=int(time.time()))
        _save(d)
        if kind != "opencode":
            await _ask(s)
    if kind == "opencode":                                   # corre adentro de la app: si se cortó, se empieza de nuevo
        if not await _still(kind):
            return end("ok")

        async def quiet(_text: str) -> None:
            return None
        return end("ok", await versions.update_opencode(quiet))
    while True:
        try:
            status, text, _ = await asyncio.to_thread(_look, s)
        except casa.CasaError as e:                          # otra máquina, que al actualizarse puede cortarse un rato
            status, text = ("failed" if time.time() - s["since"] > 1800 else "running"), str(e)
        if status != "running":
            return end("ok" if status == "ok" else "failed", text)
        if time.time() - s["since"] > LIMIT:
            return end("failed", T("No terminó. Mirá ./hmictl estado en la máquina."))
        await asyncio.sleep(EVERY)


async def _run(d: dict, done) -> None:
    i18n.use(d.get("lang"))
    for s in d["steps"]:
        if s["status"] not in ("pending", "running"):
            continue
        try:
            await _one(d, s)
        except asyncio.CancelledError:
            raise
        except (app_update.UpdateError, versions.VersionError, casa.CasaError, OSError) as e:
            s.update(status="failed", message=str(e)[:400])
        except Exception as e:  # noqa: BLE001 — pase lo que pase, se cuenta y se sigue
            log.exception("actualizar todo: %s", s["id"])
            s.update(status="failed", message=T("No se pudo ({0}).", type(e).__name__))
        log.info("actualizar todo: %s %s %s", s["id"], s["status"], s["message"])
        _save(d)
    d.update(running=False, ended=int(time.time()))
    _save(d)
    await done()


def running() -> bool:
    return bool(_load().get("running"))


async def start(done) -> None:
    global _task
    if running():
        raise app_update.UpdateError(T("ya se está actualizando"))
    if await asyncio.to_thread(versions.running):
        raise app_update.UpdateError(T("hay agentes trabajando: esperá a que terminen o pausalos"))
    steps = await pending()
    if not steps:
        raise app_update.UpdateError(T("No hay nada para actualizar."))
    d = {"running": True, "started": int(time.time()), "lang": i18n.current(), "steps": [{"where": "", **s, "status": "pending", "message": ""} for s in steps]}
    _save(d)
    log.info("actualizar todo: %s", ", ".join(s["id"] for s in steps))
    _task = asyncio.create_task(_run(d, done))


def resume(done) -> None:
    """Al arrancar: si la app se reinició en el medio, sigue."""
    global _task
    d = _load()
    if not d.get("running"):
        return
    if time.time() - (d.get("started") or 0) > 6 * 3600:     # quedó de otro día: no se retoma sin que lo pidan
        d.update(running=False, ended=int(time.time()))
        for s in d["steps"]:
            if s["status"] in ("pending", "running"):
                s.update(status="failed", message=T("Se cortó a mitad de camino."))
        return _save(d)
    _task = asyncio.create_task(_run(d, done))
