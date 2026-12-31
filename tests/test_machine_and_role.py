"""Memoria, procesador y temperatura de la máquina; y cambiarle el rol a un agente."""

import asyncio
import dataclasses

import pytest
import yaml

from casa import medir as M
from hmi import crew, team_actions as A, worker


def test_reads_the_machine(tmp_path, monkeypatch):
    monkeypatch.setattr(M, "PROC", tmp_path / "proc")
    monkeypatch.setattr(M, "SYS", tmp_path / "sys")
    monkeypatch.setattr(M, "_last", None)
    monkeypatch.setattr(M.time, "sleep", lambda s: None)
    reloj = [1000.0]
    monkeypatch.setattr(M.time, "monotonic", lambda: reloj[0])
    assert {k: v for k, v in M.status().items() if k != "cores"} == {"memory": {}, "cpu": None, "temp": None}          # nada que leer: no se inventa
    (tmp_path / "proc").mkdir()
    (tmp_path / "proc/meminfo").write_text("MemTotal: 8000000 kB\nMemFree: 100 kB\nMemAvailable: 2000000 kB\n")
    (tmp_path / "proc/stat").write_text("cpu 100 0 100 700 100 0 0 0 0 0\n")
    assert M.memory() == {"total_gb": 8.2, "used_gb": 6.1, "used": 75} and M.cpu() == 0          # recién mirada: nada se movió
    (tmp_path / "proc/stat").write_text("cpu 150 0 150 700 100 0 0 0 0 0\n")
    assert M.cpu() == 0                                                      # dos preguntas seguidas: la misma respuesta
    reloj[0] += 5
    assert M.cpu() == 100                                                    # desde la consulta anterior
    for i, (name, temp) in enumerate([("iwlwifi_1", 99000), ("coretemp", 53000)]):
        d = tmp_path / f"sys/class/hwmon/hwmon{i}"
        d.mkdir(parents=True)
        (d / "name").write_text(name)
        (d / "temp1_input").write_text(str(temp))
    assert M.temperature() == 53                                             # la del procesador, no la del wifi


@pytest.fixture
def agent(tmp_path, monkeypatch):
    s = dataclasses.replace(A.settings, data_dir=tmp_path / "data", hermes_home=tmp_path / "hermes")
    (tmp_path / "data").mkdir()
    (tmp_path / "hermes").mkdir()
    for mod in (A, crew):
        monkeypatch.setattr(mod, "settings", s)
    monkeypatch.setattr(A, "_lead_name", lambda: "Aurora")
    monkeypatch.setattr(A, "existing_profiles", crew.names)
    monkeypatch.setattr(A, "profile_dir", crew.dir_of)
    tasks = []
    monkeypatch.setattr(A, "_tasks_of", lambda name: tasks)
    text = A.SOULS["dev"].replace("{name}", "Orion").replace("{lead}", "Aurora")
    crew.create("orion", "Programa", f"# SOUL.md — orion\n\n{text}", {"default": "qwen"})
    A.store_role("orion", "dev")
    return tasks


def test_role_changes_instructions_and_permissions(agent):
    d = crew.dir_of("orion")
    assert not A.custom_soul("orion", "dev") and not worker.read_only({"role": A.stored_role("orion")})
    A._write_agent_model("orion", "modelos/qwen4.gguf")
    assert not A.custom_soul("orion", "dev")                    # elegir modelo no es tener instrucciones propias
    agent += ["ready", "done"]
    out = asyncio.run(A.set_role("orion", "security"))
    assert "1 tarea" in out and worker.read_only({"role": A.stored_role("orion")})
    assert "seguridad" in (d / "SOUL.md").read_text() and not (d / "SOUL-anterior.md").exists()
    assert A.agent_opencode("orion") == "modelos/qwen4.gguf"
    assert "Programa" != yaml.safe_load((d / "profile.yaml").read_text())["description"]
    assert yaml.safe_load((d / "config.yaml").read_text())["model"]["default"] == "qwen"


def test_own_instructions_are_kept_aside(agent):
    d = crew.dir_of("orion")
    (d / "SOUL.md").write_text("Hablás en verso.")
    assert A.custom_soul("orion", "dev")
    asyncio.run(A.set_role("orion", "writer"))
    assert (d / "SOUL-anterior.md").read_text() == "Hablás en verso." and not A.custom_soul("orion", "writer")


def test_not_while_working_nor_to_an_unknown_role(agent):
    with pytest.raises(A.TeamError):
        asyncio.run(A.set_role("orion", "jefe"))
    agent.append("running")
    with pytest.raises(A.TeamError, match="trabajando"):
        asyncio.run(A.set_role("orion", "security"))
    assert A.stored_role("orion") == "dev"
    from hmi.users import allowed
    assert allowed("dueno", "team_role") and not allowed("lider", "team_role")


def test_own_role_has_name_and_icon(agent):
    from hmi.team import role_of
    with pytest.raises(A.TeamError, match="Especial"):                       # los roles fijos ya tienen los suyos
        A.set_look("orion", "calc", "Cuentas")
    A.store_role("orion", "custom")
    soul = (crew.dir_of("orion") / "SOUL.md").read_text()
    A.set_look("orion", "calc", "  Conta\n bilidad general de la casa ")
    assert A.look_of("orion") == {"icon": "calc", "label": "Conta bilidad general de"}
    assert (crew.dir_of("orion") / "SOUL.md").read_text() == soul and role_of({"id": "orion"}) == "custom"
    A.set_look("orion", "<svg>", "")
    assert A.look_of("orion") == {}                                          # un ícono que no está en la lista no entra


def test_icons_are_the_same_in_the_app_and_the_server():
    import re
    from pathlib import Path
    s = (Path(__file__).parent.parent / "public/js/roles.js").read_text()
    drawn = set(re.findall(r"^  (\w+): '<", s, re.M))
    assert tuple(re.findall(r'\["(\w+)", T\(', s)) == A.ROLE_ICONS and set(A.ROLE_ICONS) <= drawn
    used = dict(re.findall(r'(\w+): "(\w+)"', s.split("ROLE_ICON = {")[1].split("}")[0]))
    assert set(A.ROLES) <= set(used) and set(used.values()) <= drawn
