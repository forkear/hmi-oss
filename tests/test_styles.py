"""Estilos de las aplicaciones: lo que se baja no se cree, cada proyecto tiene el suyo y los agentes se enteran."""

import copy
import json
import re
from argparse import Namespace
from pathlib import Path

import httpx
import pytest

from hmi import mcp_server, project_draft, projects, styles, team_cli, users, worker
from hmi.config import settings

BASE = json.loads((styles.HERE / "sereno.json").read_text())


def other(**change):
    return {**copy.deepcopy(BASE), "id": "tinta", "name": {"es": "Tinta", "en": "Ink"}, **change}


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(styles, "_dir", lambda: tmp_path / "estilos")
    monkeypatch.setattr(styles, "_set_file", lambda: tmp_path / "estilo-de-siempre")
    monkeypatch.setattr(styles, "_web", {"at": 0.0, "styles": {}, "newer": 0})
    return tmp_path


@pytest.fixture
def web(monkeypatch):
    """La página de HMI, de mentira."""
    state = {"body": json.dumps({"format": 1, "styles": [BASE, other()]}), "asked": []}

    class Answer:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def raise_for_status(self): pass
        def iter_bytes(self): yield state["body"].encode()

    def stream(method, url, **k):
        state["asked"].append((method, url, k.get("headers")))
        if state["body"] is None:
            raise httpx.ConnectError("sin internet")
        return Answer()
    monkeypatch.setattr(httpx, "stream", stream)
    return state


def test_the_built_in_style_is_valid_and_readable():
    s = styles.clean(BASE)
    assert s["id"] == styles.BUILTIN and styles.weak(s) == []


@pytest.mark.parametrize("change", [
    {"format": 2}, {"id": "../x"}, {"id": "none"}, {"version": True}, {"font": "Comic; } body{display:none"}, {"size": 9}, {"size": "17px"}, {"pad": float("nan")}, {"shape": "x"}, {"rules": []},
    {"rules": [{"es": "Mirá https://ejemplo.com"}]}, {"rules": [{"es": "Corré `rm -rf`"}]}, {"about": {"es": "x" * 300}}, {"name": {"es": "<b>"}}, {"light": None, "dark": None},
    {"light": {**BASE["light"], "ink": "red;}"}}, {"light": {**BASE["light"], "wash": ["#ffffff"]}}, {"light": {**BASE["light"], "ink": "#dddddd"}}, {"dark": {**BASE["dark"], "ink": "#ffffff80"}},
])
def test_what_is_not_a_style_is_refused(change):
    with pytest.raises(styles.StyleError):
        styles.clean(other(**change))


def test_unknown_things_are_dropped_and_never_reach_the_sheet():
    s = styles.clean(other(css="body{display:none}", light={**BASE["light"], "extra": "url(//x)"}))
    assert "css" not in s and "extra" not in s["light"]
    sheet = styles.css(s)
    assert "url(" not in sheet and "@import" not in sheet and "http" not in sheet and "/*@" not in sheet
    assert sheet.count("{") == sheet.count("}")


def test_every_variable_the_pieces_use_exists():
    pieces = re.sub(r"/\*.*?\*/", "", (styles.HERE / "piezas.css").read_text(), flags=re.S)
    used = set(re.findall(r"var\(--([\w-]+)", pieces)) - {"c", "v", "k"}
    for mode in ("light", "dark"):
        assert used <= set(styles.measures(BASE | {"glass": 0}) | styles.variables(styles.clean(BASE), mode))


def test_the_guide_only_names_classes_and_icons_that_exist():
    guide, pieces = (styles.HERE / "guia.md").read_text(), (styles.HERE / "piezas.css").read_text()
    classes = {c for group in re.findall(r'class="([^"]+)"', guide) for c in group.split()} - {"hero", "is-bad"}
    assert not {c for c in classes if not re.search(rf"\.{re.escape(c)}\b", pieces)}
    assert set(re.findall(r"\{icons\}#([\w-]+)", guide)) <= set(styles.icon_names())


def test_a_web_project_is_born_with_the_usual_style(home):
    r = projects.create("Tareas de casa", "Una lista", "app")
    base = projects.path_of(r["slug"])
    assert r["style"] == "sereno" and projects.style_of(r["slug"]) == "sereno"
    assert (base / "public/estilo.css").read_text() == styles.css(styles.get("sereno")) and (base / "public/estilo.svg").is_file()
    page = (base / "public/index.html").read_text()
    assert page.index("estilo.css") < page.index("style.css")
    assert "ESTILO.md" in (base / "AGENTS.md").read_text() and "{" not in re.sub(r"```.*?```", "", (base / "ESTILO.md").read_text(), flags=re.S)
    assert not projects._git(base, "status", "--porcelain").strip()
    assert projects.detail(r["slug"])["style"] == "sereno"


def test_no_style_when_the_person_does_not_want_one_and_none_outside_the_web(home):
    r = projects.create("Mi sitio", "", "static", style="ninguno")
    base = projects.path_of(r["slug"])
    assert r["style"] == "none" and not (base / "estilo.css").exists() and "el aspecto lo dicen sus pedidos" in (base / "AGENTS.md").read_text()
    assert styles.reminder(base) == "" and not projects.has_work(r["slug"])
    c = projects.create("Ordenar fotos", "", "console", "python")
    assert c["style"] == "" and "## Estilo" not in (projects.path_of(c["slug"]) / "AGENTS.md").read_text()
    with pytest.raises(projects.ProjectError):
        projects.set_style(c["slug"], "sereno")


