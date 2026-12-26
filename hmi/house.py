"""Planos de casas: de una lista de ambientes (`planos/casa.json`) a muros, puertas, ventanas y escaleras, controlados.

El agente describe la casa y nada más: dónde va cada ambiente, qué se comunica con qué y qué ventanas hay. Los muros salen
de los bordes de los ambientes, y acá se controla lo que un modelo no ve de cabeza (ambientes encimados o separados, puertas
que no entran o chocan, dormitorios sin ventana, plantas que no coinciden). Dibujarla es de house_draw.py.

Medidas en metros. Cada planta se describe por franjas de sur a norte, con los ambientes de oeste a este y sus medidas
LIBRES (de pared a pared); las posiciones las calcula esto, así no hay forma de encimar nada. Para una casa que no se deja
partir en franjas están las coordenadas: x hacia el este, y hacia el norte, y los rectángulos al EJE de los muros."""

from __future__ import annotations

import json
import math
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from .i18n import T

FILE = "planos/casa.json"
MAX_FILE, MAX_FLOORS, MAX_ROOMS, MAX_OPENINGS, MAX_SIDE = 200_000, 5, 40, 80, 100
SLAB, TREAD, RISER = 0.20, 0.27, 0.18
SIDES = {"norte": (False, 1), "sur": (False, 0), "este": (True, 1), "oeste": (True, 0)}      # (muro vertical, ¿lado mayor?)
OUTSIDE = {"afuera", "exterior", "calle", "patio", "jardin", "outside"}
NEEDS_LIGHT = re.compile(r"dormitorio|habitacion|living|estar|comedor|cocina|estudio|suite|bedroom|kitchen|dining")
PASSAGE = re.compile(r"pasillo|hall|distribuidor|recibidor|palier|circulacion|corridor")
SLEEP = re.compile(r"dormitorio|habitacion|suite|bedroom")
WET = re.compile(r"bano|toilette|lavadero|bath|laundry")


class Problem(Exception):
    """El archivo no se puede leer como una casa."""


def norm(s) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", str(s or "").strip().lower()) if not unicodedata.combining(c))


@dataclass(eq=False)
class Room:
    name: str
    x: float
    y: float
    w: float
    h: float
    kind: str = "interior"                   # interior · exterior (galería, patio, cochera abierta) · escalera
    up: str = ""                             # escalera: hacia dónde sube

    @property
    def key(self) -> str:
        return norm(self.name)

    @property
    def x2(self) -> float:
        return round(self.x + self.w, 2)

    @property
    def y2(self) -> float:
        return round(self.y + self.h, 2)


@dataclass(eq=False)
class Wall:
    upright: bool                            # vertical (x fijo) o no (y fijo)
    at: float
    a: float
    b: float
    low: Room | None                         # el ambiente del oeste o del sur
    high: Room | None
    t: float
    trim: tuple = (0.0, 0.0)                 # cuánto se comen los muros que cruzan en cada punta


@dataclass(eq=False)
class Opening:
    kind: str                                # puerta · corrediza · abierto · ventana
    wall: Wall
    start: float
    width: float
    into: Room | None = None
    hinge_low: bool = True                   # bisagra del lado del comienzo del muro
    sill: float = 0.0
    top: float = 2.05

    @property
    def end(self) -> float:
        return self.start + self.width


@dataclass(eq=False)
class Floor:
    name: str
    rooms: list[Room]
    rows: bool = False                       # descrita por franjas: las medidas se hablan libres, no al eje
    walls: list[Wall] = field(default_factory=list)
    openings: list[Opening] = field(default_factory=list)

    def pieces(self) -> list[tuple]:
        """Los muros en rectángulos (x, y, x2, y2), ya sin el lugar de las aberturas."""
        out = []
        for w in self.walls:
            cuts = sorted((o.start, o.end) for o in self.openings if o.wall is w)
            at = w.a - w.trim[0]
            for s, e in [*cuts, (w.b + w.trim[1],) * 2]:
                if s - at > 0.001:
                    out.append(strip(w, at, s))
                at = max(at, e)
        return out

    def box(self) -> tuple:
        inside = [r for r in self.rooms if r.kind != "exterior"] or self.rooms
        return min(r.x for r in inside), min(r.y for r in inside), max(r.x2 for r in inside), max(r.y2 for r in inside)


@dataclass(eq=False)
class House:
    name: str
    floors: list[Floor]
    outer: float
    inner: float
    height: float
    scale: int = 0
    model_scale: int = 100
    north: float = 0
    plot: tuple | None = None                # (ancho, largo, x, y de la casa adentro del terreno)
    notes: list[str] = field(default_factory=list)      # lo que supuso el agente
    model: bool = True                       # también la maqueta en STL


def strip(w: Wall, a: float, b: float) -> tuple:
    lo, hi = w.at - w.t / 2, w.at + w.t / 2
    return (lo, a, hi, b) if w.upright else (a, lo, b, hi)


# ---------------------------------------------------------------- leer

def _num(d: dict, key: str, what: str, default: float | None = None, lo: float = 0.0, hi: float = MAX_SIDE) -> float:
    v = d.get(key, default)
    try:
        n = float(v.replace(",", ".") if isinstance(v, str) else v)
    except (TypeError, ValueError):
        raise Problem(T("{0}: falta «{1}» o no es un número", what, key)) from None
    if isinstance(v, bool) or not math.isfinite(n) or not lo <= n <= hi:
        raise Problem(T("{0}: «{1}» tiene que estar entre {2} y {3}", what, key, f"{lo:g}", f"{hi:g}"))
    return round(n, 2)


