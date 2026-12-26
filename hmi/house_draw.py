"""Dibuja una casa ya controlada (ver house.py): láminas en PDF y SVG a escala, DXF con capas y cotas, y maqueta en STL.

Cada planta se arma una vez como una lista de trazos en metros; de ahí salen el SVG y el DXF, así dicen lo mismo."""

from __future__ import annotations

import io
import math
import re
import tarfile
from html import escape

from .house import SLAB, Floor, House, clear, norm, stair_steps, strip
from .i18n import T

A = {"A4": (297, 210), "A3": (420, 297), "A2": (594, 420), "A1": (841, 594)}
TRY = [(50, "A4"), (50, "A3"), (100, "A4"), (100, "A3"), (100, "A2"), (100, "A1"), (200, "A2"), (200, "A1"), (500, "A1")]
MARGIN, STRIP, DIMS = 10, 62, 19              # mm de papel: borde, columna de datos, lugar para las cotas de cada lado
LAYERS = {"MUROS": (7, 50), "PUERTAS": (30, 25), "VENTANAS": (5, 25), "ESCALERA": (8, 18), "EXTERIOR": (3, 18), "COTAS": (1, 13), "TEXTOS": (7, 18), "TERRENO": (8, 25)}
TIMEOUT = 240


# ---------------------------------------------------------------- los trazos de una planta

def outline(rects: list[tuple]) -> list[tuple]:
    """El contorno de la unión de rectángulos, en segmentos (x, y, x2, y2)."""
    xs = sorted({round(v, 4) for r in rects for v in (r[0], r[2])})
    ys = sorted({round(v, 4) for r in rects for v in (r[1], r[3])})
    ix, iy = {v: i for i, v in enumerate(xs)}, {v: i for i, v in enumerate(ys)}
    full = {(i, j) for r in rects for i in range(ix[round(r[0], 4)], ix[round(r[2], 4)]) for j in range(iy[round(r[1], 4)], iy[round(r[3], 4)])}
    out = []
    for upright, lines, steps in ((True, xs, ys), (False, ys, xs)):
        for i, at in enumerate(lines):
            start = None
            for j in range(len(steps)):
                edge = j < len(steps) - 1 and ((i - 1, j) in full) != ((i, j) in full) if upright else j < len(steps) - 1 and ((j, i - 1) in full) != ((j, i) in full)
                if edge and start is None:
                    start = steps[j]
                elif not edge and start is not None:
                    out.append((at, start, at, steps[j]) if upright else (start, at, steps[j], at))
                    start = None
    return out