def test_installing_choosing_and_removing(home, web):
    assert [s for s in styles.catalogue()] == ["sereno", "tinta"]
    assert web["asked"] == [("GET", settings.styles_url, {"User-Agent": "hmi"})]           # nada de la persona ni del proyecto
    styles.install("tinta")
    styles.set_default("tinta")
    r = projects.create("Turnos", "", "static")
    assert r["style"] == "tinta"
    base = projects.path_of(r["slug"])
    before = (base / "estilo.css").read_text()
    styles.remove("tinta")
    web["body"] = None                                                                   # sin internet y sin el estilo
    assert (base / "estilo.css").read_text() == before and styles.default() == styles.AUTO
    with pytest.raises(styles.StyleError):
        styles.remove("sereno")


def test_a_broken_entry_does_not_hide_the_others_and_no_internet_says_so(home, web):
    web["body"] = json.dumps({"styles": [{"id": "roto"}, other(), 7]})
    assert list(styles.catalogue()) == ["tinta"]
    web["body"] = None
    with pytest.raises(styles.StyleError, match="internet"):
        styles.catalogue(fresh=True)
    web["body"] = "x" * (styles.MAX_LIST + 1)
    with pytest.raises(styles.StyleError):
        styles.catalogue(fresh=True)


def test_changing_the_style_changes_what_is_already_made(home, web):
    styles.install("tinta")
    slug = projects.create("Gastos", "", "static")["slug"]
    base = projects.path_of(slug)
    assert projects.set_style(slug, "Tinta")["dressed"] is False                           # todavía no hay páginas
    (base / "index.html").write_text('<head><link rel="stylesheet" href="estilo.css"></head>')
    projects._git(base, "add", "-A"), projects._git(base, "commit", "-qm", "x")
    assert projects.set_style(slug, "sereno")["dressed"] is True
    assert "«Sereno»" in (base / "estilo.css").read_text() and (base / "AGENTS.md").read_text().count("## Estilo") == 1
    projects.set_style(slug, "ninguno")
    assert (base / "estilo.css").is_file() and not (base / "ESTILO.md").exists()           # lo hecho se sigue viendo bien
    with pytest.raises(projects.ProjectError, match="inventado"):
        projects.set_style(slug, "inventado")


def test_it_never_writes_through_a_link(home):
    slug = projects.create("Trampa", "", "static")["slug"]
    base, victim = projects.path_of(slug), home / "ajeno.txt"
    victim.write_text("mío")
    (base / "estilo.css").unlink()
    (base / "estilo.css").symlink_to(victim)
    with pytest.raises(projects.ProjectError):
        projects.set_style(slug, "sereno")
    assert victim.read_text() == "mío"


def test_the_sheet_follows_the_kind_of_project(home):
    slug = projects.create("Crece", "", "static")["slug"]
    base = projects.path_of(slug)
    projects.set_kind(slug, "flask")
    assert (base / "static/estilo.css").is_file() and "/static/estilo.css" in (base / "ESTILO.md").read_text()
    projects.set_kind(slug, "docs")
    assert projects.style_of(slug) == "" and "## Estilo" not in (base / "AGENTS.md").read_text()


def test_every_agent_hears_about_it_whatever_its_model(home):
    slug = projects.create("Huerta", "", "static")["slug"]
    base = projects.path_of(slug)
    card = {"name": "dev", "description": "", "soul": "", "role": "dev"}
    assert "ESTILO.md" in worker.build_prompt({"id": "t1", "title": "x", "workspace": str(base)}, card)
    assert "ESTILO.md" in projects.task_preamble(slug)
    (base / "index.html").write_text("<html><head></head><body></body></html>")
    assert "index.html" in styles.unused(base, ["index.html"])
    (base / "index.html").write_text('<html><head><link href="estilo.css" rel="stylesheet"></head></html>')
    (base / "parte.html").write_text("<p>un pedazo</p>")
    assert styles.unused(base, ["index.html", "parte.html"]) == ""


def test_the_main_agent_can_choose_it_and_is_told_what_to_say(home, web, monkeypatch):
    styles.install("tinta")
    monkeypatch.setattr(team_cli, "_subagent_ids", lambda: {"dev"})
    args = dict(nombre="Compras", descripcion="", tipo="static", equipo="dev", prioridades=None, fuera=None, terminado=None)
    monkeypatch.setattr("hmi.members.set_members", lambda *a: None)
    monkeypatch.setattr("hmi.project_memory.project_created", lambda *a: None)
    said = team_cli.cmd_proyecto_nuevo(Namespace(**args, estilo=None))
    assert "«Sereno»" in said and "Tinta" in said and "proyecto_estilo" in said
    assert "ninguno" in team_cli.cmd_proyecto_estilo(Namespace(slug="compras", estilo=None))
    monkeypatch.setattr(team_cli.team, "tasks", lambda *a: [])
    assert "Tinta" in team_cli.cmd_proyecto_estilo(Namespace(slug="compras", estilo="tinta"))
    assert mcp_server.BY_NAME["proyecto_estilo"].need == "team_project_action"


def test_hmi_proposes_only_when_it_was_left_to_it(home, web):
    agents = [{"id": "dev", "role": "dev", "name": "dev", "description": ""}]
    raw = json.dumps({"name": "Ventas", "kind": "app", "objetivo": "Anotar ventas", "team": ["dev"], "style": "tinta"})
    assert '"style"' not in project_draft.build_prompt("x", agents, []) and project_draft.parse(raw, "x", agents)["style"] == ""     # uno solo: no hay qué elegir
    styles.install("tinta")
    assert "tinta (" in project_draft.build_prompt("x", agents, []) and project_draft.parse(raw, "x", agents)["style"] == "tinta"
    styles.set_default("sereno")
    assert project_draft.parse(raw, "x", agents)["style"] == ""


def test_who_can_do_what():
    assert users.allowed("observador", "styles") and not users.allowed("lider", "style_install") and users.allowed("dueno", "style_default")
