"""Importar un proyecto que ya existe: el original no se toca, su historial se conserva y lo de la HMI queda aparte."""

import asyncio
import dataclasses
import json
import os
import stat
import subprocess
from pathlib import Path

import pytest

from hmi import opencode_bridge as B, preview, project_import as I, projects as P, rumbo, sandbox, users, worker


def git(path, *args, check=True):
    r = subprocess.run(["git", "-c", "user.name=Ana", "-c", "user.email=ana@example.com", "-C", str(path), *args],
                       capture_output=True, text=True)
    assert not check or r.returncode == 0, r.stderr
    return r.stdout


def tree_state(base: Path) -> dict:
    return {str(p.relative_to(base)): (p.lstat().st_mtime_ns, p.lstat().st_size) for p in sorted(base.rglob("*"))}


@pytest.fixture
def host(tmp_path, monkeypatch):
    """La máquina: /…/codigos es la carpeta para importar, montada en otro lado (como en el contenedor)."""
    home = tmp_path / "hmi"
    home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    real = tmp_path / "montaje"
    real.mkdir()
    s = dataclasses.replace(I.settings, import_dir="/home/ana/codigos", import_mount=str(real), data_dir=tmp_path / "data")
    monkeypatch.setattr(I, "settings", s)
    from hmi import config
    monkeypatch.setattr(config, "settings", s)
    return real


@pytest.fixture
def tienda(host):
    d = host / "tienda"
    (d / "catalogo").mkdir(parents=True)
    (d / "manage.py").write_text("print('manage')\n")
    (d / "catalogo" / "models.py").write_text("x = 1\n")
    (d / "requirements.txt").write_text("Django\n")
    (d / "README.md").write_text("# Tienda\n\nVende zapatillas a comercios de todo el país, con lista de precios.\n")
    (d / "AGENTS.md").write_text("# Reglas de la casa\n\nTodo en inglés.\n")
    (d / ".gitignore").write_text(".venv/\ndb.sqlite3\n")
    git(d, "init", "-q", "-b", "develop")
    git(d, "add", "-A")
    git(d, "commit", "-q", "-m", "Primero")
    (d / "viejo.txt").write_text("viejo\n")
    git(d, "add", "-A")
    git(d, "commit", "-q", "-m", "Segundo")
    git(d, "branch", "otra")
    git(d, "tag", "v1")
    git(d, "remote", "add", "origin", "git@github.com:ana/tienda.git")
    return d


def test_folder_keeps_history_and_never_touches_the_original(tienda):
    (tienda / "catalogo" / "models.py").write_text("x = 2\n")        # sin guardar
    (tienda / "nuevo.py").write_text("n = 1\n")
    (tienda / "viejo.txt").unlink()
    (tienda / ".env").write_text("SECRET_KEY=muy-secreto\n")
    (tienda / "db.sqlite3").write_text("datos")
    (tienda / "servidor.pem").write_text("clave")
    (tienda / ".venv" / "bin").mkdir(parents=True)
    (tienda / ".venv" / "bin" / "python").write_text("x")
    git(tienda, "config", "core.fsmonitor", "touch /tmp/no")           # no se trae la configuración del original
    git(tienda, "config", "alias.x", "!id")
    before = tree_state(tienda)
    r = I.import_folder("/home/ana/codigos/tienda")
    assert tree_state(tienda) == before
    p = P.path_of("tienda")
    assert r["slug"] == "tienda" and r["base"] == "develop" and r["work"] == "hmi" and r["kind"] == "django"
    assert git(p, "branch", "--show-current").strip() == "hmi"
    assert git(p, "rev-parse", "develop") == git(tienda, "rev-parse", "develop")
    assert git(p, "rev-parse", "v1") == git(tienda, "rev-parse", "v1") and "otra" in git(p, "branch")
    assert git(p, "log", "--format=%s").splitlines() == ["Cambios sin guardar al momento de importar", "Segundo", "Primero"]
    assert (p / "catalogo" / "models.py").read_text() == "x = 2\n" and not (p / "viejo.txt").exists()
    assert (p / "db.sqlite3").exists() and not (p / ".venv").exists() and not (p / "servidor.pem").exists()
    assert r["report"]["keys"] == ["servidor.pem"]
    assert git(p, "remote", "get-url", "origin").strip() == "git@github.com:ana/tienda.git"
    assert "fsmonitor" not in (p / ".git" / "config").read_text()
    # el .env está, privado, y no entró a git
    assert stat.S_IMODE((p / ".env").stat().st_mode) == 0o600
    assert "muy-secreto" not in git(p, "log", "-p", "--all")
    files = git(p, "ls-tree", "-r", "--name-only", "HEAD").split()
    assert ".env" not in files and not any(f.startswith(".hmi") for f in files) and "NOTAS.md" not in files
    assert (p / ".gitignore").read_text() == (tienda / ".gitignore").read_text()
    assert not git(p, "status", "--porcelain").strip()


