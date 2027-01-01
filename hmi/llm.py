"""Llamada directa al modelo principal de Hermes (/chat/completions), sin herramientas ni sesiones.
La usan la reunión del equipo y "Resumir y seguir": nada de esto queda guardado en Hermes."""

from __future__ import annotations

import logging

import httpx

from .i18n import T
from . import i18n, providers, system, usage

log = logging.getLogger("hmi.llm")


class LLMError(Exception):
    pass


async def complete(messages: list[dict], max_tokens: int = 500, temperature: float = 0.7, read_timeout: float = 120) -> str:
    m = system.models().get("main")
    if not m:
        raise LLMError(T("no hay un modelo principal configurado en Hermes"))
    headers = {"Authorization": f"Bearer {m['key']}"} if m.get("key") else {}
    if messages:                                                      # en qué idioma contestar
        messages = [{**messages[0], "content": i18n.prompt(messages[0]["content"], i18n.current())}, *messages[1:]]
    body = {"model": m["model"], "temperature": temperature, "max_tokens": max_tokens, "messages": messages,
            "chat_template_kwargs": {"enable_thinking": False}}       # respuesta directa, sin razonamiento largo
    async with httpx.AsyncClient(timeout=httpx.Timeout(connect=5, read=read_timeout, write=20, pool=5)) as c:
        try:
            r = await c.post(f"{m['url']}/chat/completions", json=providers.ask(m["url"], body), headers=headers)
            if r.status_code == 400:                                  # servidores que no aceptan chat_template_kwargs
                body.pop("chat_template_kwargs")
                r = await c.post(f"{m['url']}/chat/completions", json=providers.ask(m["url"], body), headers=headers)
        except httpx.HTTPError as e:
            raise LLMError(T("el modelo principal no responde")) from e
    if r.status_code != 200:
        log.warning("modelo: HTTP %s: %s", r.status_code, r.text[:200])
        raise LLMError(T("el modelo principal respondió con error ({0})", r.status_code))
    try:
        usage.record(m["url"], m["model"], r.json().get("usage"))
        return r.json()["choices"][0]["message"]["content"] or ""
    except (ValueError, KeyError, IndexError, TypeError) as e:
        raise LLMError(T("respuesta inválida del modelo")) from e