def strokes(house: House, i: int) -> list[tuple]:
    """("line", capa, x, y, x2, y2) · ("fill", capa, rect) · ("arc", capa, cx, cy, r, desde, hasta) ·
    ("text", capa, x, y, texto, mm, negrita, ancho en m) · ("dim", x, y, x2, y2, corrimiento en mm de papel)."""
    fl = house.floors[i]
    out: list[tuple] = [("fill", "MUROS", *p) for p in fl.pieces()]
    out += [("line", "MUROS", *s) for s in outline(fl.pieces())]
    for r in fl.rooms:
        if r.kind == "exterior":
            out += [("line", "EXTERIOR", *s) for s in outline([(r.x, r.y, r.x2, r.y2)])]
    for o in fl.openings:
        w = o.wall
        lo, hi = w.at - w.t / 2, w.at + w.t / 2
        put = (lambda layer, p, a, q, b, w=w: ("line", layer, *((p, a, q, b) if w.upright else (a, p, b, q))))
        if o.kind == "ventana":
            out += [put("VENTANAS", p, o.start, p, o.end) for p in (lo, w.at, hi)] + [put("VENTANAS", lo, a, hi, a) for a in (o.start, o.end)]
        elif o.kind == "corrediza":
            mid, d = (o.start + o.end) / 2, w.t / 6
            out += [put("PUERTAS", w.at - d, o.start, w.at - d, mid + 0.05), put("PUERTAS", w.at + d, mid - 0.05, w.at + d, o.end)]
        elif o.kind == "puerta":
            up = o.into is w.high
            face, way = (hi, 1) if up else (lo, -1)
            pin, tip = (o.start, o.end) if o.hinge_low else (o.end, o.start)
            out.append(put("PUERTAS", face, pin, face + way * o.width, pin))
            a1 = (math.pi / 2 if tip > pin else -math.pi / 2) if w.upright else (0 if tip > pin else math.pi)
            a2 = (0 if way > 0 else math.pi) if w.upright else (math.pi / 2 if way > 0 else -math.pi / 2)
            a, b = sorted((math.degrees(a1) % 360, math.degrees(a2) % 360))
            if b - a > 180:
                a, b = b, a + 360
            out.append(("arc", "PUERTAS", *((face, pin) if w.upright else (pin, face)), o.width, a, b))
    stairs_from = i if i < len(house.floors) - 1 else i - 1
    for r in fl.rooms:
        if r.kind == "escalera" and stairs_from >= 0:
            base = r if stairs_from == i else next((q for q in house.floors[stairs_from].rooms if q.kind == "escalera" and abs(q.x - r.x) < 0.06 and abs(q.y - r.y) < 0.06), None)
            if base:
                out += [("line", "ESCALERA", *s) for st in stair_steps(house, base, house.floors[stairs_from])[0] for s in outline([st[:4]])]
    for r in fl.rooms:
        w, h = clear(fl, r)
        cx, cy = (r.x + r.x2) / 2, (r.y + r.y2) / 2
        name = r.name if r.kind != "escalera" else f"{r.name} ({T('sube') if i < len(house.floors) - 1 else T('baja')})"
        out.append(("text", "TEXTOS", cx, cy, name, 3.0, True, w, 1.9))
        out.append(("text", "TEXTOS", cx, cy, f"{w:.2f} × {h:.2f}", 2.3, False, w, -1.6))
        if r.kind != "escalera":
            out.append(("text", "TEXTOS", cx, cy, f"{w * h:.1f} m²", 2.3, False, w, -4.7))
    x, y, x2, y2 = fl.box()
    e = house.outer / 2
    rooms = [r for r in fl.rooms if r.kind != "exterior"]
    for edge, way in (("s", -1), ("n", 1), ("o", -1), ("e", 1)):
        flat = edge in "sn"
        near = [r for r in rooms if abs({"s": r.y - y, "n": r.y2 - y2, "o": r.x - x, "e": r.x2 - x2}[edge]) < 0.005]
        cuts = sorted({v for r in near for v in ((r.x, r.x2) if flat else (r.y, r.y2))})
        # las cotas van por fuera de la galería o el balcón, no encima
        at = {"s": min([y - e, *(r.y for r in fl.rooms)]), "n": max([y2 + e, *(r.y2 for r in fl.rooms)]), "o": min([x - e, *(r.x for r in fl.rooms)]), "e": max([x2 + e, *(r.x2 for r in fl.rooms)])}[edge]
        if len(cuts) > 2:
            out += [("dim", *((a, at, b, at) if flat else (at, a, at, b)), way * 7) for a, b in zip(cuts, cuts[1:])]
        if edge in "so":
            a, b = (x - e, x2 + e) if flat else (y - e, y2 + e)
            out.append(("dim", *((a, at, b, at) if flat else (at, a, at, b)), way * (14 if len(cuts) > 2 else 7)))
    return out


def site(house: House) -> list[tuple]:
    """Implantación: la planta baja dentro del terreno, con lo que queda libre de cada lado."""
    pw, ph, px, py = house.plot
    fl, e = house.floors[0], house.outer / 2
    x, y, x2, y2 = fl.box()
    ox, oy = px + e - x, py + e - y           # casa_x, casa_y: del límite del terreno a la cara de afuera del muro
    move = lambda r: (r[0] + ox, r[1] + oy, r[2] + ox, r[3] + oy)      # noqa: E731
    inside = [strip(w, w.a - w.trim[0], w.b + w.trim[1]) for w in fl.walls] + [(r.x, r.y, r.x2, r.y2) for r in fl.rooms if r.kind != "exterior"]
    out = [("line", "TERRENO", *s) for s in outline([(0, 0, pw, ph)])] + [("line", "MUROS", *s) for s in outline([move(r) for r in inside])]
    out += [("line", "EXTERIOR", *s) for r in fl.rooms if r.kind == "exterior" for s in outline([move((r.x, r.y, r.x2, r.y2))])]
    bx, by, bx2, by2 = x - e + ox, y - e + oy, x2 + e + ox, y2 + e + oy
    out += [("dim", 0, 0, pw, 0, -14), ("dim", 0, 0, 0, ph, -14)]
    out += [("dim", a, 0, b, 0, -7) for a, b in ((0, bx), (bx, bx2), (bx2, pw)) if b - a > 0.05]
    out += [("dim", 0, a, 0, b, -7) for a, b in ((0, by), (by, by2), (by2, ph)) if b - a > 0.05]
    out.append(("text", "TEXTOS", (bx + bx2) / 2, (by + by2) / 2, house.name, 3.0, True, bx2 - bx, 0))
    return out


