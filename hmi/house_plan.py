"""Acomoda los ambientes de una casa. Un modelo sabe qué ambientes pidieron y de qué medida, pero no ubicarlos: eso lo busca
esto. Prueba muchas distribuciones de la misma forma (un ambiente de paso al medio, el living o un pasillo, y los demás
alrededor), las controla con house.py y se queda con la que cierra y más se parece a lo pedido."""

from __future__ import annotations

import json
import random
import re
import sys
import time
from pathlib import Path

from .house import FILE, MAX_FLOORS, MAX_ROOMS, NEEDS_LIGHT, PASSAGE, WET, Problem, _num, _obj, clear, norm, read
from .i18n import T

SOCIAL = re.compile(r"living|estar|comedor|sala|family|lounge|dining")
ENTRY = re.compile(r"recibidor|acceso|ingreso|entrada|vestibulo|zaguan|foyer|entry")
GARAGE = re.compile(r"garage|garaje|cochera|carport")
# lo que mide habitualmente el ambiente al que no le dieron medidas
USUAL = ((WET, (1.8, 2.4)), (SOCIAL, (5, 4)), (re.compile(r"cocina|kitchen"), (3.2, 3)), (GARAGE, (3.5, 5.5)), (re.compile(r"lavadero|laundry"), (2, 2.2)),
         (ENTRY, (2, 2)), (PASSAGE, (1.2, 1.2)), (re.compile(r"guardado|despensa|vestidor|placard|closet|deposito"), (1.6, 2)), (re.compile(r"principal|matrimonial|master"), (3.8, 3.6)), (re.compile(""), (3.2, 3.4)))
NORTH = {"sur": 0, "este": 90, "norte": 180, "oeste": 270}      # cuánto gira el norte si la vista (abajo en el plano) da a ese punto
SIZES = {"chico": 0.85, "normal": 1, "grande": 1.35, "muy grande": 1.75}
SIDE = {"izquierda": "E", "derecha": "W"}      # entrando desde la calle, que queda enfrente de la vista: se camina hacia abajo del plano
PRIVATE = re.compile(r"vestidor|closet|placard|guardarropa")      # con los baños, lo único que puede ser parte de otro ambiente
TIME, TRIES, KEEP = 9.0, 900, 14


def _worked():
    """Cuánto lleva buscando. Cuenta lo que trabajó y no el reloj: con la computadora ocupada busca lo mismo, solo que tarda más
    (hasta el triple)."""
    cpu, wall = time.thread_time(), time.monotonic()
    return lambda: max(time.thread_time() - cpu, (time.monotonic() - wall) / 3)


