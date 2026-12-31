"""Proyectos del equipo: carpeta con git compartida, un commit por tarea, AGENTS.md."""

import asyncio
import subprocess
from pathlib import Path

import pytest

from hmi import projects as P
from hmi import team_actions as A


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    return tmp_path


def git(path, *args):
    return subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True).stdout


def test_create_project_with_git_and_notes(home):
    r = P.create("Sokoban Ñandú", "Un juego de cajas.")
    assert r["slug"] == "sokoban-nandu"
    path = home / "equipo" / "proyectos" / "sokoban-nandu"
    assert (path / ".git").is_dir() and (path / ".gitignore").exists()
    notes = (path / "AGENTS.md").read_text()
    assert notes.startswith("# Sokoban Ñandú") and "Un juego de cajas." in notes and "NOTAS.md" in notes
    assert (path / "NOTAS.md").read_text().startswith("# Notas de Sokoban Ñandú")
    assert git(path, "log", "--format=%s").strip() == "Proyecto creado"
    [p] = P.listing()
    assert p["name"] == "Sokoban Ñandú" and p["description"] == "Un juego de cajas." and p["commits"] == 1
    with pytest.raises(P.ProjectError):
        P.create("sokoban ñandú")                   # mismo slug


@pytest.mark.parametrize("bad", ["", "!!", "../x", "a/b"])
def test_bad_names(home, bad):
    with pytest.raises(P.ProjectError):
        P.path_of(bad) if "/" in bad else P.create(bad)


def test_commit_task_only_for_project_workspaces(home):
    P.create("Juego")
    path = home / "equipo" / "proyectos" / "juego"
    task = {"id": "t_abc1", "title": "Más\nniveles", "assignee": "dev", "status": "done",
            "summary": "Agregué 5 niveles", "workspace": str(path)}
    assert P.commit_task(task) is None               # sin cambios, sin commit
    (path / "index.html").write_text("<h1>hola</h1>")
    h = P.commit_task(task)
    assert h and git(path, "log", "-1", "--format=%s").strip() == "t_abc1: Más niveles (dev, hecha)"
    assert "Agregué 5 niveles" in git(path, "log", "-1", "--format=%b")
    assert P.history("juego")[0]["task"] == "t_abc1"
    loose = {**task, "workspace": str(home / "equipo" / "dev" / "suelta")}
    assert P.project_of(loose["workspace"]) is None and P.commit_task(loose) is None


def test_assign_task_in_project_uses_shared_folder(home, monkeypatch):
    P.create("Juego")
    monkeypatch.setattr(A, "existing_profiles", lambda: {"dev"})
    calls = []

    async def fake(*args, timeout=120):
        calls.append(list(args))
        return '{"id": "t_x1"}'

    monkeypatch.setattr(A, "run_hermes", fake)
    r = asyncio.run(A.assign_task("dev", "Más niveles", "Agregá 3", project="juego"))
    assert r["project"] == "juego"
    args = calls[0]
    assert args[args.index("--workspace") + 1] == f"dir:{home / 'equipo' / 'proyectos' / 'juego'}"
    body = args[args.index("--body") + 1]
    assert "NOTAS.md" in body and "No modifiques AGENTS.md" in body and "Agregá 3" in body
    assert "equipo programar" not in body
    assert not (home / "equipo" / "dev").exists()   # no se crea una carpeta por tarea
    with pytest.raises(A.TeamError):
        asyncio.run(A.assign_task("dev", "Otra", "x", project="no-existe"))


def test_archive_flag_lives_in_git_config(home):
    P.create("Archivable")
    assert not P.listing()[0]["archived"]
    P.set_archived("archivable", True)
    assert P.listing()[0]["archived"] and P.is_archived("archivable")
    assert not P._git(P.path_of("archivable"), "status", "--porcelain").strip()     # nada para commitear
    P.set_archived("archivable", False)
    assert not P.is_archived("archivable")


def test_local_remote_is_created_and_push_works(home, tmp_path):
    P.create("Con repo")
    info = P.set_remote("con-repo", str(tmp_path / "git" / "con-repo.git"), autopush=True)
    assert info["kind"] == "local" and info["autopush"]
    assert (tmp_path / "git" / "con-repo.git" / "HEAD").is_file()                   # repositorio bare nuevo
    assert P.test_remote("con-repo").startswith("conexión ok")
    assert P.push("con-repo") == "subido"
    assert P.repo_info("con-repo")["pushed"] > 0
    heads = P._git(tmp_path / "git" / "con-repo.git", "branch", "--list").strip()
    assert "main" in heads
    # después de una tarea: sube solo
    (P.path_of("con-repo") / "x.txt").write_text("hola")
    P.commit_task({"id": "t_abc1", "title": "x", "status": "done", "assignee": "dev",
                   "workspace": str(P.path_of("con-repo"))})
    assert P.autopush("con-repo") == "subido"
    assert P.set_remote("con-repo", "", False)["url"] == ""


