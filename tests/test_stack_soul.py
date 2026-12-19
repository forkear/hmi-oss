"""Instrucciones del agente principal: se escriben si no hay o si son las genéricas de Hermes, nunca encima de unas propias."""

from hmi import stack_init


def test_soul_written_when_missing_or_generic(tmp_path):
    (tmp_path / "hermes").mkdir()
    assert stack_init.soul(tmp_path, "Aurora")
    text = (tmp_path / "hermes" / "SOUL.md").read_text()
    assert "Aurora" in text and "equipo proyecto-nuevo" in text and "No programás vos" in text
    (tmp_path / "hermes" / "SOUL.md").write_text("You are Hermes Agent, built by Nous Research.")
    assert stack_init.soul(tmp_path, "Lu")
    assert "Sos Lu" in (tmp_path / "hermes" / "SOUL.md").read_text()


def test_soul_keeps_custom(tmp_path):
    (tmp_path / "hermes").mkdir()
    (tmp_path / "hermes" / "SOUL.md").write_text("Soy otra cosa, a mi manera.")
    assert not stack_init.soul(tmp_path, "Aurora")
    assert (tmp_path / "hermes" / "SOUL.md").read_text() == "Soy otra cosa, a mi manera."
