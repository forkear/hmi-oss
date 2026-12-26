"""Planos de casas: de los ambientes a muros, aberturas y controles, y los dibujos que salen de ahí."""

import copy
import io
import json
import tarfile

import pytest

from hmi import deliverables as D, house as H, house_draw as W, projects, sandbox

SMALL = json.loads("""{"nombre": "Casa chica", "plantas": [{"nombre": "Planta baja", "ambientes": [
    {"nombre": "Living comedor", "x": 0, "y": 0, "ancho": 5, "largo": 4}, {"nombre": "Cocina", "x": 5, "y": 0, "ancho": 3, "largo": 4},
    {"nombre": "Pasillo", "x": 0, "y": 4, "ancho": 8, "largo": 1.1}, {"nombre": "Dormitorio", "x": 0, "y": 5.1, "ancho": 5, "largo": 3.5},
    {"nombre": "Baño", "x": 5, "y": 5.1, "ancho": 3, "largo": 3.5}, {"nombre": "Galería", "tipo": "exterior", "x": 0, "y": -2, "ancho": 5, "largo": 2}],
  "puertas": [{"entre": ["Living comedor", "Galería"]}, {"entre": ["Living comedor", "Cocina"], "tipo": "abierto", "ancho": 1.6},
    {"entre": ["Living comedor", "Pasillo"], "tipo": "abierto", "ancho": 1.2}, {"entre": ["Pasillo", "Dormitorio"]}, {"entre": ["Pasillo", "Baño"], "ancho": 0.7}],
  "ventanas": [{"en": "Living comedor", "lado": "oeste", "ancho": 1.8}, {"en": "Cocina", "lado": "este"}, {"en": "Dormitorio", "lado": "norte"},
    {"en": "Baño", "lado": "norte", "ancho": 0.6}]}]}""")      # por coordenadas


def two_floors() -> dict:
    d = {"nombre": "Dos plantas", "terreno": {"ancho": 12, "largo": 20, "casa_x": 1.5, "casa_y": 4}, "plantas": [
        {"nombre": "Planta baja", "ambientes": [
            {"nombre": "Living", "x": 0, "y": 0, "ancho": 6, "largo": 5}, {"nombre": "Escalera", "x": 6, "y": 0, "ancho": 2, "largo": 5}],
         "puertas": [{"entre": ["Living", "afuera"], "lado": "sur"}, {"entre": ["Living", "Escalera"], "tipo": "abierto"}],
         "ventanas": [{"en": "Living", "lado": "oeste"}]}]}
    up = copy.deepcopy(d["plantas"][0])
    up["nombre"], up["ambientes"][0]["nombre"] = "Planta alta", "Dormitorio"
    up["puertas"], up["ventanas"] = [{"entre": ["Escalera", "Dormitorio"]}], [{"en": "Dormitorio", "lado": "sur"}]
    d["plantas"].append(up)
    return d


def bad(d: dict) -> str:
    return "\n".join(H.read(d)[1])


def test_the_example_agents_read_really_works():
    rules = projects.KINDS["house"]["rules"]
    assert projects.HOUSE_EXAMPLE in rules and "revisar_casa" in rules
    house, wrong, warn = H.read(json.loads(projects.HOUSE_EXAMPLE))
    assert wrong == [] and warn == []
    low, up = [{r.name: H.clear(f, r) for r in f.rooms} for f in house.floors]
    assert low["Living comedor"] == pytest.approx((6, 4.5)) and low["Cocina"] == pytest.approx((3.5, 4.5))      # lo pedido, libre
    assert low["Escalera"] == pytest.approx(up["Escalera"]) and up["Dormitorio 2"][0] == pytest.approx(4)      # sin ancho: lo que falta


def test_coordinates_go_to_the_wall_axis():
    house, wrong, warn = H.read(SMALL)
    assert wrong == [] and warn == []
    rooms = {r.name: H.clear(house.floors[0], r) for r in house.floors[0].rooms}
    assert rooms["Dormitorio"] == pytest.approx((4.85, 3.35))      # medio muro exterior de un lado, medio interior del otro


def strips(*rows) -> dict:
    return {"plantas": [{"nombre": "PB", "franjas": [{"largo": h, "ambientes": cells} for h, cells in rows]}]}