def test_remote_url_is_validated(home):
    P.create("Validar")
    for bad in ["ftp://x/y", "rm -rf /", "https://", "github.com/x"]:
        with pytest.raises(P.ProjectError):
            P.set_remote("validar", bad, False)
    assert P.set_remote("validar", "git@github.com:alguien/validar.git", False)["kind"] == "github"


def test_push_error_is_readable(home, tmp_path):
    P.create("Sin acceso")
    P.set_remote("sin-acceso", str(tmp_path / "noexiste.git"), False)
    import shutil
    shutil.rmtree(tmp_path / "noexiste.git")
    with pytest.raises(P.ProjectError, match="repositorio"):
        P.push("sin-acceso")
    assert P.repo_info("sin-acceso")["push_error"]


def test_delete_removes_whole_folder(home):
    P.create("Borrame")
    P.delete("borrame")
    assert not P.path_of("borrame").exists() and P.listing() == []
    with pytest.raises(P.ProjectError):
        P.delete("borrame")


def test_project_key_and_token(home):
    import stat                                                 # data/ es el temporal de conftest
    P.create("Con clave")
    pub = P.generate_key("con-clave")
    assert pub.startswith("ssh-ed25519 ") and pub.endswith("hmi-con-clave")
    key = P.keys_dir("con-clave") / "id_ed25519"
    assert stat.S_IMODE(key.stat().st_mode) == 0o600
    assert P.repo_info("con-clave")["public_key"] == pub
    assert P.generate_key("con-clave") != pub                   # otra clave reemplaza a la anterior
    P.set_token("con-clave", "ghp_abc123")
    tok = P.keys_dir("con-clave") / "token"
    assert stat.S_IMODE(tok.stat().st_mode) == 0o600 and P.repo_info("con-clave")["token"] is True
    with pytest.raises(P.ProjectError):
        P.set_token("con-clave", "con espacios")
    P.set_token("con-clave", "")
    assert not P.has_token("con-clave")
    P.delete_key("con-clave")
    assert P.public_key("con-clave") == ""
    P.generate_key("con-clave")
    P.delete("con-clave")
    assert not P.keys_dir("con-clave").exists()                 # borrar el proyecto borra sus claves


def test_service_help():
    assert P.service_of("git@github.com:a/b.git") == "github"
    assert P.service_of("https://gitlab.miempresa.com/a/b.git") == "gitlab"
    assert P.service_of("ssh://git@gitea.lan:2222/a/b.git") == "gitea"
    assert P.service_of("~/git/b.git") == "otro" and P.service_of("/srv/git/b.git") == "local"


def test_project_kinds(home):
    import json
    r = P.create("Tienda", "Una tienda", kind="django")
    base = P.path_of("tienda")
    assert r["kind"] == "django" and P.listing()[0]["kind"] == "django"
    cfg = json.loads((base / "hmi-preview.json").read_text())
    assert "manage.py migrate" in cfg["setup"] and "$PORT" in cfg["command"]
    assert "db.sqlite3" in (base / ".gitignore").read_text() and "Django" in (base / "requirements.txt").read_text()
    agents = (base / "AGENTS.md").read_text()
    assert "Django + Postgres" in agents and "PostGIS" in agents and "CSRF_TRUSTED_ORIGINS" in agents and "{domain}" not in agents
    assert not git(base, "status", "--porcelain").strip()                     # todo commiteado
    P.create("Pagina")
    assert not (P.path_of("pagina") / "hmi-preview.json").exists() and "localStorage" in (P.path_of("pagina") / "AGENTS.md").read_text()
    with pytest.raises(P.ProjectError):
        P.create("Otra", kind="cobol")