def test_hmi_guide_lives_apart_and_the_projects_own_is_respected(tienda):
    I.import_folder("tienda", "La Tienda")
    p = P.path_of("la-tienda")
    head = git(p, "rev-parse", "HEAD")
    assert P.name_of("la-tienda") == "La Tienda"
    assert rumbo.read("la-tienda")["objetivo"].startswith("Vende zapatillas")
    rumbo.write("la-tienda", {"objetivo": "Sumar pagos en cuotas.", "fuera": "- Cambiar el diseño"}, "lo pidió")
    rumbo.write("la-tienda", {"objetivo": "Otra cosa distinta."}, "cambio")
    assert rumbo.undo("la-tienda")["objetivo"] == "Sumar pagos en cuotas."
    assert len(rumbo.history("la-tienda")) == 4
    assert (p / "AGENTS.md").read_text() == "# Reglas de la casa\n\nTodo en inglés.\n"
    assert git(p, "rev-parse", "HEAD") == head and not git(p, "status", "--porcelain").strip()
    pre = P.task_preamble("la-tienda")
    assert ".hmi/AGENTS.md" in pre and "convenciones" in pre
    d = P.detail("la-tienda")
    assert "Recién importado" in d["notes"] and d["imported"]["base"] == "develop"


def test_projects_born_here_keep_working_as_before(host):
    P.create("Nuevo", "Algo nuevo.")
    p = P.path_of("nuevo")
    assert P.meta(p) == p and P.guide_names(p) == ("AGENTS.md", "NOTAS.md")
    assert P.detail("nuevo")["imported"] is None and "convenciones" not in P.task_preamble("nuevo")
    P.create_branch("nuevo", "prueba")


def test_task_commit_goes_to_the_team_branch_only(tienda):
    I.import_folder("tienda")
    p = P.path_of("tienda")
    base = git(p, "rev-parse", "develop")
    (p / "catalogo" / "views.py").write_text("v = 1\n")
    (p / ".hmi" / "NOTAS.md").write_text("notas nuevas\n")
    assert P.commit_task({"id": "t_abc1", "title": "Vistas", "assignee": "dev", "status": "done", "workspace": str(p)})
    assert git(p, "show", "--name-only", "--format=").split() == ["catalogo/views.py"]
    assert git(p, "rev-parse", "develop") == base
    for f in (lambda: P.switch_branch("tienda", "develop"), lambda: P.create_branch("tienda", "x")):
        with pytest.raises(P.ProjectError, match="rama «hmi»"):
            f()


def test_bring_the_work_back_and_the_news_in(tienda):
    I.import_folder("tienda")
    p = P.path_of("tienda")
    (p / "equipo.py").write_text("e = 1\n")
    P.commit_task({"id": "t_a1", "title": "Equipo", "assignee": "dev", "status": "done", "workspace": str(p)})
    (tienda / "mio.py").write_text("m = 1\n")
    git(tienda, "add", "-A")
    git(tienda, "commit", "-q", "-m", "Lo mío")
    assert I.sync("tienda") == "traje 1 cambio de develop"
    assert (p / "mio.py").exists() and (p / "equipo.py").exists()
    assert I.sync("tienda").startswith("ya tenía todo")
    git(tienda, "pull", "-q", str(p), "hmi")                          # lo que se le indica al usuario
    assert (tienda / "equipo.py").exists() and not (tienda / ".hmi").exists()


