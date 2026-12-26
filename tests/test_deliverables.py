"""Proyectos que no son programas: piezas (CAD) e informes."""

import struct
import zlib
from pathlib import Path

import pytest

from hmi import deliverables as D, projects, sandbox, worker


def stl(tris):
    out = b"\0" * 80 + struct.pack("<I", len(tris))
    for t in tris:
        out += struct.pack("<12fH", 0, 0, 0, *(x for p in t for x in p), 0)
    return out


def tetra(z=0.0):
    a, b, c, d = (0, 0, z), (10, 0, z), (0, 20, z), (0, 0, z + 5)
    return [(a, c, b), (a, b, d), (b, c, d), (c, a, d)]


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    return tmp_path


def scad(monkeypatch, fn):
    calls = []

    def run(cmd, workdir, **kw):
        calls.append(cmd)
        return fn(cmd, Path(workdir))
    monkeypatch.setattr(sandbox, "run", run)
    return calls


def test_measure_and_closed():
    m = D.measure(stl(tetra()))
    assert m["size"] == [10, 20, 5] and m["closed"] and m["triangles"] == 4
    assert not D.measure(stl(tetra()[:3]))["closed"]
    with pytest.raises(ValueError):
        D.measure(b"\0" * 84)


def test_kinds_and_guess(home):
    assert projects.guess_kind("Un soporte para impresora 3D") == "cad"
    assert projects.guess_kind("Investigar baterías para la casa") == "docs"
    assert projects.guess_kind("una web para ver informes") == "static"
    assert projects.guess_kind("Planos de una casa de dos plantas") == projects.guess_kind("Maqueta 3D de mi casa") == "house"
    assert projects.guess_kind("Plan de comidas para la casa") == "static"
    for kind in ("docs", "cad", "house"):
        projects.create(f"Uno {kind}", "", kind)
        assert projects.detail(f"uno-{kind}")["outputs"] == []


def test_a_piece_becomes_a_measured_stl(home, monkeypatch):
    projects.create("Soporte", "", "cad")
    base = projects.path_of("soporte")
    (base / "piezas").mkdir()
    (base / "piezas/base.scad").write_text("cube(1);")

    def ok(cmd, _):
        Path(cmd[cmd.index("-o") + 1]).write_bytes(stl(tetra(3)))
        return sandbox.Result(0, "", "")
    scad(monkeypatch, ok)
    good, lines = worker.verify(str(base), ["piezas/base.scad"], {"role": "dev"}, "soporte")
    assert good and "10 × 20 × 5 mm" in lines[0] and "z=0" in lines[0]
    assert [o["path"] for o in projects.outputs("soporte")] == ["salida/base.stl"]
    # sin cambios en las piezas no se rehace; si se borra la pieza, se va su STL
    calls = scad(monkeypatch, ok)
    assert D.cad(base, ["NOTAS.md"]) == [] and not calls
    (base / "piezas/base.scad").rename(base / "piezas/otra.scad")
    D.cad(base, ["piezas/otra.scad"])
    assert [o["name"] for o in projects.outputs("soporte")] == ["otra.stl"]


def test_broken_piece_and_flat_drawing(home, monkeypatch):
    (home / "piezas").mkdir()
    (home / "piezas/a.scad").write_text("x")
    scad(monkeypatch, lambda *a: sandbox.Result(1, "", "ERROR: Parser error in line 1"))
    ok, lines = D.check(home, "cad", ["piezas/a.scad"])
    assert not ok and "Parser error" in lines[0] and worker.FAILED.search(lines[0])

    def flat(cmd, _):
        out = Path(cmd[cmd.index("-o") + 1])
        if out.suffix == ".stl":
            return sandbox.Result(1, "", "Current top level object is not a 3D object.")
        out.write_text("<svg/>")
        return sandbox.Result(0, "", "")
    scad(monkeypatch, flat)
    ok, _ = D.check(home, "cad", ["piezas/a.scad"])
    assert ok and sorted(f.name for f in (home / "salida").iterdir()) == ["a.dxf", "a.svg"]


def test_reports_need_content_and_working_links(home):
    d = home / "informes"
    d.mkdir()
    (d / "a.md").write_text("# A\n" + "palabra " * 40 + "[x](https://a.org/1) ![f](img/no.png)")
    ok, lines = D.check(home, "docs", ["informes/a.md"])
    assert not ok and "img/no.png" in lines[0]
    (d / "img").mkdir()
    (d / "img/no.png").write_text("x")
    ok, lines = D.check(home, "docs", ["informes/a.md"])
    assert ok and "1 fuentes" in lines[0]
    (d / "a.md").write_text("# A")
    assert not D.check(home, "docs", ["informes/a.md"])[0]


def test_researchers_write_only_in_document_projects():
    assert worker.read_only({"role": "research"}) and not worker.read_only({"role": "research", "writes": True})


