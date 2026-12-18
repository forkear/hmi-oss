"""Panel "Memoria": lectura de MEMORY.md/USER.md y LanceDB, layout 3D, aristas y búsqueda."""

import asyncio
import json
from datetime import datetime, timezone

import numpy as np
import pytest

from hmi import memory
from hmi.memory import MemoryGraph, core_entries, lance_facts, layout, links, recalled_ids, signature


def _home(tmp_path, mem="Uno\n§\nDos", user="Tres"):
    d = tmp_path / "memories"
    d.mkdir()
    (d / "MEMORY.md").write_text(mem)
    (d / "USER.md").write_text(user)
    return tmp_path


def test_core_entries_split_by_section_sign(tmp_path):
    home = _home(tmp_path, mem="Persona: Aurora\n§\nRegla: paths con ~\n§\n", user="Castellano")
    entries = core_entries(home)
    assert [(e["group"], e["text"]) for e in entries] == [
        ("memory", "Persona: Aurora"), ("memory", "Regla: paths con ~"), ("user", "Castellano")]
    assert len({e["id"] for e in entries}) == 3
    assert core_entries(home)[0]["id"] == entries[0]["id"]          # id estable entre lecturas


def test_core_entries_without_files(tmp_path):
    assert core_entries(tmp_path) == []


def test_layout_shapes_and_scale():
    assert layout(np.zeros((0, 8))).shape == (0, 3)
    assert layout(np.ones((1, 8))).tolist() == [[0, 0, 0]]
    rng = np.random.default_rng(1)
    pos = layout(rng.normal(size=(40, 16)))
    assert pos.shape == (40, 3)
    assert np.linalg.norm(pos, axis=1).max() == pytest.approx(1, abs=1e-6)
    assert np.isfinite(pos).all()


def test_layout_separates_duplicates():
    pos = layout(np.array([[1.0, 0, 0], [1.0, 0, 0], [0, 1.0, 0], [0, 0, 1.0]]))
    assert np.linalg.norm(pos[0] - pos[1]) > 0.05


def test_links_join_similar_and_skip_unrelated():
    v = np.array([[1, 0, 0], [0.95, 0.05, 0], [0, 1, 0], [0, 0.97, 0.03], [0, 0, 1]], dtype=float)
    edges = {(a, b) for a, b, _ in links(v)}
    assert (0, 1) in edges and (2, 3) in edges
    assert all(4 not in e for e in edges)                         # sin vecino parecido: queda suelto
    assert links(np.ones((1, 3))) == []


def test_recalled_ids():
    result = json.dumps({"results": [{"id": "fact_a"}, {"id": "fact_b"}, {"x": 1}], "total": 2})
    assert recalled_ids(result) == ["fact_a", "fact_b"]
    assert recalled_ids({"results": [{"id": "fact_c"}]}) == ["fact_c"]
    assert recalled_ids("no es json") == []
    assert recalled_ids(None) == []


def _lance(home, rows):
    lancedb = pytest.importorskip("lancedb")
    db = lancedb.connect(str(home / "lancedb"))
    base = {"category": "general", "tags": [], "session_id": "s", "platform": "cli", "source": "remember",
            "created_at": datetime(2026, 12, 13, tzinfo=timezone.utc), "agent_workspace": "hermes"}
    db.create_table("memories", [{**base, **r} for r in rows])


def test_lance_facts_filters_kind_and_workspace(tmp_path):
    _lance(tmp_path, [
        {"id": "f1", "kind": "fact", "content": "Wallet", "vector": [1.0, 0.0]},
        {"id": "t1", "kind": "turn", "content": "hola", "vector": [0.0, 1.0]},
        {"id": "f2", "kind": "fact", "content": "Otro agente", "vector": [0.5, 0.5], "agent_workspace": "otro"},
    ])
    facts, meta = lance_facts(tmp_path)
    assert [f["id"] for f in facts] == ["f1"]
    assert meta["turns"] == 1
    assert lance_facts(tmp_path / "nada") == ([], {"version": 0, "turns": 0})


class FakeEmbedder:
    """Vectores fijos por palabra clave: no hace falta el servicio real."""
    KEYS = ("wallet", "juego", "familia")

    def __init__(self):
        self.calls = 0

    async def embed(self, texts):
        self.calls += 1
        return [[1.0 if k in t.lower() else 0.01 for k in self.KEYS] for t in texts]

    async def close(self):
        pass