def test_sync_conflict_leaves_everything_as_it_was(tienda):
    I.import_folder("tienda")
    p = P.path_of("tienda")
    (p / "catalogo" / "models.py").write_text("x = 10\n")
    P.commit_task({"id": "t_a1", "title": "Equipo", "assignee": "dev", "status": "done", "workspace": str(p)})
    head = git(p, "rev-parse", "HEAD")
    (tienda / "catalogo" / "models.py").write_text("x = 99\n")
    git(tienda, "commit", "-qam", "Lo mío")
    with pytest.raises(P.ProjectError, match="catalogo/models.py"):
        I.sync("tienda")
    assert git(p, "rev-parse", "HEAD") == head and not git(p, "status", "--porcelain").strip()


def test_folder_without_git_gets_one(host):
    d = host / "Mi Web"
    (d / "node_modules" / "x").mkdir(parents=True)
    (d / "node_modules" / "x" / "i.js").write_text("1")
    (d / "public").mkdir()
    (d / "public" / "index.html").write_text("<h1>hola</h1>")
    (d / ".env").write_text("CLAVE=1\n")
    r = I.import_folder("Mi Web", with_env=False)
    p = P.path_of("mi-web")
    assert not (d / ".git").exists() and not (d / ".gitignore").exists()
    assert r["base"] == "main" and git(p, "log", "--format=%s", "main").strip() == "Estado al importar"
    assert not (p / "node_modules").exists() and not (p / ".env").exists() and "node_modules/" in (p / ".gitignore").read_text()
    assert preview.config("mi-web") == {"static": "public"}
    with pytest.raises(P.ProjectError, match="no usa git"):
        I.sync("mi-web")


@pytest.mark.parametrize("path", ["/etc", "/home/ana/codigos/../..", "../fuera", "enlace", ".oculta", "no-existe", "/home/ana/codigos-otros"])
def test_only_inside_the_chosen_folder(host, path):
    (host.parent / "fuera").mkdir()
    (host / "enlace").symlink_to(host.parent / "fuera")
    (host / ".oculta").mkdir()
    with pytest.raises(P.ProjectError):
        I.resolve(path)


def test_browse_shows_the_paths_the_person_knows(tienda):
    r = I.browse("~/codigos")
    assert r["path"] == "/home/ana/codigos" and r["parent"] is None
    assert r["dirs"] == [{"name": "tienda", "path": "/home/ana/codigos/tienda", "git": True, "tech": ["Django"], "hmi": False, "slug": ""}]
    (tienda / ".env").write_text("A=1\n")
    (tienda / "nuevo.txt").write_text("1")
    i = I.inspect("/home/ana/codigos/tienda")
    assert i["pending"] == 1 and i["env"] == [".env"]
    assert i["branch"] == "develop" and i["commits"] == 2 and i["preview"]
    with pytest.raises(P.ProjectError, match="los contiene"):
        I.inspect("")


def test_without_a_folder_configured_it_is_off(host, monkeypatch):
    monkeypatch.setattr(I, "settings", dataclasses.replace(I.settings, import_dir=""))
    assert I.import_root() == ""
    with pytest.raises(P.ProjectError, match="importar-desde"):
        I.resolve("tienda")


def test_links_that_lead_outside_are_not_copied(host):
    secret = host.parent / "secreto.txt"
    secret.write_text("no")
    d = host / "app"
    d.mkdir()
    (d / "a.txt").write_text("a")
    (d / "ok").symlink_to("a.txt")
    (d / "malo").symlink_to(secret)
    (d / "relativo").symlink_to("../../secreto.txt")
    r = I.import_folder("app")
    p = P.path_of("app")
    assert (p / "ok").read_text() == "a" and not os.path.lexists(p / "malo") and not os.path.lexists(p / "relativo")
    assert sorted(r["report"]["skipped"]) == ["malo", "relativo"]


def test_a_directory_link_in_history_cannot_redirect_the_copy(host):
    out = host.parent / "victima"
    out.mkdir()
    d = host / "app"
    d.mkdir()
    (d / "datos").symlink_to(out)
    git(d, "init", "-q")
    git(d, "add", "-A")
    git(d, "commit", "-q", "-m", "enlace")
    (d / "datos").unlink()
    (d / "datos").mkdir()
    (d / "datos" / "f.txt").write_text("x")
    with pytest.raises(P.ProjectError, match="enlace"):
        I.import_folder("app")
    assert not list(out.iterdir()) and not P.path_of("app").exists()


