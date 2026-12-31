"""Cambiar el idioma en la app: cambia también cómo escucha, en qué contesta el agente principal y lo que ven los demás."""

import dataclasses

import pytest

from hmi import hermes as H, i18n, runtime, stack_init
from hmi.users import UserStore


@pytest.fixture
def english(tmp_path, monkeypatch):
    monkeypatch.setenv("HMI_LANG", "en")
    monkeypatch.setenv("HMI_DATA", str(tmp_path))
    u = UserStore(tmp_path / "users.json")
    u.add("hmi", "una-clave-mia", "dueno", "HMI")
    monkeypatch.setattr(runtime, "users", u)
    monkeypatch.setattr(runtime, "settings", dataclasses.replace(runtime.settings, stt_language=""))
    token = runtime.current_user.set("hmi")
    yield u
    runtime.current_user.reset(token)


def test_it_listens_in_the_language_of_the_app(english):
    assert runtime.speech_lang() == "en" and runtime.stt._lang() == "en"
    english.set_lang("hmi", "es", "ui_lang")
    assert runtime.stt._lang() == "es"
    english.set_lang("hmi", "pt")                          # el que eligió en Voz manda
    assert runtime.stt._lang() == "pt"
    english.set_lang("hmi", "auto")
    assert runtime.stt._lang() is None


def test_the_owner_s_choice_stays(english, tmp_path):
    assert i18n.default() == "en"
    i18n.set_default("es")
    i18n.set_default("xx")
    assert i18n.default() == "es" and i18n.prompt("en castellano") == "en castellano"
    i18n._chosen.clear()                                   # otro arranque: queda
    assert i18n.default() == "es" and i18n.T("Listo.") == "Listo."


def test_the_main_agent_s_instructions_follow(english, tmp_path):
    soul = tmp_path / "hermes" / "SOUL.md"
    stack_init.soul(tmp_path, "Aurora")
    first = soul.read_text().replace("Respuestas cortas", "Mi regla propia. Respuestas cortas")
    soul.write_text(first)
    assert "Hablás en inglés" in first and "LANGUAGE:" in first and not stack_init.soul_language(tmp_path)
    i18n.set_default("es")
    assert stack_init.soul_language(tmp_path)
    es = soul.read_text()
    assert "Hablás en castellano rioplatense, de vos, natural" in es and "LANGUAGE" not in es and "inglés" not in es and "Mi regla propia" in es
    i18n.set_default("en")
    assert stack_init.soul_language(tmp_path) and soul.read_text().strip() == first.strip()
    soul.write_text("Hablás en inglés, natural. Lo escribí yo.")
    assert not stack_init.soul_language(tmp_path)


def test_every_message_says_which_language_to_answer_in():
    assert "castellano" in i18n.reply("es") and "English" in i18n.reply("en")