def test_graph_and_search(tmp_path):
    home = _home(tmp_path, mem="Wallet: regla de autorización\n§\nJuego Return 0", user="Familia: Ana y Leo")
    _lance(home, [{"id": "fact_w", "kind": "fact", "content": "Dirección de la wallet", "vector": [1.0, 0.01, 0.01],
                   "category": "wallet"}])

    async def run():
        g = MemoryGraph(home)
        g.embedder = FakeEmbedder()
        graph = await g.graph()
        assert (graph["core"], graph["facts"]) == (3, 1)
        assert graph["groups"] == ["wallet"]
        assert all(len(n["pos"]) == 3 for n in graph["nodes"])
        ids = [n["id"] for n in graph["nodes"]]
        wallet_core = ids[0]
        assert [ids.index(wallet_core), ids.index("fact_w")] in [e[:2] for e in graph["edges"]]
        calls = g.embedder.calls
        assert await g.graph() is graph and g.embedder.calls == calls    # caché: sin cambios no recalcula
        hits = await g.search("la wallet")
        assert {h["id"] for h in hits} == {wallet_core, "fact_w"}
        assert await g.search("   ") == []

    asyncio.run(run())


def test_graph_without_embeddings_service(tmp_path):
    home = _home(tmp_path)

    class Down(FakeEmbedder):
        async def embed(self, texts):
            raise memory.MemoryUnavailable("el servicio de embeddings no responde")

    async def run():
        g = MemoryGraph(home)
        g.embedder = Down()
        graph = await g.graph()
        assert graph["core"] == 3 and graph["edges"] == []
        assert "embeddings" in graph["notice"]
        assert all(len(n["pos"]) == 3 for n in graph["nodes"])

    asyncio.run(run())


def test_signature_changes_when_memory_changes(tmp_path):
    home = _home(tmp_path)
    before = signature(home)
    (home / "memories" / "USER.md").write_text("Otra cosa")
    import os
    os.utime(home / "memories" / "USER.md", ns=(1, 1))
    assert signature(home) != before


def test_memory_event_broadcasts(monkeypatch):
    from hmi import turn
    sent = []

    async def fake_broadcast(msg):
        sent.append(msg)

    monkeypatch.setattr(turn.hub, "broadcast", fake_broadcast)
    result = json.dumps({"results": [{"id": "fact_a"}, {"id": "fact_b"}]})

    async def run():
        await turn.memory_event("lancedb_recall", {"query": "mi jefe"}, result)
        await turn.memory_event("lancedb_recall", {"query": "nada"}, json.dumps({"results": []}))
        await turn.memory_event("lancedb_remember", {"content": "x"}, "{}")
        await turn.memory_event("memory", {"action": "add"}, "{}")
        await turn.memory_event("terminal", {"command": "ls"}, "{}")

    asyncio.run(run())
    assert sent == [{"type": "memory_recall", "query": "mi jefe", "ids": ["fact_a", "fact_b"]},
                    {"type": "memory_changed"}, {"type": "memory_changed"}]


def test_node_lookup_and_start_context(tmp_path):
    home = _home(tmp_path, mem="Wallet: regla de autorización\n§\nJuego Return 0", user="Familia: Ana y Leo")
    _lance(home, [{"id": "fact_w", "kind": "fact", "content": "Dirección de la wallet", "vector": [1.0, 0.01, 0.01],
                   "category": "wallet"}])

    async def run():
        g = MemoryGraph(home)
        g.embedder = FakeEmbedder()
        node, related = await g.node("fact_w")
        assert node["text"] == "Dirección de la wallet"
        assert [r["text"] for r in related] == ["Wallet: regla de autorización"]   # su vecino más parecido
        assert await g.node("no-existe") is None
        ctx = memory.start_context(node, related)
        assert ctx.startswith("[Contexto para vos, no lo repitas") and ctx.endswith("]")
        assert "«Dirección de la wallet»" in ctx and "categoría wallet" in ctx
        assert "- Wallet: regla de autorización" in ctx
        core, _ = await g.node([n["id"] for n in (await g.graph())["nodes"] if n["group"] == "user"][0])
        assert "sobre el usuario" in memory.start_context(core, [])

    asyncio.run(run())