def _list(d: dict, key: str, what: str, top: int) -> list:
    v = d.get(key) or []
    if not isinstance(v, list) or len(v) > top:
        raise Problem(T("{0}: «{1}» tiene que ser una lista de hasta {2}", what, key, top))
    return v


def _obj(v, what: str) -> dict:
    if not isinstance(v, dict):
        raise Problem(T("{0}: se esperaba un objeto con sus datos", what))
    return v


def load(base: Path) -> tuple[House, list[str], list[str]]:
    """(la casa, lo que hay que corregir, lo que conviene mirar). Problem si no se puede leer."""
    f = base / FILE
    if f.is_symlink() or f.parent.is_symlink() or not f.is_file():
        raise Problem(T("no existe"))
    if f.stat().st_size > MAX_FILE:
        raise Problem(T("es demasiado grande"))
    try:
        data = json.loads(f.read_text(errors="replace"))
    except (ValueError, RecursionError) as e:
        raise Problem(T("no es un JSON válido: {0}", str(e)[:200])) from None
    return read(data)


def read(data) -> tuple[House, list[str], list[str]]:
    data = _obj(data, FILE)
    walls, plot = _obj(data.get("muros") or {}, "muros"), data.get("terreno")
    house = House(name=str(data.get("nombre") or "Casa")[:60], floors=[], outer=_num(walls, "exterior", "muros", 0.2, 0.08, 0.6),
                  inner=_num(walls, "interior", "muros", 0.1, 0.05, 0.6), height=_num(walls, "alto", "muros", 2.6, 2, 6),
                  scale=int(_num(data, "escala", FILE, 0, 0, 500)), model_scale=int(_num(data, "escala_maqueta", FILE, 100, 20, 500)),
                  north=_num(data, "norte", FILE, 0, -360, 360), notes=[str(n)[:200] for n in _list(data, "supuestos", FILE, 20)],
                  model=data.get("maqueta") is not False)
    if plot:
        plot = _obj(plot, "terreno")
        house.plot = tuple(_num(plot, k, "terreno", d, lo, 500) for k, d, lo in (("ancho", None, 1), ("largo", None, 1), ("casa_x", 0, 0), ("casa_y", 0, 0)))
    bad: list[str] = []
    warn: list[str] = []
    todo = []
    for i, fd in enumerate(_list(data, "plantas", FILE, MAX_FLOORS)):
        fd = _obj(fd, f"plantas[{i}]")
        fl = Floor(str(fd.get("nombre") or T("Planta {0}", i + 1))[:40], [])
        if fd.get("franjas"):
            fl.rows = True
            fl.rooms = _rows(fl.name, _list(fd, "franjas", fl.name, 20), house.outer, house.inner, house.floors[-1] if house.floors else None)
            if len(fl.rooms) > MAX_ROOMS:
                raise Problem(T("{0}: «{1}» tiene que ser una lista de hasta {2}", fl.name, "ambientes", MAX_ROOMS))
        for j, rd in enumerate([] if fl.rows else _list(fd, "ambientes", fl.name, MAX_ROOMS)):
            rd = _obj(rd, f"{fl.name}, ambientes[{j}]")
            name, kind = _who(rd, fl.name)
            what = f"{fl.name}, {name}"
            fl.rooms.append(Room(name, _num(rd, "x", what, None, -MAX_SIDE), _num(rd, "y", what, None, -MAX_SIDE),
                                 _num(rd, "ancho", what, None, 0.5), _num(rd, "largo", what, None, 0.5), kind, norm(rd.get("sube"))))
        if not any(r.kind != "exterior" for r in fl.rooms):
            raise Problem(T("{0}: no tiene ambientes", fl.name))
        house.floors.append(fl)
        todo.append((fl, _list(fd, "puertas", fl.name, MAX_OPENINGS), _list(fd, "ventanas", fl.name, MAX_OPENINGS)))
    if not house.floors:
        raise Problem(T("no tiene plantas"))
    if len(house.floors) > 1 and house.height > 4:       # casi siempre es el alto de toda la casa: agranda la escalera y no entra nada
        bad.append(T("muros: `alto` es el de UNA planta, de piso a techo, no el de la casa entera. Dice {0} m: poné 2.6 o 2.7", f"{house.height:.2f}"))
    for below, fl in zip(house.floors, house.floors[1:]):
        _stack(below, fl)
    for fl, doors, windows in todo:
        clash = _clashes(fl)
        bad += clash
        if clash:                            # con ambientes encimados los muros no quieren decir nada
            continue
        fl.walls = walls_of(fl, house.outer, house.inner)
        _place(fl, doors, windows, bad)
    if not bad:
        _check(house, bad, warn)
    return house, bad, warn


def _who(rd: dict, where: str) -> tuple[str, str]:
    name = str(rd.get("nombre") or "").strip()[:40]
    if not name:
        raise Problem(T("{0}: hay un ambiente sin nombre", where))
    kind = norm(rd.get("tipo") or "interior")
    if kind == "interior" and norm(name).startswith("escalera"):
        kind = "escalera"
    if kind not in ("interior", "exterior", "escalera"):
        raise Problem(T("{0}: «tipo» puede ser interior, exterior o escalera", f"{where}, {name}"))
    return name, kind


# ---------------------------------------------------------------- por franjas

