"""Respaldar, restaurar y actualizar: los scripts de verdad, con un Docker de mentira."""

import os
import shutil
import subprocess
import tarfile
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FAKE = r'''#!/usr/bin/env bash
echo "$*" >> "$FAKE_LOG"
case "$*" in
  *pg_dumpall*) echo "CREATE DATABASE kaka;" ;;
  *"psql -q"*) cat >> "$FAKE_LOG.sql" ;;
  *"ps -q --status running hmi"*) echo abc ;;
  "exec hmi-app python -c"*) [ ! -f "$FAKE_LOG.enferma" ] || exit 1 ;;
  "exec -i hmi-app python -"*) cat "$FAKE_LOG.tareas" 2>/dev/null ;;
  "compose version"*|info*) ;;
esac
exit 0
'''


@pytest.fixture
def hmi(tmp_path):
    """Una copia de los scripts, una HMI con datos y el Docker falso en el PATH."""
    if not shutil.which("bash") or not shutil.which("git"):
        pytest.skip("hacen falta bash y git")
    repo, home, bin_ = tmp_path / "repo", tmp_path / "hmi", tmp_path / "bin"
    shutil.copytree(ROOT / "deploy", repo / "deploy", ignore=shutil.ignore_patterns(".env*"))
    for f in ("hmictl", "VERSION"):
        shutil.copy(ROOT / f, repo / f)
    (repo / "instalar").write_text('#!/bin/bash\n[ ! -f "$FAKE_LOG.instalar_falla" ] || exit 1\necho nuevo > "$(sed -n s/^HMI_HOME=//p deploy/.env)/data/migrado"\n')
    (repo / "instalar").chmod(0o755)
    (repo / "deploy" / "construir.sh").write_text("#!/bin/bash\nexit 0\n")
    for d in ("data", "hermes", "equipo/proyectos/kaka/.venv", ".cache", "sandbox/cache", "sandbox/opencode", "voices"):
        (home / d).mkdir(parents=True)
    (home / "data" / "users.json").write_text("original")
    (home / "equipo/proyectos/kaka/game.js").write_text("juego")
    (home / ".cache" / "grande").write_text("x")
    (home / "equipo/proyectos/kaka/.venv/lib.py").write_text("x")
    (home / "voices/v.onnx").write_text("x")
    (home / "sandbox/opencode/opencode.db").write_text("sesiones")
    (home / "sandbox/pg-admin-password").write_text("clave")
    (repo / "deploy" / ".env").write_text(f"HMI_HOME={home}\nHMI_IMAGE=hmi:0.9.0\nHMI_LANG=es\nHMI_PORT=9999\n")
    bin_.mkdir()
    (bin_ / "docker").write_text(FAKE)
    (bin_ / "docker").chmod(0o755)
    (bin_ / "sleep").write_text("#!/bin/sh\n")
    (bin_ / "sleep").chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "FAKE_LOG": str(tmp_path / "log"), "HMI_SI": "1", "NO_COLOR": "1"}
    for k in ("HMI_HOME", "HMI_LANG", "HMI_RESPALDOS"):
        env.pop(k, None)

    class H:
        pass
    h = H()
    h.repo, h.home, h.backups, h.log = repo, home, tmp_path / "hmi-respaldos", tmp_path / "log"

    def run(*args, ok=True, **more):
        r = subprocess.run(args, cwd=repo, env={**env, **more}, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        assert (r.returncode == 0) == ok, r.stdout + r.stderr
        return r.stdout + r.stderr
    h.run = run
    h.status = lambda: dict(ln.split("=", 1) for ln in (home / "actualizador/estado").read_text().splitlines())
    return h


def flag(h, name, text=""):
    Path(f"{h.log}.{name}").write_text(text)


def names(b):
    f = next(b.glob("datos.tar.*"))
    data = subprocess.run(["zstd" if f.suffix == ".zst" else "gzip", "-dc", f], capture_output=True, check=True).stdout
    return subprocess.run(["tar", "-tf", "-"], input=data, capture_output=True, check=True).stdout.decode()


@pytest.fixture(params=["zstd", "gzip"])
def packer(request, hmi):
    """Con zstd y en una máquina que no lo tiene."""
    if request.param == "zstd" and not shutil.which("zstd"):
        pytest.skip("sin zstd")
    if request.param == "gzip":
        only = hmi.home.parent / "sin-zstd"
        only.mkdir()
        for d in os.environ["PATH"].split(":"):
            for p in Path(d).glob("*") if Path(d).is_dir() else ():
                if p.name != "zstd" and not (only / p.name).exists():
                    (only / p.name).symlink_to(p)
        run, path = hmi.run, f"{hmi.home.parent / 'bin'}:{only}"
        hmi.run = lambda *a, **k: run(*a, PATH=path, **k)
    return {"zstd": ".zst", "gzip": ".gz"}[request.param]


def test_backup_and_restore_bring_everything_back(hmi, packer):
    hmi.run("./hmictl", "respaldar")
    b = next(hmi.backups.iterdir())
    assert b.stat().st_mode & 0o077 == 0 and hmi.backups.stat().st_mode & 0o077 == 0        # tiene claves
    assert (b / f"datos.tar{packer}").exists()
    inside = names(b)
    assert all(x in inside for x in ("game.js", "opencode.db", "pg-admin-password", "users.json"))
    assert not any(x in inside for x in ("grande", ".venv", "v.onnx"))
    assert abs(int((hmi.home / "actualizador/completo").read_text()) - time.time()) < 60
    assert b.name in hmi.run("./hmictl", "respaldos")
    (hmi.home / "data/users.json").write_text("roto")
    with open(hmi.repo / "deploy/.env", "a") as f:
        f.write("HMI_COMMIT=nuevo\n")
    shutil.rmtree(hmi.home / "equipo")
    hmi.run("./hmictl", "restaurar", b.name)
    assert (hmi.home / "data/users.json").read_text() == "original"
    assert (hmi.home / "equipo/proyectos/kaka/game.js").exists() and (hmi.home / ".cache/grande").exists()
    assert (hmi.home / "voices/v.onnx").exists()
    assert (hmi.home / "actualizador").is_dir() and hmi.home.stat().st_mode & 0o077 == 0
    assert "HMI_COMMIT=nuevo" in (hmi.repo / "deploy/.env").read_text()
    assert "CREATE DATABASE kaka" in Path(f"{hmi.log}.sql").read_text()
    old = next(p for p in hmi.home.parent.iterdir() if p.name.startswith("hmi-antes-"))
    assert (old / "data/users.json").read_text() == "roto"                                  # lo de ahora no se pierde


def test_backup_waits_for_running_tasks_and_restore_checks_the_name(hmi):
    flag(hmi, "tareas", "2")
    assert "2 tarea" in hmi.run("./hmictl", "respaldar", ok=False)
    assert not hmi.backups.exists()
    hmi.run("./hmictl", "restaurar", "../../etc", ok=False)
    assert (hmi.home / "data/users.json").exists()


def test_a_damaged_backup_touches_nothing(hmi):
    hmi.run("./hmictl", "respaldar")
    b = next(hmi.backups.iterdir())
    next(b.glob("datos.tar.*")).write_bytes(b"nada")
    assert "no toqué nada" in hmi.run("./hmictl", "restaurar", b.name, ok=False)
    assert (hmi.home / "data/users.json").read_text() == "original"


def test_update_saves_a_backup_first(hmi):
    hmi.run("deploy/actualizar.sh")
    b = next(hmi.backups.iterdir())
    assert b.name.endswith("-auto") and hmi.status()["situacion"] == "listo" and hmi.status()["respaldo"] == b.name
    assert (hmi.home / "data/migrado").exists()
    assert (hmi.home / "actualizador/completo").read_text() == "0\n"          # la rápida no cuenta como completa


def test_quick_backup_leaves_the_projects_as_they_are_now(hmi):
    hmi.run("deploy/actualizar.sh")
    b = next(hmi.backups.iterdir())
    inside = names(b)
    assert "users.json" in inside and "pg-admin-password" in inside
    assert not any(x in inside for x in ("equipo", "voices", "grande", "sandbox/cache"))
    assert "sin los proyectos" in hmi.run("./hmictl", "respaldos")
    (hmi.home / "data/users.json").write_text("roto")
    (hmi.home / "equipo/proyectos/kaka/game.js").write_text("juego mejorado")
    (hmi.home / "sandbox/opencode/nueva").write_text("x")
    Path(f"{hmi.log}.sql").unlink(missing_ok=True)
    hmi.run("./hmictl", "restaurar", b.name)
    assert (hmi.home / "data/users.json").read_text() == "original" and not (hmi.home / "data/migrado").exists()
    assert (hmi.home / "equipo/proyectos/kaka/game.js").read_text() == "juego mejorado"
    assert all((hmi.home / p).exists() for p in ("voices/v.onnx", ".cache/grande", "sandbox/cache", "sandbox/opencode/opencode.db",
                                                 "sandbox/pg-admin-password", "equipo/proyectos/kaka/.venv/lib.py"))
    assert not Path(f"{hmi.log}.sql").exists()                                  # sus bases tampoco se tocan


def test_quick_backup_takes_opencode_only_when_its_version_changes(hmi):
    git(hmi.repo, "init", "-q")
    git(hmi.repo, "add", "deploy/versions")
    git(hmi.repo, "commit", "-qm", "x")
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=hmi.repo, capture_output=True, text=True).stdout
    with open(hmi.repo / "deploy/.env", "a") as f:
        f.write(f"HMI_COMMIT={head}\n")
    hmi.run("deploy/respaldo.sh", "crear", "-auto")
    first = next(hmi.backups.iterdir())
    assert "opencode.db" not in names(first)
    shutil.rmtree(first)
    v = hmi.repo / "deploy/versions"
    v.write_text(v.read_text().replace("OPENCODE_VERSION=", "OPENCODE_VERSION=9"))
    hmi.run("deploy/respaldo.sh", "crear", "-auto")
    assert "opencode.db" in names(next(hmi.backups.iterdir()))