def test_strips_never_overlap_and_line_up():
    d = strips((3, [{"nombre": "A", "ancho": 4}, {"nombre": "B", "ancho": 3}]), (2, [{"nombre": "C", "ancho": 2}, {"nombre": "D"}]),
               (3, [{"nombre": "E", "ancho": 3.5}, {"ancho": 3.2, "columna": [{"nombre": "F", "largo": 1.2}, {"nombre": "G"}]}]))
    house, _, _ = H.read(d)
    fl = house.floors[0]
    assert H._clashes(fl) == [] and {r.x2 for r in fl.rooms if r.name in "BDFG"} == {7.3}      # E+F quedaba 30 cm corta: se estira
    size = {r.name: H.clear(fl, r) for r in fl.rooms}
    assert size["A"] == pytest.approx((4, 3)) and size["F"][1] == pytest.approx(1.2) and size["G"][1] == pytest.approx(1.7)


@pytest.mark.parametrize("rows, says", [
    ([(3, [{"nombre": "A", "ancho": 4}]), (3, [{"nombre": "B", "ancho": 3.8}, {"nombre": "C"}])], "no queda ancho para «C»"),
    ([(3, [{"ancho": 2, "columna": [{"nombre": "A", "largo": 2.8}, {"nombre": "B"}]}])], "la columna no entra"),
    ([(3, [{"ancho": 2, "columna": [{"nombre": "A"}, {"nombre": "B"}]}])], "falta «largo»"),
    ([(3, [])], "no tiene ambientes"),
])
def test_strips_that_cannot_be_are_explained(rows, says):
    with pytest.raises(H.Problem, match=says):
        H.read(strips(*rows))


def test_the_upper_floor_rests_on_the_stairs():
    d = json.loads(projects.HOUSE_EXAMPLE)
    d["plantas"][1]["franjas"].reverse()                               # la escalera al sur: la planta entera se corre
    house = H.read(d)[0]
    a, b = [next(r for r in f.rooms if r.kind == "escalera") for f in house.floors]
    assert (a.x, a.y) == (b.x, b.y)
    d = json.loads(projects.HOUSE_EXAMPLE)
    d["plantas"][1]["franjas"][1]["ambientes"][0]["ancho"] = 2.4             # copia la de abajo
    house, wrong, _ = H.read(d)
    assert wrong == [] and H.clear(house.floors[1], next(r for r in house.floors[1].rooms if r.kind == "escalera"))[0] == pytest.approx(1.9)


def test_sizes_that_make_no_sense_are_not_a_house():
    d = json.loads(projects.HOUSE_EXAMPLE)
    d["plantas"][1]["franjas"].append({"largo": 4, "ambientes": [{"nombre": "Dormitorio 3", "ancho": 11}]})
    d["plantas"][1]["puertas"].append({"entre": ["Pasillo", "Dormitorio 3"]})
    d["plantas"][1]["ventanas"] = [{"en": n, "lado": "sur"} for n in ("Dormitorio 1", "Dormitorio 2")] + [{"en": "Dormitorio 3", "lado": "norte"}]
    assert "al norte). Poné la escalera" in bad(d)
    d = json.loads(projects.HOUSE_EXAMPLE)
    d["plantas"][0]["franjas"][2]["largo"] = 7
    assert "«Escalera» ocupa 1.90 × 7.00" in bad(d)


def test_crossing_a_bedroom_is_pointed_out():
    d = copy.deepcopy(SMALL)
    d["plantas"][0]["ambientes"][4]["nombre"] = "Estudio"
    d["plantas"][0]["ventanas"][3]["en"] = "Estudio"
    d["plantas"][0]["puertas"][4]["entre"] = ["Dormitorio", "Estudio"]
    _, wrong, warn = H.read(d)
    assert wrong == [] and "a Estudio se llega cruzando" in " ".join(warn)


def test_walls_come_from_the_rooms():
    fl = H.read(SMALL)[0].floors[0]
    assert {w.t for w in fl.walls} == {0.2, 0.1}
    assert all(w.t == 0.2 for w in fl.walls if w.low is None or w.high is None)
    x, y, x2, y2 = fl.box()
    assert (x, y, x2, y2) == (0, 0, 8, 8.6)                            # la galería no cuenta