def _rows(where: str, rows: list, outer: float, inner: float, below: Floor | None = None) -> list[Room]:
    """De franjas (sur a norte) con ambientes (oeste a este) y medidas libres, a rectángulos al eje de los muros. Un lugar de
    la franja puede ser una `columna`: varios ambientes uno arriba del otro. Al que no dice `ancho` le toca lo que falta
    para llegar a la franja más larga, o a la planta de abajo."""
    half = lambda p, q: (inner if p and q and "exterior" not in (p, q) else outer) / 2      # noqa: E731
    plan = []
    if below:
        below.walls = walls_of(below, outer, inner)
    stair = next((clear(below, r) for r in below.rooms if r.kind == "escalera"), None) if below and below.rows else None
    for i, row in enumerate(rows):
        what = f"{where}, franjas[{i}]"
        row = _obj(row, what)
        cells = []
        for j, cd in enumerate(_list(row, "ambientes", what, 20)):
            cd = _obj(cd, f"{what}, ambientes[{j}]")
            stack = _list(cd, "columna", what, 10)
            inside = []
            for rd in stack or [cd]:
                rd = _obj(rd, what)
                name, kind = _who(rd, where)
                inside.append((name, kind, norm(rd.get("sube")), _num(rd, "largo", f"{where}, {name}", None, 0.5) if stack and rd.get("largo") is not None else None))
            label = f"{where}, {' / '.join(x[0] for x in inside)}"
            cells.append({"in": inside, "kind": "exterior" if all(x[1] == "exterior" for x in inside) else "interior", "label": label,
                          "w": _num(cd, "ancho", label, None, 0.5) if cd.get("ancho") is not None else None})
        if not cells:
            raise Problem(T("{0}: no tiene ambientes", what))
        long = _num(row, "largo", what, None, 0.5)
        for c in cells:                      # la escalera mide lo mismo en todas las plantas
            if stair and any(x[1] == "escalera" for x in c["in"]):
                c["w"] = stair[0]
                if len(c["in"]) == 1:
                    long = stair[1]
                else:
                    c["in"] = [(*x[:3], stair[1]) if x[1] == "escalera" and x is not c["in"][-1] else x for x in c["in"]]
        for c, before, after in zip(cells, [None, *cells], [*cells[1:], None]):
            c["wall"] = half(c["kind"], before and before["kind"]) + half(c["kind"], after and after["kind"])
        plan.append({"what": what, "cells": cells, "h": long, "x": _num(row, "x", what, 0, -MAX_SIDE),
                     "open": all(c["kind"] == "exterior" for c in cells)})
    fixed = [p["x"] + sum(c["w"] + c["wall"] for c in p["cells"]) for p in plan if all(c["w"] is not None for c in p["cells"])]
    least = [p["x"] + sum((c["w"] or 1) + c["wall"] for c in p["cells"]) for p in plan]
    if below:
        fixed.append(below.box()[2] - below.box()[0])
    end = max(fixed or least)
    out, y = [], 0.0
    for i, p in enumerate(plan):
        blank = [c for c in p["cells"] if c["w"] is None]
        left = end - p["x"] - sum((c["w"] or 0) + c["wall"] for c in p["cells"])
        if blank:
            if left / len(blank) < 0.6:
                raise Problem(T("{0}: no queda ancho para «{1}»: la franja más larga mide {2} m. Ponele su ancho o achicá a los vecinos", p["what"], blank[0]["label"].split(", ")[-1], f"{end:.2f}"))
            for c in blank:
                c["w"] = left / len(blank)
        elif 0 < left <= 0.6 and not p["open"]:      # un escalón de unos centímetros en la fachada no lo quiere nadie
            p["cells"][-1]["w"] += left
        near = lambda k: 0 <= k < len(plan) and not plan[k]["open"] and not p["open"]      # noqa: E731
        south, north = [(inner if near(k) else outer) / 2 for k in (i - 1, i + 1)]
        if p["open"]:                        # una galería mide desde la cara del muro
            south = north = 0 if len(plan) == 1 else outer / 4
        depth = p["h"] + south + north
        x = p["x"]
        for c in p["cells"]:
            wide, at, last = c["w"] + c["wall"], y, len(c["in"]) - 1
            for k, (name, kind, up, h) in enumerate(c["in"]):
                rest = y + depth - at
                if k == last:
                    tall = rest
                elif h is None:
                    raise Problem(T("{0}: falta «{1}» o no es un número", f"{where}, {name}", "largo"))
                else:
                    tall = h + (south if not k else inner / 2) + inner / 2
                if tall > rest + 0.001 or tall < 0.5:
                    raise Problem(T("{0}: la columna no entra en los {1} m de largo de su franja", c["label"], f"{p['h']:.2f}"))
                x0, y0 = round(x, 2), round(at, 2)
                out.append(Room(name, x0, y0, round(round(x + wide, 2) - x0, 2), round(round(at + tall, 2) - y0, 2), kind, up))
                at += tall
            x += wide
        y += depth
    return out


def _stack(below: Floor, fl: Floor) -> None:
    """Apoya una planta sobre la de abajo: la corre entera para que la escalera caiga en el mismo lugar."""
    p, q = (next((r for r in f.rooms if r.kind == "escalera"), None) for f in (below, fl))
    if fl.rows and p and q:
        dx, dy = p.x - q.x, p.y - q.y
        for r in fl.rooms:
            r.x, r.y = round(r.x + dx, 2), round(r.y + dy, 2)


# ---------------------------------------------------------------- muros

