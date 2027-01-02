"""La casa se ordena sola: historial de OpenCode, modelos de voz, y cuidado de no hacerlo con agentes trabajando."""

import asyncio
import sqlite3
import subprocess
import time
from types import SimpleNamespace

import pytest

from hmi import tidy, versions, worker
from hmi.voice import STT, TTS


def base(path, now):
    con = sqlite3.connect(path)
    con.executescript("""CREATE TABLE session (id TEXT, time_updated INTEGER); CREATE TABLE message (id TEXT, session_id TEXT, data TEXT);
        CREATE TABLE part (id TEXT, data TEXT); CREATE TABLE event_sequence (aggregate_id TEXT PRIMARY KEY, seq INTEGER);
        CREATE TABLE event (id TEXT, aggregate_id TEXT, seq INTEGER, type TEXT, data TEXT);""")
    for s, age in (("vieja", 3 * 86400), ("nueva", 60)):
        con.execute("INSERT INTO session VALUES (?, ?)", (s, (now - age) * 1000))
        con.execute("INSERT INTO message VALUES (?, ?, 'hola')", (f"m-{s}", s))
        con.execute("INSERT INTO event_sequence VALUES (?, 19)", (s,))
        con.executemany("INSERT INTO event VALUES (?, ?, ?, 't', ?)", [(f"{s}{i}", s, i, "x" * 20000) for i in range(20)])
    con.commit()
    con.close()


def test_only_the_history_of_old_sessions_goes(tmp_path, monkeypatch):
    db, now = tmp_path / "opencode.db", time.time()
    base(db, now)
    monkeypatch.setattr(tidy, "WORTH", 1000)
    gone, freed = tidy.prune(db, now)
    con = sqlite3.connect(db)
    assert gone == 20 and freed > 300_000
    assert con.execute("SELECT DISTINCT aggregate_id FROM event").fetchall() == [("nueva",)]
    assert con.execute("SELECT count(*) FROM message").fetchone() == (2,)                    # con eso retoma
    assert con.execute("SELECT count(*) FROM event_sequence").fetchone() == (2,)             # con eso sigue la numeración


def test_an_unknown_format_is_left_alone(tmp_path):
    db = tmp_path / "opencode.db"
    con = sqlite3.connect(db)
    con.executescript("CREATE TABLE event (id TEXT); CREATE TABLE session (id TEXT); INSERT INTO event VALUES ('a');")
    con.close()
    assert tidy.prune(db) == (0, 0) and tidy.prune(tmp_path / "no-esta") == (0, 0)


def test_never_while_someone_works(tmp_path, monkeypatch):
    done = []
    monkeypatch.setattr(tidy, "settings", SimpleNamespace(data_dir=tmp_path))
    monkeypatch.setattr(tidy, "prune", lambda p: done.append(p) or (0, 0))
    monkeypatch.setattr(versions, "_db", lambda: tmp_path / "x")
    monkeypatch.setattr(versions, "running", lambda: 1)
    monkeypatch.setattr(worker, "jobs", {"t": 1})
    asyncio.run(tidy.history())
    monkeypatch.setattr(worker, "jobs", {})
    asyncio.run(tidy.history())
    assert done == [] and not tidy.busy
    monkeypatch.setattr(versions, "running", lambda: 0)
    asyncio.run(tidy.history())
    asyncio.run(tidy.history())                                                             # una vez por día
    assert len(done) == 1


def test_agents_at_work_are_seen_before_changing_opencode(monkeypatch):
    seen = []
    monkeypatch.setattr(versions.sandbox, "_docker", lambda: "docker")
    monkeypatch.setattr(subprocess, "run", lambda args, **k: seen.append(args) or SimpleNamespace(stdout="abc\n"))
    assert versions.running() == 1
    monkeypatch.setattr(worker.sandbox if hasattr(worker, "sandbox") else versions.sandbox, "safe_name", lambda s: s)
    name = worker.container_name("nova", "t_12345678")
    assert any(a.startswith("name=") and name.startswith(a[5:]) for a in seen[0])


def test_voices_are_let_go_when_nobody_talks(tmp_path):
    tts, stt = TTS(tmp_path / "v.onnx"), STT("", "es")
    tts._voices["v"], stt._local_model = object(), object()
    tts._used = stt._local_used = time.time()
    assert not asyncio.run(tts.rest()) and not asyncio.run(stt.rest_local())
    tts._used = stt._local_used = time.time() - TTS.IDLE - 1
    assert asyncio.run(tts.rest()) and asyncio.run(stt.rest_local())
    assert not tts._voices and stt._local_model is None


def test_a_cut_answer_teaches_the_next_task(tmp_path, monkeypatch):
    from hmi import effort
    from hmi.config import settings
    monkeypatch.setattr(type(settings), "data_dir", tmp_path, raising=False) if not hasattr(settings, "__dict__") else monkeypatch.setattr("hmi.config.settings", SimpleNamespace(data_dir=tmp_path))
    monkeypatch.setattr(effort, "known", lambda m: {"levels": {"off": {}, "low": {}}, "default": "high"})
    picked = {"nova": ""}
    monkeypatch.setattr(effort, "chosen", lambda a: picked[a])
    assert effort.learned("nova", "s/qwen", "cad") == ""
    effort.learn("s/qwen", "cad", "low")
    assert effort.learned("nova", "s/qwen", "cad") == "low"
    assert effort.learned("nova", "s/qwen", "static") == "" and effort.learned("nova", "otro", "cad") == ""
    picked["nova"] = "high"                                                                 # lo que eligió la persona manda
    assert effort.learned("nova", "s/qwen", "cad") == ""


@pytest.mark.parametrize("said, text, kind", [
    ("cad", "Planos 2D y modelo 3D de una casa de hormigón", "house"), ("cad", "Un soporte para el teléfono", "cad"),
    ("static", "Una web con planos de casas", "static"), (None, "Planos de una casa", "house"), (None, "Un juego", "static")])
def test_a_house_is_not_a_part(monkeypatch, said, text, kind):
    from hmi import members, project_memory, projects, team_cli
    got = []
    monkeypatch.setattr(team_cli, "_subagent_ids", lambda: ["nova"])
    monkeypatch.setattr(projects, "create", lambda n, d, k, **_: got.append(k) or {"name": n, "slug": "x", "path": "/x", "style": ""})
    monkeypatch.setattr(members, "set_members", lambda *a: None)
    monkeypatch.setattr(project_memory, "project_created", lambda *a: None)
    team_cli.cmd_proyecto_nuevo(SimpleNamespace(nombre="x", descripcion=text, tipo=said, equipo=None, prioridades="", fuera="", terminado=""))
    assert got == [kind]
