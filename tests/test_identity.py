import pytest

from hmi import identity


def test_without_name_shows_fallback_and_asks(tmp_path):
    assert identity.main_name(tmp_path) == ""
    assert identity.main_label(tmp_path) == identity.FALLBACK
    assert "equipo nombre" in identity.prompt_note(tmp_path) and "preguntale" in identity.prompt_note(tmp_path)


def test_set_name_keeps_the_rest_of_profile_yaml(tmp_path):
    (tmp_path / "profile.yaml").write_text("description: Coordina al equipo\nprevious_names: [viejo]\n")
    assert identity.set_main_name("  Nova   Prime ", tmp_path) == "Nova Prime"
    assert identity.main_name(tmp_path) == "Nova Prime"
    text = (tmp_path / "profile.yaml").read_text()
    assert "description: Coordina al equipo" in text and "viejo" in text
    assert "te llamás Nova Prime" in identity.prompt_note(tmp_path)


@pytest.mark.parametrize("bad", ["", "   ", "x" * 65, "[alegria]", "a`b"])
def test_rejects_bad_names(tmp_path, bad):
    with pytest.raises(ValueError):
        identity.set_main_name(bad, tmp_path)


def test_cli_refuses_inside_a_task(monkeypatch):
    from hmi import team_cli
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_123")
    assert team_cli.main(["nombre", "Otro"]) == 1


def test_the_new_name_reaches_the_instructions(tmp_path):
    from hmi import identity
    identity.set_main_name("Aurora", tmp_path)
    soul = tmp_path / "SOUL.md"
    soul.write_text("Sos Aurora, la coordinadora. Auroras no se toca.")
    identity.set_main_name("Lara", tmp_path)
    assert soul.read_text() == "Sos Lara, la coordinadora. Auroras no se toca."
