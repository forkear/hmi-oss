"""Servidor MCP de la HMI: protocolo, claves y permisos por rol."""

import asyncio
import dataclasses

import pytest

from hmi import mcp_server as M


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(M, "settings", dataclasses.replace(M.settings, data_dir=tmp_path))
    M._turns.clear()
    M._cut.clear()


def roles(monkeypatch, table):
    from hmi import runtime
    monkeypatch.setattr(runtime.users, "get", lambda u: {"username": u, "role": table[u]} if u in table else None)
    monkeypatch.setattr(runtime.users, "any", lambda: True)


def call(key, method, params=None):
    return asyncio.run(M.handle({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}, key))


def test_initialize_and_keys():
    tok = M.new_key("cuenta", "ana", "Claude")
    key = M.who(tok)
    assert key["owner"] == "ana" and M.who("hmi_falsa") is None
    r = call(key, "initialize", {"protocolVersion": "2025-03-26"})
    assert r["result"]["protocolVersion"] == "2025-03-26" and "tools" in r["result"]["capabilities"]
    assert M.handle.__name__ and asyncio.run(M.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}, key)) is None
    kid = M.keys_of("ana")[0]["id"]
    assert M.revoke("ana", kid) and M.who(tok) is None


def test_tools_follow_the_role(monkeypatch):
    roles(monkeypatch, {"obs": "observador", "lid": "lider"})
    obs = {"kind": "cuenta", "owner": "obs"}
    lid = {"kind": "cuenta", "owner": "lid"}
    names = lambda k: {t["name"] for t in call(k, "tools/list")["result"]["tools"]}  # noqa: E731
    assert "proyectos" in names(obs) and "tarea_asignar" not in names(obs) and "proyecto_crear" not in names(obs)
    assert {"tarea_asignar", "proyecto_crear", "tarea_decidir"} <= names(lid)
    assert "reunion_empezar" not in names(lid)            # solo el agente principal (las voces van a un dispositivo)
    r = call(obs, "tools/call", {"name": "tarea_asignar", "arguments": {"agente": "x", "titulo": "t", "pedido": "p"}})
    assert r["result"]["isError"] and "observador" in r["result"]["content"][0]["text"]


def test_main_agent_acts_with_the_speakers_role(monkeypatch):
    roles(monkeypatch, {"leo": "dev", "ana": "dueno"})
    main = {"kind": "principal", "owner": "principal"}
    M.turn_begin("1", "leo")
    assert M.role_for(main) == ("leo", "dev")
    assert "proyecto_crear" not in {t.name for t in M.allowed_tools(main)}
    M.turn_end("1")
    M.turn_begin("2", "ana")
    assert "proyecto_crear" in {t.name for t in M.allowed_tools(main)}


def test_missing_arguments_and_cli_errors(monkeypatch):
    roles(monkeypatch, {"ana": "dueno"})
    key = {"kind": "cuenta", "owner": "ana"}
    r = call(key, "tools/call", {"name": "tarea_asignar", "arguments": {"agente": "nova"}})
    assert r["result"]["isError"] and "titulo" in r["result"]["content"][0]["text"]
    from hmi import team_cli
    monkeypatch.setattr(team_cli, "run_text", lambda argv: (False, "No se pudo: «juego» no es un agente del equipo"))
    r = call(key, "tools/call", {"name": "tarea_asignar", "arguments": {"agente": "juego", "titulo": "t", "pedido": "p"}})
    assert r["result"]["isError"] and "no es un agente" in r["result"]["content"][0]["text"]


def test_unblock_tool_for_leads_only():
    from hmi import mcp_server as m
    t = m.BY_NAME["tarea_desbloquear"]
    assert t.action == "unblock" and t.need == "team_task"


MAIN = {"kind": "principal", "owner": "principal"}


def refused(r):
    """Se le dice que no, pero nunca como error: Hermes corta las herramientas de todos tras tres seguidos."""
    assert not r.get("isError")
    return r["content"][0]["text"].startswith("NO SE HIZO")


def test_two_people_at_once_never_lend_their_role(monkeypatch):
    """Hermes no dice de qué charla viene un pedido: con un Desarrollador hablando a la vez, el del Dueño no vale."""
    roles(monkeypatch, {"leo": "dev", "ana": "dueno"})
    M.turn_begin("1", "ana")
    assert M.role_for(MAIN) == ("ana", "dueno")
    M.turn_begin("2", "leo")
    M.turn_begin("3", "ana")                       # aunque el último en hablar sea el Dueño
    assert M.role_for(MAIN) == ("leo", "dev")
    r = call(MAIN, "tools/call", {"name": "proyecto_crear", "arguments": {"nombre": "x", "descripcion": "y"}})
    assert refused(r["result"]) and "más de una persona" in r["result"]["content"][0]["text"]
    M.turn_end("2")
    assert M.role_for(MAIN) == ("ana", "dueno")


def test_outside_a_conversation_it_can_only_look(monkeypatch):
    roles(monkeypatch, {"ana": "dueno"})
    assert M.role_for(MAIN) == ("", "observador")
    r = call(MAIN, "tools/call", {"name": "agente_baja", "arguments": {"nombre": "x"}})
    assert refused(r["result"]) and "Fuera de una charla" in r["result"]["content"][0]["text"]
    assert "agente_baja" in {t["name"] for t in call(MAIN, "tools/list")["result"]["tools"]}      # Hermes la pide al arrancar


