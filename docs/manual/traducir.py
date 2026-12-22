#!/usr/bin/env python3
"""Traduce el documento técnico: el diseño y los textos en castellano están en src/*.html; los textos en otro
idioma, en src/<idioma>.json ({castellano: traducción}). Si falta alguno, avisa cuál y no arma nada.

uso: traducir.py en < manual.html > manual.en.html"""

import json
import re
import sys
from pathlib import Path

BLOCK = re.compile(r"(<!--.*?-->|<style.*?</style>|</?(?:section|div|h1|h2|h3|h4|p|ul|ol|li|table|thead|tbody|tr|td|th|figure|figcaption|svg|g"
                   r"|rect|path|line|circle|polygon|polyline|ellipse|defs|marker|text|tspan|pre|main|body|html|head|title|meta|link|a|kbd"
                   r"|linearGradient|stop|pattern|br)\b[^>]*>|<!doctype[^>]*>)", re.S | re.I)


def texts(html: str):
    """Los pedazos de texto (con sus etiquetas de línea) y los que no lo son, en orden: (es_texto, pedazo)."""
    for part in BLOCK.split(html):
        plain = re.sub(r"<[^>]+>", "", part)
        yield bool(not BLOCK.fullmatch(part) and re.search(r"[^\W\d_]{2}", plain)), part


def translate(html: str, lang: str, catalog: dict) -> tuple[str, list[str]]:
    out, missing = [], []
    for is_text, part in texts(html):
        key = part.strip()
        if is_text:
            if key not in catalog:
                missing.append(key)
            part = part.replace(key, catalog.get(key, key))
        elif lang == "en" and not part.startswith("<"):
            part = re.sub(r"(\d),(\d)", r"\1.\2", part)          # los decimales de tablas y gráficos
        out.append(part)
    return "".join(out).replace('<html lang="es">', f'<html lang="{lang}">'), missing


if __name__ == "__main__":
    lang = sys.argv[1]
    catalog = json.loads((Path(__file__).parent / "src" / f"{lang}.json").read_text(encoding="utf-8"))
    html, missing = translate(sys.stdin.read(), lang, catalog)
    if missing:
        sys.exit(f"Faltan {len(missing)} textos en src/{lang}.json:\n" + "\n".join(f"  {t}" for t in missing))
    sys.stdout.write(html)
