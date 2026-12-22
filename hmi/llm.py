"""Llamada directa al modelo principal de Hermes (/chat/completions), sin herramientas ni sesiones.
La usan la reunión del equipo y "Resumir y seguir": nada de esto queda guardado en Hermes."""

from __future__ import annotations

import logging

import httpx

from . import system, usage

log = logging.getLogger("hmi.llm")


class LLMError(Exception):
    pass


async def complete(messages: list[dict], max_tokens: int = 500, temperature: float = 0.7, read_timeout: float = 120) -> str:
    m = system.models().get("main")
    if not m:
        raise LLMError("no hay un modelo principal configurado en Hermes")
    headers = {"Authorization": f"Bearer {m['key']}"} if m.get("key") else {}
    body = {"model": m["model"], "temperature": temperature, "max_tokens": max_tokens, "messages": messages,
            "chat_template_kwargs": {"enable_thinking": False}}       # respuesta directa, sin razonamiento largo
    async with httpx.AsyncClient(timeout=httpx.Timeout(connect=5, read=read_timeout, write=20, pool=5)) as c:
        try:
            r = await c.post(f"{m['url']}/chat/completions", json=body, headers=headers)
            if r.status_code == 400:                                  # servidores que no aceptan chat_template_kwargs
                body.pop("chat_template_kwargs")
                r = await c.post(f"{m['url']}/chat/completions", json=body, headers=headers)
        except httpx.HTTPError as e:
            raise LLMError("el modelo principal no responde") from e
    if r.status_code != 200:
        log.warning("modelo: HTTP %s: %s", r.status_code, r.text[:200])
        raise LLMError(f"el modelo principal respondió con error ({r.status_code})")
    try:
        usage.record(m["url"], m["model"], r.json().get("usage"))
        return r.json()["choices"][0]["message"]["content"] or ""
    except (ValueError, KeyError, IndexError, TypeError) as e:
        raise LLMError("respuesta inválida del modelo") from e