def _clashes(fl: Floor) -> list[str]:
    out, seen = [], set()
    for r in fl.rooms:
        if r.key in seen or r.key in ("afuera", "exterior", "calle", "outside"):
            out.append(T("{0}: hay dos ambientes «{1}», o ese nombre no se puede usar", fl.name, r.name))
        seen.add(r.key)
    for i, p in enumerate(fl.rooms):
        for q in fl.rooms[i + 1:]:
            ox, oy = round(min(p.x2, q.x2) - max(p.x, q.x), 2), round(min(p.y2, q.y2) - max(p.y, q.y), 2)
            if ox > 0 and oy > 0:
                out.append(T("{0}: «{1}» y «{2}» se enciman {3} × {4} m", fl.name, p.name, q.name, f"{ox:.2f}", f"{oy:.2f}"))
            elif (ox > 0.3 and -0.5 < oy < 0) or (oy > 0.3 and -0.5 < ox < 0):
                out.append(T("{0}: entre «{1}» y «{2}» queda un hueco de {3} m. Las medidas van al eje del muro: los vecinos se tocan",
                             fl.name, p.name, q.name, f"{-min(ox, oy):.2f}"))
    return out


def walls_of(fl: Floor, outer: float, inner: float) -> list[Wall]:
    """Donde cambia el ambiente hay un muro: exterior si de un lado no hay nada (o hay una galería), interior si no."""
    xs = sorted({v for r in fl.rooms for v in (r.x, r.x2)})
    ys = sorted({v for r in fl.rooms for v in (r.y, r.y2)})

    def at(i: int, j: int) -> Room | None:
        if not (0 <= i < len(xs) - 1 and 0 <= j < len(ys) - 1):
            return None
        x, y = (xs[i] + xs[i + 1]) / 2, (ys[j] + ys[j + 1]) / 2
        return next((r for r in fl.rooms if r.x < x < r.x2 and r.y < y < r.y2), None)

    out: list[Wall] = []
    for upright, lines, steps in ((True, xs, ys), (False, ys, xs)):
        for i, pos in enumerate(lines):
            last = None
            for j in range(len(steps) - 1):
                low, high = (at(i - 1, j), at(i, j)) if upright else (at(j, i - 1), at(j, i))
                closed = [r for r in (low, high) if r and r.kind != "exterior"]
                if low is high or not closed:
                    last = None
                elif last and last.low is low and last.high is high:
                    last.b = steps[j + 1]
                else:
                    last = Wall(upright, pos, steps[j], steps[j + 1], low, high, inner if len(closed) == 2 else outer)
                    out.append(last)
    for w in out:
        w.trim = tuple(max((o.t / 2 for o in out if o.upright != w.upright and abs(o.at - p) < 0.005 and o.a - 0.005 <= w.at <= o.b + 0.005), default=0.0)
                       for p in (w.a, w.b))
    return out


# ---------------------------------------------------------------- puertas y ventanas

def _open_air(r: Room | None) -> bool:
    return r is None or r.kind == "exterior"


def _find(fl: Floor, a: Room, b, side: str, light: bool = False) -> Wall | None:
    """El muro entre un ambiente y otro (o afuera). El más largo, si hay varios."""
    found = []
    for w in fl.walls:
        if a not in (w.low, w.high):
            continue
        other = w.high if w.low is a else w.low
        if (_open_air(other) if light else other is b) and (not side or SIDES[side] == (w.upright, 1 if w.low is a else 0)):
            found.append(w)
    return max(found, key=lambda w: w.b - w.a, default=None)


def _place(fl: Floor, doors: list, windows: list, bad: list[str]) -> None:
    by = {r.key: r for r in fl.rooms}
    jobs = []
    for i, d in enumerate([*doors, *windows]):
        window = i >= len(doors)
        what = f"{fl.name}, {'ventanas' if window else 'puertas'}[{i - len(doors) if window else i}]"
        d = _obj(d, what)
        side, kind = norm(d.get("lado")), "ventana" if window else norm(d.get("tipo") or "puerta")
        if side and side not in SIDES:
            bad.append(T("{0}: «lado» puede ser norte, sur, este u oeste", what))
            continue
        if kind not in ("puerta", "corrediza", "abierto", "ventana"):
            bad.append(T("{0}: «tipo» puede ser puerta, corrediza o abierto", what))
            continue
        ends = [d.get("en"), "afuera"] if window else d.get("entre")
        if not isinstance(ends, list) or len(ends) != 2:
            bad.append(T("{0}: «entre» lleva los dos ambientes que une, por ejemplo [\"Cocina\", \"Living\"] o [\"Living\", \"afuera\"]", what))
            continue
        keys = [norm(e) for e in ends]
        unknown = [str(e)[:40] for e, k in zip(ends, keys) if k not in by and k not in OUTSIDE]
        if unknown or all(k in OUTSIDE for k in keys):
            bad.append(T("{0}: no hay ningún ambiente «{1}» en esta planta", what, ", ".join(unknown) or ends[0]))
            continue
        a, b = by.get(keys[0]), by.get(keys[1])
        if a is None or (a.kind == "exterior" and b is not None):
            a, b = b, a
        what += f" ({' – '.join(str(e)[:40] for e in (ends[:1] if window else ends))})"
        wall = _find(fl, a, b, side, light=window)
        if wall is None and window:          # se equivocó de lado: va en el que sí da afuera
            wall = _find(fl, a, b, "", light=True)
        if wall is None:
            bad.append(T("{0}: no hay un muro ahí. {1}", what, _borders(fl, a)))
            continue
        room = wall.b - wall.a - wall.trim[0] - wall.trim[1]
        small = any(r and WET.search(r.key) for r in (a, b))
        usual = {"ventana": 0.6 if small else 1.5, "corrediza": 1.6, "abierto": room}.get(kind, 0.9 if b is None else 0.7 if small else 0.8)
        width = _num(d, "ancho", what, round(min(usual, room), 2) if kind == "ventana" else usual, 0, 20)
        if kind != "abierto" and width < (0.3 if window else 0.6):
            bad.append(T("{0}: {1} m de ancho es muy poco", what, f"{width:.2f}"))
            continue
        if width > room + 0.011:
            bad.append(T("{0}: mide {1} m y ese muro tiene {2} m libres", what, f"{width:.2f}", f"{room:.2f}")
                       + ". " + T("Esos dos ambientes se tocan solo en ese tramo: cambiá los anchos para que coincidan más, o sacá esta puerta y poné otra. {0}", _borders(fl, a)))
            continue
        o = Opening(kind, wall, 0, min(width, room))
        if window:
            o.sill = _num(d, "alfeizar", what, 1.4 if small else 0.9, 0, 3)
            o.top = max(o.sill + 0.3, 2.05)
        elif kind == "abierto":
            o.top = 99
        want = by.get(norm(d.get("abre_hacia")))
        jobs.append((d.get("desde") is None, kind == "ventana", o, d, what, a, b, want))
    for free, _, o, d, what, a, b, want in sorted(jobs, key=lambda j: (not (j[2].kind == "abierto"), j[0], j[1])):
        why = _fit(fl, o, d, what, free, a, b, want)
        if why:
            bad.append(why)
        else:
            fl.openings.append(o)


