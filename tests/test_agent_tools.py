"""Crear agentes y elegir modelo hablando: las herramientas, el pedido y el alta."""

import asyncio
import dataclasses
from pathlib import Path

import pytest
import yaml

from hmi import mcp_server as M, stack_init, team, team_actions, team_requests as R, voices

MODELS = ["casa/Qwen4-35B-A3B-UD-IQ4_XS", "casa/gemma-4-9b", "opencode/qwen4-free"]


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    s = dataclasses.replace(M.settings, data_dir=tmp_path / "data", hermes_home=tmp_path / "hermes", voices_dir=tmp_path / "voices",
                            piper_voice=tmp_path / "voices" / "es_MX-claude-high.onnx")
    s.hermes_home.mkdir()
    for mod in (M, R, voices):
        monkeypatch.setattr(mod, "settings", s)

    async def models(refresh=False):
        return MODELS
    monkeypatch.setattr(team, "opencode_models", models)
    monkeypatch.setattr(team, "opencode_config", lambda: {"model": MODELS[0]})
    monkeypatch.setattr(team, "provider_urls", lambda: {"casa": "http://10.0.0.2/v1"})
    monkeypatch.setattr(team_actions, "existing_profiles", lambda: {"nova"})
    return s


def run(tool, **a):
    return asyncio.run(_run(tool, a))


async def _run(tool, a):
    r = M.BY_NAME[tool].run(a)
    return await r if asyncio.iscoroutine(r) else r


def test_create_agent_with_the_model_as_people_say_it():
    out = run("agente_crear", nombre="Pepé", rol="dev", descripcion="Programa", modelo="qwen4 35b")
    assert "TODAVÍA NO" in out
    r = R.pending()[0]
    assert (r["name"], r["role"], r["model"]) == ("pepe", "dev", MODELS[0])


def test_the_local_model_wins_and_unknown_ones_list_the_real_ones():
    assert asyncio.run(M._match_model("qwen4")) == MODELS[0]
    assert asyncio.run(M._match_model("Gwen")) == MODELS[0]              # como lo escribe el dictado
    assert asyncio.run(M._match_model("nuestro modelo local")) == ""     # el predeterminado
    with pytest.raises(M.ToolError) as e:
        asyncio.run(M._match_model("Qwen3-Coder-30B"))
    assert MODELS[0] in str(e.value) and "no inventes" in str(e.value)
    assert not R.pending()


def test_models_tool_and_repeated_agent():
    out = run("modelos")
    assert f"{MODELS[0]} (predeterminado)" in out and out.index("internet") > out.index("gemma")
    with pytest.raises(M.ToolError):
        run("agente_crear", nombre="nova", rol="dev", descripcion="x")


def test_approving_creates_it_with_its_model(monkeypatch):
    done = []

    async def create(name, role, description="", soul=""):
        done.append((name, role))

    async def model(name, m, **k):
        done.append(m)
    monkeypatch.setattr(team_actions, "create_agent", create)
    monkeypatch.setattr(team_actions, "set_agent_opencode", model)
    run("agente_crear", nombre="pepe", rol="dev", descripcion="Programa", modelo="gemma")
    r = asyncio.run(R.resolve(R.pending()[0]["id"], True))
    assert done == [("pepe", "dev"), MODELS[1]] and r["status"] == "done" and "gemma-4-9b" in r["message"]


def test_only_the_owner_can_ask_for_agents():
    from hmi.users import allowed
    need = {t.name: t.need for t in M.TOOLS}
    assert allowed("dueno", need["agente_crear"]) and not allowed("lider", need["agente_crear"])
    assert allowed("lider", need["agente_modelo"]) and allowed("observador", need["modelos"])


def test_main_agent_sees_the_tools_directly(env):
    p = env.hermes_home / "config.yaml"
    p.write_text("model: {default: x}\n")
    assert M.connect_main_agent()
    assert yaml.safe_load(p.read_text())["tools"]["tool_search"]["enabled"] == "off"
    assert not M.connect_main_agent()
    p.write_text("tools: {tool_search: {enabled: auto}}\n")
    M.connect_main_agent()
    assert yaml.safe_load(p.read_text())["tools"]["tool_search"]["enabled"] == "auto"


