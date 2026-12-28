"""Lo que entregan los proyectos que no son programas: piezas (CAD) y documentos.

CAD: cada `piezas/*.scad` se convierte, en el entorno aislado, en `salida/<pieza>.stl` (o SVG y DXF si es plana), y se
mide el resultado: así el agente y el usuario ven cuánto mide de verdad, sin depender de lo que diga el modelo.
Documentos: que las imágenes y los enlaces internos de los informes existan, y el informe en PDF.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import struct
import threading
from collections import Counter
from pathlib import Path

from .i18n import T

PIECES, OUT, REPORTS = "piezas", "salida", "informes"
RENDER_TIMEOUT = 300
MAX_PIECES = 40


def check(base: Path, kind: str, changed: list[str]) -> tuple[bool, list[str]]:
    from . import console
    results = {"cad": cad, "house": house, "console": console.check}.get(kind, docs)(base, changed)
    return all(ok for ok, _ in results), [text for _, text in results]


# ---------------------------------------------------------------- piezas

def pieces(base: Path, changed: list[str]) -> list[Path]:
    """Las que hay que generar: las que cambiaron; si cambió algo compartido, todas."""
    folder = base / PIECES
    if folder.is_symlink() or not folder.is_dir():
        return []
    every = sorted(f for f in folder.glob("*.scad") if f.is_file() and not f.is_symlink())
    if any(c.startswith(f"{PIECES}/") and c.count("/") > 1 for c in changed):
        return every[:MAX_PIECES]
    missing = [f for f in every if not list((base / OUT).glob(f"{f.stem}.*"))]
    names = {Path(c).name for c in changed if c.startswith(f"{PIECES}/")}
    return [f for f in every if f.name in names or f in missing][:MAX_PIECES]


def cad(base: Path, changed: list[str]) -> list[tuple[bool, str]]:
    from . import sandbox
    todo = pieces(base, changed)
    out = base / OUT
    if out.is_symlink():
        return [(False, T("{0}: FALLÓ", OUT))]
    have = {f.stem for f in (base / PIECES).glob("*.scad")} if (base / PIECES).is_dir() else set()
    if out.is_dir():                             # piezas que ya no están
        for f in out.iterdir():
            if f.suffix in (".stl", ".svg", ".dxf") and f.stem not in have:
                f.unlink()
    if not have:
        return [(False, T("{0}: FALLÓ", PIECES) + "\n" + T("no hay ninguna pieza en piezas/*.scad"))]
    out.mkdir(exist_ok=True)
    results = []
    for f in todo:
        name, src = f.stem, f"{PIECES}/{f.name}"
        stl = out / f"{name}.stl"
        for ext in ("stl", "svg", "dxf"):
            (out / f"{name}.{ext}").unlink(missing_ok=True)
        try:
            r = sandbox.run(["openscad", "--export-format", "binstl", "-o", str(stl), src], base, timeout=RENDER_TIMEOUT)
            text = f"{r.stdout}\n{r.stderr}"
            flat = "not a 3D object" in text
            if flat:
                for ext in ("svg", "dxf"):
                    r = sandbox.run(["openscad", "-o", str(out / f"{name}.{ext}"), src], base, timeout=RENDER_TIMEOUT)
                    text = f"{r.stdout}\n{r.stderr}"
        except (sandbox.SandboxError, OSError) as e:
            results.append((False, T("{0}: no se pudo verificar ({1})", src, e)))
            continue
        if r.timed_out:
            results.append((False, T("{0}: tardó más de {1} s", src, RENDER_TIMEOUT) + " (FALLÓ)"))
        elif r.returncode == 127 or "executable file not found" in text:
            results.append((False, T("{0}: no se pudo verificar ({1})", src, T("la imagen de trabajo no trae OpenSCAD: actualizá la HMI"))))
        elif r.returncode != 0:
            results.append((False, T("{0}: FALLÓ", src) + "\n" + "\n".join(_errors(text))))
        elif flat:
            results.append((True, T("{0}: plano 2D listo en {1}", src, f"{OUT}/{name}.svg / .dxf")))
        else:
            results.append(_measured(src, stl, text))
    return results


def _errors(text: str) -> list[str]:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return ([ln for ln in lines if re.match(r"(ERROR|WARNING|Current top level)", ln)] or lines)[:8]


def _measured(src: str, stl: Path, text: str) -> tuple[bool, str]:
    try:
        m = measure(stl.read_bytes())
    except (OSError, ValueError, struct.error) as e:
        return False, T("{0}: FALLÓ", src) + f"\n{e}"
    size = " × ".join(f"{x:.4g}" for x in m["size"])
    line = T("{0}: pieza de {1} mm", src, size)
    warn = [ln for ln in _errors(text) if ln.startswith("WARNING")]
    if not m["closed"]:
        return False, T("{0}: FALLÓ", src) + "\n" + T("la superficie no queda cerrada: así no se puede imprimir")
    if abs(m["min"][2]) > 0.01:
        line += ". " + T("Ojo: no apoya en z=0 (empieza en {0})", f"{m['min'][2]:.4g}")
    return True, line + (f". {warn[0][:200]}" if warn else "")


def measure(data: bytes) -> dict:
    """Medidas de un STL binario: {"size", "min", "triangles", "closed"}."""
    n = struct.unpack_from("<I", data, 80)[0]
    if not n or len(data) < 84 + 50 * n:
        raise ValueError("STL vacío")
    lo, hi, edges = [float("inf")] * 3, [float("-inf")] * 3, Counter()
    for i in range(n):
        v = struct.unpack_from("<9f", data, 84 + 50 * i + 12)
        pts = [tuple(v[k:k + 3]) for k in (0, 3, 6)]
        for p in pts:
            for k in range(3):
                lo[k], hi[k] = min(lo[k], p[k]), max(hi[k], p[k])
        for a, b in ((0, 1), (1, 2), (2, 0)):
            if pts[a] != pts[b]:
                edges[(pts[a], pts[b])] += 1
    closed = all(edges.get((b, a)) == c for (a, b), c in edges.items())
    return {"size": [h - a for h, a in zip(hi, lo)], "min": lo, "triangles": n, "closed": closed}


# ---------------------------------------------------------------- planos de una casa

def house(base: Path, changed: list[str]) -> list[tuple[bool, str]]:
    """Controla `planos/casa.json` y, si cierra, dibuja todo de nuevo en `salida/`."""
    from . import house as plan, house_draw, sandbox
    out = base / OUT
    if out.is_symlink():
        return [(False, T("{0}: FALLÓ", OUT))]
    if plan.FILE not in changed and (out / "planos.pdf").is_file():
        return []
    try:
        h, bad, warn = plan.load(base)
    except plan.Problem as e:
        return [(False, T("{0}: FALLÓ", plan.FILE) + f"\n{e}")]
    if bad:
        return [(False, T("{0}: FALLÓ", plan.FILE) + "\n" + "\n".join(bad[:12]))]
    results = [(True, line) for line in plan.summary(h)] + [(True, T("Para mirar: {0}", w)) for w in warn[:8]]
    try:
        made, wrong = house_draw.files(h)
    except (sandbox.SandboxError, OSError) as e:
        return [*results, (False, T("{0}: no se pudo verificar ({1})", plan.FILE, e))]
    if wrong:
        return [*results, *((False, T("{0}: FALLÓ", OUT) + f"\n{w}") for w in wrong)]
    out.mkdir(exist_ok=True)
    for f in out.iterdir():                      # plantas que ya no están o cambiaron de nombre
        if f.suffix in (".pdf", ".svg", ".dxf", ".stl") and f.name not in made:
            f.unlink()
    for name, data in made.items():
        (out / name).unlink(missing_ok=True)
        (out / name).write_bytes(data)
    return [*results, (True, T("planos listos en {0}: {1}", f"{OUT}/", ", ".join(sorted(made))))]


# ---------------------------------------------------------------- documentos

_LINK = re.compile(r"!?\[[^\]]*\]\(\s*<?([^)\s>]+)")


def docs(base: Path, changed: list[str]) -> list[tuple[bool, str]]:
    out = []
    for c in [c for c in changed if c.endswith(".md") and c.startswith(f"{REPORTS}/")][:30]:
        f = base / c
        if f.is_symlink() or not f.is_file():
            continue
        text = f.read_text(errors="replace")
        broken = [u for u in _LINK.findall(re.sub(r"```[\s\S]*?```", "", text))
                  if not re.match(r"[a-z][a-z0-9+.-]*:|#|//", u, re.I) and not (f.parent / u.split("#")[0]).exists()]
        if len(text.split()) < 20:
            out.append((False, T("{0}: FALLÓ", c) + "\n" + T("el informe está vacío")))
        elif broken:
            out.append((False, T("{0}: FALLÓ", c) + "\n" + T("enlaces a archivos que no existen: {0}", ", ".join(broken[:5]))))
        else:
            links = len(set(re.findall(r"https?://[^\s)>\]]+", text)))
            out.append((True, T("{0}: {1} palabras, {2} fuentes enlazadas", c, len(text.split()), links)))
    return out


# ---------------------------------------------------------------- un informe en PDF

PDF_TIMEOUT = 60
IMAGES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif", ".svg": "image/svg+xml"}
MAX_IMAGES = 30_000_000
_pdfs: dict[tuple, bytes] = {}
_pdf_lock = threading.Lock()                 # de a uno: abre un navegador

# Corre en el entorno aislado: pasa el Markdown a HTML con el mismo código que lo muestra en la HMI (escapa todo) y ese HTML no
# puede ejecutar ni traer nada de afuera.
_TO_HTML = r"""
import { readFileSync, writeFileSync } from "node:fs";
globalThis.document = { documentElement: { lang: "es" } };
const { renderMarkdownDoc } = await import("./markdown.js");
const { title, lang, images } = JSON.parse(readFileSync("in.json", "utf8"));
const esc = (s) => s.replace(/[&<>"]/g, (c) => `&#${c.charCodeAt(0)};`);
const body = renderMarkdownDoc(readFileSync("in.md", "utf8"))
  .replace(/<span class="md-img" data-src="([^"]*)">([^<]*)<\/span>/g, (all, src, alt) => (images[src] ? `<img src="${images[src]}" alt="${alt}">` : all));
writeFileSync("out.html", `<!doctype html><html lang="${esc(lang)}"><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy"
 content="default-src 'none'; img-src data:; style-src 'unsafe-inline'"><title>${esc(title)}</title><style>${readFileSync("doc.css", "utf8")}</style></head><body>${body}</body></html>`);
"""

_CSS = """
@page { size: A4; margin: 20mm 18mm 20mm; @bottom-right { content: counter(page) " / " counter(pages); font: 9pt sans-serif; color: #777; } }
body { margin: 0; font: 10.5pt/1.55 "DejaVu Sans", sans-serif; color: #1c1f24; overflow-wrap: anywhere; }
h1, h2, h3, h4 { line-height: 1.25; break-after: avoid; color: #0c1726; }
h1 { font-size: 20pt; margin: 0 0 10pt; } h2 { font-size: 14.5pt; margin: 18pt 0 6pt; } h3 { font-size: 12pt; margin: 13pt 0 4pt; }
p, ul, ol { margin: 0 0 8pt; } a { color: #00607a; text-decoration: none; }
table { width: 100%; border-collapse: collapse; margin: 8pt 0 12pt; font-size: 9pt; } thead { display: table-header-group; }
tr, img, pre, blockquote { break-inside: avoid; } th, td { padding: 4pt 6pt; border: 0.6pt solid #c9d0d8; text-align: left; vertical-align: top; } th { background: #eef2f6; }
img { display: block; max-width: 100%; max-height: 210mm; margin: 8pt auto; }
pre { padding: 7pt 9pt; background: #f4f6f8; border-radius: 4pt; font-size: 8.5pt; white-space: pre-wrap; } code { font-family: "DejaVu Sans Mono", monospace; font-size: 0.9em; }
blockquote { margin: 0 0 8pt; padding-left: 9pt; border-left: 2.5pt solid #00869c; color: #4a5462; } hr { border: 0; border-top: 0.6pt solid #c9d0d8; }
"""


def pdf(slug: str, rel: str, lang: str = "es") -> bytes:
    """Un informe (.md) del proyecto en PDF, con sus imágenes adentro. Los últimos quedan en memoria."""
    from . import projects, sandbox
    from .config import settings
    f = projects.download(slug, rel)
    if f.suffix.lower() not in (".md", ".markdown"):
        raise projects.ProjectError(T("solo los informes en Markdown se pasan a PDF"))
    text, images, room = f.read_text(errors="replace"), {}, MAX_IMAGES
    base = projects.path_of(slug).resolve()
    for src in dict.fromkeys(_LINK.findall(text)):
        kind = IMAGES.get(Path(src).suffix.lower())
        if not kind or re.match(r"[a-z][a-z0-9+.-]*:|//", src, re.I):
            continue
        try:
            img = projects.download(slug, str((f.parent / src).resolve().relative_to(base)))
        except (projects.ProjectError, OSError, ValueError):
            continue
        if img.stat().st_size > room:
            continue
        room -= img.stat().st_size
        images[src.replace("&", "&amp;")] = f"data:{kind};base64,{base64.b64encode(img.read_bytes()).decode()}"
    key = (rel, lang, hashlib.sha256(json.dumps([text, images]).encode()).digest())
    with _pdf_lock:
        if key in _pdfs:
            return _pdfs[key]
        js = settings.public_dir / "js"
        title = next((ln.lstrip("# ").strip() for ln in text.splitlines() if ln.startswith("# ")), f.stem)
        r = sandbox.run_tool(["sh", "-c", "cd {dir} && node html.mjs && chromium --headless=new --no-sandbox --disable-gpu --disable-dev-shm-usage --no-first-run "
                              "--user-data-dir={dir}/nav --no-pdf-header-footer --print-to-pdf={dir}/out.pdf file://{dir}/out.html"],
                             timeout=PDF_TIMEOUT, take="out.pdf", files={
            "package.json": b'{"type":"module"}', "html.mjs": _TO_HTML.encode(), "doc.css": _CSS.encode(), "in.md": text.encode(),
            "in.json": json.dumps({"title": title[:200], "lang": lang, "images": images}).encode(),
            "markdown.js": (js / "markdown.js").read_bytes(), "i18n.js": (js / "i18n.js").read_bytes()})
        if not r.data.startswith(b"%PDF"):
            raise projects.ProjectError(T("no se pudo armar el PDF: {0}", T("tardó demasiado") if r.timed_out else ((r.stderr or r.stdout).strip().splitlines() or ["?"])[-1][:200]))
        while len(_pdfs) >= 6:
            _pdfs.pop(next(iter(_pdfs)))
        _pdfs[key] = r.data
        return r.data


# ---------------------------------------------------------------- ver un PDF en la app
# Los navegadores de los teléfonos no muestran un PDF adentro de una página: se le da cada hoja como imagen. El archivo lo
# escribió un agente (o quien sabe quién): se abre en el entorno aislado, nunca en la app.

MAX_PDF, PAGE_PIXELS = 40_000_000, 2400
_pages: dict[tuple, tuple[bytes, int]] = {}
_pages_lock = threading.Lock()


def page(slug: str, rel: str, n: int) -> tuple[bytes, int]:
    """La hoja `n` (desde 1) de un PDF del proyecto en PNG, y cuántas tiene."""
    from . import projects, sandbox
    f = projects.download(slug, rel)
    if f.suffix.lower() != ".pdf" or f.stat().st_size > MAX_PDF:
        raise projects.ProjectError(T("ese PDF no se puede mostrar: descargalo"))
    data, n = f.read_bytes(), max(1, min(int(n), 9999))
    key = (hashlib.sha256(data).digest(), n)
    with _pages_lock:
        if key not in _pages:
            r = sandbox.run_tool(["sh", "-c", f"cd {{dir}} && pdfinfo in.pdf | grep ^Pages: && pdftoppm -f {n} -l {n} -scale-to {PAGE_PIXELS} -singlefile -png in.pdf out"],
                                 timeout=60, take="out.png", files={"in.pdf": data})
            total = re.search(r"^Pages:\s+(\d+)", r.stdout, re.M)
            if not r.data.startswith(b"\x89PNG") or not total:
                raise projects.ProjectError(T("ese PDF no se puede mostrar: descargalo"))
            while len(_pages) >= 24:
                _pages.pop(next(iter(_pages)))
            _pages[key] = (r.data, int(total[1]))
        return _pages[key]