@pytest.mark.parametrize("change, says", [
    (lambda r: r[1].update(x=4.5), "enciman 0.50"),
    (lambda r: r[1].update(x=5.15), "hueco de 0.15"),
    (lambda r: r[1].update(nombre="Living comedor"), "dos ambientes"),
])
def test_rooms_have_to_fit_together(change, says):
    d = copy.deepcopy(SMALL)
    change(d["plantas"][0]["ambientes"])
    assert says in bad(d)


@pytest.mark.parametrize("change, says", [
    (lambda f: f["puertas"].pop(3), "«Dormitorio» puede tener puerta a Pasillo"),
    (lambda f: f["ventanas"].pop(2), "«Dormitorio» no tiene ventana"),
    (lambda f: f["puertas"][3].update(entre=["Cocina", "Dormitorio"]), "«Cocina» da a: "),
    (lambda f: f["ventanas"][2].update(ancho=6), "tiene 4.85 m libres"),
    (lambda f: f["puertas"][3].update(entre=["Pasillo", "Altillo"]), "ningún ambiente «Altillo»"),
    (lambda f: f["puertas"][3].update(desde=4.5), "se sale del muro"),
    (lambda f: f["puertas"].extend([{"entre": ["Pasillo", "Dormitorio"], "desde": d} for d in (1, 1.4)]), "se encima con otra"),
    (lambda f: f["puertas"][3].update(ancho=1.4, abre_hacia="Pasillo"), "sin chocar"),
])
def test_doors_and_windows_are_checked(change, says):
    d = copy.deepcopy(SMALL)
    change(d["plantas"][0])
    assert says in bad(d)


def test_a_window_on_the_wrong_side_goes_where_there_is_air():
    d = copy.deepcopy(SMALL)
    d["plantas"][0]["ventanas"][2]["lado"] = "este"                          # ahí está el baño
    house, wrong, _ = H.read(d)
    assert wrong == [] and sum(o.kind == "ventana" for o in house.floors[0].openings) == 4


def test_doors_find_a_place_where_they_do_not_clash():
    d = {"plantas": [{"ambientes": [{"nombre": "Hall", "x": 0, "y": 0, "ancho": 2, "largo": 2}, {"nombre": "A", "x": 2, "y": 0, "ancho": 3, "largo": 2},
                                    {"nombre": "B", "x": 0, "y": 2, "ancho": 2, "largo": 3}],
                      "puertas": [{"entre": ["Hall", "afuera"], "lado": "oeste"}, {"entre": ["Hall", "A"], "abre_hacia": "Hall"}, {"entre": ["Hall", "B"], "abre_hacia": "Hall"}]}]}
    house, wrong, _ = H.read(d)
    doors = [H.sweep(o) for o in house.floors[0].openings]
    assert wrong == [] and len(doors) == 3
    assert not any(H._overlap(p, q) for i, p in enumerate(doors) for q in doors[i + 1:])


def test_floors_have_to_match():
    assert bad(two_floors()) == ""
    d = two_floors()
    d["plantas"][1]["ambientes"][1]["ancho"] = 2.5
    assert "mismo lugar que abajo" in bad(d)
    d = two_floors()
    for f in d["plantas"]:
        f["ambientes"][1]["largo"] = 2
    assert "la escalera no entra" in bad(d)
    d = two_floors()
    d["terreno"]["ancho"] = 9
    assert "se sale del terreno" in bad(d)


def test_stairs_climb_the_whole_height():
    house = H.read(two_floors())[0]
    fl = house.floors[0]
    stair = next(r for r in fl.rooms if r.kind == "escalera")
    steps, why = H.stair_steps(house, stair, fl)
    assert why == "" and len(steps) == 15 and steps[0][4] < 0.18 and steps[-1][4] == pytest.approx(2.8 * 15 / 16)      # el último paso es el piso
    fl.rooms.remove(stair)
    small = H.Room("Escalera", stair.x, stair.y, 2, 3.2, "escalera")
    steps, why = H.stair_steps(house, small, fl)                       # más corta: en U
    assert why == "" and max(s[4] for s in steps) == pytest.approx(2.8 * 15 / 16)
    assert all(s[0] >= small.x - 0.01 and s[1] >= small.y - 0.01 and s[2] <= small.x2 + 0.01 and s[3] <= small.y2 + 0.01 for s in steps)