def _borders(fl: Floor, a: Room) -> str:
    near: dict[str, list[str]] = {}
    for w in fl.walls:
        if a in (w.low, w.high):
            side = next(s for s, v in SIDES.items() if v == (w.upright, 1 if w.low is a else 0))
            other = w.high if w.low is a else w.low
            near.setdefault(side, []).append(other.name if other else T("afuera"))
    return T("«{0}» da a: {1}", a.name, "; ".join(f"{s}, {' y '.join(dict.fromkeys(n))}" for s, n in near.items()))


def sweep(o: Opening) -> tuple:
    """El cuadrado que barre la hoja al abrirse."""
    w, up = o.wall, o.into is o.wall.high
    near, far = (w.at + w.t / 2, w.at + w.t / 2 + o.width) if up else (w.at - w.t / 2 - o.width, w.at - w.t / 2)
    return (near, o.start, far, o.end) if w.upright else (o.start, near, o.end, far)


def _overlap(p: tuple, q: tuple) -> bool:
    return min(p[2], q[2]) - max(p[0], q[0]) > 0.02 and min(p[3], q[3]) - max(p[1], q[1]) > 0.02


def _fit(fl: Floor, o: Opening, d: dict, what: str, free: bool, a: Room, b: Room | None, want: Room | None) -> str:
    """Le busca lugar en su muro. Lo que el agente no dijo (dónde, para qué lado abre) lo elige la HMI. Devuelve el problema."""
    w = o.wall
    lo, hi = w.a + w.trim[0], w.b - w.trim[1] - o.width
    if free:
        gap = min(0.1, max(0.0, (hi - lo) / 2))
        mid = (lo + hi) / 2
        spots = [mid, lo + gap, hi - gap] if o.kind in ("ventana", "corrediza") else [lo + gap, hi - gap, mid]
        spots += [lo + k * 0.25 for k in range(int(max(0, hi - lo) / 0.25) + 1)]
    else:
        at = w.a + _num(d, "desde", what, None, 0)
        if not lo - 0.011 <= at <= hi + 0.011:
            return T("{0}: con «desde» {1} se sale del muro: puede ir de {2} a {3}", what, f"{at - w.a:.2f}", f"{lo - w.a:.2f}", f"{max(lo, hi) - w.a:.2f}")
        spots = [min(max(at, lo), max(lo, hi))]
    taken = [x for x in fl.openings if x.wall is w]
    spots = [s for s in spots if not any(s < x.end + 0.05 and x.start < s + o.width + 0.05 for x in taken)]
    if not spots:
        return T("{0}: se encima con otra abertura del mismo muro", what)
    if o.kind != "puerta":
        o.start = spots[0]
        return ""
    if want is not None and want not in (a, b):
        return T("{0}: «abre_hacia» tiene que ser uno de los dos ambientes", what)
    rooms = [want] if want else [r for r in ((a,) if b is None else (b, a) if PASSAGE.search(a.key) or not PASSAGE.search(b.key) else (a, b)) if not (_open_air(r) or r.kind == "escalera")]
    rooms = rooms or [r for r in (a, b) if r is not None]
    others = [sweep(x) for x in fl.openings if x.kind == "puerta"]
    for into in rooms:
        for s in spots:
            for low in ((True, False) if s - lo <= hi - s else (False, True)):
                o.start, o.into, o.hinge_low = s, into, low
                sq = sweep(o)
                inside = sq[0] >= into.x - 0.01 and sq[1] >= into.y - 0.01 and sq[2] <= into.x2 + 0.01 and sq[3] <= into.y2 + 0.01
                if (inside or into.kind == "exterior") and not any(_overlap(sq, q) for q in others):
                    return ""
    return T("{0}: la hoja no puede abrir sin chocar. Movela con «desde», achicala o hacela corrediza", what)


# ---------------------------------------------------------------- controles

def clear(fl: Floor, r: Room) -> tuple[float, float]:
    """Medida libre de un ambiente: sin la mitad de cada muro que lo rodea."""
    cut = {}
    for w in fl.walls:
        if r in (w.low, w.high) and not any(o.wall is w and o.kind == "abierto" and o.width >= w.b - w.a - w.trim[0] - w.trim[1] - 0.02 for o in fl.openings):
            side = (w.upright, w.low is r)
            cut[side] = max(cut.get(side, 0), w.t / 2)
    return (r.w - cut.get((True, True), 0) - cut.get((True, False), 0), r.h - cut.get((False, True), 0) - cut.get((False, False), 0))