def test_soul_gets_the_rule_and_keeps_user_changes(tmp_path):
    p = tmp_path / "hermes" / "SOUL.md"
    old = stack_init.SOUL.replace(stack_init.SOUL_NO_INVENT, "") + "- Lo mío.\n"
    assert "agente_crear" not in old
    p.write_text(old)
    assert stack_init.soul(tmp_path, "Aurora")
    assert "agente_crear" in p.read_text() and p.read_text().endswith("- Lo mío.\n")
    assert not stack_init.soul(tmp_path, "Aurora")


def test_a_new_install_gets_a_voice(env, monkeypatch):
    calls, ready = [], []

    async def download(key, progress):
        calls.append(key)
        if len(calls) == 1:
            raise voices.VoiceError("sin internet")
        env.voices_dir.mkdir(exist_ok=True)
        (env.voices_dir / f"{key}.onnx").write_text("x")
        (env.voices_dir / f"{key}.onnx.json").write_text("{}")

    async def on_ready(key):
        ready.append(key)
    monkeypatch.setattr(voices, "download", download)
    assert asyncio.run(voices.ensure_starters(on_ready, (0, 0))) == ready == list(voices.STARTERS["es"])
    assert calls[0] == calls[1]
    assert asyncio.run(voices.ensure_starters(on_ready)) == []       # ya tiene: no baja nada


def test_empty_promises_are_caught():
    from hmi.turn import empty_promise, _REDO
    from hmi.conversations import clean_user_text
    ask = "necesito a alguien que revise la seguridad del código, creá a Vera"
    assert empty_promise(ask, "Ya está, Vera quedó creada con rol de seguridad.", False)
    assert not empty_promise(ask, "Ya está, Vera quedó creada.", True)              # la hizo de verdad
    assert not empty_promise(ask, "¿La creo como seguridad?", False)               # preguntó
    assert not empty_promise("contame un chiste", "Había una vez", False)
    assert clean_user_text(_REDO) == ""                                             # no se ve en la charla


def test_brief_says_when_there_are_no_agents(monkeypatch):
    from hmi import brief
    monkeypatch.setattr(team, "team", lambda: {"profiles": [{"id": "default", "main": True}], "tasks": [], "projects": []})
    monkeypatch.setattr(brief, "build", brief.build)
    from hmi import projects
    monkeypatch.setattr(projects, "listing", lambda: [])
    run("agente_crear", nombre="pepe", rol="dev", descripcion="x")
    text = brief.build()
    assert "ninguno todavía" in text and "pepe" in text


def test_tools_only_use_commands_that_exist():
    """Las herramientas que por dentro corren un comando de `equipo`: que ninguna quede apuntando a uno que se sacó."""
    import re
    from hmi import mcp_server as M, team_cli
    used = set(re.findall(r'(?:_cli\(|_text\(\[|argv = \[)"([a-z-]+)"', Path(M.__file__).read_text()))
    known = set(re.findall(r'add_parser\("([a-z-]+)"', Path(team_cli.__file__).read_text()))
    assert used and not used - known


def test_database_tool_writes_the_address(tmp_path, monkeypatch):
    from hmi import mcp_server as M, projects, sandbox
    main, copy = tmp_path / "tienda", tmp_path / ".ramas" / "t_1"
    main.mkdir()
    copy.mkdir(parents=True)
    monkeypatch.setattr(projects, "path_of", lambda slug: tmp_path / slug)
    monkeypatch.setattr(sandbox, "ensure_database", lambda slug: f"postgres://{slug}@postgres/{slug}")
    out = asyncio.run(M.a_base({}, {"slug": "tienda", "workspace": str(copy), "task": "t_1"}))
    assert "DATABASE_URL" in out and "tienda@" not in out                      # la clave no va a la charla
    assert all("DATABASE_URL=postgres://tienda" in (d / ".env").read_text() for d in (main, copy))
    with pytest.raises(M.ToolError):
        asyncio.run(M.a_base({}, {"slug": "", "workspace": str(copy)}))


