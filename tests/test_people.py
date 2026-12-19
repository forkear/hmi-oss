"""Notas por persona del agente principal."""

import dataclasses

import pytest

from hmi import people, stack_init


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(people, "settings", dataclasses.replace(people.settings, data_dir=tmp_path))
    people._shown.clear()
    return tmp_path


def test_notes_are_per_person():
    people.add("ana", "Prefiere respuestas cortas")
    people.add("leo", "Le dicen Leo")
    assert [n["text"] for n in people.notes("ana")] == ["Prefiere respuestas cortas"]
    assert "Leo" not in people.block("ana", "Ana")
    with pytest.raises(people.PeopleError):
        people.add("ana", "prefiere respuestas cortas")
    assert people.forget("ana", 1) == "Prefiere respuestas cortas"
    assert people.notes("ana") == []


def test_context_only_when_new_or_changed():
    people.add("ana", "Usa Flask")
    first = people.context_for("s1", "ana", "Ana")
    assert "Usa Flask" in first
    assert people.context_for("s1", "ana", "Ana") == ""
    people.add("ana", "Colores oscuros")
    assert "Colores oscuros" in people.context_for("s1", "ana", "Ana")
    assert "Usa Flask" in people.context_for("s2", "ana", "Ana")


def test_bad_username_rejected():
    with pytest.raises(people.PeopleError):
        people.add("../x", "nota")


def test_upgrade_moves_shared_user_md(tmp_path):
    home = tmp_path / "home"
    (home / "hermes" / "memories").mkdir(parents=True)
    (home / "hermes" / "config.yaml").write_text("model: {}\n")
    (home / "hermes" / "memories" / "USER.md").write_text("Habla rioplatense\n§\nSe hace llamar Leo")
    assert stack_init.people_upgrade(home, ["leo"])
    assert [n["text"] for n in people.notes("leo")] == ["Habla rioplatense", "Se hace llamar Leo"]
    assert (home / "hermes" / "memories" / "USER.md.migrado").exists()
    assert "user_profile_enabled: false" in (home / "hermes" / "config.yaml").read_text()
    # varias cuentas: no se sabe de quién era, queda aparte
    (home / "hermes" / "memories" / "USER.md").write_text("algo")
    stack_init.people_upgrade(home, ["ana", "leo"])
    assert (people._dir() / "_USER.md-anterior.txt").read_text() == "algo"


def test_learn_only_on_cues(monkeypatch):
    import asyncio
    from hmi import llm
    calls = []

    async def fake(messages, *a, **k):
        calls.append(messages)
        return "- Quiere que le digan Anita\n- Prefiere respuestas cortas\nalgo suelto"

    monkeypatch.setattr(llm, "complete", fake)
    assert asyncio.run(people.learn("ana", "Hacé un juego de penales")) == []
    assert not calls
    saved = asyncio.run(people.learn("ana", "De ahora en más llamame Anita y respondeme corto"))
    assert saved == ["Quiere que le digan Anita", "Prefiere respuestas cortas"]
    assert len(people.notes("ana")) == 2
