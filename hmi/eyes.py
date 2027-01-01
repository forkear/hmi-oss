"""Con qué ve la HMI las fotos: solo (el modelo principal si ve imágenes; si no, otro de los servidores) o el que se
elija en Más → Servidores. Lo usan la cámara y las fotos de la charla, y la herramienta «mirar» de los agentes que no
tienen uno propio.

La elección queda en data/vision.json (sin claves: son las del servidor). Si el servidor elegido no responde, mira otro.
HMI_VISION_URL/_MODEL (o auxiliary.vision de Hermes) vale mientras no se elija nada en la app.
"""

from __future__ import annotations

import asyncio
import logging
import struct
import time
import zlib

from . import nodes, providers, voice_services as vs
from .config import settings
from .i18n import T
from .vision import Vision, VisionError

log = logging.getLogger("hmi.vision")


def _path():
    return settings.data_dir / "vision.json"


def _saved() -> dict:
    s = vs._read(_path())
    return s if s.get("url") and s.get("model") else {}


def _of(node, model: str) -> dict:
    return {"url": node.url, "model": model, "key": node.key or "", "name": node.name}


def automatic() -> dict | None:
    """El que se usa sin elegir nada: el configurado al instalar, el principal si ve, o el primero que vea."""
    from . import system
    env = settings.vision
    if env.get("url") and env.get("model"):
        node = nodes.find(env["url"])
        if node is None or node.ok:
            return {**env, "name": node.name if node else ""}
    seeing = nodes.vision_models()
    main = system.models().get("main") or {}
    if main and providers.of(main["url"]):                # ya le habla a un servicio de internet porque una persona lo eligió
        node = nodes.find(main["url"])
        if node is not None and node.ok and main["model"] in node.vision:
            return _of(node, main["model"])
    for node, model in seeing:
        if main and nodes.norm_url(main["url"]) == node.url and nodes.same_model(model, main["model"]):
            return _of(node, model)
    return _of(*seeing[0]) if seeing else None


def resolve() -> dict | None:
    """{url, model, key, name} del modelo que mira ahora, o None si ninguno ve. Consulta los servidores: en un hilo."""
    s = _saved()
    if s:
        node = nodes.find(s["url"])
        real = next((m for m in node.models if nodes.same_model(m, s["model"])), "") if node is not None and node.ok else ""
        if real:
            return _of(node, real)
        log.warning("visión: %s no está disponible; miro con otro", s["model"])
    return automatic()


def public() -> dict:
    """Para la pantalla: lo elegido, el automático y si lo elegido no está disponible."""
    short = lambda m: {"url": m["url"], "model": m["model"], "name": m["name"]} if m else None      # noqa: E731
    s, now = _saved(), resolve()
    return {"chosen": {"url": s["url"], "model": s["model"]} if s else None, "auto": short(automatic()), "now": short(now),
            "down": bool(s) and (now is None or (now["url"], now["model"]) != (s["url"], s["model"]))}


async def _look(m: dict, image: bytes, question: str = "") -> str:
    v = Vision(m["url"], m["model"], m["key"])
    try:
        return await v.describe(image, question)
    finally:
        await v.close()


async def describe(image: bytes, question: str = "") -> str:
    m = await asyncio.to_thread(resolve)
    if m is None:
        raise VisionError(T("ningún modelo de tus servidores ve imágenes (se elige en Más → Servidores)"))
    return await _look(m, image, question)


# ---------------------------------------------------------------- probar y elegir

def sample(w: int = 480, h: int = 320) -> bytes:
    """Un PNG con un círculo rojo a la izquierda y un cuadrado azul a la derecha, sobre blanco."""
    rows = bytearray()
    for y in range(h):
        rows.append(0)
        for x in range(w):
            if (x - 130) ** 2 + (y - 160) ** 2 < 80 ** 2:
                rows += b"\xdc\x1e\x1e"
            elif 270 <= x < 420 and 85 <= y < 235:
                rows += b"\x1e\x3c\xdc"
            else:
                rows += b"\xff\xff\xff"
    chunk = lambda k, d: struct.pack(">I", len(d)) + k + d + struct.pack(">I", zlib.crc32(k + d))      # noqa: E731
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(rows))) + chunk(b"IEND", b""))


def _pick(url: str, model: str) -> dict:
    """El modelo a probar (sin dirección: el automático). Solo de los servidores de la lista."""
    if not url:
        m = automatic()
        if m is None:
            raise VisionError(T("ningún modelo de tus servidores ve imágenes"))
        return m
    node = nodes.find(url)
    if node is None or not node.ok:
        raise VisionError(T("ese servidor no está en la lista o no responde"))
    if model not in node.models:
        raise VisionError(T("el servidor no tiene el modelo «{0}»", model))
    return _of(node, model)


async def test(url: str = "", model: str = "") -> dict:
    """Le muestra un dibujo y devuelve qué vio y cuánto tardó. No guarda nada."""
    m = await asyncio.to_thread(_pick, url, model)
    t = time.monotonic()
    seen = await _look(m, await asyncio.to_thread(sample))
    return {"seen": seen[:500], "seconds": round(time.monotonic() - t, 1)}


async def use(url: str = "", model: str = "") -> dict:
    """Elige con qué mirar, si la prueba sale bien. Sin dirección: vuelve al automático."""
    if not url:
        await asyncio.to_thread(vs._write, _path(), {})
        log.info("visión: automática")
        return {}
    result = await test(url, model)
    await asyncio.to_thread(vs._write, _path(), {"url": nodes.norm_url(url), "model": model})
    log.info("visión: %s en %s", model, url)
    return result