def bounds(ops: list[tuple]) -> tuple:
    pts = [p for o in ops if o[0] in ("line", "fill") for p in ((o[2], o[3]), (o[4], o[5]))]
    return min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)


def fits(boxes: list[tuple], scale: int, name: str) -> bool:
    (pw, ph), k = A[name], 1000 / scale
    return (max(b[2] - b[0] for b in boxes) * k + 2 * DIMS <= pw - 2 * MARGIN - STRIP
            and max(b[3] - b[1] for b in boxes) * k + 2 * DIMS <= ph - 2 * MARGIN)


def paper(boxes: list[tuple], wanted: int = 0) -> tuple[int, str]:
    """La escala y la hoja más chica donde entran todas las láminas."""
    return next((t for t in [*((wanted, a) for a in A if wanted), *TRY] if fits(boxes, *t)), TRY[-1])


# ---------------------------------------------------------------- SVG (una lámina)

PEN = {"MUROS": 0.35, "PUERTAS": 0.25, "VENTANAS": 0.25, "ESCALERA": 0.15, "EXTERIOR": 0.2, "TERRENO": 0.4}


def sheet(house: House, ops: list[tuple], title: str, page: tuple[int, int], scale: int, name: str, table: list[tuple]) -> str:
    pw, ph = A[name]
    x, y, x2, y2 = bounds(ops)
    k = 1000 / scale
    room_w, room_h = pw - 2 * MARGIN - STRIP, ph - 2 * MARGIN
    ox, oy = MARGIN + (room_w - (x2 - x) * k) / 2, MARGIN + (room_h + (y2 - y) * k) / 2
    X, Y = lambda v: ox + (v - x) * k, lambda v: oy - (v - y) * k      # noqa: E731
    n = lambda v: f"{v:.2f}".rstrip("0").rstrip(".")                     # noqa: E731
    s = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{pw}mm" height="{ph}mm" viewBox="0 0 {pw} {ph}" font-family="DejaVu Sans, Arial, sans-serif" fill="#111">',
         f'<rect width="{pw}" height="{ph}" fill="#fff"/><rect x="{MARGIN}" y="{MARGIN}" width="{pw - 2 * MARGIN}" height="{ph - 2 * MARGIN}" fill="none" stroke="#111" stroke-width=".5"/>']
    line = lambda a, b, c, d, w, more="": f'<path d="M{n(a)} {n(b)}L{n(c)} {n(d)}" fill="none" stroke="#111" stroke-width="{w}"{more}/>'      # noqa: E731
    text = lambda a, b, t, size, more="": f'<text x="{n(a)}" y="{n(b)}" font-size="{n(size)}"{more}>{escape(t)}</text>'      # noqa: E731
    halo = ' text-anchor="middle" stroke="#fff" stroke-width=".9" stroke-linejoin="round" paint-order="stroke"'
    for o in ops:
        if o[0] == "fill":
            s.append(f'<rect x="{n(X(o[2]))}" y="{n(Y(o[5]))}" width="{n((o[4] - o[2]) * k)}" height="{n((o[5] - o[3]) * k)}" fill="#3a3f47"/>')
        elif o[0] == "line":
            s.append(line(X(o[2]), Y(o[3]), X(o[4]), Y(o[5]), PEN[o[1]], ' stroke-dasharray="2 1"' if o[1] in ("EXTERIOR", "TERRENO") else ""))
        elif o[0] == "arc":
            _, _, cx, cy, r, a, b = o
            p, q = [(X(cx + r * math.cos(math.radians(v))), Y(cy + r * math.sin(math.radians(v)))) for v in (a, b)]
            s.append(f'<path d="M{n(p[0])} {n(p[1])}A{n(r * k)} {n(r * k)} 0 0 0 {n(q[0])} {n(q[1])}" fill="none" stroke="#111" stroke-width=".13"/>')
        elif o[0] == "dim":
            _, a, b, c, d, off = o
            flat = abs(b - d) < 1e-9
            p, q = (X(a), Y(b)), (X(c), Y(d))
            size = min(2.2, max(1.3, math.dist(p, q) / 3.2))
            if flat:
                at = p[1] - off
                s += [line(p[0], at, q[0], at, .13), *(line(v, p[1] - math.copysign(1.5, off), v, at - math.copysign(1.2, off), .1) for v in (p[0], q[0])),
                      *(line(v - .8, at + .8, v + .8, at - .8, .3) for v in (p[0], q[0])), text((p[0] + q[0]) / 2, at - .8, f"{c - a:.2f}", size, ' text-anchor="middle"')]
            else:
                at = p[0] + off
                my = (p[1] + q[1]) / 2
                s += [line(at, p[1], at, q[1], .13), *(line(p[0] + math.copysign(1.5, off), v, at + math.copysign(1.2, off), v, .1) for v in (p[1], q[1])),
                      *(line(at - .8, v + .8, at + .8, v - .8, .3) for v in (p[1], q[1])),
                      text(at - .8, my, f"{d - b:.2f}", size, f' text-anchor="middle" transform="rotate(-90 {n(at - .8)} {n(my)})"')]
    for o in ops:
        if o[0] == "text":
            _, _, cx, cy, t, size, bold, width, up = o
            size = max(1.4, min(size, width * k * 0.92 / max(1, len(t)) / (0.68 if bold else 0.6)))
            s.append(text(X(cx), Y(cy) - up, t, size, halo + (' font-weight="700"' if bold else "")))
    left = pw - MARGIN - STRIP
    s.append(line(left, MARGIN, left, ph - MARGIN, .35))
    a = left + 4
    s.append(f'<g transform="translate({n(left + STRIP / 2)} {MARGIN + 16}) rotate({n(house.north)})"><circle r="8" fill="none" stroke="#111" stroke-width=".2"/><path d="M0 -8L3 5L0 2.5L-3 5Z"/></g>'
             + text(left + STRIP / 2, MARGIN + 29, "N", 3.4, ' text-anchor="middle" font-weight="700"'))
    top = MARGIN + 37
    if table:
        s.append(text(a, top, T("Superficies libres (m²)"), 2.6, ' font-weight="700"'))
        step = min(4.2, (ph - 2 * MARGIN - 37 - 66) / max(1, len(table)))
        for who, m2 in table:
            top += step
            s += [text(a, top, who[:30], min(2.3, step * .62)), text(pw - MARGIN - 4, top, m2, min(2.3, step * .62), ' text-anchor="end"')]
    b = ph - MARGIN - 58
    s.append(line(left, b, pw - MARGIN, b, .35))
    s += [text(a, b + 8, house.name[:28], min(4.4, 54 / max(1, len(house.name[:28])) / .7), ' font-weight="700"'), text(a, b + 15, title[:34], 3.2),
          text(a, b + 23, T("Escala 1:{0} en hoja {1}", scale, name), 2.6), text(a, b + 27.5, T("Medidas en metros"), 2.2), text(a, b + 32, T("Lámina {0} de {1}", *page), 2.2)]
    bar = next((v for v in (5, 2, 1) if v * k <= STRIP - 14), 1)
    s += [f'<rect x="{n(a + j * bar * k / 2)}" y="{n(b + 36)}" width="{n(bar * k / 2)}" height="1.6" fill="{("#111", "#fff")[j]}" stroke="#111" stroke-width=".15"/>' for j in (0, 1)]
    s += [text(a, b + 41, "0", 2), text(a + bar * k, b + 41, f"{bar} m", 2, ' text-anchor="middle"')]
    for j, t in enumerate((T("ANTEPROYECTO"), T("Para construir o presentar hace falta"), T("la revisión y firma de un profesional."))):
        s.append(text(a, b + 47 + j * 3.6, t, 2.4 if not j else 2.1, ' font-weight="700"' if not j else ""))
    return "".join(s) + "</svg>"


