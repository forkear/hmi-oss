"""Lo que entregan los proyectos que no son programas: piezas (CAD) y documentos.

CAD: cada `piezas/*.scad` se convierte, en el entorno aislado, en `salida/<pieza>.stl` (o SVG y DXF si es plana), y se
mide el resultado: así el agente y el usuario ven cuánto mide de verdad, sin depender de lo que diga el modelo.
Documentos: que las imágenes y los enlaces internos de los informes existan.
"""

from __future__ import annotations

import re
import struct
from collections import Counter
from pathlib import Path

from .i18n import T

PIECES, OUT, REPORTS = "piezas", "salida", "informes"
RENDER_TIMEOUT = 300
MAX_PIECES = 40


def check(base: Path, kind: str, changed: list[str]) -> tuple[bool, list[str]]:
    results = cad(base, changed) if kind == "cad" else docs(base, changed)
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
