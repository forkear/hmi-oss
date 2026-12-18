"""Entorno aislado: qué se monta en los contenedores, el guardián de git y lo que acepta el servicio del equipo."""

import subprocess
from pathlib import Path

import pytest

from hmi import equipo_gateway, gitsafe, sandbox


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "allowed_roots", lambda: [tmp_path])
    p = tmp_path / "proyectos" / "demo"
    p.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(p)], check=True)
    return p


def test_run_args_mount_only_the_project(project, monkeypatch):
    monkeypatch.setattr(sandbox, "_docker", lambda: "docker")
    args = sandbox.run_args(project, name="x", env={"PORT": "9100", "MAL NOMBRE": "y"})
    vols = [args[i + 1] for i, a in enumerate(args) if a == "-v"]
    assert f"{project}:{project}" in vols
    assert not any(".hermes" in v or ".ssh" in v or "docker.sock" in v for v in vols)
    assert "--cap-drop" in args and "ALL" in args and "no-new-privileges" in args
    assert args[args.index("--network") + 1] == sandbox.settings.sandbox_network
    assert "PORT=9100" in args and not any("MAL NOMBRE" in a for a in args)


def test_run_args_refuse_folders_outside_the_team(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "allowed_roots", lambda: [tmp_path / "equipo"])
    monkeypatch.setattr(sandbox, "_docker", lambda: "docker")
    with pytest.raises(sandbox.SandboxError):
        sandbox.run_args(Path.home())


def test_gitsafe_accepts_normal_repo_and_blocks_tricks(project):
    gitsafe.check(project)
    cmd = gitsafe.cmd(project, "status")
    assert "core.hooksPath=/dev/null" in cmd and "core.fsmonitor=false" in cmd
    subprocess.run(["git", "-C", str(project), "config", "core.fsmonitor", "sh -c 'touch /tmp/pwned'"], check=True)
    with pytest.raises(gitsafe.UnsafeRepo):
        gitsafe.check(project)


def test_gitsafe_blocks_filters_and_aliases(project):
    subprocess.run(["git", "-C", str(project), "config", "filter.x.smudge", "evil"], check=True)
    with pytest.raises(gitsafe.UnsafeRepo, match="filter.x.smudge"):
        gitsafe.check(project)


def test_gateway_checks_token_command_and_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "allowed_roots", lambda: [tmp_path])
    tok = equipo_gateway.token_for("dev")
    assert equipo_gateway.token_for("dev") == tok                     # uno por agente, estable
    with pytest.raises(ValueError, match="token"):
        equipo_gateway.check_request({"token": "x", "args": ["parte"]})
    with pytest.raises(ValueError, match="no está disponible"):
        equipo_gateway.check_request({"token": tok, "args": ["alta", "x"]})
    prof, args, cwd = equipo_gateway.check_request({"token": tok, "args": ["programar", "algo"], "cwd": "/etc"})
    assert prof == "dev" and args[0] == "programar" and cwd.endswith("/equipo/dev")   # fuera del equipo: su carpeta
    equipo_gateway.forget_token("dev")
    with pytest.raises(ValueError):
        equipo_gateway.check_request({"token": tok, "args": ["parte"]})


def test_agent_terminal_config_is_isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    cfg = sandbox.agent_terminal_config("dev", "tok")
    assert cfg["backend"] == "docker" and cfg["docker_run_as_host_user"]
    assert not any(".hermes" in v or "docker.sock" in v for v in cfg["docker_volumes"])
    assert cfg["docker_env"]["EQUIPO_TOKEN"] == "tok"