def arrange(data) -> tuple[dict, list[str]]:
    """De {"plantas": [{"nombre", "ambientes": [{"nombre", "ancho", "largo", "tipo"?, "suite_de"?}]}]} a la casa entera, y
    lo que conviene contar. Problem si no hay manera."""
    data = _obj(data, "casa")
    given = data.get("plantas")
    if not isinstance(given, list) or not 0 < len(given) <= MAX_FLOORS:
        raise Problem(T("{0}: «{1}» tiene que ser una lista de hasta {2}", "casa", "plantas", MAX_FLOORS))
    floors = [_wanted(fd, i, len(given)) for i, fd in enumerate(given)]
    # la franja de la escalera mide lo mismo en todas las plantas: que entren ahí los ambientes de arriba
    tall = max((min(r["w"], r["h"]) for f in floors[1:] for r in f["rooms"] if not WET.search(r["key"]) and not SOCIAL.search(r["key"])), default=0)
    walls = _obj(data.get("muros") or {}, "muros")
    height = _num(walls, "alto", "muros", 2.6, 2, 6)
    base = {"nombre": str(data.get("nombre") or "Casa")[:80], "muros": {"exterior": _num(walls, "exterior", "muros", 0.2, 0.05, 0.6),
            "interior": _num(walls, "interior", "muros", 0.1, 0.05, 0.6), "alto": height if height <= 4 or len(floors) == 1 else 2.7}}
    for k in ("terreno", "norte", "escala"):
        if data.get(k) is not None:
            base[k] = data[k]
    # adentro la vista está siempre abajo en el plano: lo que gira es la flecha del norte
    if (sea := norm(data.get("vista_hacia"))) in NORTH:
        base["norte"] = NORTH[sea]
    if data.get("maqueta") is False:
        base["maqueta"] = False
    if data.get("ventanales") is True:
        for f in floors:
            for r in f["rooms"]:
                r["glass"] = r["glass"] or not WET.search(r["key"]) and bool(NEEDS_LIGHT.search(r["key"]) or SOCIAL.search(r["key"]))
    wide = [max(sum(r["w"] + 0.2 for g in f["groups"] if g[0]["view"] for r in g), 0) for f in floors]      # lo que ocupan, en fila, los que miran a la vista
    for f, up in zip(floors, [max(wide[i + 1:], default=0) for i in range(len(floors))]):
        f["above"] = up
    for i, f in enumerate(floors):                # y lo que tienen de fondo, con su pasillo
        f["deep"] = max((r["h"] + 1.5 for g in floors[i + 1:] for r in g["rooms"] if r["view"]), default=0)
    rnd, now = random.Random(7), _worked()
    best: list[tuple[float, list]] = [(0.0, [])]
    why = ""
    for i, want in enumerate(floors):
        share = TIME - (len(floors) - 1 - i) * TIME / (len(floors) + 0.5)
        found, seen = [], set()
        for n in range(TRIES * (1 if i == 0 else 12)):
            if (spent := now()) > share and (found or spent > share + TIME):      # sin nada todavía: un rato más antes de darse por vencido
                break
            cost, done = best[n % len(best)]
            plan = _guess(want, base, done, rnd, min(tall, 4.5))
            if plan is None or (key := json.dumps([n % len(best) if i else 0, plan], sort_keys=True)) in seen:
                continue
            seen.add(key)
            score, wrong = _score({**base, "plantas": [*done, plan]}, want, i)
            if score is None:
                why = wrong or why
            else:
                found.append((cost + score, [*done, plan]))
        if not found:
            raise Problem(T("{0}: no encontré cómo acomodar esos ambientes ({1}). Probá con medidas más parecidas entre sí o con menos ambientes", want["name"], why[:300] or "?"))
        found.sort(key=lambda f: f[0])
        best = found[:1] if i == len(floors) - 1 else _varied(found)
    house = {**base, "plantas": best[0][1]}
    notes = _notes(house, floors)
    house["supuestos"] = ([str(x)[:200] for x in (data.get("supuestos") if isinstance(data.get("supuestos"), list) else [])][:20] + notes)[:20]
    return house, notes


def write(base: Path, data) -> list[str]:
    """La deja en planos/casa.json. Solo en la carpeta de la tarea: ni por un enlace a otro lado."""
    house, notes = arrange(data)
    f = base / FILE
    if f.is_symlink() or f.parent.is_symlink():
        raise Problem(T("ese archivo es un enlace: {0}", FILE))
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(_pretty(house))
    return notes


# ---------------------------------------------------------------- qué pidieron

