"""Los proyectos quedan en la memoria de Aurora: mismo formato que sus recuerdos y sin repetirse."""

from datetime import datetime, timezone

import pytest

from hmi import project_memory as M


def _table(home):
    lancedb = pytest.importorskip("lancedb")
    db = lancedb.connect(str(home / "lancedb"))
    row = {"id": "fact_x", "kind": "fact", "content": "algo viejo", "vector": [0.0, 1.0, 0.0],
           "abstract": "", "category": "general", "tags": ["a"], "provenance_turn_ids": [], "session_id": "s",
           "turn_index": 0, "role": "", "user_id": "", "agent_identity": "", "agent_workspace": "hermes",
           "platform": "cli", "source": "remember", "created_at": datetime(2026, 12, 13, tzinfo=timezone.utc),
           "schema_version": 1, "content_hash": "h"}
    db.create_table("memories", [row])
    return db


def test_remember_adds_fact_once(tmp_path):
    db = _table(tmp_path)
    fake = lambda text: [0.5, 0.5, 0.0]                                    # noqa: E731
    assert M.remember("Proyecto «Clima» creado.", tags=["clima"], home=tmp_path, embedder=fake)
    assert not M.remember("proyecto «clima»   creado.", tags=["clima"], home=tmp_path, embedder=fake)   # repetido
    rows = db.open_table("memories").search().where("source = 'equipo'").to_list()
    assert len(rows) == 1
    r = rows[0]
    assert r["kind"] == "fact" and r["category"] == "proyectos" and r["agent_workspace"] == "hermes"
    assert r["content_hash"] == M.content_hash("Proyecto «Clima» creado.") and list(r["tags"]) == ["clima"]


def test_remember_never_raises(tmp_path, monkeypatch):
    from hmi import knowledge
    monkeypatch.setattr(knowledge, "add", lambda *a, **kw: (_ for _ in ()).throw(OSError("disco lleno")))
    assert M.remember("sin memoria", home=tmp_path, embedder=lambda t: [0.0]) is False   # ni LanceDB ni lo que sabemos
    _table(tmp_path)
    def broken(_):
        raise RuntimeError("embeddings caídos")
    assert M.remember("con memoria", home=tmp_path, embedder=broken) is False


def test_forget_project_removes_only_its_facts(tmp_path):
    db = _table(tmp_path)
    fake = lambda text: [0.1, 0.2, 0.3]                                    # noqa: E731
    M.remember("Proyecto del equipo «Minecraft Web» (carpeta ~/equipo/proyectos/minecraft-web).", tags=["minecraft-web"],
               home=tmp_path, embedder=fake)
    M.remember("En el proyecto «Minecraft Web» (minecraft-web), dev terminó la tarea «Mundo».", tags=["minecraft-web"],
               home=tmp_path, embedder=fake)
    M.remember("El usuario quiere que el proyecto Minecraft Web tenga multijugador.", category="general", home=tmp_path, embedder=fake)
    M.remember("Proyecto del equipo «Clima».", tags=["clima"], home=tmp_path, embedder=fake)
    M.remember("Al usuario le gusta jugar Minecraft los domingos.", category="preference", home=tmp_path, embedder=fake)
    assert M.forget_project("minecraft-web", "Minecraft Web", home=tmp_path) == 3
    left = [r["content"] for r in db.open_table("memories").search().limit(50).to_list()]
    assert any("Clima" in c for c in left) and any("domingos" in c for c in left) and "algo viejo" in left
    assert not any("Minecraft Web" in c for c in left)
    assert M.forget_project("no-existe", "No existe", home=tmp_path) == 0