def test_sync_pull_and_branches(home, tmp_path):
    P.create("Sync")
    base = P.path_of("sync")
    remote = tmp_path / "git" / "sync.git"
    P.set_remote("sync", str(remote), False)
    P.push("sync")
    other = tmp_path / "otro"                                        # alguien más trabaja en el repo
    subprocess.run(["git", "clone", "-q", str(remote), str(other)], check=True)
    def other_commit(name, text):
        (other / name).write_text(text)
        subprocess.run(["git", *P.AUTHOR, "-C", str(other), "commit", "-qam", f"otro {name}"] if (other / name).exists() and
                       git(other, "ls-files", name).strip() else ["sh", "-c", f"git -C {other} add {name} && git -c user.name=o -c user.email=o@x -C {other} commit -qm 'otro {name}'"], check=True)
        subprocess.run(["git", "-C", str(other), "push", "-q"], check=True)
    other_commit("remoto.txt", "hola")
    st = P.git_state("sync", fetch=True)
    assert st["behind"] == 1 and st["ahead"] == 0 and st["branch"] == "main"
    assert P.pull("sync").startswith("traje 1")                       # avance directo
    assert (base / "remoto.txt").read_text() == "hola"
    # los dos cambiaron cosas distintas: se acomodan
    other_commit("b.txt", "de allá")
    (base / "a.txt").write_text("de acá")
    git(base, "add", "a.txt"); subprocess.run(["git", *P.AUTHOR, "-C", str(base), "commit", "-qm", "acá"], check=True)
    assert "encima" in P.pull("sync") and (base / "b.txt").exists() and (base / "a.txt").exists()
    # chocan en el mismo archivo: no se toca nada
    other_commit("a.txt", "versión de allá")
    (base / "a.txt").write_text("versión de acá")
    subprocess.run(["git", *P.AUTHOR, "-C", str(base), "commit", "-qam", "acá 2"], check=True)
    head = git(base, "rev-parse", "HEAD")
    with pytest.raises(P.ProjectError, match="chocan en a.txt"):
        P.pull("sync")
    assert git(base, "rev-parse", "HEAD") == head and not git(base, "status", "--porcelain").strip()
    # ramas
    assert P.create_branch("sync", "nueva-funcion") == "nueva-funcion" and P.git_state("sync")["branch"] == "nueva-funcion"
    with pytest.raises(P.ProjectError):
        P.create_branch("sync", "mal..nombre")
    P.switch_branch("sync", "main")
    assert set(P.git_state("sync")["branches"]) == {"main", "nueva-funcion"}


def test_rename_changes_the_name_and_nothing_else(home):
    P.create("Ola Mundo", "Saluda.", "console", "rust")
    base = P.path_of("ola-mundo")
    (base / "main.rs").write_text("fn main() {}")
    before = (base / "AGENTS.md").read_text()
    assert P.rename("ola-mundo", "  # Hola\nMundo ") == ("Ola Mundo", "Hola Mundo")
    assert P.name_of("ola-mundo") == "Hola Mundo" and P.listing()[0]["slug"] == "ola-mundo"
    assert (base / "AGENTS.md").read_text() == before.replace("# Ola Mundo", "# Hola Mundo", 1)
    assert (base / "NOTAS.md").read_text().startswith("# Notas de Hola Mundo\n\n## Estado")
    assert "Ola Mundo → Hola Mundo" in git(base, "log", "-1", "--format=%s")
    assert git(base, "status", "--porcelain").split() == ["??", "main.rs"]           # lo que estaba sin guardar no se mezcla
    count = git(base, "rev-list", "--count", "HEAD")
    P.rename("ola-mundo", "Hola Mundo")                                               # el mismo: no hace nada
    assert git(base, "rev-list", "--count", "HEAD") == count


def test_rename_leaves_notes_an_agent_is_writing(home):
    P.create("Uno", "x")
    notes = P.path_of("uno") / "NOTAS.md"
    notes.write_text(notes.read_text() + "a medio escribir\n")
    P.rename("uno", "Otro nombre")
    assert P.name_of("uno") == "Otro nombre" and notes.read_text().startswith("# Notas de Uno") and "a medio escribir" in notes.read_text()


def test_names_do_not_repeat_and_a_freed_name_can_be_used_again(home):
    P.create("Tienda", "x")
    P.create("Agenda", "x")
    for bad in ("tienda", "", "#", "¡!"):
        with pytest.raises(P.ProjectError):
            P.rename("agenda", bad)
    with pytest.raises(P.ProjectError):
        P.rename("no-esta", "Algo")
    P.rename("agenda", "AGENDA")                                                      # solo mayúsculas: es él mismo
    P.rename("tienda", "Librería")
    with pytest.raises(P.ProjectError):
        P.create("Librería", "x")                                                     # ya hay uno que se llama así
    assert P.create("Tienda", "otra")["slug"] == "tienda-2"                           # la carpeta «tienda» sigue siendo de Librería
    with pytest.raises(P.ProjectError):
        P.create("Tienda", "x")


def test_rename_from_the_app_and_from_the_main_agent(home, monkeypatch):
    from hmi import app, project_memory, team_cli
    seen = []
    monkeypatch.setattr(project_memory, "project_renamed", lambda *a: seen.append(a))
    P.create("Ola", "x")

    async def go():
        out = await app.project_action("ola", "rename", {"name": "Hola"})
        await asyncio.sleep(0.05)
        return out
    assert "Hola" in asyncio.run(go()) and seen == [("Ola", "Hola", "ola")]
    monkeypatch.delenv("HERMES_KANBAN_TASK", raising=False)
    a = team_cli.parser().parse_args(["proyecto-nombre", "ola", "Hola", "gente"])
    assert "Hola gente" in a.fn(a) and P.name_of("ola") == "Hola gente"
    from hmi import users
    assert users.allowed("lider", "team_project_action") and not users.allowed("dev", "team_project_action")