@pytest.mark.parametrize("role, command, ok", [
    ("observador", "parte", True), ("observador", "flujo tienda", True), ("dev", "flujo tienda --apagar", False),
    ("dev", "detener t_1234", False), ("lider", "detener t_1234", True), ("lider", "memoria --opencode 64K", False),
    ("dueno", "memoria --opencode 64K", True), ("dev", "tarea nova --titulo x --pedido y", False),
    ("lider", "alta x --rol dev", False), ("dev", "reuniones tienda --apagar", False), ("lider", "nombre Otra", False),
    ("dev", "persona ana", False), ("dev", "persona leo", True), ("dev", "nodos --declarar http://x --sesiones 9", False),
])
def test_commands_need_the_same_role_as_the_button(monkeypatch, role, command, ok):
    roles(monkeypatch, {"leo": role, "ana": "dueno"})

    async def text(argv):
        return "hecho"
    monkeypatch.setattr(M, "_text", text)
    M.turn_begin("1", "leo")
    r = call(MAIN, "tools/call", {"name": "equipo", "arguments": {"comando": command}})["result"]
    assert refused(r) is not ok, r


def test_every_command_has_its_permission():
    """Un comando nuevo sin anotar queda solo para el Dueño: que sea a propósito."""
    import argparse
    from hmi.team_cli import parser
    subs = next(a for a in parser()._actions if isinstance(a, argparse._SubParsersAction)).choices
    for name in subs:
        assert M.command_needs(argparse.Namespace(cmd=name))[0] != "solo_dueno", name


def test_main_agent_has_no_terminal_and_sees_only_its_folder():
    from pathlib import Path

    import yaml

    from hmi import stack_init as S
    cfg = {"agent": {"disabled_toolsets": ["tts"]}}
    S.limit_tools(cfg, True)
    S.limit_tools(cfg, True)
    off = cfg["agent"]["disabled_toolsets"]
    assert {"tts", "terminal", "file", "code_execution", "cronjob", "session_search"} <= set(off) and len(off) == len(set(off))
    S.limit_tools(cfg, False)
    assert "session_search" not in cfg["agent"]["disabled_toolsets"]
    svc = yaml.safe_load((Path(S.__file__).parent.parent / "deploy" / "compose.yaml").read_text())["services"]["hermes"]
    assert svc["volumes"] == ["${HMI_HOME}/hermes:${HMI_HOME}/hermes"] and not svc["environment"]["DOCKER_HOST"]


def test_installed_instructions_stop_mentioning_the_terminal(tmp_path):
    from hmi import stack_init as S
    f = tmp_path / "hermes" / "SOUL.md"
    f.parent.mkdir()
    f.write_text("""Sos Sofía, la coordinadora de un equipo de agentes de software dentro de la HMI. X

- No programás vos. Los proyectos se crean con `equipo proyecto-nuevo` y el trabajo lo hacen los subagentes con `equipo tarea`. Nunca crees carpetas de proyecto ni escribas código a mano en tu terminal, aunque parezca más rápido: lo que hagas ahí no queda en el proyecto ni lo ve nadie.
- Para cualquier cosa usá (`mcp__hmi__…`) agente_crear plan_proponer. Para lo que no cubren, el comando `/opt/hmi/scripts/equipo` (también `equipo`).
- Si `equipo` da un error, contale. No inventes comandos: `equipo -h` lista los que hay.
- Anotalo con `equipo persona USUARIO --anotar "…"`, antes de responder.
- Algo mío.
""")
    assert S.soul(tmp_path, "Sofía") and not S.soul(tmp_path, "Sofía")
    text = f.read_text()
    assert "scripts/equipo" not in text and "equipo -h" not in text and "--anotar" not in text and "proyecto-nuevo" not in text
    assert "No tenés terminal" in text and "Algo mío" in text and "persona_anotar" in text


def test_a_cut_turn_keeps_counting_for_a_while(monkeypatch):
    """Hermes puede seguir unos segundos después de cortarlo: no puede usar el rol de quien habla después."""
    roles(monkeypatch, {"leo": "dev", "ana": "dueno"})
    M.turn_begin("1", "leo")
    M.turn_end("1", cut=True)
    assert M.role_for(MAIN) == ("", "observador")
    M.turn_begin("2", "ana")
    assert M.role_for(MAIN) == ("leo", "dev")
    now = M.time.time()
    monkeypatch.setattr(M.time, "time", lambda: now + M.CUT_SECONDS + 1)
    assert M.role_for(MAIN) == ("ana", "dueno")


def test_creating_a_project_asks_for_the_team_by_its_field(monkeypatch):
    """El aviso de la terminal (`--equipo`) no le decía a qué campo se refería, y repetía el mismo pedido."""
    from hmi import team_cli
    roles(monkeypatch, {"ana": "dueno"})
    monkeypatch.setattr(team_cli, "_subagent_ids", lambda: {"nova", "iris"})
    sent = []

    async def text(argv):
        sent.append(argv)
        return "hecho"
    monkeypatch.setattr(M, "_text", text)
    M.turn_begin("1", "ana")
    ask = {"nombre": "x", "descripcion": "y"}
    r = call(MAIN, "tools/call", {"name": "proyecto_crear", "arguments": ask})["result"]
    assert refused(r) and '"equipo": ["iris"]' in r["content"][0]["text"] and not sent
    assert not refused(call(MAIN, "tools/call", {"name": "proyecto_crear", "arguments": {**ask, "equipo": ["nova"]}})["result"])
    assert sent[0][-2:] == ["--equipo", "nova"]


def test_agents_never_wait_for_a_permission_nobody_will_give():
    """OpenCode da por rechazado lo que preguntaría y termina ahí la tarea: nada puede quedar en «ask»."""
    import json

    from hmi import worker as W
    p = json.loads(W.run_config("/x", "clave", {"provider": {}})[0]["OPENCODE_CONFIG_CONTENT"])["permission"]
    assert "ask" not in json.dumps(p)
    out = p["external_directory"]
    assert out["/tmp/*"] == "allow" and out["*"] == "deny" and list(out)[0] == "*"        # gana la última que coincide
