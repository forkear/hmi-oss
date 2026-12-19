"""Servidor MCP de la HMI: protocolo, claves y permisos por rol."""

import asyncio
import dataclasses

import pytest

from hmi import mcp_server as M


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(M, "settings", dataclasses.replace(M.settings, data_dir=tmp_path))
    M._speaker.update(user="", at=0)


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
    M.set_speaker("leo")
    assert M.role_for(main) == ("leo", "dev")
    assert "proyecto_crear" not in {t.name for t in M.allowed_tools(main)}
    M.set_speaker("ana")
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