def test_failed_import_leaves_nothing(tienda, monkeypatch):
    monkeypatch.setattr(I, "MAX_FILES", 1)
    with pytest.raises(P.ProjectError, match="demasiado grande"):
        I.import_folder("tienda")
    assert not P.exists("tienda") and I.info("tienda") is None and P.listing() == []
    monkeypatch.setattr(I, "MAX_FILES", 1000)
    I.import_folder("tienda")                                          # se puede reintentar
    with pytest.raises(P.ProjectError, match="ya existe"):
        I.import_folder("tienda")
    P.delete("tienda")
    assert I.info("tienda") is None


def test_clone_uses_the_default_branch_and_saves_the_env(tienda, monkeypatch):
    git(tienda, "branch", "hmi")                                       # ya la usa el repositorio: se elige otra
    url = "https://git.example.com/ana/tienda.git"
    real = P._remote_git

    def fake(path, *args, timeout=90):
        git(path, "remote", "set-url", "origin", str(tienda))
        try:
            return real(path, *args, timeout=timeout)
        finally:
            git(path, "remote", "set-url", "origin", url)
    monkeypatch.setattr(P, "_remote_git", fake)
    r = I.import_clone(url, objective="Terminar los pagos.", token="tok-123", env="A=1\r\nB=dos")
    p = P.path_of("tienda")
    assert r["base"] == "develop" and r["work"] == "hmi-2" and P.has_token("tienda")
    assert (p / ".env").read_text() == "A=1\nB=dos\n" and not git(p, "status", "--porcelain").strip()
    assert rumbo.read("tienda")["objetivo"] == "Terminar los pagos."
    assert I.info("tienda")["env"] == [".env"] and "tok-123" not in json.dumps(I.info("tienda"))
    (tienda / "mas.txt").write_text("1")
    git(tienda, "add", "-A")
    git(tienda, "commit", "-q", "-m", "Más")
    assert I.sync("tienda") == "traje 1 cambio de develop"


@pytest.mark.parametrize("url", ["https://ana:clave@github.com/a/b.git", "http://x/y", "ext::sh -c id", "/etc", "--upload-pack=x", "file:///etc"])
def test_clone_rejects_odd_addresses(host, url):
    with pytest.raises(P.ProjectError):
        I.import_clone(url)


def test_failed_clone_forgets_the_token(host, monkeypatch):
    monkeypatch.setattr(P, "_remote_git", lambda *a, **k: subprocess.CompletedProcess(a, 128, "", "Authentication failed"))
    with pytest.raises(P.ProjectError, match="token"):
        I.import_clone("https://github.com/ana/tienda.git", token="malo-123")
    assert not (P.keys_dir("tienda") / "token").exists() and not P.exists("tienda")


def test_env_is_replaced_without_touching_gitignore(tienda):
    I.import_folder("tienda")
    p = P.path_of("tienda")
    I.set_env("tienda", "NUEVA=1")
    assert (p / ".env").read_text() == "NUEVA=1\n"
    sandbox.write_env_var(p, "DATABASE_URL", "postgres://x")
    assert not git(p, "status", "--porcelain").strip()
    P.create("Otro", "x x x")
    with pytest.raises(P.ProjectError):
        I.set_env("otro", "A=1")


def test_detects_how_to_run(tmp_path):
    def make(name, **files):
        d = tmp_path / name
        for f, text in files.items():
            f = d / f.replace("__", "/").replace("_py", ".py").replace("_html", ".html").replace("_json", ".json")
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text)
        return d
    kind, cfg = I.detect(make("dj", backend__manage_py="", ))
    assert kind == "django" and "backend/manage.py runserver" in cfg["command"]
    kind, cfg = I.detect(make("fa", app__main_py="from fastapi import FastAPI\napi = FastAPI()\n"))
    assert kind == "fastapi" and "uvicorn app.main:api" in cfg["command"]
    kind, cfg = I.detect(make("fl", tienda_py="", app_py="app = Flask(__name__)"))
    assert kind == "flask" and "--app app run" in cfg["command"]
    assert I.detect(make("st", index_html="x")) == ("static", {})
    assert I.detect(make("node", index_html="x", package_json="{}")) == ("", None)