# ---------------------------------------------------------------- DXF

def dxf(ops: list[tuple], scale: int) -> bytes:
    """Con capas, en metros, y las cotas como cotas (se editan en LibreCAD, FreeCAD o AutoCAD)."""
    import ezdxf
    from ezdxf.enums import TextEntityAlignment
    doc = ezdxf.new("R2010", setup=True, units=6)
    mm = scale / 1000
    for name, (color, weight) in LAYERS.items():
        doc.layers.add(name, color=color, lineweight=weight, linetype="DASHED" if name in ("EXTERIOR", "TERRENO") else "CONTINUOUS")
    doc.header["$LTSCALE"] = 0.3
    msp = doc.modelspace()
    for o in ops:
        if o[0] == "line":
            msp.add_line(o[2:4], o[4:6], dxfattribs={"layer": o[1]})
        elif o[0] == "arc":
            msp.add_arc((o[2], o[3]), o[4], o[5], o[6], dxfattribs={"layer": o[1]})
        elif o[0] == "text":
            _, layer, cx, cy, t, size, bold, width, up = o
            size = max(1.4, min(size, width / mm * 0.92 / max(1, len(t)) / 0.68))
            msp.add_text(t, height=size * mm * 0.72, dxfattribs={"layer": layer, "style": "OpenSans-Bold" if bold else "OpenSans"}).set_placement(
                (cx, cy + up * mm), align=TextEntityAlignment.CENTER)
        elif o[0] == "dim":
            _, a, b, c, d, off = o
            flat = abs(b - d) < 1e-9
            base = (a, b + off * mm) if flat else (a + off * mm, b)
            msp.add_linear_dim(base=base, p1=(a, b), p2=(c, d), angle=0 if flat else 90, dimstyle="EZDXF", dxfattribs={"layer": "COTAS"}, override={
                "dimtxt": 1.7 * mm, "dimasz": 1.2 * mm, "dimtsz": 0.9 * mm, "dimexe": 1.2 * mm, "dimexo": 1.5 * mm, "dimgap": 0.6 * mm, "dimdec": 2,
                "dimlfac": 1, "dimscale": 1, "dimtad": 1, "dimzin": 0, "dimdsep": ord("."), "dimrnd": 0, "dimclrt": 7}).render()
    out = io.StringIO()
    doc.write(out)
    return out.getvalue().encode("utf-8")