def _wanted(fd, i: int, many: int) -> dict:
    fd = _obj(fd, f"plantas[{i}]")
    name = str(fd.get("nombre") or (T("Planta {0}", i + 1)))[:40]
    rooms = fd.get("ambientes")
    if not isinstance(rooms, list) or not 0 < len(rooms) <= MAX_ROOMS:
        raise Problem(T("{0}: «{1}» tiene que ser una lista de hasta {2}", name, "ambientes", MAX_ROOMS))
    got: dict[str, dict] = {}
    for rd in rooms:
        rd = _obj(rd, name)
        label = " ".join(str(rd.get("nombre") or "").split())[:40]
        key, kind = norm(label), norm(rd.get("tipo") or "interior")
        if not key or key in got or key in ("afuera", "exterior", "calle", "outside"):
            raise Problem(T("{0}: hay dos ambientes «{1}», o ese nombre no se puede usar", name, label))
        if key.startswith("escalera"):
            kind = "escalera"
        if kind == "exterior" and GARAGE.search(key):      # techada o no, un auto necesita su lugar: no es una franja de 2 m
            kind = "interior"
        usual = (1.9, 3.2) if kind == "escalera" else (6, 2) if kind == "exterior" else next(size for rx, size in USUAL if rx.search(key))
        w, h = (_num(rd, k, f"{name}, {label}", d, 0.8) if rd.get(k) is not None else d for k, d in zip(("ancho", "largo"), usual))
        size = norm(rd.get("tamano"))
        if size in SIZES and not (rd.get("ancho") is not None and rd.get("largo") is not None):
            w, h = w * SIZES[size], h * SIZES[size]
        got[key] = {"name": label, "key": key, "kind": kind, "w": round(w, 2), "h": round(h, 2), "view": rd.get("vista") is True and kind != "exterior", "glass": rd.get("ventanal") is True,
                    "side": SIDE.get(norm(rd.get("costado")), ""), "free": rd.get("ancho") is None or rd.get("largo") is None, "of": norm(rd.get("suite_de")) if (PRIVATE.search(key) or WET.search(key)) and "compartid" not in key else ""}
    if many > 1 and not any(r["kind"] == "escalera" for r in got.values()):
        got["escalera"] = {"name": "Escalera", "key": "escalera", "kind": "escalera", "w": 1.9, "h": 3.2, "of": "", "view": False, "glass": False, "side": "", "free": True}
    out = [r for r in got.values() if r["kind"] == "exterior"][:2]
    inside = [r for r in got.values() if r["kind"] != "exterior"]
    beds = [r for r in inside if re.search(r"dormitorio|habitacion|bedroom|suite", r["key"]) and not WET.search(r["key"])]
    for r in inside:                              # «Baño en suite», sin decir de quién: del principal, o del primero
        if beds and WET.search(r["key"]) and "suite" in r["key"] and r["of"] not in got:
            r["of"] = next((b for b in beds if "principal" in b["key"]), beds[0])["key"]
    for r in inside:                              # la suite de una suite es de la misma: baño y vestidor cuelgan del dormitorio
        if r["of"] in got and got[r["of"]]["of"]:
            r["of"] = got[r["of"]]["of"] if got[r["of"]]["of"] != r["key"] else ""
    halls = [r for r in inside if PASSAGE.search(r["key"]) and not ENTRY.search(r["key"]) and r["kind"] != "escalera"]
    social = sorted((r for r in inside if SOCIAL.search(r["key"])), key=lambda r: -r["w"] * r["h"])
    groups = [[r] for r in inside if r not in halls[:1] and not (r["of"] in got and r["of"] != r["key"])]
    for r in inside:
        if r["of"] in got and r["of"] != r["key"]:
            home = next((g for g in groups if any(x["key"] == r["of"] for x in g)), None)
            (home.append(r) if home else groups.append([r]))
    return {"name": name, "rooms": inside, "out": out, "groups": groups, "hall": halls[0] if halls else None, "living": social[0] if social else None,
            "first": i == 0, "above": 0, "deep": 0, "street": any(r["view"] or r["side"] for r in inside)}


# ---------------------------------------------------------------- una distribución cualquiera

