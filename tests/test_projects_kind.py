from pathlib import Path

from hmi import preview, projects
from hmi import project_import as I


def test_guess_kind_from_description():
    assert projects.guess_kind("Una web hecha con Flask en Python") == "flask"
    assert projects.guess_kind("API con FastAPI") == "fastapi"
    assert projects.guess_kind("panel en Django") == "django"
    assert projects.guess_kind("una página de recetas") == "static"
    assert projects.guess_kind("flasko") == "static"


def _write(base, **files):
    for name, text in files.items():
        f = base / name.replace("__", "/").replace("_py", ".py").replace("_txt", ".txt").replace("_html", ".html").replace("_json", ".json")
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)


def test_detect_server_from_files(tmp_path):
    assert I.detect_server(tmp_path) == ("", {})
    _write(tmp_path, app_py="from flask import Flask\napp = Flask(__name__)\n")
    assert I.detect_server(tmp_path)[0] == "flask"
    _write(tmp_path, manage_py="")
    assert I.detect_server(tmp_path)[0] == "django"


def test_a_static_site_that_gets_a_backend_starts_the_server(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    projects.create("Tienda")
    base = projects.path_of("tienda")
    _write(base, index_html="<h1>vieja</h1>")
    projects.commit_task({"id": "t_1", "title": "Página", "workspace": str(base), "status": "done"})
    assert preview.describe("tienda")["kind"] == "static" and projects._cfg(base, "kind") == "static"
    # la app se arma en un paquete (create_app) y app.py la expone; el index.html de antes sigue en la raíz
    _write(base, app_py="from buscador import create_app\n\napp = create_app()\n", requirements_txt="flask>=3.0")
    (base / "buscador").mkdir()
    (base / "buscador" / "__init__.py").write_text("from flask import Flask\ndef create_app():\n    return Flask(__name__)\n")
    d = preview.describe("tienda")
    assert d["kind"] == "server" and "--app app run" in d["command"]
    projects.commit_task({"id": "t_2", "title": "Backend en Flask", "workspace": str(base), "status": "done"})
    guide = (base / "AGENTS.md").read_text()
    assert projects._cfg(base, "kind") == "flask" and "## Tipo: Flask" in guide and "sin servidor" not in guide
    assert not projects._git(base, "status", "--porcelain").strip()


def test_the_rules_a_person_changed_are_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    projects.create("Mia")
    base = projects.path_of("mia")
    mine = (base / "AGENTS.md").read_text().replace("sin servidor", "a mi manera")
    (base / "AGENTS.md").write_text(mine)
    _write(base, app_py="from flask import Flask\napp = Flask(__name__)\n")
    assert projects.update_kind("mia") == "flask" and (base / "AGENTS.md").read_text() == mine


def test_a_loose_tool_does_not_turn_a_site_into_a_server(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    projects.create("Juego")
    base = projects.path_of("juego")
    _write(base, index_html="x", herramientas__server_py="from flask import Flask\napp = Flask(__name__)\n")
    assert preview.describe("juego")["kind"] == "static"
    (base / "hmi-preview.json").write_text('{"static": "."}')           # y lo que se eligió a mano manda siempre
    _write(base, app_py="from flask import Flask\napp = Flask(__name__)\n")
    assert preview.describe("juego")["kind"] == "static"


def test_the_copy_of_a_task_is_seen_as_it_is_now(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    projects.create("Otra")
    _write(projects.path_of("otra"), index_html="x")
    copy = tmp_path / "copia"
    _write(copy, index_html="x", app_py="from flask import Flask\napp = Flask(__name__)\n")
    assert not preview.config("otra") and preview.config("otra", copy)["detected"] == "flask"


def test_changing_the_type_changes_the_rules_and_keeps_the_work(tmp_path, monkeypatch):
    import pytest
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    projects.create("Casa", "mi casa", "cad")
    base = projects.path_of("casa")
    (base / "piezas").mkdir()
    (base / "piezas" / "casa.scad").write_text("cube(1);")
    (base / "AGENTS.md").write_text((base / "AGENTS.md").read_text() + "\n## Mío\nno tocar\n")
    projects.set_kind("casa", "house")
    guide = (base / "AGENTS.md").read_text()
    assert projects._cfg(base, "kind") == "house" and guide.count("## Tipo:") == 1 and "revisar_casa" in guide
    assert "OpenSCAD en `piezas/`" not in guide and "mi casa" in guide and "## Mío\nno tocar" in guide
    assert (base / "piezas" / "casa.scad").is_file()
    assert "Tipo de proyecto" in projects._git(base, "log", "-1", "--format=%s")
    assert "piezas/" in projects._git(base, "status", "--porcelain")            # lo que estaba sin guardar no se mezcla
    projects.set_kind("casa", "flask")                                          # con servidor: vista previa y datos fuera de git
    assert (base / "hmi-preview.json").is_file() and "db.sqlite3" in (base / ".gitignore").read_text() and "Flask" in (base / "requirements.txt").read_text()
    projects.set_kind("casa", "static")
    assert not (base / "hmi-preview.json").exists() and (base / "requirements.txt").is_file()
    for slug, kind in (("casa", "static"), ("casa", "otro"), ("no-esta", "docs")):
        with pytest.raises(projects.ProjectError):
            projects.set_kind(slug, kind)


def test_the_type_does_not_change_under_a_working_task(tmp_path, monkeypatch):
    import asyncio
    import pytest
    from hmi import app as A
    from hmi.team_actions import TeamError
    done = []
    monkeypatch.setattr(projects, "set_kind", lambda *a: done.append(a) or ("", ""))
    state = {"status": "running", "project": "casa"}
    monkeypatch.setattr(A.team, "tasks", lambda: [state])
    with pytest.raises(TeamError):
        asyncio.run(A.project_action("casa", "kind", {"kind": "house"}))
    state["status"] = "done"
    asyncio.run(A.project_action("casa", "kind", {"kind": "house"}))
    assert done == [("casa", "house")]