def _joined(fl: Floor, kinds: tuple) -> dict:
    """Ambiente → el grupo con el que se comunica por esos tipos de abertura."""
    group = {r: {r} for r in fl.rooms}
    for o in fl.openings:
        if o.kind in kinds and o.wall.low and o.wall.high:
            both = group[o.wall.low] | group[o.wall.high]
            for r in both:
                group[r] = both
    return group


def stair_steps(house: House, r: Room, fl: Floor) -> tuple[list[tuple], str]:
    """Los escalones de una escalera: ([(x, y, x2, y2, altura)], problema). Recta si entra; si no, en U. Si no dijo hacia
    dónde sube, a lo largo del lado más largo o, si así no entra, del otro."""
    w, h = clear(fl, r)
    longer = r.up in ("este", "oeste") if r.up in SIDES else w > h
    steps, why = _climb(house, r, fl, w, h, longer)
    if why and r.up not in SIDES:
        steps, other = _climb(house, r, fl, w, h, not longer)
        why = why if other else ""
    return steps, why


def _climb(house: House, r: Room, fl: Floor, w: float, h: float, along_x: bool) -> tuple[list[tuple], str]:
    n = math.ceil((house.height + SLAB) / RISER)
    rise = (house.height + SLAB) / n
    cx, cy = (r.x + r.x2) / 2, (r.y + r.y2) / 2
    length, wide = (w, h) if along_x else (h, w)
    flip = r.up in ("oeste", "sur")

    def put(a: float, b: float, c: float, d: float, z: float) -> tuple:       # a..b a lo largo, c..d a lo ancho, desde el centro
        if flip:
            a, b, c, d = -b, -a, -d, -c
        return (cx + a, cy + c, cx + b, cy + d, z) if along_x else (cx - d, cy + a, cx - c, cy + b, z)

    run = (n - 1) * TREAD
    if run <= length + 0.01 and wide >= 0.8:
        return [put(-length / 2 + i * TREAD, -length / 2 + (i + 1) * TREAD, -wide / 2, wide / 2, (i + 1) * rise) for i in range(n - 1)], ""
    first = math.ceil(n / 2)
    half = wide / 2
    rest = min(half, 1.2)
    turn = length / 2 - rest                  # donde empieza el descanso
    if wide >= 1.6 and (first - 1) * TREAD + rest <= length + 0.01:
        out = [put(turn - (first - 1 - i) * TREAD, turn - (first - 2 - i) * TREAD, -half, 0, (i + 1) * rise) for i in range(first - 1)]
        out.append(put(turn, length / 2, -half, half, first * rise))
        return out + [put(turn - (i + 1) * TREAD, turn - i * TREAD, 0, half, (first + 1 + i) * rise) for i in range(n - first - 1)], ""
    up = lambda v: math.ceil(v * 20 - 0.01) / 20                              # noqa: E731 — de a 5 cm, para copiar tal cual
    cut_w, cut_l = (0, 0) if fl.rows else ((r.h if along_x else r.w) - wide, (r.w if along_x else r.h) - length)
    need = [(up(1.7 + cut_w), up((first - 1) * TREAD + min(max(wide, 1.7) / 2, 1.2) + cut_l)), (up(0.9 + cut_w), up(run + cut_l))]      # al eje, como en el archivo
    say = [f"ancho {long if along_x else short:.2f}, largo {short if along_x else long:.2f}" for short, long in need]
    return [], T("la escalera no entra: para subir {0} m son {1} escalones. Ahora tiene ancho {2}, largo {3}. Poné como mínimo {4} (en U) o {5} (recta), igual en todas las plantas, y corré a los vecinos",
                 f"{house.height + SLAB:.2f}", n, *(f"{v:.2f}" for v in ((w, h) if fl.rows else (r.w, r.h))), *say)


