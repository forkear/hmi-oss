"""Resumir y seguir: la conversación actual se resume y se sigue en una nueva, con el resumen como contexto
oculto del primer mensaje (igual que "Retomar acá"). La conversación vieja queda en la lista, intacta."""

from __future__ import annotations

import re

from .i18n import T
from .mood import strip_tags
from .llm import LLMError, complete

MAX_CHARS = 24000        # lo que se le pasa al modelo para resumir (lo más reciente)

PROMPT = """Resumí esta conversación entre el usuario y vos ({name}) para seguirla en una conversación nueva con menos contexto. Escribí en castellano, en viñetas cortas, máximo 300 palabras, solo lo que sirve para continuar:
- de qué se está hablando (proyecto, tema)
- qué se decidió y qué se hizo (cambios, tareas encargadas al equipo y a quién, su estado si se sabe)
- qué quedó pendiente o en qué se estaba por seguir
- datos concretos que hagan falta (nombres, rutas, números, preferencias que dijo el usuario)
No inventes nada. No agregues saludos ni comentarios: solo el resumen.

Conversación:
{transcript}"""


def transcript(items: list[dict], name: str) -> str:
    lines, total = [], 0
    for m in reversed(items):
        who = "Usuario" if m.get("role") == "user" else name
        text = re.sub(r"\s+", " ", strip_tags(m.get("text") or "")).strip()
        tools = [t.get("tool") for t in (m.get("tools") or []) if isinstance(t, dict) and t.get("tool")]
        if tools:
            text += f" [usó: {', '.join(dict.fromkeys(tools))}]"
        if not text:
            continue
        text = text[:2500]
        total += len(text)
        if total > MAX_CHARS:
            break
        lines.append(f"{who}: {text}")
    return "\n".join(reversed(lines))


def context_block(title: str, summary: str) -> str:
    return (f"[Contexto para vos, no lo repitas: venimos de una conversación larga («{title}») que se resumió para "
            f"seguir acá con menos contexto. Resumen:\n{summary}\nSeguí desde ahí con naturalidad, sin mencionar "
            "el resumen salvo que te lo pregunten.]")


async def summarize(items: list[dict], name: str) -> str:
    text = transcript(items, name)
    if len(text) < 200:
        raise LLMError(T("la conversación es muy corta para resumirla"))
    out = await complete([{"role": "user", "content": PROMPT.format(name=name, transcript=text)}],
                         max_tokens=700, temperature=0.2, read_timeout=180)
    out = re.sub(r"<think>.*?</think>", "", out, flags=re.S).strip()
    if len(out) < 40:
        raise LLMError(T("el modelo no devolvió un resumen"))
    return out[:4000]
