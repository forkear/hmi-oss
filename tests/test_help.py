"""Ayuda dentro de la app: las guías del repositorio, la técnica solo para el Dueño."""

from hmi import help as H, users


def test_docs_exist_and_technical_is_owner_only():
    ids = {d["id"] for d in H.docs("dueno")}
    assert ids == {d[0] for d in H.DOCS}
    assert all(d["text"].strip() for d in H.docs("dueno"))
    for role in ("lider", "dev", "observador"):
        assert "tecnico" not in {d["id"] for d in H.docs(role)}
        assert "guia" in {d["id"] for d in H.docs(role)}


def test_everyone_with_an_account_can_ask_for_help():
    assert users.required("help") == "observador"


def test_unknown_role_reads_nothing():
    assert H.docs("nadie") == []