def _check(house: House, bad: list[str], warn: list[str]) -> None:
    from collections import deque
    floors, apart = house.floors, set()       # plantas a las que la escalera no llega: ya está dicho
    for i, fl in enumerate(floors):
        stairs = [r for r in fl.rooms if r.kind == "escalera"]
        if len(floors) > 1:
            if not stairs:
                bad.append(T("{0}: falta un ambiente de tipo escalera", fl.name))
            elif i and not any(_same(r, q) for r in stairs for q in floors[i - 1].rooms if q.kind == "escalera"):
                q = next((q for q in floors[i - 1].rooms if q.kind == "escalera"), None)
                apart.update(floors[i:])
                if q and fl.rows:
                    bad.append(T("{0}: la escalera tiene que medir lo mismo que abajo: {1} de ancho y {2} de largo", fl.name, *(f"{v:.2f}" for v in clear(floors[i - 1], q))))
                elif q:
                    bad.append(T("{0}: la escalera tiene que estar en el mismo lugar que abajo (x {1}, y {2}, ancho {3}, largo {4})", fl.name, f"{q.x:g}", f"{q.y:g}", f"{q.w:g}", f"{q.h:g}"))
            if i < len(floors) - 1:
                bad += [f"{fl.name}, {r.name}: {why}" for r in stairs if (why := stair_steps(house, r, fl)[1])]
        lit = {r for o in fl.openings if o.kind != "puerta" and o.kind != "abierto" for r in (o.wall.low, o.wall.high)
               if r and (_open_air(o.wall.low) or _open_air(o.wall.high))}
        for o in fl.openings:                # abierto a la galería o al patio también da luz
            if o.kind == "abierto" and (_open_air(o.wall.low) or _open_air(o.wall.high)):
                lit |= {r for r in (o.wall.low, o.wall.high) if r}
        one = _joined(fl, ("abierto",))
        for r in fl.rooms:
            if r.kind == "exterior":
                continue
            w, h = clear(fl, r)
            if NEEDS_LIGHT.search(r.key) and not WET.search(r.key) and not one[r] & lit:
                bad.append(T("{0}: «{1}» no tiene ventana. {2}", fl.name, r.name, _borders(fl, r)))
            elif WET.search(r.key) and not one[r] & lit:
                warn.append(T("{0}: «{1}» no tiene ventana: va a necesitar ventilación", fl.name, r.name))
            if fl.rows and r.kind == "escalera" and max(w, h) > 5.5:
                bad.append(T("{0}: «{1}» ocupa {2} × {3} m. Ponela en una franja de 3.20 de largo, con el hall o el pasillo; no en la del living", fl.name, r.name, f"{w:.2f}", f"{h:.2f}"))
            elif i and PASSAGE.search(r.key) and min(w, h) > 3.6:
                bad.append(T("{0}: «{1}» de {2} × {3} m es demasiado grande para ser un paso: ponelo en una franja más corta", fl.name, r.name, f"{w:.2f}", f"{h:.2f}"))
            least = 0.9 if PASSAGE.search(r.key) else 1.2 if WET.search(r.key) else 2.5 if SLEEP.search(r.key) else 0
            if min(w, h) < least - 0.005:
                warn.append(T("{0}: «{1}» queda de {2} × {3} m libres: es angosto", fl.name, r.name, f"{w:.2f}", f"{h:.2f}"))
    # ¿se llega a todos lados desde la calle?
    links: dict = {}
    for i, fl in enumerate(floors):
        for o in fl.openings:
            if o.kind == "ventana":
                continue
            p, q = o.wall.low or ("out", i), o.wall.high or ("out", i)
            links.setdefault(p, set()).add(q)
            links.setdefault(q, set()).add(p)
        for r in fl.rooms:
            if r.kind == "exterior" and not i:
                links.setdefault(("out", 0), set()).add(r)
            if r.kind == "escalera" and i:
                for q in floors[i - 1].rooms:
                    if q.kind == "escalera" and _same(r, q):
                        links.setdefault(q, set()).add(r)

    def reach(private: bool) -> set:
        """Hasta dónde se llega desde la calle. private: sin atravesar dormitorios ni baños."""
        got, line = {("out", 0)}, deque([("out", 0)])
        while line:
            here = line.popleft()
            if private and isinstance(here, Room) and (SLEEP.search(here.key) or WET.search(here.key)):
                continue
            for nxt in links.get(here, ()):
                if nxt not in got:
                    got.add(nxt)
                    line.append(nxt)
        return got
    seen, easy = reach(False), reach(True)

    def offer(fl: Floor, r: Room) -> str:
        """Con qué ambiente de paso, al que ya se llega, podría tener una puerta."""
        good = []
        for w in fl.walls:
            other = (w.high if w.low is r else w.low) if r in (w.low, w.high) else None
            if other in easy and w.b - w.a - sum(w.trim) >= 0.7 and not SLEEP.search(other.key) and not WET.search(other.key):
                good.append(other.name)
        return (T("«{0}» puede tener puerta a {1}", r.name, " / ".join(dict.fromkeys(good))) if good
                else T("«{0}» no toca ningún ambiente de paso: cambiá su lugar o alargá el pasillo", r.name))
    for fl in floors:
        lost = [r.name for r in fl.rooms if r.kind != "exterior" and r not in seen]
        if lost and fl not in apart and (fl is floors[0] or any(r.kind == "escalera" for r in fl.rooms)):
            bad.append(T("{0}: no se puede entrar a {1} desde la puerta de calle: falta una puerta o un paso abierto", fl.name, ", ".join(lost)) + ". " + "; ".join(offer(fl, r) for r in fl.rooms if r.name in lost and not (WET.search(r.key) and len(lost) > 1)))
        through = [r.name for r in fl.rooms if r.kind != "exterior" and r in seen and r not in easy and not WET.search(r.key) and not re.search(r"vestidor|closet", r.key)]
        if through:
            warn.append(T("{0}: a {1} se llega cruzando un dormitorio o un baño", fl.name, ", ".join(through)) + ". " + "; ".join(offer(fl, r) for r in fl.rooms if r.name in through))
    if floors:
        x, y, x2, y2 = floors[0].box()
        for fl in floors[1:]:
            a = fl.box()
            if a[0] < x - 0.06 or a[1] < y - 0.06 or a[2] > x2 + 0.06 or a[3] > y2 + 0.06:
                over = {"oeste": x - a[0], "sur": y - a[1], "este": a[2] - x2, "norte": a[3] - y2}
                (bad if max(over.values()) > 1.5 else warn).append(T("{0}: sobresale de la planta de abajo ({1}). Poné la escalera en la misma punta y en la misma franja que abajo, o achicá la planta",
                              fl.name, ", ".join(f"{v:.2f} m al {k}" for k, v in over.items() if v > 0.06)) + _shift(house, floors[0], fl, over))
        if house.plot:
            pw, ph, px, py = house.plot
            e = house.outer
            if px + (x2 - x) + e > pw + 0.01 or py + (y2 - y) + e > ph + 0.01:
                bad.append(T("la casa ({0} × {1} m, desde casa_x {2}, casa_y {3}) se sale del terreno de {4} × {5} m",
                             f"{x2 - x + e:.2f}", f"{y2 - y + e:.2f}", f"{px:g}", f"{py:g}", f"{pw:g}", f"{ph:g}"))