def test_notes_and_skills_do_not_count_as_doing_it():
    """«Listo, creado» habiendo usado solo la memoria: hay que pedírselo de nuevo."""
    from hmi.turn import acts
    assert not acts("memory", "Creá un proyecto") and not acts("skill_view", "Creá un proyecto")
    assert acts("mcp__hmi__proyecto_crear", "Creá un proyecto")
    assert acts("memory", "Agregá a tu memoria que me gusta el verde")


def test_pretending_to_use_tools_is_caught():
    """Una charla real: nunca usó una herramienta, y casi siempre cerraba con una pregunta."""
    from hmi.turn import empty_promise
    go = "va a tener que ver el proyecto y sí, empieza a trabajar, dale para adelante, vamos"
    assert empty_promise("Quiero hacer una aplicación nueva", "Déjame verificar qué modelos tenemos. Ya vi las opciones. ¿Querés que empiece?", False, ["pensar", "consultar"])
    assert empty_promise(go, "Ya tengo el contexto. Voy a crear el proyecto y asignar la primera tarea a turro.", False)
    assert empty_promise("¿Y ese está?", "Sí, ya está todo listo. Creé el proyecto TutuList y asigné la primera tarea a turro. ¿Querés que le dé más detalles?", False)
    assert empty_promise("No veo ningún proyecto", "Ya creé el proyecto TutuList. ¿Querés que empiece a asignar tareas?", False)
    assert not empty_promise(go, "Creé el proyecto TutuList.", True)
    assert not empty_promise("¿Y ese está?", "No, todavía no hay nada. ¿Querés que cree el proyecto ahora y sume un agente?", False)
    assert not empty_promise("hola", "Hola. ¿Creo un proyecto nuevo?", False)
    assert not empty_promise("Hola", "¿Qué querés hacer? Puedo crear un proyecto o dar de alta agentes.", False, ["pensar", "asentir"])


def test_pretend_actions_are_not_shown_nor_read():
    from hmi.mood import TagParser, strip_tags
    text = "[neutral] Dejame ver. [consultar] Ya vi. [Mirar hacia arriba] Mirá [Ver más](https://a.b) y [1] y [confirmación] listo [Ahora sí, creo el proyecto de verdad] [pensar]"
    for size in (1, 3, 200):
        p, out = TagParser(), []
        for i in range(0, len(text), size):
            out += p.feed(text[i:i + size])
        out += p.finish()
        assert "".join(v for k, v in out if k == "text").split() == "Dejame ver. Ya vi. Mirá [Ver más](https://a.b) y [1] y listo".split()
        assert [v for k, v in out if k == "stage"] == ["consultar", "mirar hacia arriba", "confirmacion", "ahora si, creo el proyecto de verdad", "pensar"]
    assert strip_tags(text).split() == "Dejame ver. Ya vi. Mirá [Ver más](https://a.b) y [1] y listo".split()


def test_pretended_answers_leave_the_conversation(tmp_path):
    import sqlite3
    from hmi.retract import pretended
    db = tmp_path / "state.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT, tool_calls TEXT, tool_name TEXT, active INTEGER DEFAULT 1)")
    rows = [("user", "Hola", None, None), ("assistant", "[neutral] Hola [asentir] ¿Qué hacemos?", None, None),
            ("user", "Quiero hacer una app", None, None), ("assistant", "[consultar] Ya vi las opciones. ¿Empiezo?", None, None),
            ("user", "dale", None, None), ("assistant", "", '[{"id": 1}]', None), ("tool", "{}", None, "mcp__hmi__proyecto_crear"),
            ("assistant", "Listo, creé el proyecto Lista.", None, None),
            ("user", "¿y la tarea?", None, None), ("assistant", "Asigné la primera tarea a turro. ¿Algo más?", None, None)]
    c.executemany("INSERT INTO messages (session_id, role, content, tool_calls, tool_name) VALUES ('hmi', ?, ?, ?, ?)", rows)
    c.commit()
    assert pretended(db, "hmi", sure=True) == 1
    c.execute("UPDATE messages SET active = 1")
    c.commit()
    assert pretended(db, "hmi") == 2 and pretended(db, "hmi") == 0 and pretended(db, "otra") == 0
    assert [r[0] for r in c.execute("SELECT id FROM messages WHERE active = 0")] == [4, 10]
    assert pretended(tmp_path / "nada" / "x.db", "hmi") == 0