def test_download_stays_inside_and_hides_secrets(home):
    projects.create("Info", "", "docs")
    base = projects.path_of("info")
    (base / "informes").mkdir()
    (base / "informes/a.md").write_text("hola")
    (base / ".env").write_text("K=1")
    (base / "lindo.md").symlink_to(base / ".env")
    (home / "afuera.md").write_text("no")
    (base / "informes/fuga.md").symlink_to(home / "afuera.md")
    assert projects.download("info", "informes/a.md").read_text() == "hola"
    for bad in (".env", "lindo.md", ".git/config", "../../../afuera.md", "informes/fuga.md", "informes", "no.md"):
        with pytest.raises(projects.ProjectError):
            projects.download("info", bad)
    assert [o["name"] for o in projects.outputs("info")] == ["a.md"]


_chunk = lambda k, b: struct.pack(">I", len(b)) + k + b + struct.pack(">I", zlib.crc32(k + b))      # noqa: E731
PNG = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)) + _chunk(b"IDAT", zlib.compress(b"\0" * 4)) + _chunk(b"IEND", b"")


def test_report_to_pdf_embeds_only_its_images(home, monkeypatch):
    projects.create("Informe", "", "docs")
    base = projects.path_of("informe")
    (base / "informes/img").mkdir(parents=True)
    (base / "informes/img/a.png").write_bytes(PNG)
    (home / "afuera.png").write_bytes(PNG)
    (base / "informes/a.md").write_text("# Título\n![a](img/a.png) ![b](https://x.org/b.png) ![c](../../../../afuera.png) ![d](img/no.png)")
    calls = []

    def tool(cmd, **k):
        calls.append(k)
        return sandbox.Result(0, "", "", data=b"%PDF-1.4 x")
    monkeypatch.setattr(sandbox, "run_tool", tool)
    monkeypatch.setattr(D, "_pdfs", {})
    assert D.pdf("informe", "informes/a.md").startswith(b"%PDF")
    data = __import__("json").loads(calls[0]["files"]["in.json"])
    assert list(data["images"]) == ["img/a.png"] and data["title"] == "Título"
    D.pdf("informe", "informes/a.md")
    assert len(calls) == 1                                        # descargar y después compartir: se arma una vez
    (base / "informes/a.md").write_text("# Otro título distinto")
    D.pdf("informe", "informes/a.md")
    assert len(calls) == 2
    monkeypatch.setattr(sandbox, "run_tool", lambda *a, **k: sandbox.Result(1, "", "se rompió"))
    (base / "informes/a.md").write_text("# Uno más")
    for bad in ("informes/a.md", "informes/img/a.png", "../../afuera.png", ".env"):
        with pytest.raises(projects.ProjectError):
            D.pdf("informe", bad)


def test_reference_photos(home, monkeypatch):
    import base64
    projects.create("Tapa", "", "cad")
    base = projects.path_of("tapa")
    (base / "a_medias.txt").write_text("otra tarea trabajando")
    b64 = base64.b64encode(PNG).decode()
    assert projects.add_photo("tapa", b64) == "fotos/foto-1.png" and projects.add_photo("tapa", b64) == "fotos/foto-2.png"
    assert projects.detail("tapa")["photos"] == ["fotos/foto-1.png", "fotos/foto-2.png"]
    assert projects.commit_files("tapa", "HEAD") == ["fotos/foto-2.png"]                     # lo de la otra tarea no se toca
    assert "a_medias" in projects._git(base, "status", "--porcelain")
    projects.remove_photo("tapa", "fotos/foto-1.png")
    assert projects.photos("tapa") == ["fotos/foto-2.png"] and projects.add_photo("tapa", b64) == "fotos/foto-3.png"
    for bad in (base64.b64encode(b"<svg onload=x>").decode(), "%%%", ""):
        with pytest.raises(projects.ProjectError):
            projects.add_photo("tapa", bad)
    for bad in ("NOTAS.md", "../x", "fotos/no.png"):
        with pytest.raises(projects.ProjectError):
            projects.remove_photo("tapa", bad)
    card = {"name": "nova", "description": "", "soul": "", "role": "dev"}
    text = worker.build_prompt({"id": "t1", "title": "Tapa", "workspace": str(base)}, card)
    assert "foto-2.png" in text and "mirar" in text
    assert "Fotos de referencia" not in worker.build_prompt({"id": "t1", "title": "x", "workspace": str(home)}, card)


def test_a_pdf_is_seen_page_by_page(home, monkeypatch):
    projects.create("Casa", "", "house")
    base = projects.path_of("casa")
    (base / "salida").mkdir(exist_ok=True)
    (base / "salida/planos.pdf").write_bytes(b"%PDF-1.7 x")
    calls = []

    def run(cmd, *, files=None, take="", **k):
        calls.append(cmd[-1])
        return sandbox.Result(0, "Pages:           2\n", "", data=PNG)
    monkeypatch.setattr(sandbox, "run_tool", run)
    assert D.page("casa", "salida/planos.pdf", 2) == (PNG, 2) == D.page("casa", "salida/planos.pdf", 2) and len(calls) == 1
    assert "-f 2 -l 2" in calls[0]
    monkeypatch.setattr(sandbox, "run_tool", lambda *a, **k: sandbox.Result(1, "", "Syntax Error", data=b""))
    for bad in ("salida/planos.pdf", "AGENTS.md", "../x.pdf"):
        with pytest.raises(projects.ProjectError):
            D.page("casa", bad, 1)