def _guess(want: dict, base: dict, done: list, rnd: random.Random, tall: float = 0) -> dict | None:
    t, name = base["muros"]["interior"], lambda r: r["name"]
    groups = [list(g) for g in want["groups"]]
    living = want["living"]
    round_living = bool(living) and any(g[0] is living for g in groups) and len(groups) > 1 and (rnd.random() < (0.75 if want["first"] else 0.15))
    zones: dict[str, list] = {z: [] for z in "SNWE"}
    if round_living:
        hub = next(g for g in groups if g[0] is living)
        groups.remove(hub)
        if living["free"]:                        # sin medida pedida, crece hasta donde haga falta para sostener la planta de arriba
            grow = rnd.choice([0, 0, 1, 2, 3, max(0, want["above"] - living["w"]), max(0, want["above"] - living["w"] - 3)])
            living = {**living, "w": round(living["w"] + max(0, grow), 2), "h": max(living["h"], rnd.choice([0, want["deep"], want["deep"]]))}
        if len(hub) > 1:                          # algo en suite del living: es otro ambiente más
            groups += [[x] for x in hub[1:]]
    rnd.shuffle(groups)
    single = len(groups) == 1 and not round_living
    for g in groups:
        if want["first"]:                         # una escalera más larga deja que los dormitorios de su franja, arriba, midan lo pedido
            g = [{**r, "h": round(max(r["h"], rnd.choice([0, tall, tall, tall + 0.1])), 2)} if r["kind"] == "escalera" else r for r in g]
        g = [{**r, **({"w": r["h"], "h": r["w"]} if rnd.random() < 0.5 and r["kind"] != "escalera" else {})} for r in g]
        stairs = any(r["kind"] == "escalera" for r in g)
        zone = rnd.choice("NNS" if stairs or not round_living else "NNSWE") if not (round_living and want["out"] and rnd.random() < 0.8) else rnd.choice("NN" if stairs else "NNWE")
        if len(g) == 3:                           # baño, dormitorio, vestidor: los dos pegados al suyo
            g = [g[1], g[0], g[2]]
        if g[1 if len(g) == 3 else 0]["view"] or g[0]["view"]:
            zone = rnd.choice("WE") if round_living else "S"
        elif round_living and any(r["side"] for r in g) and not stairs and rnd.random() < 0.7:
            zone = next(r["side"] for r in g if r["side"])
        elif not round_living and any(x[0]["view"] for x in want["groups"]) and rnd.random() < 0.8:
            zone = "N"
        zones[zone].append(g if rnd.random() < 0.5 else g[::-1])
    if len(want["groups"]) > 9 and rnd.random() < 0.5:
        return None
    flat = {z: [r for g in gs for r in g] for z, gs in zones.items()}
    mains = {g[0]["key"] for g in want["groups"]}
    cell = lambda r, w=None: {"nombre": name(r), **({"tipo": r["kind"]} if r["kind"] != "interior" else {}), "ancho": round(w or r["w"], 2)}      # noqa: E731
    strip = lambda rs: {"largo": round(max(r["h"] for r in rs), 2), "ambientes": [cell(r) for r in rs]}      # noqa: E731
    wide = lambda rs: sum(r["w"] for r in rs) + t * max(0, len(rs) - 1)      # noqa: E731
    middle, hub_name = None, ""
    if round_living:
        flip = rnd.random() < 0.3 and not want["out"]
        lw, lh = (living["h"], living["w"]) if flip else (living["w"], living["h"])
        for z in "WE":
            lh = max(lh, sum(r["h"] for r in flat[z]) + t * (len(flat[z]) - 1))
        col = lambda rs: [{"ancho": round(max(r["w"] for r in rs), 2), "columna": [{k: v for k, v in {**cell(r), "largo": round(r["h"], 2)}.items() if k != "ancho" and not (k == "largo" and r is rs[-1])}      # noqa: E731
                                                                               for r in rs]}] if len(rs) > 1 else [cell(r) for r in rs]
        middle = {"largo": round(lh, 2), "ambientes": [*col(flat["W"]), {"nombre": name(living), "ancho": round(lw, 2)}, *col(flat["E"])]}
        hub_name = name(living)
        west = max((r["w"] for r in flat["W"]), default=-t) + t
        span = (west, west + lw)
    elif not single:
        hall = want["hall"] or {"name": "Pasillo", "w": 1.2, "h": 1.2}
        hub_name = hall["name"]
        middle = {"largo": round(min(1.6, max(1.2, min(hall["w"], hall["h"]))), 2)}
    rows, starts = {}, {}
    for z in "SN":
        if flat[z]:
            rows[z] = strip(flat[z])
            starts[z] = 0.0
            if round_living:                      # la franja se corre para tocar al living
                room = span[1] - wide(flat[z])
                starts[z] = rnd.choice([0.0, span[0], max(0.0, room)])
    if len(rows) == 2 and rnd.random() < 0.5:      # las dos franjas igual de anchas: una casa rectangular, sin escalones
        a, b = sorted(rows, key=lambda z: wide(flat[z]))
        miss = wide(flat[b]) - wide(flat[a])
        cells = [c for c, r in zip(rows[a]["ambientes"], flat[a]) if r["kind"] != "escalera" and not WET.search(r["key"])]
        if cells and 0 < miss <= 2.4 and not round_living:
            for c in cells:
                c["ancho"] = round(c["ancho"] + miss / len(cells), 2)
    if done:                                      # la escalera, justo arriba de la de abajo
        below = _stairs_at(base, done)
        z = next((z for z in "SN" if any(r["kind"] == "escalera" for r in flat[z])), None)
        if below is None or z is None or round_living and not flat[z]:
            return None
        west = 0.0
        for c in rows[z]["ambientes"]:
            if c.get("tipo") == "escalera":
                c["ancho"] = below[1]
                break
            west += c["ancho"] + t
        rows[z]["largo"] = below[2]
        if z == "N" and "S" in rows and middle is not None and not round_living and rnd.random() < 0.8:      # que las fachadas coincidan
            need, room = rows["S"]["largo"], round(below[3] - middle["largo"] - t, 2)
            if need * 0.92 <= room <= need * 1.8:
                rows["S"]["largo"] = room
        at = round(below[0] - west, 2)
        shift = at - starts[z]
        for q in rows:
            starts[q] += shift if round_living or q == z else rnd.choice([0.0, at])
        base_x = shift if round_living else None
    else:
        base_x = 0.0 if round_living else None
    if middle is not None and not round_living:
        ends = [starts[z] + sum(c["ancho"] + t for c in rows[z]["ambientes"]) - t for z in rows]
        lo = min(starts[z] for z in rows)
        middle["ambientes"] = [{"nombre": hub_name, "ancho": round(max(ends) - lo, 2)}]
        base_x = lo
    order = [rows.get("S"), middle, rows.get("N")]
    for z in rows:
        rows[z]["x"] = round(starts[z], 2)
    if middle is not None:
        middle["x"] = round(base_x or 0.0, 2)
    doors, air = [], []
    link = lambda a, b, **k: doors.append({"entre": [a, b], **k})      # noqa: E731
    first = next((r for r in want["rooms"] if ENTRY.search(r["key"])), None)
    everyone = {r["key"]: r for rs in flat.values() for r in rs}
    if want["first"]:
        link(name(first or living) if first or living else hub_name or name(groups[0][0]), "afuera", **({"lado": "norte"} if want["street"] and rnd.random() < 0.8 else {}))
    for r in everyone.values():
        if want["first"] and GARAGE.search(r["key"]):          # el portón
            link(name(r), "afuera", tipo="corrediza", ancho=round(min(2.4, r["w"] - 0.2, r["h"] - 0.2), 2))
        parent = everyone.get(r["of"])
        if parent and r["key"] not in mains:
            link(name(parent), name(r))
        elif hub_name:
            soft = r["kind"] == "escalera" or (SOCIAL.search(r["key"]) or (round_living and re.search(r"cocina|kitchen", r["key"])) or r is first) and not WET.search(r["key"])
            link(hub_name, name(r), **({"tipo": "abierto", "ancho": round(min(1.2, r["w"] - 0.1, r["h"] - 0.1 if r["key"] in {x["key"] for x in flat["W"] + flat["E"]} else 9), 2)} if soft else {}))
    for k, r in enumerate(want["out"]):           # galería, patio, terraza: una franja abierta al sur, y otra al norte
        z = "SN"[k]
        near = [x for x in flat[z] if x["key"] in mains and x["kind"] != "escalera"] if flat[z] else []
        to = next((x for x in near if SOCIAL.search(x["key"])), near[0] if near else None)
        side = rows.get(z) or middle
        full = sum(c["ancho"] + t for c in side["ambientes"]) - t if side else r["w"]
        open_row = {"largo": round(min(r["w"], r["h"]), 2), "x": side.get("x", 0) if side else 0,
                    "ambientes": [{"nombre": name(r), "tipo": "exterior", "ancho": round(full, 2)}]}
        order.insert(0, open_row) if z == "S" else order.append(open_row)
        if to or hub_name:
            who = [x for x in near if x["view"]] or [to] if to else [None]       # al balcón salen todos los que miran para ese lado
            for x in who:
                glass = (x or living or {}).get("glass")
                link(name(x) if x else hub_name, name(r), tipo="corrediza", ancho=round(min(3.2 if glass else 1.6, ((x or living or {"w": 3})["w"]) * 0.75), 2), lado="sur" if z == "S" else "norte")
    for r in [*everyone.values(), *([living] if round_living else [])]:
        if r["kind"] != "escalera" and (NEEDS_LIGHT.search(r["key"]) or WET.search(r["key"]) or SOCIAL.search(r["key"])):
            w = {"en": name(r), **({"lado": "sur"} if r["view"] else {})}
            if r["glass"] and not WET.search(r["key"]):
                w |= {"ancho": round(min(3.0, max(1.2, min(r["w"], r["h"]) * 0.55)), 2), "alfeizar": 0.1}
            open_air = any(d.get("tipo") == "corrediza" and name(r) in d["entre"] and "afuera" not in d["entre"] for d in doors)
            if not (open_air and r["view"]):      # al balcón ya da con su puerta vidriada
                air.append(w)
            if r["glass"] and SOCIAL.search(r["key"]):      # un ventanal más, en el costado que haya libre
                air += [{**w, "lado": side} for side in ("oeste", "este") if rnd.random() < 0.4]
    return {"nombre": want["name"], "franjas": [x for x in order if x], "puertas": doors, "ventanas": air}


