"""Olvidar recuerdos: resguardos del núcleo (.md), LanceDB y papelera."""

import threading
import time
from datetime import datetime, timezone

import pytest

from hmi.forget import ENTRY_DELIMITER, ForgetError, Forgetter, core_id, file_lock, parse_entries
from hmi.memory import distinctive_terms

ENTRIES = ["Persona: castellano", "Wallet: regla de autorización", "Paths con ~", "Infra: LLM local"]


def _setup(tmp_path, entries=ENTRIES):
    mem = tmp_path / "home" / "memories"
    mem.mkdir(parents=True)
    (mem / "MEMORY.md").write_text(ENTRY_DELIMITER.join(entries))
    (mem / "USER.md").write_text("Castellano")
    return Forgetter(tmp_path / "home", tmp_path / "trash"), mem / "MEMORY.md"


def test_parse_matches_hermes_rules():
    raw = "  Uno \n§\n\n§\nDos con § adentro\n§\n Tres\n"
    assert parse_entries(raw) == ["Uno", "Dos con § adentro", "Tres"]


def test_forget_core_removes_exactly_one_entry(tmp_path):
    f, path = _setup(tmp_path)
    item = f.forget_core("memory", core_id("memory", ENTRIES[1]))
    assert parse_entries(path.read_text()) == [ENTRIES[0], ENTRIES[2], ENTRIES[3]]
    assert path.read_text() == ENTRY_DELIMITER.join([ENTRIES[0], ENTRIES[2], ENTRIES[3]])
    assert (tmp_path / "trash" / item["files"][0]).read_text() == ENTRY_DELIMITER.join(ENTRIES)   # copia de antes
    assert item["text"] == ENTRIES[1] and item["index"] == 1
    assert (tmp_path / "home" / "memories" / "USER.md").read_text() == "Castellano"            # el otro, intacto
    assert [x["id"] for x in f.listing()] == [item["id"]]


def test_forget_core_refuses_changed_or_missing_entry(tmp_path):
    f, path = _setup(tmp_path)
    before = path.read_text()
    with pytest.raises(ForgetError):
        f.forget_core("memory", core_id("memory", "Wallet: regla de autorizacion"))   # sin tilde: otra huella
    with pytest.raises(ForgetError):
        f.forget_core("otro", core_id("memory", ENTRIES[0]))
    assert path.read_text() == before
    assert f.listing() == []


def test_forget_core_refuses_duplicates(tmp_path):
    f, path = _setup(tmp_path, ENTRIES + [ENTRIES[2]])
    before = path.read_text()
    with pytest.raises(ForgetError):
        f.forget_core("memory", core_id("memory", ENTRIES[2]))
    assert path.read_text() == before


def test_forget_core_waits_for_the_lock(tmp_path):
    """Si Hermes está escribiendo (tiene el lock), el HMI espera y después relee lo que Hermes dejó."""
    f, path = _setup(tmp_path)
    started = threading.Event()

    def hermes_writes():
        with file_lock(path):
            started.set()
            time.sleep(0.4)
            path.write_text(path.read_text() + ENTRY_DELIMITER + "Nueva de Hermes")

    t = threading.Thread(target=hermes_writes)
    t.start()
    started.wait()
    t0 = time.monotonic()
    f.forget_core("memory", core_id("memory", ENTRIES[0]))
    assert time.monotonic() - t0 >= 0.3
    t.join()
    assert parse_entries(path.read_text()) == ENTRIES[1:] + ["Nueva de Hermes"]    # no se pisó lo nuevo


def test_restore_core_back_in_place(tmp_path):
    f, path = _setup(tmp_path)
    item = f.forget_core("memory", core_id("memory", ENTRIES[2]))
    path.write_text(path.read_text() + ENTRY_DELIMITER + "Otra")       # mientras tanto, algo nuevo
    f.restore(item["id"])
    assert parse_entries(path.read_text()) == ENTRIES[:3] + [ENTRIES[3], "Otra"]
    assert f.listing() == []
    with pytest.raises(ForgetError):
        f.restore(item["id"])                                           # ya restaurado


def _lance(home, rows):
    lancedb = pytest.importorskip("lancedb")
    db = lancedb.connect(str(home / "lancedb"))
    base = {"category": "general", "tags": [], "session_id": "s", "platform": "cli", "source": "remember",
            "created_at": datetime(2026, 12, 13, tzinfo=timezone.utc), "agent_workspace": "hermes",
            "provenance_turn_ids": []}
    db.create_table("memories", [{**base, **r} for r in rows])
    return Reopen(home)


