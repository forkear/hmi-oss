"""Revisión previa de las tareas de análisis: la hace la HMI con OpenCode ANTES de que el agente arranque.

Por qué: con un modelo local, la regla escrita ("usá `equipo revisar`, no leas el código a mano") no alcanza. El agente
de seguridad la ignoraba y leía el proyecto con sed/grep hasta llenar la memoria, resumir, olvidarse y releer.
Así que el paso 1 no se le deja a él: la tarea nace bloqueada, la HMI corre `equipo revisar` con el pedido entero (el
mismo puente, `opencode_bridge.review`, en el entorno aislado), deja el INFORME como comentario y recién ahí la
libera. Al agente le queda escribir el entregable; si le falta algo puntual, su `equipo revisar` sigue la misma
sesión de OpenCode, que recuerda lo que ya leyó.

Una revisión a la vez, y solo cuando nadie trabaja (es la misma GPU). Estado en data/prereview.json:
    {tarea: {"state": "waiting" | "running" | "done" | "error", "release": "unblock" | "triage", "at": ts, "note": "…"}}
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from pathlib import Path

from .config import settings

log = logging.getLogger("hmi.prereview")

MARK = "Revisión previa: ya está hecha"
COMMENT_HEAD = "REVISIÓN PREVIA (la hizo la HMI con OpenCode antes de que empieces)"
MAX_REPORT = 7000
_running: str | None = None          # tarea que se está revisando en este proceso


def _path() -> Path:
    return settings.data_dir / "prereview.json"


def _load() -> dict:
    try:
        return json.loads(_path().read_text())
    except (OSError, ValueError):
        return {}


def _save(data: dict) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    tmp.replace(p)


def _set(task_id: str, **kw) -> None:
    data = _load()
    cur = data.get(task_id) or {}
    cur.update(kw, at=int(time.time()))
    data[task_id] = cur
    # se olvidan las viejas (más de 30 días)
    old = time.time() - 30 * 86400
    data = {k: v for k, v in data.items() if v.get("at", 0) > old}
    _save(data)


def state(task_id: str) -> dict | None:
    return _load().get(task_id)


def active() -> dict[str, str]:
    """Tareas esperando o en revisión previa: {id: "waiting" | "running"} (para la vista)."""
    return {k: v["state"] for k, v in _load().items() if v.get("state") in ("waiting", "running")}


def needed(task_id: str) -> bool:
    """¿Hay que hacerle la revisión previa? (análisis, en una carpeta, y todavía sin una hecha)."""
    from .team_actions import _raw_task, is_analysis
    t = _raw_task(task_id)
    if not t or t["workspace_kind"] != "dir" or not is_analysis(t["assignee"] or "", t["title"] or ""):
        return False
    st = state(task_id)
    return not st or st.get("state") not in ("done", "running", "waiting")


def enqueue(task_id: str, release: str) -> None:
    """La anota para revisar. `release`: cómo liberarla después ("unblock" si quedó bloqueada, "triage" si está
    "por definir")."""
    _set(task_id, state="waiting", release=release, note="")
    log.info("revisión previa: %s en espera", task_id)


def prompt_for(title: str, body: str) -> str:
    """El pedido para OpenCode: lo que pide la tarea, sin las reglas para el agente."""
    core = re.split(r"\n#+ *(?:Regla obligatoria|Revisar, auditar o analizar código|Revisión previa)", body or "")[0].strip()
    return (f"Tarea de análisis: «{title}». Hacé vos el análisis completo que pide, leyendo el código que haga falta "
            "(solo lectura: no cambies nada). Lo que pide la tarea:\n\n"
            f"{core[:5000]}\n\n"
            "Devolvé un informe que alcance para escribir el entregable sin volver a leer el código: por cada hallazgo, "
            "archivo:línea, qué pasa, por qué es un problema, severidad (crítica, alta, media, baja) y cómo corregirlo. "
            "Al final, qué revisaste y está bien (para que quede la cobertura).")


def _body_note() -> str:
    return (f"\n\n## {MARK}\n"
            "La HMI ya le pidió a OpenCode el análisis completo: el INFORME está en los comentarios de esta tarea "
            "(«REVISIÓN PREVIA»). Tu trabajo es escribir el entregable con ese informe y completar. Si falta algo "
            "puntual, `equipo revisar \"<solo eso>\"` (sigue la misma sesión, recuerda lo que leyó). No leas el código "
            "a mano.\n")


async def _run(task_id: str, notify) -> None:
    global _running
    from . import opencode_bridge, team_actions
    _running = task_id
    st = state(task_id) or {}
    t = team_actions._raw_task(task_id) or {}
    title = t.get("title") or task_id
    try:
        try:
            out = await asyncio.to_thread(opencode_bridge.review, prompt_for(title, t.get("body") or ""), task_id, None, True)
            ok = "INFORME:" in out
        except opencode_bridge.BridgeError as e:
            out, ok = f"No se pudo: {e}", False
        text = (f"{COMMENT_HEAD}:\n\n{out[:MAX_REPORT]}" if ok else
                f"{COMMENT_HEAD}: no salió ({out[:600]}). Seguí con la regla de la tarea: `equipo revisar` por partes.")
        try:
            await team_actions.run_hermes("kanban", "comment", "--author", "hmi", task_id, text)
            if ok and MARK not in (t.get("body") or ""):
                await team_actions.run_hermes("kanban", "edit", task_id, "--body", (t.get("body") or "") + _body_note())
        except team_actions.TeamError as e:
            log.warning("revisión previa: no pude dejar el informe en %s: %s", task_id, e)
        _set(task_id, state="done" if ok else "error", note="" if ok else out[:300])
        # liberarla: vuelve a la cola
        status = await asyncio.to_thread(team_actions.task_status, task_id)
        try:
            if status == "triage":
                await team_actions.release_triage(task_id)
            elif status == "blocked":
                await team_actions.run_hermes("kanban", "unblock", task_id, "--reason",
                                              "Revisión previa lista: el informe está en los comentarios.")
        except team_actions.TeamError as e:
            log.warning("revisión previa: no pude liberar %s: %s", task_id, e)
        log.info("revisión previa de %s: %s", task_id, "lista" if ok else "falló")
        if notify:
            await notify(task_id, title, ok, st.get("release") or "")
    finally:
        _running = None


async def tick(tasks: list[dict], notify=None) -> None:
    """Desde el vigía del equipo (cada pocos segundos): si nadie trabaja y hay una esperando con lo que necesita ya
    hecho, arranca su revisión en segundo plano."""
    global _running
    data = _load()
    if not data:
        return
    by = {t["id"]: t for t in tasks}
    # una "running" que quedó de antes de reiniciar la HMI vuelve a esperar
    for k, v in data.items():
        if v.get("state") == "running" and _running != k:
            _set(k, state="waiting")
            data = _load()
    if _running or any(t["status"] in ("running", "claimed") for t in tasks):
        return
    for k, v in sorted(data.items(), key=lambda kv: kv[1].get("at", 0)):
        if v.get("state") != "waiting":
            continue
        t = by.get(k)
        if t is None or t["status"] in ("done", "archived"):
            _set(k, state="error", note="la tarea ya no está")
            continue
        if t.get("waits"):            # todavía espera a otra tarea: el código puede cambiar
            continue
        _set(k, state="running")
        _running = k
        asyncio.create_task(_run(k, notify))
        return