def _stairs_at(base: dict, done: list) -> tuple[float, float, float, float] | None:
    """Dónde cae la escalera de la última planta: metros libres hasta la punta oeste, ancho, largo y metros libres hacia la vista."""
    fl = read({**base, "plantas": done})[0].floors[-1]
    r = next((r for r in fl.rooms if r.kind == "escalera"), None)
    if not r:
        return None
    w, h = clear(fl, r)
    lost = (base["muros"]["exterior"] - base["muros"]["interior"]) / 2
    x = r.x - fl.box()[0]
    return round(x - lost if x > 0.05 else 0.0, 2), round(w, 2), round(h, 2), round(max(0.0, r.y - fl.box()[1] - lost - base["muros"]["interior"]), 2)


# ---------------------------------------------------------------- qué tan buena es

def _score(data: dict, want: dict, i: int) -> tuple[float | None, str]:
    try:
        house, bad, warn = read(data if i else {**data, "plantas": [data["plantas"][0]]})
    except Problem as e:
        return None, str(e)
    if bad:
        return None, bad[0]
    fl = house.floors[i]
    asked = {r["key"]: r["w"] * r["h"] for r in want["rooms"]}
    least = {r["key"]: min(r["w"], r["h"]) for r in want["rooms"] if r["kind"] != "escalera" and not PASSAGE.search(r["key"])}
    roomy = {r["key"] for r in want["rooms"] if r["free"] and SOCIAL.search(r["key"])}      # sin medida pedida, un living más grande no molesta
    total, extra, inside = sum(asked.values()), 0.0, 0.0
    for r in fl.rooms:
        if r.kind == "exterior":
            continue
        w, h = clear(fl, r)
        inside += w * h
        if min(w, h) < least.get(r.key, 0) - 0.1:            # más chico que lo pedido: peor que más grande
            extra += 4 + 8 * (least[r.key] - min(w, h))
        if r.key in asked:
            extra += abs(w * h - asked[r.key]) * (2.5 if WET.search(r.key) else 0.4 if r.key in roomy and w * h > asked[r.key] else 1) + (3 if max(w, h) > 3.2 * min(w, h) and not PASSAGE.search(r.key) else 0)
        else:
            extra += w * h / 2
    x, y, x2, y2 = fl.box()
    asks = {r["key"]: r for r in want["rooms"]}
    blind = [r.name for r in fl.rooms if (q := asks.get(r.key)) and q["view"] and not looks(fl, r)]
    if blind:
        return None, T("{0}: «{1}» no llega a mirar a la vista", fl.name, ", ".join(blind))
    for r in fl.rooms:                            # a la derecha o a la izquierda, como lo pidieron
        if (q := asks.get(r.key)) and q["side"] and not on_side(fl, r, q["side"]):
            extra += total * 0.4
    if i == 0 and want["street"] and not any(o.kind == "puerta" and o.wall.high is None and not o.wall.upright for o in fl.openings):
        extra += total * 0.3                      # se entra de frente, por la calle
    if i == 0:                                    # la planta de arriba tiene que apoyar en esta
        extra += total * 0.12 * max(0, want["above"] - (x2 - x) - 0.3)
        up = next((r.y - y for r in fl.rooms if r.kind == "escalera" and r.y > y + 0.1), y2 - y)
        extra += total * 0.2 * max(0, want["deep"] - (house.outer - house.inner) - up - 0.1)
    glazed = {q["name"] for q in want["rooms"] if q["glass"] and SOCIAL.search(q["key"])}
    extra -= total * 0.08 * min(2, sum(o.kind == "ventana" and any(x and x.name in glazed for x in (o.wall.low, o.wall.high)) for o in fl.openings))
    mine = [w for w in warn if w.startswith(fl.name)]
    return extra / total + 0.4 * ((x2 - x) * (y2 - y) - inside) / total + 0.25 * len(mine), ""


