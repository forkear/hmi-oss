"""Probar un modelo de verdad: si contesta y a qué velocidad, si sabe usar herramientas y si ve imágenes.

Lo que informa el servidor (nodes.py) es lo que el modelo dice saber hacer; esto comprueba que ande. El último
resultado de cada uno queda en data/model-tests.json, para verlo sin volver a probar.
"""

from __future__ import annotations

import asyncio
import logging
import time

import httpx

from . import eyes, nodes, providers, system, usage, voice_services as vs
from .config import settings
from .i18n import T
from .vision import VisionError

log = logging.getLogger("hmi.bench")

TOOL = {"type": "function", "function": {
    "name": "clima", "description": "Dice el clima de una ciudad", "parameters": {
        "type": "object", "properties": {"ciudad": {"type": "string"}}, "required": ["ciudad"]}}}
_running: set[str] = set()


class BenchError(Exception):
    pass


def _path():
    return settings.data_dir / "model-tests.json"


def key(url: str, model: str) -> str:
    return f"{url}|{model.rsplit('/', 1)[-1]}"


def results() -> dict[str, dict]:
    return vs._read(_path())


def pick(url: str, model: str) -> dict:
    """{url, model, key, name} de un modelo de la lista (nunca una dirección que mande la app)."""
    node = nodes.find(url)
    if node is None or not node.ok:
        raise BenchError(T("ese servidor no está en la lista o no responde"))
    real = next((m for m in node.models if nodes.same_model(m, model)), "")
    if not real:
        raise BenchError(T("el servidor no tiene el modelo «{0}»", nodes.short_model(model)))
    if (node.info.get(real) or {}).get("chat") is False:
        raise BenchError(T("no conversa: sirve para buscar en textos"))
    return {"url": node.url, "model": real, "key": node.key or "", "name": node.name}


async def uses_tools(m: dict) -> bool:
    body = {"model": m["model"], "max_tokens": 1500, "temperature": 0, "tools": [TOOL],
            "messages": [{"role": "user", "content": "¿Qué clima hace ahora en Rosario? Usá la herramienta."}]}
    async with httpx.AsyncClient(timeout=httpx.Timeout(connect=5, read=120, write=10, pool=5)) as c:
        r = await c.post(f"{m['url']}/chat/completions", json=providers.ask(m["url"], body), headers={"Authorization": f"Bearer {m['key']}"} if m["key"] else {})
    if r.status_code != 200:
        return False
    try:
        d = r.json()
        usage.record(m["url"], m["model"], d.get("usage"), kind="other")
        calls = d["choices"][0]["message"].get("tool_calls") or []
        return any((c.get("function") or {}).get("name") == "clima" and "rosario" in str(c["function"].get("arguments")).lower() for c in calls)
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        return False


async def run(url: str, model: str, step=None) -> dict:
    """La prueba completa. `step(texto)` avisa por dónde va. Devuelve lo que se guarda."""
    m = await asyncio.to_thread(pick, url, model)
    k = key(m["url"], m["model"])
    if k in _running:
        raise BenchError(T("ya se está probando"))
    _running.add(k)

    async def say(text):
        if step:
            await step(text)
    try:
        await say(T("Midiendo la velocidad…"))
        speed = await system.measure(m)
        if speed.get("error"):
            raise BenchError(speed["error"])
        out = {"at": int(time.time()), "tps": speed["tps"], "ttft": speed["ttft"]}
        await say(T("Probando si usa herramientas…"))
        try:
            out["tools"] = await uses_tools(m)
        except httpx.HTTPError:
            out["tools"] = False
        node = await asyncio.to_thread(nodes.find, m["url"])
        if m["model"] in (node.vision if node else []):
            await say(T("Mostrándole una imagen…"))
            try:
                out["seen"] = (await eyes.test(m["url"], m["model"]))["seen"]
                out["seen"] = out["seen"] if len(out["seen"]) <= 160 else out["seen"][:160].rsplit(" ", 1)[0] + "…"
                out["vision"] = True
            except VisionError as e:
                out["vision"], out["seen"] = False, str(e)
        await asyncio.to_thread(_save, k, out)
        return out
    finally:
        _running.discard(k)


def _save(k: str, out: dict) -> None:
    vs._write(_path(), {**results(), k: out})