# ---------------------------------------------------------------- maqueta

def scad(house: House, only: int | None = None) -> str:
    """La maqueta en OpenSCAD: una planta sin techo, para ver adentro, o la casa entera con su losa."""
    f = lambda v: f"{v:.4f}"                                             # noqa: E731
    cube = lambda x, y, z, x2, y2, z2: f"translate([{f(x)},{f(y)},{f(z)}]) cube([{f(x2 - x)},{f(y2 - y)},{f(z2 - z)}]);"      # noqa: E731
    out, step = [f"scale({1000 / house.model_scale}) {{"], house.height + SLAB
    for i, fl in enumerate(house.floors):
        if only not in (None, i):
            continue
        z = SLAB if only is not None else i * step + SLAB
        out += ["union() {", "difference() {", "union() {", *(cube(*r[:2], z - SLAB, *r[2:], z) for r in _ground(fl)), "}"]
        if i:                                # el hueco de la escalera
            out += [cube(r.x + 0.1, r.y + 0.1, z - SLAB - 1, r.x2 - 0.1, r.y2 - 0.1, z + 1) for r in fl.rooms if r.kind == "escalera"]
        out += ["}", *(cube(*p[:2], z - 0.01, *p[2:], z + house.height) for p in fl.pieces())]
        for o in fl.openings:                # lo que queda de muro debajo y encima de cada abertura
            r = strip(o.wall, o.start - 0.01, o.end + 0.01)
            if o.sill > 0.02:
                out.append(cube(*r[:2], z - 0.01, *r[2:], z + o.sill))
            if o.top < house.height - 0.02:
                out.append(cube(*r[:2], z + o.top, *r[2:], z + house.height))
        if i < len(house.floors) - 1:
            grow = lambda s: (s[0] - 0.005, s[1] - 0.005, s[2] + 0.005, s[3] + 0.005)      # noqa: E731 — que se toquen de verdad
            for r in fl.rooms:
                if r.kind == "escalera":
                    for st in stair_steps(house, r, fl)[0]:
                        g = grow(st)
                        out.append(cube(g[0], g[1], z - 0.01, g[2], g[3], z + st[4]))
        out.append("}")
    if only is None:
        top = len(house.floors) * step
        for i, fl in enumerate(house.floors):       # losa: arriba de todo y donde la planta de abajo sobresale
            z = (i + 1) * step if i < len(house.floors) - 1 else top
            covered = house.floors[i + 1] if i < len(house.floors) - 1 else None
            out += ["difference() {", "union() {", *(cube(*r[:2], z - 0.01, *r[2:], z + SLAB) for r in _ground(fl)), "}"]
            if covered:
                out += [cube(r.x + 0.1, r.y + 0.1, z - 1, r.x2 - 0.1, r.y2 - 0.1, z + 1) for r in covered.rooms if r.kind == "escalera"]
            out.append("}")
    return "\n".join([*out, "}"])


