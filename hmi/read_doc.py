"""El texto de un documento (PDF, Word, texto, Markdown, CSV), por páginas o partes.

Un archivo ajeno puede venir roto o hecho para colgar a quien lo lea: se lee en otro proceso, con tope de tiempo y de
memoria (`text_of`). Ese proceso es este mismo archivo: recibe la ruta y escribe un JSON.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

KINDS = {".pdf", ".docx", ".txt", ".md", ".csv"}
MAX_BYTES = 200_000_000
MAX_CHARS = 20_000_000            # unas 8.000 páginas
TIMEOUT = 900
MEMORY = 1_500_000_000
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _pdf(path: Path) -> list[dict] | str:
    from pypdf import PdfReader
    r = PdfReader(str(path))
    if r.is_encrypted and not r.decrypt(""):
        return "clave"
    return [{"page": n, "text": p.extract_text() or ""} for n, p in enumerate(r.pages, 1)]


def _docx(path: Path) -> list[dict] | str:
    from xml.etree import ElementTree as ET
    with zipfile.ZipFile(path) as z:
        info = z.getinfo("word/document.xml")
        if info.file_size > 60_000_000:
            return "grande"
        body = ET.fromstring(z.read(info)).find(f"{_W}body")
    out = []

    def words(p) -> str:
        return "".join(x.text or "" if x.tag == f"{_W}t" else "\t" if x.tag == f"{_W}tab" else "\n" if x.tag == f"{_W}br" else "" for x in p.iter())
    for el in body if body is not None else []:
        if el.tag == f"{_W}p":
            style = el.find(f"{_W}pPr/{_W}pStyle")
            title = bool(re.match(r"(?i)(heading|t[ií]tulo|title)", style.get(f"{_W}val", "") if style is not None else ""))
            out.append(("# " if title else "") + words(el))
        elif el.tag == f"{_W}tbl":
            out += [" | ".join(" ".join(words(p) for p in c.iter(f"{_W}p")).strip() for c in row.iter(f"{_W}tc")) for row in el.iter(f"{_W}tr")]
    return [{"page": 0, "text": "\n".join(out)}]


def _plain(path: Path) -> list[dict]:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return [{"page": 0, "text": raw.decode(enc)}]
        except UnicodeDecodeError:
            continue
    return [{"page": 0, "text": raw.decode("latin-1")}]


def read(path: Path) -> list[dict] | str:
    """Las partes, o el código de por qué no se puede."""
    return {".pdf": _pdf, ".docx": _docx}.get(path.suffix.lower(), _plain)(path)


def text_of(path: Path) -> tuple[list[dict], str]:
    """(partes, problema): problema es "" o un código: clave, vacio, tiempo, roto."""
    try:
        r = subprocess.run([sys.executable, "-I", str(Path(__file__).resolve()), str(path)], capture_output=True, timeout=TIMEOUT)
        out = json.loads(r.stdout or b"{}")
    except subprocess.TimeoutExpired:
        return [], "tiempo"
    except (OSError, ValueError):
        return [], "roto"
    if out.get("error") or "parts" not in out:
        return [], out.get("error") or "roto"
    if not any(re.search(r"\w{3}", p["text"]) for p in out["parts"]):
        return [], "vacio"
    return out["parts"], ""


if __name__ == "__main__":
    import logging
    import os
    import resource
    os.nice(10)                                 # lo demás de la máquina va primero
    resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))
    resource.setrlimit(resource.RLIMIT_CPU, (TIMEOUT, TIMEOUT))
    logging.disable(logging.CRITICAL)
    try:
        parts, left = [], MAX_CHARS
        found = read(Path(sys.argv[1]))
        for part in found if isinstance(found, list) else []:
            part["text"] = part["text"].replace("\x00", "")
            left -= len(part["text"])
            parts.append(part)
            if left < 0:                       # no se guarda por la mitad sin decirlo
                found = "grande"
                break
        answer = {"parts": parts} if isinstance(found, list) else {"error": found}
    except Exception:  # noqa: BLE001 — cualquier cosa que traiga un archivo roto
        answer = {"error": "roto"}
    sys.stdout.write(json.dumps(answer))