def looks(fl, r) -> bool:
    """¿Tiene una ventana o una puerta vidriada hacia la vista (abajo en el plano)?"""
    return any(o.kind in ("ventana", "corrediza") and not o.wall.upright and o.wall.high is r and (o.wall.low is None or o.wall.low.kind == "exterior") for o in fl.openings)


def on_side(fl, r, side: str) -> bool:
    x, _, x2, _ = fl.box()
    mid = (r.x + r.x2) / 2
    return mid < (x + x2) / 2 if side == "W" else mid > (x + x2) / 2


def _varied(found: list) -> list:
    """Las mejores, pero con la escalera en lugares distintos: si una no sirve para la planta de arriba, sirve otra."""
    out, seen = [], set()
    for cost, plan in found:
        rows = plan[-1]["franjas"]
        spot = next(((i, j) for i, row in enumerate(rows) for j, c in enumerate(row["ambientes"]) if c.get("tipo") == "escalera"), None)
        mark = (spot, round(sum(c["ancho"] for c in rows[spot[0]]["ambientes"][:spot[1]]), 1), len(rows)) if spot else None
        if mark not in seen:
            seen.add(mark)
            out.append((cost, plan))
        if len(out) >= KEEP:
            break
    return out


def _notes(data: dict, floors: list) -> list[str]:
    house, out = read(data)[0], []
    for fl, want in zip(house.floors, floors):
        asked = {r["key"]: r for r in want["rooms"]}
        for r in fl.rooms:
            if (q := asked.get(r.key)) and q["side"] and not on_side(fl, r, q["side"]):
                out.append(T("{0}: «{1}» no quedó del lado que pidieron", fl.name, r.name))
        for r in fl.rooms:
            w, h = clear(fl, r)
            if r.kind != "exterior" and r.kind != "escalera" and (q := asked.get(r.key)) and q is not want["hall"] and abs(sorted((w, h))[0] - min(q["w"], q["h"])) + abs(max(w, h) - max(q["w"], q["h"])) > 0.15:
                if q["free"]:                     # no dijeron cuánto: no hay nada que avisar
                    continue
                out.append(T("{0}: «{1}» quedó de {2} × {3} m (pedido: {4} × {5})", fl.name, r.name, f"{w:.2f}", f"{h:.2f}", f"{q['w']:g}", f"{q['h']:g}"))
    return out


