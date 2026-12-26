#!/usr/bin/env python3
"""Arma el manual en PDF, en los dos idiomas, con las guías del repositorio (GUIA.md y EQUIPO.md).

Necesita markdown-it-py (requirements-dev.txt) y Chromium o Chrome. Hay que volver a correrlo cuando cambian las guías:
    python docs/manual/build.py
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from markdown_it import MarkdownIt

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
BOOKS = {
    "es": ("HMI-manual.pdf", ROOT, "Manual de uso", "Tu propio equipo de agentes de inteligencia artificial, en tu casa o en tu empresa.",
           "Índice", ("Usar la HMI", "El equipo de agentes")),
    "en": ("HMI-handbook.pdf", ROOT / "docs" / "en", "User handbook", "Your own team of artificial intelligence agents, at home or at work.",
           "Contents", ("Using HMI", "The team of agents")),
}
CSS = """
@font-face { font-family: Cinzel; src: url(%(font)s); font-weight: 400 900; }
@page { size: A4; margin: 19mm 18mm 18mm; background: #05060b; @bottom-right { content: counter(page); font: 9pt sans-serif; color: #8796b0; } }
@page cover { margin: 0; @bottom-right { content: none; } }
* { box-sizing: border-box; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
html { background: #05060b; color-scheme: dark; }
body { margin: 0; font: 10.4pt/1.55 Cantarell, "Noto Sans", "DejaVu Sans", sans-serif; color: #dbe6f5; }
.cover { page: cover; height: 297mm; background: #05060b; color: #e9f4fb; padding: 34mm 24mm; break-after: page; position: relative; }
.cover img { width: 56mm; display: block; margin-bottom: 26mm; border-radius: 12mm; }
.cover h1 { font: 600 58pt/1 Cinzel, serif; color: #00f0ff; margin: 0 0 7mm; border: 0; padding: 0; letter-spacing: 3mm; }
.cover h2 { font: 400 20pt/1.3 Cinzel, serif; color: #fff; margin: 0 0 8mm; border: 0; padding: 0; }
.cover p { font-size: 13pt; color: #a9bccb; max-width: 120mm; }
.cover small { position: absolute; bottom: 24mm; color: #7d92a3; font-size: 10pt; }
h1 { font: 600 23pt/1.2 Cinzel, serif; color: #fff; margin: 0 0 5mm; padding-bottom: 3mm; border-bottom: .5mm solid #00f0ff; }
h2 { font-size: 15pt; line-height: 1.25; color: #00f0ff; margin: 8mm 0 2.5mm; break-after: avoid; }
h3 { font-size: 11.6pt; color: #fff; margin: 5.5mm 0 1.5mm; break-after: avoid; }
p, ul, ol, table, pre { margin: 0 0 3mm; }
ul, ol { padding-left: 6mm; } li { margin-bottom: 1mm; }
a { color: #8cfbff; text-decoration: none; }
code { font: 9pt "Noto Sans Mono", "DejaVu Sans Mono", monospace; background: #14203a; color: #8cfbff; padding: .3mm 1mm; border-radius: 1mm; overflow-wrap: anywhere; }
pre { background: #0d1322; color: #dff3fa; border-left: .7mm solid #00f0ff; padding: 3.5mm 4.5mm; border-radius: 1.6mm; white-space: pre-wrap; break-inside: avoid; }
pre code { background: none; padding: 0; color: inherit; }
table { width: 100%%; border-collapse: collapse; font-size: 9.6pt; } tr { break-inside: avoid; }
th { text-align: left; background: #0d1a2c; color: #00f0ff; } th, td { padding: 1.8mm 2.4mm; border-bottom: .2mm solid #22304a; vertical-align: top; }
blockquote { margin: 0 0 3mm; padding: 2.5mm 4mm; background: #0d1322; border-left: 1mm solid #ff2a6d; } blockquote p { margin: 0; }
img { max-width: 100%%; border-radius: 2mm; border: .3mm solid #2a3b58; } .cover img { border: 0; } img[src*="tel-"] { width: 56mm; } p:has(> img) { break-inside: avoid; }
hr { display: none; }
.part { break-before: page; }
.toc { break-after: page; } .toc h3 { margin-top: 5mm; color: #00f0ff; } .toc ol { list-style: none; padding: 0; } .toc li { padding: .55mm 0; margin: 0; border-bottom: .2mm solid #22304a; }
"""


def slug(text: str) -> str:
    """El mismo que arman GitHub y la app."""
    return re.sub(r"[^\w -]", "", re.sub(r"[`*]", "", text).lower().strip()).replace(" ", "-")


def chapter(path: Path, part: str) -> tuple[str, list[tuple[str, str]]]:
    """La guía en HTML (sin su índice: el manual tiene el suyo) y sus secciones."""
    text = re.sub(r"^## (?:Índice|Contents)\n.*?(?=^## 1\.)", "", path.read_text(encoding="utf-8"), flags=re.S | re.M)
    md = MarkdownIt("commonmark").enable(["table", "strikethrough"])
    tokens, heads = md.parse(text), []
    for i, t in enumerate(tokens):
        if t.type == "heading_open":
            title = tokens[i + 1].content
            t.attrSet("id", f"{part}-{slug(title)}")
            if t.tag == "h2":
                heads.append((f"{part}-{slug(title)}", title))
        for c in t.children or ():
            if c.type == "image":
                c.attrs["src"] = (path.parent / c.attrs["src"]).resolve().as_uri()
            elif c.type == "link_open" and not re.match(r"https?:", c.attrs["href"]):
                file, _, anchor = c.attrs["href"].partition("#")
                to = {"": part, "GUIA.md": "guia", "EQUIPO.md": "equipo"}.get(file)
                if to:
                    c.attrs["href"] = f"#{to}-{anchor}" if anchor else f"#{to}"
                else:                                      # lo que no está en el manual, sin enlace roto
                    del c.attrs["href"]
    return f'<section class="part" id="{part}">{md.renderer.render(tokens, md.options, {})}</section>', heads


def build(lang: str, browser: str) -> str:
    name, base, title, tagline, contents, parts = BOOKS[lang]
    chapters = [chapter(base / f, p) for f, p in (("GUIA.md", "guia"), ("EQUIPO.md", "equipo"))]
    toc = "".join(f'<h3>{p}</h3><ol>{"".join(f"""<li><a href="#{i}">{t}</a></li>""" for i, t in heads)}</ol>' for p, (_, heads) in zip(parts, chapters))
    css = CSS % {"font": (ROOT / "public/fonts/cinzel-latin.woff2").as_uri()}
    icon = (ROOT / "public/img/icon-512.png").as_uri()
    html = (f'<!doctype html><html lang="{lang}"><meta charset="utf-8"><title>HMI · {title}</title><style>{css}</style>'
            f'<div class="cover"><img src="{icon}" alt=""><h1>HMI</h1><h2>{title}</h2><p>{tagline}</p><small>MIT</small></div>'
            f'<nav class="toc"><h1>{contents}</h1>{toc}</nav>{"".join(c for c, _ in chapters)}</html>')
    with tempfile.TemporaryDirectory() as tmp:
        page = Path(tmp) / "manual.html"
        page.write_text(html, encoding="utf-8")
        subprocess.run([browser, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={tmp}/perfil", "--no-pdf-header-footer",
                        "--generate-pdf-document-outline", f"--print-to-pdf={HERE / name}", page.as_uri()], check=True, capture_output=True, timeout=90)
    return f"{HERE / name} ({(HERE / name).stat().st_size // 1024} KB)"


if __name__ == "__main__":
    chrome = next((b for b in map(shutil.which, ("chromium", "chromium-browser", "google-chrome")) if b), None)
    if not chrome:
        sys.exit("Falta Chromium o Chrome.")
    with ThreadPoolExecutor() as pool:
        for line in pool.map(lambda x: build(x, chrome), BOOKS):
            print("listo:", line)