def _sides(house: House, fl: Floor) -> dict | None:
    """Cuántos metros libres hay a cada lado de la escalera, hasta el muro de afuera."""
    r = next((r for r in fl.rooms if r.kind == "escalera"), None)
    if not r:
        return None
    x, y, x2, y2 = fl.box()
    walls = (house.outer + house.inner) / 2
    return {k: max(0.0, round(v - walls, 2)) for k, v in {"oeste": r.x - x, "sur": r.y - y, "este": x2 - r.x2, "norte": y2 - r.y2}.items()}


def _shift(house: House, below: Floor, fl: Floor, over: dict) -> str:
    """Las plantas se apoyan por la escalera: dice cuánto va a cada lado para que la de arriba quede sobre la de abajo."""
    a, b = _sides(house, below), _sides(house, fl)
    if not a or not b or not fl.rows:
        return ""
    out = []
    for p, q in (("oeste", "este"), ("sur", "norte")):
        if max(over[p], over[q]) <= 0.06:
            continue
        what = T("en su franja, los ambientes") if p == "oeste" else T("las franjas")
        out.append(T("Abajo hay {0} m al {1} de la escalera y {2} m al {3}; arriba pusiste {4} y {5}. Hacé que arriba {6} de antes de la escalera (al {1}) sumen {0} m y que no pasen de {2} m después",
                     f"{a[p]:.2f}", p, f"{a[q]:.2f}", q, f"{b[p]:.2f}", f"{b[q]:.2f}", what))
    return ". " + ". ".join(out) if out else ""


def _same(p: Room, q: Room) -> bool:
    return max(abs(p.x - q.x), abs(p.y - q.y), abs(p.x2 - q.x2), abs(p.y2 - q.y2)) < 0.06


def summary(house: House) -> list[str]:
    """Una línea por planta con lo que mide de verdad cada ambiente."""
    out = []
    for fl in house.floors:
        rooms = [(r, *clear(fl, r)) for r in fl.rooms]
        total = sum(w * h for r, w, h in rooms if r.kind != "exterior")
        out.append(T("{0} ({1} m² libres): {2}", fl.name, f"{total:.1f}", "; ".join(f"{r.name} {w:.2f} × {h:.2f}" for r, w, h in rooms)))
    return out


def facts(base: Path) -> list[str]:
    """La casa contada con lo que de verdad tiene, para compararla con lo que pidieron. La vista, si hay, está abajo en el plano."""
    house = load(base)[0]
    out = [T("Se entregan las láminas con medidas en PDF, SVG y DXF, una por planta"), T("Maqueta 3D: {0}", T("sí") if house.model else T("no"))]
    for fl in house.floors:
        x, y, x2, y2 = fl.box()
        out.append(T("{0}: mide {1} × {2} m por fuera", fl.name, f"{x2 - x + house.outer:.2f}", f"{y2 - y + house.outer:.2f}"))
        for r in fl.rooms:
            w, h = clear(fl, r)
            air, doors = [], []
            for o in fl.openings:
                if r not in (o.wall.low, o.wall.high):
                    continue
                other = o.wall.high if o.wall.low is r else o.wall.low
                side = next(s for s, v in SIDES.items() if v == (o.wall.upright, 1 if o.wall.low is r else 0))
                where = {"sur": T("la vista o el frente de abajo"), "norte": T("la calle o el lado opuesto a la vista"), "oeste": T("la derecha entrando"), "este": T("la izquierda entrando")}[side]
                if o.kind in ("ventana", "corrediza") and _open_air(other) and r.kind != "exterior":
                    air.append(T("{0} de {1} m hacia {2}", T("ventana") if o.kind == "ventana" else T("puerta vidriada"), f"{o.width:.2f}", where))
                if o.kind != "ventana":
                    doors.append(other.name if other else T("afuera"))
            entry = next((o for o in fl.openings if o.kind == "puerta" and {o.wall.low, o.wall.high} == {r, None}), None) if fl is house.floors[0] else None
            if entry:
                out.append(T("Se entra a la casa por {0}, desde {1}", r.name, T("el frente") if not entry.wall.upright and entry.wall.high is None else T("el lado de la vista") if not entry.wall.upright else T("un costado")))
            place = "" if r.kind == "exterior" else T(", del lado de {0}", T("la derecha entrando") if (r.x + r.x2) / 2 < (x + x2) / 2 else T("la izquierda entrando"))
            out.append(f"{fl.name}, {r.name}: {w:.2f} × {h:.2f} m{place}. " + (T("Da a: {0}. ", "; ".join(air)) if air else "") + (T("Se pasa a: {0}.", ", ".join(dict.fromkeys(doors))) if doors else "")
                       + (T(" La usan todos los de la planta que no tienen baño propio.") if WET.search(r.key) and any(PASSAGE.search(norm(d)) for d in doors) else "")
                       + (T(" Techada por lo que tiene encima en la planta de arriba.") if r.kind == "exterior" and any(q.x < r.x2 - 0.5 and q.x2 > r.x + 0.5 and q.y < r.y2 - 0.5 and q.y2 > r.y + 0.5
                                                                                 for up in house.floors[house.floors.index(fl) + 1:] for q in up.rooms) else ""))
    return out


def review(base: Path) -> tuple[bool, str]:
    """Para la herramienta del agente: revisa planos/casa.json sin dibujar nada."""
    try:
        house, bad, warn = load(base)
    except Problem as e:
        return False, f"{FILE}: {e}"
    lines = [T("Hay que corregir:"), *(f"- {b}" for b in bad)] if bad else [T("La casa cierra. Medidas libres, de pared a pared:"), *(f"- {s}" for s in summary(house))]
    if warn:
        lines += [T("Mejorá esto antes de terminar, salvo que la persona lo haya pedido así:"), *(f"- {w}" for w in warn)]
    return not bad, "\n".join(lines)