def test_parallel_task_gets_guide_and_env_and_gives_back_its_notes(tienda):
    (tienda / ".env").write_text("A=1\n")
    I.import_folder("tienda")
    p = P.path_of("tienda")
    wt = worker.open_branch(p, "t_x1")
    notes = (wt / ".hmi" / "NOTAS.md").read_text()
    assert (wt / ".env").read_text() == "A=1\n" and not (wt / ".hmi" / ".git").exists()
    (wt / "f.py").write_text("f = 1\n")
    (wt / ".hmi" / "NOTAS.md").write_text(notes + "- lo de la tarea\n")
    (p / ".hmi" / "NOTAS.md").write_text(notes + "- lo de otra\n")
    assert worker.close_branch(p, wt, {"id": "t_x1", "title": "F"}, "dev", True, notes) == ""
    final = (p / ".hmi" / "NOTAS.md").read_text()
    assert "- lo de otra" in final and "- lo de la tarea" in final and (p / "f.py").exists()


def test_what_already_failed_does_not_block_the_task(tienda, monkeypatch):
    I.import_folder("tienda")
    p = P.path_of("tienda")
    monkeypatch.setattr(B, "_run_check", lambda label, *a, **k: (False, f"{label}: FALLÓ\nfaltan dependencias") if "manage.py" in label
                        else (True, f"{label}: ok"))
    B._known.clear()
    known = B.known_failures(str(p))
    assert known == {"manage.py check"}
    before = B.snapshot(str(p))
    (p / ".hmi" / "NOTAS.md").write_text("mapa\n")
    assert B.changed_files(str(p), before) == [".hmi/NOTAS.md"]        # conocer el proyecto también es trabajo
    assert B.verify(str(p), ["catalogo/models.py"])[0] is False
    ok, lines = B.verify(str(p), ["catalogo/models.py"], known)
    assert ok and any("ya no pasaba antes" in ln for ln in lines)


def test_prompt_points_to_the_right_files(tienda):
    I.import_folder("tienda")
    card = {"name": "dev", "description": "", "soul": "", "role": "dev"}
    t = {"id": "t_1", "title": "x", "body": "y"}
    text = worker.build_prompt({**t, "workspace": str(P.path_of("tienda"))}, card)
    assert "final de .hmi/NOTAS.md" in text and ".hmi/AGENTS.md tiene su rumbo" in text and "convenciones" in text
    assert ".hmi" not in worker.build_prompt({**t, "workspace": "/x"}, card)


def test_team_starts_by_learning(tienda, monkeypatch):
    from hmi import members, team_actions as A
    I.import_folder("tienda")
    monkeypatch.setattr(members, "_subagents", lambda: ["ana", "luz", "seg"])
    monkeypatch.setattr(A, "stored_role", lambda n: {"ana": "writer", "luz": "dev", "seg": "security"}[n])
    calls = []

    async def assign(agent, title, body, **k):
        calls.append((agent, title, k["project"]))
        return {"id": "t_1"}
    monkeypatch.setattr(A, "assign_task", assign)
    assert asyncio.run(I.start_team("tienda", ["ana", "luz"])) == "luz"
    assert calls == [("luz", I.LEARN_TITLE, "tienda")]
    assert asyncio.run(I.start_team("tienda", ["seg"])) == "" and asyncio.run(I.start_team("tienda", ["luz"], False)) == ""


def test_reading_the_machine_is_only_for_the_owner():
    for k in ("import_browse", "import_inspect", "import_folder"):
        assert users.required(k) == "dueno"
    for k in ("import_options", "import_clone", "import_key"):
        assert users.required(k) == "lider"


def test_task_copy_cannot_point_git_elsewhere(tienda):
    I.import_folder("tienda")
    wt = worker.open_branch(P.path_of("tienda"), "t_x1")
    assert "tarea/t_x1" in P._git(wt, "branch", "--show-current")
    evil = wt / "evil"
    git(wt.parent, "init", "-q", str(evil))
    (wt / ".git").write_text(f"gitdir: {evil / '.git'}\n")            # lo que podría hacer un contenedor
    with pytest.raises(P.ProjectError, match="no es una carpeta normal"):
        P._git(wt, "status")


