"""Leer un YAML sin volver a interpretarlo si no cambió: la pantalla del equipo y el trabajador miran las mismas fichas
a cada rato, y PyYAML es lento."""

from __future__ import annotations

import copy
import os
from pathlib import Path

_seen: dict[str, tuple[tuple, object]] = {}


def load(path: Path) -> dict:
    """Lo que dice el archivo ({} si está vacío). Es una copia: se puede modificar. Los errores salen como siempre."""
    import yaml
    st = os.stat(path)
    key = (st.st_mtime_ns, st.st_size, st.st_ino)
    hit = _seen.get(str(path))
    if not hit or hit[0] != key:
        hit = _seen[str(path)] = (key, yaml.safe_load(Path(path).read_text()) or {})
    return copy.deepcopy(hit[1])
