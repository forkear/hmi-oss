"""Cuánto ocupa de verdad la conversación actual en la ventana del modelo.

Hermes no lo dice directo: el `usage` de un turno suma TODAS las llamadas al modelo de ese turno (un turno
con 6 pasos de herramientas manda la conversación 6 veces), así que dividirlo por la ventana daba 100 % casi
siempre. Acá se estima con lo que Hermes tiene guardado:

    tokens ≈ fijo (prompt de sistema + herramientas) + caracteres de los mensajes / CHARS_PER_TOKEN

El "fijo" se calibra solo: cuando un turno hizo UNA sola llamada al modelo, sus tokens de entrada son el
tamaño exacto del pedido, y la diferencia con lo estimado de los mensajes es el fijo. La ventana se lee del
servidor del modelo (llama.cpp `/props`); si no responde, `HMI_CONTEXT_WINDOW`.
"""

from __future__ import annotations

import json
import logging
import time

import httpx

from . import system
from .config import settings

log = logging.getLogger("hmi.context")

CHARS_PER_TOKEN = 3.6
DEFAULT_OVERHEAD = 22000            # medido 2026-12-16: prompt de sistema + esquemas de herramientas de Hermes
_window: tuple[float, int] | None = None


def message_chars(messages: list[dict]) -> int:
    n = 0
    for m in messages:
        c = m.get("content")
        n += len(c) if isinstance(c, str) else len(json.dumps(c, ensure_ascii=False)) if c else 0
        if m.get("tool_calls"):
            tc = m["tool_calls"]
            n += len(tc) if isinstance(tc, str) else len(json.dumps(tc, ensure_ascii=False))
    return n


def estimate(chars: int, overhead: int) -> int:
    return int(overhead + chars / CHARS_PER_TOKEN)


def calibrate(prev: dict | None, session_id: str, sess: dict, messages: list[dict], overhead: int) -> int:
    """Nuevo "fijo" si el último turno fue de una sola llamada al modelo; si no, el que había."""
    if not prev or prev.get("sid") != session_id:
        return overhead
    calls = int(sess.get("api_call_count") or 0) - int(prev.get("api") or 0)
    used = _prompt_total(sess) - int(prev.get("inp") or 0)
    if calls != 1 or used <= 0:
        return overhead
    # el pedido exacto no incluía la respuesta que vino después
    before = list(messages)
    if before and before[-1].get("role") == "assistant":
        before = before[:-1]
    guess = int(used - message_chars(before) / CHARS_PER_TOKEN)
    if not 2000 <= guess <= 80000:
        return overhead
    return int((overhead + guess) / 2) if overhead else guess


def _prompt_total(sess: dict) -> int:
    return int(sess.get("input_tokens") or 0) + int(sess.get("cache_read_tokens") or 0)


async def window() -> int:
    """Tamaño de la ventana del modelo principal (llama.cpp /props → n_ctx), con 10 min de memoria."""
    global _window
    if _window and time.time() - _window[0] < 600:
        return _window[1]
    n = settings.context_window
    m = system.models().get("main")
    if m and m.get("url"):
        base = m["url"].rstrip("/").removesuffix("/v1")
        try:
            async with httpx.AsyncClient(timeout=3) as c:
                r = await c.get(f"{base}/props")
            if r.status_code == 200:
                d = r.json()
                n = int((d.get("default_generation_settings") or {}).get("n_ctx") or d.get("n_ctx") or n)
        except (httpx.HTTPError, ValueError, TypeError):
            pass
    _window = (time.time(), n)
    return n


async def measure(hermes, state, session_id: str) -> dict | None:
    """Mide la conversación y guarda el resultado en el estado: {pct, tokens, window}. None si Hermes no responde."""
    sess = await hermes.get_session(session_id)
    if not sess:
        return None
    messages = await hermes.raw_messages(session_id)
    overhead = int(state.data.get("ctx_overhead") or DEFAULT_OVERHEAD)
    new_overhead = calibrate(state.data.get("ctx_calib"), session_id, sess, messages, overhead)
    if new_overhead != overhead:
        log.info("contexto: fijo calibrado %d → %d tokens", overhead, new_overhead)
    tokens = estimate(message_chars(messages), new_overhead) if messages else 0
    win = await window()
    pct = min(100, round(tokens * 100 / win)) if win else 0
    state.update(context=pct, context_tokens=tokens, context_window=win, ctx_overhead=new_overhead,
                 ctx_calib={"sid": session_id, "api": int(sess.get("api_call_count") or 0), "inp": _prompt_total(sess)})
    return {"pct": pct, "tokens": tokens, "window": win}