class Reopen:
    """La tabla vista desde "otro proceso": se abre de nuevo en cada consulta (como hace el HMI)."""
    def __init__(self, home):
        self.home = home

    def _t(self):
        import lancedb
        return lancedb.connect(str(self.home / "lancedb")).open_table("memories")

    def to_arrow(self):
        return self._t().to_arrow()

    def count_rows(self):
        return self._t().count_rows()


def test_forget_rows_and_restore(tmp_path):
    f, _ = _setup(tmp_path)
    table = _lance(tmp_path / "home", [
        {"id": "fact_a", "kind": "fact", "content": "Wallet", "vector": [1.0, 0.0]},
        {"id": "turn_1", "kind": "turn", "content": "hablamos de la wallet", "vector": [0.9, 0.1]},
        {"id": "turn_2", "kind": "turn", "content": "otra cosa", "vector": [0.0, 1.0]},
    ])
    item = f.forget_rows("fact_a", ["turn_1"], "Wallet")
    assert sorted(table.to_arrow()["id"].to_pylist()) == ["turn_2"]
    assert item["turns"] == 1
    f.restore(item["id"])
    data = table.to_arrow().to_pylist()
    assert sorted(r["id"] for r in data) == ["fact_a", "turn_1", "turn_2"]
    assert next(r for r in data if r["id"] == "fact_a")["vector"] == [1.0, 0.0]          # vuelve con su vector


def test_forget_rows_guards(tmp_path):
    f, _ = _setup(tmp_path)
    table = _lance(tmp_path / "home", [
        {"id": "fact_a", "kind": "fact", "content": "A", "vector": [1.0, 0.0]},
        {"id": "fact_b", "kind": "fact", "content": "B", "vector": [0.0, 1.0]},
    ])
    with pytest.raises(ForgetError):
        f.forget_rows("fact_a", ["fact_b"])            # un recuerdo no se borra "como fragmento"
    with pytest.raises(ForgetError):
        f.forget_rows("fact_x", [])                    # no existe
    with pytest.raises(ForgetError):
        f.forget_rows("fact_a' OR '1'='1", [])         # id inválido: nunca llega a la consulta
    assert table.count_rows() == 2


def test_combined_forget_restores_everything(tmp_path):
    f, path = _setup(tmp_path)
    table = _lance(tmp_path / "home", [{"id": "turn_1", "kind": "turn", "content": "wallet", "vector": [1.0, 0.0]}])
    parts = [f.forget_core("memory", core_id("memory", ENTRIES[1]), "Wallet"), f.forget_rows(None, ["turn_1"], "Wallet")]
    combo = f.combine(parts, "Wallet")
    assert [x["id"] for x in f.listing()] == [combo["id"]] and combo["turns"] == 1
    f.restore(combo["id"])
    assert parse_entries(path.read_text()) == ENTRIES and table.count_rows() == 1


def test_trash_prunes_old_items(tmp_path, monkeypatch):
    f, _ = _setup(tmp_path)
    item = f.forget_core("memory", core_id("memory", ENTRIES[0]))
    backup = tmp_path / "trash" / item["files"][0]
    monkeypatch.setattr(time, "time", lambda: item["ts"] + 31 * 86400)
    assert f.listing() == []
    f.forget_core("memory", core_id("memory", ENTRIES[1]))          # al escribir, limpia lo vencido
    assert not backup.exists()


def test_distinctive_terms():
    text = "Starfall es un juego de estrategia publicado en Steam por Nebulosa. Su página es starfall.nebulosa.dev."
    terms = distinctive_terms(text, [])
    assert {"starfall", "steam", "nebulosa", "starfall.nebulosa.dev"} <= set(terms)
    assert "juego" not in terms and "publicado" not in terms
    corpus = ["Nebulosa esto", "Nebulosa aquello", "Nebulosa otra", "nada"]
    assert "nebulosa" not in distinctive_terms(text, corpus)            # aparece en casi todas: no distingue


def test_teaching_adds_one_note_and_respects_the_limit(tmp_path):
    f, path = _setup(tmp_path)
    f.add_core("  Usamos\n PostgreSQL § siempre ", 2200)
    assert parse_entries(path.read_text()) == [*ENTRIES, "Usamos PostgreSQL siempre"]
    before = path.read_text()
    for text, limit in (("Usamos PostgreSQL siempre", 2200), ("otra cosa", 60), ("", 2200)):       # repetida, sin lugar, vacía
        with pytest.raises(ForgetError):
            f.add_core(text, limit)
    assert path.read_text() == before