def test_restores_backups_made_before_quick_ones_existed(hmi):
    old = hmi.backups / "hmi-20260101-000000-auto"
    old.mkdir(parents=True)
    with tarfile.open(old / "datos.tar.gz", "w:gz") as t:
        t.add(hmi.home, ".")
    (old / "info").write_text(f"carpeta={hmi.home}\nversion=0.9.0\n")
    shutil.copy(hmi.repo / "deploy/.env", old / "env")
    subprocess.run(f"echo 'CREATE DATABASE kaka;' | gzip > '{old}/postgres.sql.gz'", shell=True, check=True)
    (hmi.home / "equipo/proyectos/kaka/game.js").write_text("otro")
    hmi.run("./hmictl", "restaurar", old.name)
    assert (hmi.home / "equipo/proyectos/kaka/game.js").read_text() == "juego"


@pytest.mark.parametrize("how", ["instalar_falla", "enferma"])
def test_failed_update_goes_back_to_images_and_data(hmi, how):
    flag(hmi, how)
    hmi.run("deploy/actualizar.sh", ok=False)
    assert hmi.status()["situacion"] == "fallo"
    assert (hmi.home / "data/users.json").read_text() == "original" and not (hmi.home / "data/migrado").exists()
    log = hmi.log.read_text()
    assert "tag hmi:0.9.0 hmi:anterior" in log and "tag hmi:anterior hmi:0.9.0" in log
    assert "HMI_PORT=9999" in (hmi.repo / "deploy/.env").read_text()


