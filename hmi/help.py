"""Ayuda dentro de la app (Más → Ayuda): las mismas guías del proyecto, sin copias.

Se leen los .md del repositorio tal cual están: cuando se actualiza la documentación, la ayuda queda al día sola.
En castellano están en la raíz; en los demás idiomas, en docs/<idioma>/ con el mismo nombre de archivo.
La parte técnica (cómo está armado por dentro) es solo para el Dueño.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANUALS = {"es": ROOT / "docs" / "manual" / "HMI-manual.pdf",
           "en": ROOT / "docs" / "manual" / "HMI-handbook.pdf"}

# id, título, descripción, archivo, rol mínimo
DOCS = [
    ("inicio", "Qué es", "Para qué sirve, qué trae y cómo se arma.", "README.md", "observador"),
    ("guia", "Cómo se usa", "Instalación, cuentas, el celular y cada función de la app.", "GUIA.md", "observador"),
    ("equipo", "El equipo de agentes", "Tareas, modelos, reuniones, skills y el entorno aislado.", "EQUIPO.md", "observador"),
    ("tecnico", "Cómo funciona por dentro", "La arquitectura y cada pieza del código.", "TECNICO.md", "dueno"),
    ("ruta", "Lo que viene", "La hoja de ruta: lo que está pensado para después.", "HOJA-DE-RUTA.md", "observador"),
    ("licencias", "Licencias", "La licencia de la HMI y la de cada programa que usa.", "THIRD-PARTY-LICENSES.md", "observador"),
]
BY_FILE = {d[3]: d[0] for d in DOCS}
MAX = 400_000


def allowed(role: str) -> list[tuple]:
    from .users import RANK
    return [d for d in DOCS if RANK.get(role, -1) >= RANK[d[4]]]


def _read(name: str, lang: str) -> str:
    """La guía en ese idioma (si no está traducida, en castellano), con los enlaces como los abre la app."""
    path = ROOT / "docs" / lang / name
    text = (path if path.is_file() else ROOT / name).read_text(encoding="utf-8")[:MAX]
    text = re.sub(r"^.*(?:\*\*Español\*\*|\*\*English\*\*) *(?:·.*)?\n\n?", "", text, count=1, flags=re.M)   # el cambio de idioma va por la cuenta
    text = re.sub(r"^\|[^\n]*\n\|[-| ]+\n(?:\| !\[[^\n]*\n)+\n?|^!\[[^\n]*\n\n?", "", text, flags=re.M)        # las capturas: la app ya es lo que muestran
    text = re.sub(r"\]\((?:\.\./)+([\w.-]+\.md)", r"](\1", text)
    return re.sub(r"\[([^\]\n]+)\]\((?!https?:)[^)\s]*(?:\.pdf|LICENSE)\)", r"\1", text)


def docs(role: str, lang: str = "es") -> list[dict]:
    """Las guías que puede leer ese rol, con su texto (para leer y buscar sin ir y volver)."""
    out = []
    for did, title, desc, name, _ in allowed(role):
        try:
            text = _read(name, lang)
        except OSError:
            continue
        out.append({"id": did, "title": title, "description": desc, "file": name, "text": text})
    return out


def manual(lang: str = "es") -> Path | None:
    return next((p for p in (MANUALS.get(lang), MANUALS["es"]) if p and p.is_file()), None)
