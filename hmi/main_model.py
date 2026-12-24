"""Con qué modelo piensa el agente principal (Más → el agente → Modelo).

Se prueba antes de cambiar nada. Después se escribe la configuración de su Hermes y se reinicia; si no vuelve a
levantar, queda el de antes.
"""

from __future__ import annotations

import asyncio
import logging

import yaml

from . import bench, nodes, system
from .config import settings
from .i18n import T

log = logging.getLogger("hmi.main_model")

MIN_CONTEXT = 64_000            # Hermes no arranca una charla con menos


class MainModelError(Exception):
    pass


def current() -> dict:
    m = system.models().get("main") or {}
    try:
        return {"url": nodes.norm_url(m.get("url") or ""), "model": m.get("model") or ""}
    except nodes.NodeError:
        return {"url": "", "model": m.get("model") or ""}


def unfit(node: nodes.Node, model: str) -> str:
    """Por qué no sirve para el agente principal ("" = sirve)."""
    i = node.info.get(model) or {}
    if i.get("chat") is False:
        return T("no conversa: sirve para buscar en textos")
    if i.get("tools") is False:
        return T("no sabe usar herramientas")
    if i.get("context") and i["context"] < MIN_CONTEXT:
        return T("tiene {0}K de contexto y hacen falta {1}K", round(i["context"] / 1024), 64)
    return ""


async def check(url: str, model: str) -> dict:
    """Que exista, que alcance y que sepa usar herramientas (sin eso no puede manejar el equipo)."""
    m = await asyncio.to_thread(bench.pick, url, model)
    node = await asyncio.to_thread(nodes.find, m["url"])
    why = unfit(node, m["model"])
    if why:
        raise MainModelError(why)
    import httpx
    try:
        if not await bench.uses_tools(m):
            raise MainModelError(T("no usó una herramienta en la prueba, y sin eso no puede manejar el equipo"))
    except httpx.HTTPError:
        raise MainModelError(T("no contestó la prueba")) from None
    return m


def write(m: dict) -> str:
    """Escribe el modelo en la configuración de Hermes. Devuelve el texto de antes, por si hay que volver."""
    path = settings.hermes_home / "config.yaml"
    before = path.read_text()
    cfg = yaml.safe_load(before) or {}
    old = {k: v for k, v in (cfg.get("model") or {}).items() if k not in ("context_length", "ollama_num_ctx", "max_tokens")}
    cfg["model"] = {**old, "provider": "custom", "base_url": m["url"], "default": m["model"].rsplit("/", 1)[-1] if m["model"].endswith(".gguf")
                    else m["model"], "api_key": m["key"] or "sin-clave"}
    _put(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False))
    return before


def _put(text: str) -> None:
    path = settings.hermes_home / "config.yaml"
    tmp = path.with_suffix(".yaml.tmp")
    tmp.write_text(text)
    tmp.chmod(path.stat().st_mode & 0o777)
    tmp.replace(path)


async def use(url: str, model: str, restart) -> dict:
    """Prueba, cambia y reinicia. `restart()` → True si Hermes volvió."""
    m = await check(url, model)
    before = await asyncio.to_thread(write, m)
    if not await restart():
        await asyncio.to_thread(_put, before)
        await restart()
        raise MainModelError(T("Hermes no arrancó con ese modelo, así que volví al anterior"))
    log.info("agente principal: ahora piensa con %s en %s", m["model"], m["url"])
    return m