def _pretty(d: dict) -> str:
    """Un ambiente, puerta o ventana por renglón: así el agente puede cambiar uno solo."""
    line = lambda v: json.dumps(v, ensure_ascii=False)      # noqa: E731
    many = lambda vs, pad: "[\n" + ",\n".join(pad + line(v) for v in vs) + "]"      # noqa: E731
    floors = [f'    {{"nombre": {line(p["nombre"])},\n     "franjas": [\n' + ",\n".join(
        "       {" + "".join(f"{line(k)}: {line(v)}, " for k, v in row.items() if k != "ambientes") + '"ambientes": ' + many(row["ambientes"], "         ") + "}" for row in p["franjas"])
        + f'],\n     "puertas": {many(p["puertas"], "       ")},\n     "ventanas": {many(p["ventanas"], "       ")}}}' for p in d["plantas"]]
    rest = {k: v for k, v in d.items() if k != "plantas"}
    return "{\n" + "".join(f"  {line(k)}: {line(v)},\n" for k, v in rest.items()) + '  "plantas": [\n' + ",\n".join(floors) + "]\n}\n"


if __name__ == "__main__":                       # en un proceso aparte (ver mcp_server.a_distribuir): son segundos de cálculo puro
    try:
        ask = json.load(sys.stdin)
        print(json.dumps({"notes": write(Path(ask["base"]), ask["casa"])}))
    except Problem as e:
        print(json.dumps({"error": str(e)}))
