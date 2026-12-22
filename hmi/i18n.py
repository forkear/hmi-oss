"""Idioma de los textos del servidor. El castellano del código es la clave; las traducciones están en lang/<idioma>.json
y lo que falte se ve en castellano.

    T("Listo.")                       T("faltan {0} de {1}", n, total)

El idioma sale de `use(...)` (el de la cuenta que hace el pedido) o, si no, de HMI_LANG (el de la instalación).
"""

from __future__ import annotations

import contextvars
import json
import os
import re
from functools import lru_cache
from pathlib import Path

LANGS = {"es": "Español", "en": "English"}
_current: contextvars.ContextVar[str] = contextvars.ContextVar("hmi_lang", default="")


def norm(lang: str | None, default: str = "es") -> str:
    lang = (lang or "").strip().lower()[:2]
    return lang if lang in LANGS else default


def default() -> str:
    return norm(os.environ.get("HMI_LANG"))


def use(lang: str | None) -> None:
    """El idioma de lo que se escriba de acá en más en este pedido (cada tarea de asyncio tiene el suyo)."""
    _current.set(norm(lang, ""))


def current() -> str:
    return _current.get() or default()


@lru_cache
def catalog(lang: str) -> dict[str, str]:
    path = Path(__file__).parent / "lang" / f"{lang}.json"
    return json.loads(path.read_text()) if lang != "es" and path.exists() else {}


# Los agentes. Sus instrucciones están en castellano; en otro idioma se les agrega en cuál tienen que escribir. Las
# palabras que lee el código (órdenes, claves de JSON, VEREDICTO…, etiquetas) no se traducen.
_NAMES = {"en": "inglés"}
_RULES = {"en": "LANGUAGE: write everything in English: replies, reports, summaries, titles, notes, comments and the text "
                "values inside JSON, even though these instructions and some of the data are in Spanish. Only use another "
                "language if the person writes to you in it or the task asks for it. Keep exactly as given: commands, tool "
                "names, file names, JSON keys and their allowed values, words the format asks for in capitals (VEREDICTO, "
                "APROBADO, CAMBIOS, NADA) and tags in brackets such as [alegria]."}


def rule(lang: str | None = None) -> str:
    """En qué idioma escribir (vacío en castellano). Sin `lang`, el de la instalación."""
    return _RULES.get(lang or default(), "")


def prompt(text: str, lang: str | None = None) -> str:
    """Unas instrucciones para un modelo, para que conteste en ese idioma (sin `lang`, el de la instalación)."""
    lang = lang or default()
    if lang not in _RULES:
        return text
    text = re.sub(r"\b(?:[Cc]astellano|[Ee]spañol)(?: rioplatense)?(?:, de vos)?", _NAMES[lang], text)
    return f"{text}\n\n{_RULES[lang]}"


def T(text: str, *values) -> str:
    out = catalog(current()).get(text, text)
    return out.format(*values) if values else out
