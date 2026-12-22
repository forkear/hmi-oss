"""Ayuda dentro de la app (Más → Ayuda): las mismas guías del proyecto, sin copias.

Se leen los .md del repositorio tal cual están: cuando se actualiza la documentación, la ayuda queda al día sola.
La parte técnica (cómo está armado por dentro) es solo para el Dueño.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANUAL = ROOT / "docs" / "manual" / "HMI-documento-tecnico.pdf"

# id, título, descripción, archivo, rol mínimo
DOCS = [
    ("inicio", "Qué es", "Para qué sirve, qué trae y cómo se arma.", "README.md", "observador"),
    ("guia", "Cómo se usa", "Instalación, cuentas, el celular y cada función de la app.", "GUIA.md", "observador"),
    ("equipo", "El equipo de agentes", "Tareas, reuniones, modelos, poderes, bucles y el entorno aislado.", "EQUIPO.md", "observador"),
    ("tecnico", "Cómo funciona por dentro", "La arquitectura y cada pieza del código.", "TECNICO.md", "dueno"),
    ("ruta", "Lo que viene", "La hoja de ruta: lo que está pensado para después.", "HOJA-DE-RUTA.md", "observador"),
    ("licencias", "Licencias", "La licencia de la HMI y la de cada programa que usa.", "THIRD-PARTY-LICENSES.md", "observador"),
]
BY_FILE = {d[3]: d[0] for d in DOCS}
MAX = 400_000


def allowed(role: str) -> list[tuple]:
    from .users import RANK
    return [d for d in DOCS if RANK.get(role, -1) >= RANK[d[4]]]


def docs(role: str) -> list[dict]:
    """Las guías que puede leer ese rol, con su texto (para leer y buscar sin ir y volver)."""
    out = []
    for did, title, desc, name, _ in allowed(role):
        try:
            text = (ROOT / name).read_text(encoding="utf-8")[:MAX]
        except OSError:
            continue
        out.append({"id": did, "title": title, "description": desc, "file": name, "text": text})
    return out


def manual() -> Path | None:
    return MANUAL if MANUAL.is_file() else None