@pytest.mark.parametrize("data", ["[]", "{", "{}", '{"plantas": 3}', '{"plantas": [{"ambientes": [{"nombre": "A", "x": 0, "y": 0, "ancho": 1e999, "largo": 2}]}]}',
                                  '{"plantas": [{"ambientes": [{"nombre": "A", "x": "nan", "y": 0, "ancho": 2, "largo": 2}]}]}', '{"plantas": [{"ambientes": [7]}]}'])
def test_a_broken_file_is_explained(tmp_path, data):
    (tmp_path / "planos").mkdir()
    (tmp_path / H.FILE).write_text(data)
    ok, text = H.review(tmp_path)
    assert not ok and H.FILE in text


def test_review_tells_the_real_sizes(tmp_path):
    (tmp_path / "planos").mkdir()
    (tmp_path / H.FILE).write_text(json.dumps(SMALL))
    ok, text = H.review(tmp_path)
    assert ok and "Dormitorio 4.85 × 3.35" in text


def test_outline_of_joined_rectangles():
    assert len(W.outline([(0, 0, 1, 1), (1, 0, 2, 1)])) == 4            # dos pegados son uno solo
    assert len(W.outline([(0, 0, 2, 1), (0, 0, 1, 2)])) == 6


def test_drawings_say_the_same(monkeypatch):
    import ezdxf
    house = H.read({**two_floors(), "nombre": "<b>Casa & co</b>"})[0]
    ops = W.strokes(house, 1)
    scale, size = W.paper([W.bounds(ops)])
    assert (scale, size) == (50, "A4") or W.fits([W.bounds(ops)], scale, size)
    svg = W.sheet(house, ops, "Planta alta", (1, 1), scale, size, [])
    assert "<b>" not in svg and "&lt;b&gt;" in svg and f'width="{W.A[size][0]}mm"' in svg and f"1:{scale}" in svg
    doc = ezdxf.read(io.StringIO(W.dxf(ops, scale).decode()))
    assert not doc.audit().errors
    layers = {e.dxf.layer for e in doc.modelspace()}
    assert {"MUROS", "PUERTAS", "VENTANAS", "COTAS", "TEXTOS", "ESCALERA"} <= layers
    total = max(e.get_measurement() for e in doc.modelspace().query("DIMENSION"))
    assert total == pytest.approx(8.2)                                    # 8 al eje más medio muro de cada lado


def fake_tool(calls, leave=()):
    def run(cmd, *, timeout=0, files=None, take="", **k):
        calls.append(files)
        out = io.BytesIO()
        with tarfile.open(fileobj=out, mode="w") as tar:
            for name in ["planos.pdf", *(f.replace(".scad", ".stl") for f in files if f.endswith(".scad"))]:
                if name not in leave:
                    info = tarfile.TarInfo(f"out/{name}")
                    info.size = 3
                    tar.addfile(info, io.BytesIO(b"abc"))
        return sandbox.Result(0, "", "", data=out.getvalue())
    return run