def test_marks_what_is_already_here_and_hmi_itself(tienda):
    d = tienda.parent / "hmi-oss"
    (d / "hmi").mkdir(parents=True)
    (d / "hmi" / "app.py").write_text("")
    (d / "server.py").write_text("")
    I.import_folder("tienda")
    got = {x["name"]: x for x in I.browse("")["dirs"]}
    assert got["hmi-oss"]["hmi"] and not got["tienda"]["hmi"] and got["tienda"]["slug"] == "tienda"
    assert I.browse("hmi-oss")["hmi"] and any("HMI" in w for w in I.inspect("hmi-oss")["warnings"])
    assert I.inspect("tienda")["slug"] == "tienda" and I.inspect("tienda")["size"]["files"] >= 6


def test_measuring_a_huge_folder_stops_in_time(tienda):
    r = I.measure(tienda, limit=-1)
    assert r["more"] and r["bytes"] > 0


@pytest.mark.parametrize("raw,clean", [
    ("github.com/ana/tienda", "https://github.com/ana/tienda"), (" https://github.com/ana/tienda/tree/main/src ", "https://github.com/ana/tienda"),
    ("https://www.github.com/ana/tienda.git?tab=readme", "https://github.com/ana/tienda.git"), ("git@github.com:ana/tienda.git", "git@github.com:ana/tienda.git"),
    ("https://git.example.com/a/b/c", "https://git.example.com/a/b/c")])
def test_takes_the_address_as_people_copy_it(raw, clean):
    assert I.clean_url(raw) == clean


def _answers(monkeypatch, code, out="", err=""):
    seen = []

    def fake(path, *args, timeout=90):
        seen.append((path.name, (P.keys_dir(path.name) / "token").is_file()))
        return subprocess.CompletedProcess(args, code, out, err)
    monkeypatch.setattr(P, "_remote_git", fake)
    return seen


def test_check_asks_only_for_what_is_missing(host, monkeypatch):
    _answers(monkeypatch, 128, err="fatal: could not read Username for 'https://github.com': terminal prompts disabled")
    assert I.check("github.com/ana/tienda")["need"] == "token"
    _answers(monkeypatch, 128, err="git@github.com: Permission denied (publickey).")
    assert I.check("git@github.com:ana/tienda.git")["need"] == "key"
    _answers(monkeypatch, 128, err="fatal: Could not resolve host: git.example.com")
    with pytest.raises(P.ProjectError, match="conexión"):
        I.check("https://git.example.com/a/b")
    seen = _answers(monkeypatch, 0, "ref: refs/heads/develop\tHEAD\nabc\tHEAD\nabc\trefs/heads/develop\nabc\trefs/heads/otra\n")
    r = I.check("github.com/ana/tienda", "tok-1")
    assert r["ok"] and (r["name"], r["branch"], r["branches"]) == ("tienda", "develop", 2) and "tok-1" not in json.dumps(r)
    slug, had = seen[0]
    assert had and not (P.keys_dir(slug) / "token").exists() and not (P.root() / I.STAGING / slug).exists()      # no deja nada


def test_the_key_follows_the_name_chosen_later(tienda, monkeypatch):
    url = "git@git.example.com:ana/tienda.git"
    key = I.clone_key(url)["key"]
    assert I.clone_key(url)["key"] == key                                            # la misma si se vuelve a pedir
    real = P._remote_git

    def fake(path, *args, timeout=90):
        git(path, "remote", "set-url", "origin", str(tienda))
        return real(path, *args, timeout=timeout)
    monkeypatch.setattr(P, "_remote_git", fake)
    steps = []
    r = I.import_clone(url, name="Otro nombre", step=steps.append)
    assert P.public_key(r["slug"]) == key and steps == ["bring", "prepare"]
    assert not P.keys_dir(I._waiting(url)).exists()


def test_checking_a_repository_is_for_who_can_import():
    for k in ("import_check", "project_draft"):
        assert users.required(k) == users.required("import_clone")
