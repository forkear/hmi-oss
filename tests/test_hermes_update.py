"""deploy/hermes.sh con un Docker y un git simulados: qué queda puesto y qué pasa con los datos en cada caso."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DOCKER = r"""#!/usr/bin/env bash
echo "$*" >> "$SIM/docker.log"
case "$*" in
  *"-i hmi-app python -"*) cat >/dev/null; cat "$SIM/tareas" 2>/dev/null ;;
  *hermes_check\ copiar*) mkdir -p "${@: -1}" ;;
  *hermes_check\ probar*) [ ! -e "$SIM/prueba-falla" ] ;;
  "exec hmi-app python -c"*) [ ! -e "$SIM/no-arranca" ] || grep -q "HERMES_REF=v1.0.5" deploy/.env ;;
  *" up -d") echo cambio > "$HMI_CASA/hermes/usado-por-$(sed -n 's/^HERMES_REF=//p' deploy/.env)" ;;
  "image inspect"*) exit 1 ;;
  "images --format"*) printf 'v1.0.5\nv1.0.8\nv1.0.1\n' ;;
esac
"""
GIT = r"""#!/usr/bin/env bash
printf 'aaa\trefs/tags/v1.0.5\nbbb\trefs/tags/v1.0.8\nccc\trefs/tags/v1.0.8^{}\nddd\trefs/tags/v1.0.10-rc1\neee\trefs/tags/canary-v2.0.0\n'
"""


@pytest.fixture
def sim(tmp_path):
    repo, home, bin_ = tmp_path / "repo", tmp_path / "hmi", tmp_path / "bin"
    (repo / "deploy").mkdir(parents=True)
    for f in ("hermes.sh", "lib.sh", "construir.sh"):
        shutil.copy(ROOT / "deploy" / f, repo / "deploy" / f)
    (repo / "deploy" / "versions").write_text("OPENCODE_VERSION=1.0.0\nHERMES_REF=v1.0.5\nHERMES_COMMIT=aaa\n")
    (repo / "deploy" / ".env").write_text(f"HMI_HOME={home}\n")
    (repo / "VERSION").write_text("0.1\n")
    (home / "hermes").mkdir(parents=True)
    (home / "hermes" / "config.yaml").write_text("a: 1")
    (home / "hermes" / "charlas").write_text("las de antes")
    bin_.mkdir()
    for name, text in (("docker", DOCKER), ("git", GIT), ("sleep", "#!/bin/sh\n"),
                       ("df", "#!/bin/sh\necho cabecera\necho x 1 1 99999999 1% /\n")):
        (bin_ / name).write_text(text)
        (bin_ / name).chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "SIM": str(tmp_path), "HMI_CASA": str(home), "HMI_SI": "1"}

    def run(*args):
        r = subprocess.run([str(repo / "deploy" / "hermes.sh"), *args], capture_output=True, text=True, env=env, timeout=120)
        dot = dict(ln.split("=", 1) for ln in (repo / "deploy" / ".env").read_text().splitlines())
        log = (tmp_path / "docker.log").read_text() if (tmp_path / "docker.log").exists() else ""
        return r, dot, log
    run.told = lambda: dict(ln.split("=", 1) for ln in (home / "actualizador/estado-hermes").read_text().splitlines())
    return run, home, tmp_path


def test_update_and_back(sim):
    run, home, _ = sim
    r, env, log = run("actualizar")
    assert r.returncode == 0, r.stdout + r.stderr
    assert env["HERMES_REF"] == "v1.0.8" and env["HERMES_COMMIT"] == "ccc" and env["HERMES_ANTERIOR"] == "v1.0.5"
    assert run.told()["situacion"] == "listo" and run.told()["hermes_anterior"] == "v1.0.5" and "v1.0.8" in run.told()["mensaje"]
    assert "--network none" in log and "rmi hmi-hermes:v1.0.1" in log and "rmi hmi-hermes:v1.0.5" not in log
    (home / "hermes" / "charlas").write_text("con cosas nuevas")
    r, env, _ = run("volver")
    assert r.returncode == 0, r.stdout + r.stderr
    assert env["HERMES_REF"] == "v1.0.5" and "HERMES_ANTERIOR" not in env
    assert (home / "hermes" / "charlas").read_text() == "las de antes"
    assert (home / "respaldos" / "hermes-descartado" / "charlas").read_text() == "con cosas nuevas"
    assert run("volver")[0].returncode == 1


def test_failed_trial_touches_nothing(sim):
    run, home, tmp = sim
    (tmp / "prueba-falla").touch()
    r, env, log = run("actualizar")
    assert r.returncode == 1 and "no pasó la prueba" in r.stderr
    assert "HERMES_REF" not in env and " stop " not in log and not (home / "respaldos" / "prueba-hermes").exists()
    assert run.told()["situacion"] == "fallo" and "no pasó la prueba" in run.told()["mensaje"]


def test_if_it_is_cut_short_the_app_finds_out(sim):
    run, _, tmp = sim
    d = tmp / "bin" / "docker"
    d.write_text(d.read_text().replace('"image inspect"*) exit 1', '"image inspect"*|build*) exit 1'))
    r, env, _ = run("actualizar")
    assert r.returncode and run.told()["situacion"] == "fallo" and "HERMES_REF" not in env


def test_comes_back_alone_if_it_does_not_start(sim):
    run, home, tmp = sim
    (tmp / "no-arranca").touch()
    r, env, _ = run("actualizar")
    assert r.returncode == 1 and "Quedaste en v1.0.5" in r.stderr, r.stdout + r.stderr
    assert env["HERMES_REF"] == "v1.0.5" and (home / "hermes" / "charlas").read_text() == "las de antes"
    assert not (home / "hermes" / "usado-por-v1.0.8").exists()


def test_waits_for_running_tasks(sim):
    run, _, tmp = sim
    (tmp / "tareas").write_text("2\n")
    r, env, log = run("actualizar")
    assert r.returncode == 1 and "2 tarea(s) en curso" in r.stderr and "HERMES_REF" not in env and " stop " not in log


def test_a_newer_hmi_wins_over_an_old_choice(sim):
    run, _, tmp = sim
    run("actualizar", "v1.0.8")
    out = lambda: subprocess.run(["bash", "-c", ". deploy/lib.sh; elegir_hermes; echo $HERMES_REF"], cwd=tmp / "repo",
                                 capture_output=True, text=True).stdout.strip()
    v = tmp / "repo" / "deploy" / "versions"
    v.write_text("HERMES_REF=v1.0.7\nHERMES_COMMIT=x\n")
    assert out() == "v1.0.8"
    v.write_text("HERMES_REF=v1.1.0\nHERMES_COMMIT=y\n")
    assert out() == "v1.1.0"


def test_versions_by_date_are_older_than_the_numbered_ones():
    """Hermes pasó de v2026.9.24 a v1.0.0: ordenando por número, «actualizar» instalaba una de meses atrás."""
    import subprocess
    from pathlib import Path

    from hmi.versions import key
    lib = Path(__file__).resolve().parent.parent
    sh = lambda c: subprocess.run(["bash", "-c", f". deploy/lib.sh; {c}"], cwd=lib, capture_output=True, text=True)  # noqa: E731
    out = sh(r"printf '%s\n' v1.0.8 v2026.9.24 v1.1.1 v2026.10.2 v1.0.10 | ordenar_versiones").stdout.split()
    assert out == ["v2026.9.24", "v2026.10.2", "v1.0.8", "v1.0.10", "v1.1.1"]
    assert sh("mas_nueva v1.0.5 v2026.9.24").returncode == 0 and sh("mas_nueva v2026.9.24 v1.0.5").returncode == 1
    assert key("1.0.0") > key("2026.9.24") and key("1.1.1") > key("1.0.5")


def test_two_tasks_in_one_project_even_if_hermes_says_it_is_busy(monkeypatch):
    """Hermes 1.1.3 no deja tomar una tarea si otra trabaja en la misma carpeta: la HMI le da su propia copia."""
    import asyncio
    from hmi import hermes_py, team_actions, worker
    asked = []

    async def says(text):
        raise team_actions.TeamError(text)
    monkeypatch.setattr(team_actions, "run_hermes", lambda *a, **k: says("cannot claim t_2: the worker of t_1 is still in the same directory (/p)"))
    monkeypatch.setattr(hermes_py, "run", lambda code, *a: asked.append((code, a)) or "Claimed t_2\nWorkspace: /p/x\n")
    assert asyncio.run(worker._claim("t_2")) == "/p/x"
    assert asked == [(hermes_py.CLAIM, ("t_2", str(worker.CLAIM_TTL)))]
    monkeypatch.setattr(team_actions, "run_hermes", lambda *a, **k: says("cannot claim t_2: status=done lock=(none)"))
    with pytest.raises(team_actions.TeamError):
        asyncio.run(worker._claim("t_2"))
    assert len(asked) == 1