def test_only_automatic_backups_are_rotated(hmi):
    hmi.backups.mkdir()
    for n in ("hmi-20260101-000000", *(f"hmi-2026010{i}-000000-auto" for i in range(1, 6))):
        (hmi.backups / n).mkdir()
    hmi.run("deploy/respaldo.sh", "crear", "-auto")
    left = sorted(p.name for p in hmi.backups.iterdir())
    assert "hmi-20260101-000000" in left and sum(n.endswith("-auto") for n in left) == 3


def test_the_last_full_backup_is_never_rotated(hmi):
    for i in range(1, 6):
        d = hmi.backups / f"hmi-2026010{i}-000000-auto"
        d.mkdir(parents=True)
        (d / "info").write_text("fecha=1766600000\n" + ("tipo=rapido\n" if i > 1 else ""))
    hmi.run("deploy/respaldo.sh", "crear", "-auto")
    left = sorted(p.name for p in hmi.backups.iterdir())
    assert left[0] == "hmi-20260101-000000-auto" and len(left) == 4
    assert (hmi.home / "actualizador/completo").read_text().strip() == "1766600000"


# ---------------------------------------------------------------- pedidos de la app

def git(cwd, *a):
    subprocess.run(["git", "-c", "user.name=x", "-c", "user.email=x@x", *a], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def linked(hmi, tmp_path):
    """El repo sigue a un «GitHub» de mentira que tiene un cambio nuevo."""
    git(hmi.repo, "init", "-q", "-b", "main")
    (hmi.repo / ".gitignore").write_text("deploy/.env\ndeploy/.env.*\n")
    git(hmi.repo, "add", "-A")
    git(hmi.repo, "commit", "-qm", "base")
    git(tmp_path, "clone", "-q", "--bare", str(hmi.repo), "hub.git")
    git(hmi.repo, "remote", "add", "origin", str(tmp_path / "hub.git"))
    git(hmi.repo, "fetch", "-q")
    git(hmi.repo, "branch", "-q", "-u", "origin/main")
    git(tmp_path, "clone", "-q", str(tmp_path / "hub.git"), "otro")
    (tmp_path / "otro/VERSION").write_text("0.9.1")
    git(tmp_path / "otro", "commit", "-qam", "Arreglo nuevo")
    git(tmp_path / "otro", "push", "-q")
    (hmi.home / "actualizador").mkdir()
    hmi.ask = lambda w: (hmi.home / "actualizador/pedido").write_text(w)
    return hmi


@pytest.mark.skipif(not shutil.which("flock"), reason="sin flock (Mac)")
class TestService:
    def test_looks_for_new_versions_without_installing(self, linked):
        linked.run("deploy/actualizador.sh")
        s = linked.status()
        assert (s["situacion"], s["cambio"]) == ("hay", "Arreglo nuevo") and not linked.backups.exists()
        assert (linked.repo / "VERSION").read_text().strip() != "0.9.1"

    def test_installs_when_asked(self, linked):
        linked.ask("actualizar\n")
        linked.run("deploy/actualizador.sh")
        assert linked.status()["situacion"] == "listo" and (linked.repo / "VERSION").read_text() == "0.9.1"
        assert not (linked.home / "actualizador/pedido").exists() and any(linked.backups.iterdir())

    @pytest.mark.parametrize("word,does", [("hermes", "actualizar"), ("hermes-volver", "volver")])
    def test_hermes_when_asked(self, linked, word, does):
        (linked.repo / "deploy/hermes.sh").write_text('#!/bin/bash\necho "$@" > "$FAKE_LOG.hermes"\nexit 3\n')
        linked.ask(word)
        linked.run("deploy/actualizador.sh", ok=False)
        assert Path(f"{linked.log}.hermes").read_text().strip() == does
        assert linked.status()["situacion"] == "hay" and not (linked.home / "actualizador/pedido").exists()

    @pytest.mark.parametrize("word", ["hermes v1", "$(touch /tmp/x)", "actualizar; rm -rf /", "otra", "../actualizar/../x"])
    def test_anything_else_is_ignored(self, linked, word):
        linked.ask(word)
        linked.run("deploy/actualizador.sh")
        assert not linked.backups.exists() and (linked.repo / "VERSION").read_text().strip() != "0.9.1"

    def test_links_planted_by_the_app_are_not_followed(self, linked, tmp_path):
        mine = tmp_path / "bashrc"
        mine.write_text("mío")
        (linked.home / "actualizador/estado").symlink_to(mine)
        (linked.home / "actualizador/pedido").symlink_to(mine)
        linked.run("deploy/actualizador.sh")
        assert mine.read_text() == "mío" and linked.status()["situacion"] == "hay"
        shutil.rmtree(linked.home / "actualizador")
        (tmp_path / "ajena").mkdir()
        (linked.home / "actualizador").symlink_to(tmp_path / "ajena")
        linked.run("deploy/actualizador.sh", ok=False)
        assert not list((tmp_path / "ajena").iterdir())

    def test_local_changes_that_clash_leave_everything_as_it_was(self, linked):
        (linked.repo / "VERSION").write_text("la mía")
        linked.ask("actualizar")
        linked.run("deploy/actualizador.sh", ok=False)
        assert linked.status()["situacion"] == "fallo" and (linked.repo / "VERSION").read_text() == "la mía"


def test_a_fresh_copy_without_settings_can_build(hmi):
    """Recién bajada no hay deploy/.env: el instalador se cortaba ahí, sin decir nada."""
    (hmi.repo / "deploy/.env").unlink()
    shutil.copy(ROOT / "deploy/construir.sh", hmi.repo / "deploy/construir.sh")
    out = hmi.run("deploy/construir.sh", "todo", HMI_HOME=str(hmi.home))
    assert "hmi-sandbox:1" in out


def test_time_zone_of_the_machine(hmi):
    r = subprocess.run(["bash", "-c", ". deploy/lib.sh; zona_horaria"], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0 and (not r.stdout or "\n" not in r.stdout.strip())
    assert (ROOT / "deploy" / "compose.yaml").read_text().count("TZ: ${HMI_TZ:-UTC}") == 2
    assert "set_env HMI_TZ" in (ROOT / "instalar").read_text()


def test_los_comandos_en_ingles_hacen_lo_mismo(hmi):
    hmi.run("./hmictl", "backup", HMI_LANG="en")
    es, en = (hmi.run("./hmictl", c, HMI_LANG="es") for c in ("respaldos", "backups"))
    out = lambda r: getattr(r, "stdout", r)  # noqa: E731
    assert out(es) == out(en) and "hmi-" in out(en)


def test_a_copy_for_another_disk(hmi):
    """La que se lleva copias.sh: lleva lo elegido y la clave, no cómo iba; y al volver queda la configuración de esta máquina."""
    d = hmi.home / "copias"
    d.mkdir()
    for n in ("config", "clave", "estado", "clave-pedido", "hay.json"):
        (d / n).write_text(n)
    name = hmi.repo.parent / "nombre"
    hmi.run("deploy/respaldo.sh", "crear", "-copia", HMI_NOMBRE_EN=str(name))
    n = name.read_text().strip()
    (hmi.home / "data" / "users.json").write_text("roto")
    env = (hmi.repo / "deploy" / ".env").read_text() + "HMI_PORT=1234\n"
    (hmi.repo / "deploy" / ".env").write_text(env)
    hmi.run("deploy/respaldo.sh", "restaurar", n, HMI_MI_ENV="1")
    assert (hmi.home / "data" / "users.json").read_text() == "original" and (hmi.repo / "deploy" / ".env").read_text() == env
    assert sorted(p.name for p in d.iterdir()) == ["clave", "config"]


def test_a_backup_without_a_key_or_a_disk_stops_nothing(hmi):
    d = hmi.home / "copias"
    d.mkdir()
    hmi.run("deploy/copias.sh", "hacer", ok=False)
    assert "paso=sin_clave" in (d / "estado").read_text()
    (d / "clave").write_text("x")
    hmi.run("deploy/copias.sh", "hacer", ok=False)
    assert "situacion=fallo" in (d / "estado").read_text() and "stop hmi" not in (hmi.log.read_text() if hmi.log.exists() else "")
