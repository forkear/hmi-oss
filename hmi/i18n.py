"""Idioma de los textos del servidor. El castellano del código es la clave; las traducciones están en lang/<idioma>.json
y lo que falte se ve en castellano.

    T("Listo.")                       T("faltan {0} de {1}", n, total)

El idioma sale de `use(...)` (el de la cuenta que hace el pedido) o, si no, del de la instalación:
el que eligió el Dueño en la app (`idioma`, en la carpeta de datos) o, si nunca lo cambió, el del instalador (HMI_LANG).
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


_chosen: dict[str, str] = {}                # carpeta de datos → el idioma elegido en la app ("" = nunca lo cambió)


def _file() -> Path | None:
    return Path(os.environ["HMI_DATA"]) / "idioma" if os.environ.get("HMI_DATA") else None


def chosen() -> str:
    """El idioma de la instalación si el Dueño lo eligió en la app ("" si sigue el del instalador)."""
    f = _file()
    if f is None:
        return ""
    if str(f) not in _chosen:
        try:
            _chosen[str(f)] = norm(f.read_text(), "")
        except OSError:
            _chosen[str(f)] = ""
    return _chosen[str(f)]


def set_default(lang: str) -> None:
    f = _file()
    if f is None or lang not in LANGS:
        return
    tmp = f.with_name("idioma.tmp")
    tmp.write_text(lang + "\n")
    tmp.replace(f)
    _chosen[str(f)] = lang


def default() -> str:
    return chosen() or norm(os.environ.get("HMI_LANG"))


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


def reply(lang: str) -> str:
    """En qué idioma contestarle a esta persona, en cada mensaje: vale más que el que diga la SOUL.md, que es una para todos."""
    return ("\n\nIDIOMA: contestá en el idioma en que te escribe la persona (si no se nota, en castellano rioplatense, de vos), aunque "
            "tus instrucciones digan otro o la charla venga en otro." if lang == "es" else
            "\n\nREPLY LANGUAGE: look at the person's last message and answer in that same language. If it is in Spanish, contestá en "
            "castellano; if it is in English or it isn't clear, answer in English. This goes above any other language instruction and above "
            "the language of the conversation so far.")


def rules() -> list[str]:
    return list(_RULES.values())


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