def test_closing_the_task_draws_everything(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(sandbox, "run_tool", fake_tool(calls))
    (tmp_path / "planos").mkdir()
    (tmp_path / H.FILE).write_text(json.dumps(two_floors()))
    (tmp_path / "salida").mkdir()
    (tmp_path / "salida/planta-vieja.svg").write_text("x")
    ok, report = D.check(tmp_path, "house", [H.FILE])
    names = {f.name for f in (tmp_path / "salida").iterdir()}
    assert ok and names == {"planos.pdf", "implantacion.svg", "implantacion.dxf", "planta-baja.svg", "planta-baja.dxf", "planta-alta.svg", "planta-alta.dxf",
                            "maqueta-planta-baja.stl", "maqueta-planta-alta.stl", "maqueta-completa.stl"}
    assert any("Dormitorio 5.85 × 4.80" in ln for ln in report)
    assert D.check(tmp_path, "house", ["NOTAS.md"]) == (True, []) and len(calls) == 1      # nada nuevo que dibujar


def test_nothing_is_drawn_if_the_house_does_not_close(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(sandbox, "run_tool", fake_tool(calls))
    ok, report = D.check(tmp_path, "house", ["NOTAS.md"])
    assert not ok and "no existe" in report[0]
    (tmp_path / "planos").mkdir()
    d = two_floors()
    d["plantas"][1]["ventanas"] = []
    (tmp_path / H.FILE).write_text(json.dumps(d))
    ok, report = D.check(tmp_path, "house", [H.FILE])
    assert not ok and "no tiene ventana" in report[0] and calls == [] and not (tmp_path / "salida").exists()


def test_a_missing_drawing_is_not_hidden(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "run_tool", fake_tool([], leave=("planos.pdf",)))
    (tmp_path / "planos").mkdir()
    (tmp_path / H.FILE).write_text(projects.HOUSE_EXAMPLE)
    ok, report = D.check(tmp_path, "house", [H.FILE])
    assert not ok and "planos.pdf" in report[-1]


def test_the_stairs_message_can_be_copied_as_is():
    """Lo que se le dice al agente va al eje, como lo escribe él: si lo copia, entra."""
    import re
    for w, h in ((1.8, 2.5), (0.9, 3), (2.6, 1.8)):
        d = two_floors()
        for f in d["plantas"]:
            f["ambientes"][1].update(ancho=w, largo=h, x=6, y=0)
        found = re.findall(r"ancho ([\d.]+), largo ([\d.]+)", bad(d))
        assert len(found) == 3
        for a, b in found[1:]:
            for f in d["plantas"]:
                f["ambientes"][1].update(ancho=float(a), largo=float(b))
            assert "no entra" not in bad(d), (w, h, a, b)


def test_plans_start_without_long_thinking(monkeypatch):
    from hmi import effort
    monkeypatch.setattr(effort, "known", lambda m: {"levels": {"off": {}, "low": {}}, "default": "high"})
    monkeypatch.setattr(effort, "chosen", lambda a: "")
    assert effort.least("vitru", "p/m") == "off"
    monkeypatch.setattr(effort, "chosen", lambda a: "high")
    assert effort.least("vitru", "p/m") == ""                              # lo que eligió la persona manda


def test_the_agent_can_check_the_house(tmp_path):
    import asyncio
    from hmi import mcp_server
    (tmp_path / "planos").mkdir()
    (tmp_path / H.FILE).write_text(projects.HOUSE_EXAMPLE)
    tool = mcp_server.BY_NAME["revisar_casa"]
    assert tool.who == ("agente",) and "La casa cierra" in asyncio.run(mcp_server.a_casa({}, {"workspace": str(tmp_path)}))


def test_new_roles_write_and_are_recognised():
    from hmi import team, team_actions as A, worker
    for role in ("architect", "designer"):
        assert not worker.read_only({"role": role}) and "{name}" in A.SOULS[role]
        assert team._CLASS_HINTS and next(k for k, rx in team._CLASS_HINTS if __import__("re").search(rx, A.ROLES[role]["description"].lower())) == role


def shifted() -> dict:
    """El caso real que trabó a un agente: abajo la escalera va tercera; arriba, primera."""
    A = lambda n, a=None, **k: {"nombre": n, **({"ancho": a} if a else {}), **k}      # noqa: E731
    return {"muros": {"exterior": 0.2, "interior": 0.2}, "plantas": [
        {"nombre": "Planta baja", "franjas": [
            {"largo": 8, "ambientes": [A("Living", 12.3)]},
            {"largo": 4, "ambientes": [A("Recibidor", 3), A("Cocina", 4), A("Escalera", 1.7, tipo="escalera"), A("Lavadero", 3)]}],
         "puertas": [{"entre": ["Recibidor", "afuera"], "lado": "oeste"}, *[{"entre": ["Living", x]} for x in ("Recibidor", "Cocina", "Escalera", "Lavadero")]],
         "ventanas": [{"en": "Living", "lado": "sur"}, {"en": "Cocina", "lado": "norte"}, {"en": "Lavadero", "lado": "este"}]},
        {"nombre": "Planta alta", "franjas": [
            {"largo": 1.2, "ambientes": [A("Pasillo", 12.3)]},
            {"largo": 4, "ambientes": [A("Escalera", 1.7, tipo="escalera"), A("Dormitorio 1", 10.4)]}],
         "puertas": [{"entre": ["Escalera", "Pasillo"], "tipo": "abierto", "ancho": 1.2}, {"entre": ["Pasillo", "Dormitorio 1"]}],
         "ventanas": [{"en": "Dormitorio 1", "lado": "norte"}]}]}


def test_a_shifted_floor_says_how_much_goes_before_the_stairs():
    d = shifted()
    says = bad(d)
    assert "sobresale" in says and "Abajo hay 7.20 m al oeste de la escalera y 3.00 m al este; arriba pusiste 0.00 y 10.40" in says
    d["plantas"][1]["franjas"][1]["ambientes"] = [{"nombre": "Dormitorio 1", "ancho": 7.2}, {"nombre": "Escalera", "tipo": "escalera", "ancho": 1.7},
                                                  {"nombre": "Guardado", "ancho": 3}]       # hacer lo que dice, alcanza
    d["plantas"][1]["puertas"].append({"entre": ["Pasillo", "Guardado"]})
    assert bad(d) == ""


def test_the_height_is_of_one_floor():
    d = shifted()
    d["muros"] = {"alto": 5.5}
    assert "UNA planta" in bad(d)
    d["plantas"].pop()
    assert "UNA planta" not in bad(d)


def test_going_in_circles_gets_a_way_out(tmp_path, monkeypatch):
    import asyncio
    from hmi import live, mcp_server, sandbox, worker
    (tmp_path / "planos").mkdir()
    key = {"workspace": str(tmp_path), "task": "t_vueltas"}
    d = shifted()
    says = []
    for i in range(worker.SAME_FAULT):
        d["plantas"][1]["franjas"][1]["ambientes"][1]["ancho"] = 10.4 - i / 10           # cada vez un número distinto
        (tmp_path / H.FILE).write_text(json.dumps(d))
        says.append(asyncio.run(mcp_server.a_casa({}, key)))
    assert [i + 1 for i, s in enumerate(says) if "MISMO PROBLEMA" in s] == [5, 10, 15] and "distribuir_casa" in says[4]
    monkeypatch.setattr(live, "opencode_steps", lambda *a: ([], 0))
    killed = []
    monkeypatch.setattr(sandbox, "kill", killed.append)
    job = worker.Job(task="t_vueltas", agent="orion", node="", container="c", step="work")
    ticks = iter([False, True])
    job.stop = type("S", (), {"wait": lambda self, s: next(ticks), "is_set": lambda self: False})()
    worker._watch_loops(job, str(tmp_path))
    assert killed == ["c"] and "18" in job.why_stopped and mcp_server.stuck("t_vueltas") == 0
    (tmp_path / H.FILE).write_text(projects.HOUSE_EXAMPLE)
    assert "La casa cierra" in asyncio.run(mcp_server.a_casa({}, key))


def rooms(*items) -> list:
    return [{"nombre": n, "ancho": w, "largo": l, **dict([k])} if k else {"nombre": n, "ancho": w, "largo": l} for n, w, l, k in items]


HOUSES = {
    "dos plantas": [rooms(("Recibidor", 3, 3, None), ("Cocina", 4, 4, None), ("Living comedor", 12, 8, None), ("Galería", 12, 2, ("tipo", "exterior")), ("Lavadero", 3, 3, None),
                          ("Habitación de servicio", 3, 3, None), ("Baño de servicio", 1.8, 2.4, ("suite_de", "Habitación de servicio"))),
                    rooms(*[x for i in (1, 2, 3) for x in ((f"Dormitorio {i}", 3.6, 3.6, None), (f"Baño {i}", 1.8, 2.4, ("suite_de", f"dormitorio {i}")))])],
    "una planta": [rooms(("Living", 6, 5, None), ("Cocina", 3.5, 3, None), ("Dormitorio 1", 4, 3.5, None), ("Dormitorio 2", 3, 3, None), ("Baño", 1.8, 2.4, None),
                         ("Baño en suite", 1.8, 2.4, ("suite_de", "Dormitorio 1")), ("Patio", 6, 3, ("tipo", "exterior")))],
    "un ambiente": [rooms(("Cabaña", 5, 4, None))]}


@pytest.mark.parametrize("name", HOUSES)
def test_rooms_are_arranged_into_a_house_that_works(name, tmp_path, monkeypatch):
    from hmi import house_plan as P
    monkeypatch.setattr(P, "TIME", 6.0)
    P.write(tmp_path, {"muros": {"alto": 5.5}, "supuestos": ["algo"], "plantas": [{"nombre": f"Planta {i}", "ambientes": r} for i, r in enumerate(HOUSES[name])]})
    house, wrong, _ = H.read(json.loads((tmp_path / H.FILE).read_text()))
    assert wrong == [] and "algo" in house.notes
    for fl, asked in zip(house.floors, HOUSES[name]):
        have = {r.key: H.clear(fl, r) for r in fl.rooms}
        for a in asked:
            got = have[H.norm(a["nombre"])]              # están todos, y ninguno más chico que lo pedido
            assert a.get("tipo") or min(got) >= min(a["ancho"], a["largo"]) - 0.3
            if a.get("suite_de"):                        # al baño en suite se entra solo por su dormitorio
                doors = [o.wall for o in fl.openings if o.kind != "ventana" and H.norm(a["nombre"]) in {x.key for x in (o.wall.low, o.wall.high) if x}]
                assert len(doors) == 1 and {doors[0].low.key, doors[0].high.key} == {H.norm(a["nombre"]), H.norm(a["suite_de"])}


def test_arranging_from_the_tool(tmp_path):
    import asyncio
    from hmi import mcp_server
    key = {"workspace": str(tmp_path), "task": "t_d"}
    says = asyncio.run(mcp_server.a_distribuir({"plantas": [{"nombre": "PB", "ambientes": HOUSES["un ambiente"][0]}]}, key))
    assert "La casa cierra" in says and (tmp_path / H.FILE).is_file()
    for bad_ask in ({}, {"plantas": [{"ambientes": [{"nombre": "A", "ancho": 2, "largo": 2}] * 2}]}, {"plantas": "x"}):
        with pytest.raises(mcp_server.ToolError):
            asyncio.run(mcp_server.a_distribuir(bad_ask, key))
    out = tmp_path / "ajeno"
    out.mkdir()
    (tmp_path / "otra").mkdir()
    (tmp_path / "otra/planos").symlink_to(out)
    with pytest.raises(mcp_server.ToolError):
        asyncio.run(mcp_server.a_distribuir({"plantas": [{"nombre": "PB", "ambientes": HOUSES["un ambiente"][0]}]}, {**key, "workspace": str(tmp_path / "otra")}))
    assert not list(out.iterdir())


def test_a_bedroom_is_never_part_of_another(tmp_path):
    from hmi import house_plan as P
    ask = {"plantas": [{"ambientes": [{"nombre": "Living"}, {"nombre": "Dormitorio 1", "suite_de": "Dormitorio 1"}, {"nombre": "Dormitorio 2", "suite_de": "Dormitorio 1"},
                                      {"nombre": "Baño", "suite_de": "Dormitorio 2"}, {"nombre": "Vestidor", "suite_de": "Baño"}, {"nombre": "Toilette", "suite_de": "nada"}]}]}
    assert P.write(tmp_path, ask) is not None and H.review(tmp_path)[0]        # y sin medidas usa las habituales


def test_what_people_leave_unsaid(tmp_path):
    from hmi import house_plan as P
    P.write(tmp_path, {"terreno": {"ancho": 10, "largo": 25}, "plantas": [{"ambientes": [
        {"nombre": "Living comedor", "ancho": 5, "largo": 6}, {"nombre": "Cochera", "tipo": "exterior"}, {"nombre": "Cocina"}, {"nombre": "Dormitorio 1"},
        {"nombre": "Dormitorio principal"}, {"nombre": "Baño en suite"}, {"nombre": "Baño"}, {"nombre": "Quincho", "tipo": "exterior"}]}]})
    house, wrong, _ = H.read(json.loads((tmp_path / H.FILE).read_text()))
    fl = house.floors[0]
    assert wrong == [] and fl.box()[2] - fl.box()[0] <= 10                      # entra en el terreno
    by = {r.key: r for r in fl.rooms}
    assert any(o.kind == "corrediza" and by["cochera"] in (o.wall.low, o.wall.high) and o.width > 2 for o in fl.openings)      # por el portón entra un auto
    assert min(H.clear(fl, by["cochera"])) >= 3 and {o.wall.low.key if o.wall.high is by["bano en suite"] else o.wall.high.key for o in fl.openings
                                                     if o.kind == "puerta" and by["bano en suite"] in (o.wall.low, o.wall.high)} == {"dormitorio principal"}
