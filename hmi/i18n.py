"""Idioma de los textos del servidor. El castellano del código es la clave; las traducciones están en lang/<idioma>.json
y lo que falte se ve en castellano.

    T("Listo.")                       T("faltan {0} de {1}", n, total)

El idioma sale de `use(...)` (el de la cuenta que hace el pedido) o, si no, de HMI_LANG (el de la instalación).
"""

from __future__ import annotations

import contextvars
import json
import os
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


def T(text: str, *values) -> str:
    out = catalog(current()).get(text, text)
    return out.format(*values) if values else out