def _ground(fl: Floor) -> list[tuple]:
    return [strip(w, w.a - w.trim[0], w.b + w.trim[1]) for w in fl.walls] + [(r.x, r.y, r.x2, r.y2) for r in fl.rooms]


# ---------------------------------------------------------------- todo junto

def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", norm(name)).strip("-")[:40] or "planta"


def files(house: House) -> tuple[dict[str, bytes], list[str]]:
    """{archivo: contenido} y qué salió mal. Los SVG y DXF se arman acá; el PDF y los STL, en el entorno aislado."""
    from . import sandbox
    names: list[str] = []
    for fl in house.floors:
        s = slug(fl.name)
        names.append(s if s not in names else f"{s}-{len(names) + 1}")
    plans = [strokes(house, i) for i in range(len(house.floors))]
    scale, size = paper([bounds(p) for p in plans], house.scale)
    todo = [(n, fl.name, p, scale, size, [(r.name, f"{w * h:.1f}") for r in fl.rooms for w, h in [clear(fl, r)]]) for n, fl, p in zip(names, house.floors, plans)]
    if house.plot:
        p = site(house)
        s2 = next((s for s in (50, 100, 200, 500) if fits([bounds(p)], s, size)), 500)      # en la misma hoja que las plantas
        todo.insert(0, ("implantacion", T("Implantación"), p, s2, size, []))
    out: dict[str, bytes] = {}
    pages = []
    for j, (n, title, ops, sc, pz, table) in enumerate(todo):
        svg = sheet(house, ops, title, (j + 1, len(todo)), sc, pz, table)
        out[f"{n}.svg"], out[f"{n}.dxf"] = svg.encode(), dxf(ops, sc)
        pages.append((svg, pz))
    css = "".join(f"@page {k}{{size:{w}mm {h}mm;margin:0}}.{k}{{page:{k};width:{w}mm;height:{h - 0.2}mm}}" for k, (w, h) in A.items())
    html = (f'<!doctype html><meta charset="utf-8"><title>{escape(house.name)}</title><style>*{{margin:0;padding:0}}{css}div{{overflow:hidden;break-after:page}}'
            f"div:last-child{{break-after:auto}}svg{{display:block}}</style>" + "".join(f'<div class="{pz}">{svg}</div>' for svg, pz in pages))
    models = {f"maqueta-{n}": scad(house, i) for i, n in enumerate(names)} if len(names) > 1 else {"maqueta-sin-techo": scad(house, 0)}
    models["maqueta-completa"] = scad(house)
    if not house.model:
        models = {}
    jobs = " & ".join(["chromium --headless=new --no-sandbox --disable-gpu --disable-dev-shm-usage --no-first-run --user-data-dir={dir}/nav "
                       "--no-pdf-header-footer --print-to-pdf={dir}/out/planos.pdf file://{dir}/in.html >/dev/null 2>&1",
                       *(f"openscad --export-format binstl -o out/{m}.stl {m}.scad 2>{m}.log" for m in models)])
    r = sandbox.run_tool(["sh", "-c", "cd {dir} && mkdir -p out && " + jobs + " & wait; cat *.log >&2; tar cf out.tar out"], timeout=TIMEOUT, take="out.tar",
                         files={"in.html": html.encode(), **{f"{m}.scad": code.encode() for m, code in models.items()}})
    if r.data:
        with tarfile.open(fileobj=io.BytesIO(r.data)) as tar:
            for want in ("planos.pdf", *(f"{m}.stl" for m in models)):
                try:
                    got = tar.extractfile(f"out/{want}")
                except KeyError:
                    continue
                data = got.read(60_000_000) if got else b""
                if data:
                    out[want] = data
    missing = [w for w in ("planos.pdf", *(f"{m}.stl" for m in models)) if w not in out]
    log = [ln for ln in (r.stderr or "").splitlines() if ln.startswith("ERROR")][:2]
    return out, [T("no se pudo armar {0}", ", ".join(missing)) + (f": {T('tardó demasiado') if r.timed_out else ' '.join(log)}" if r.timed_out or log else "")] if missing else []
