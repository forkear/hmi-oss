import time

import pytest

from hmi import speech
from hmi.speech import _like_name, _words, is_noise_transcript


@pytest.fixture(autouse=True)
def agent_named_aurora():
    """El agente principal se llama Aurora (lo dice Hermes; acá se fija para el test)."""
    old = speech._name_cache
    speech._name_cache = (time.time() + 3600, "aurora")
    yield
    speech._name_cache = old


def test_noise_transcripts():
    for t in ["", "  ...", "Gracias por ver el video.", "Subtítulos realizados por la comunidad de Amara.org", "mm"]:
        assert is_noise_transcript(t), t


def test_real_short_answers_are_kept():
    for t in ["Sí.", "no", "Dale", "Hola Aurora, ¿qué hora es?", "Gracias, Aurora"]:
        assert not is_noise_transcript(t), t


def test_words_strip_accents():
    assert _words("¡Esperá, Aurora!") == ["espera", "aurora"]


from hmi.speech import decide

SPOKEN = "Estoy bien, lista para lo que necesites. El sistema está en orden."


def test_decide_new_turn_when_she_is_quiet():
    assert decide("¿Qué hora es?", "", during=False) == "reply"
    assert decide("Gracias por ver el video.", "", during=False) == "ignore"


def test_decide_echo_of_her_own_voice_is_ignored():
    assert decide("Estoy bien, lista para lo que necesites.", SPOKEN, during=True) == "ignore"
    assert decide("el sistema está en orden", SPOKEN, during=True) == "ignore"


def test_decide_stop_words_cut_her():
    for t in ["Esperá.", "Pará, pará.", "Aurora, esperá.", "Auroro, esperá.", "Basta", "Esperá un momento"]:
        assert decide(t, SPOKEN, during=True) == "stop", t


def test_decide_real_interruption_gets_a_reply():
    assert decide("No, mejor contame del clima de mañana", SPOKEN, during=True) == "reply"
    assert decide("Aurora, ¿qué hora es?", SPOKEN, during=True) == "reply"


def test_decide_single_stray_word_while_she_talks_is_ignored():
    assert decide("Ajá.", SPOKEN, during=True) == "ignore"


def test_the_name_comes_from_hermes_not_from_the_code():
    assert _like_name("aurora") and _like_name("auroa") and _like_name("aurorra")       # como lo escribe Whisper
    assert not _like_name("ahora")                       # palabra común a 2 letras de "aurora": no es el nombre
    assert decide("Ahora sí, contame del clima", SPOKEN, during=True) == "reply"
    assert not _like_name("de") and not _like_name("mesa")
    speech._name_cache = (time.time() + 3600, "valentina")             # otro nombre, más largo: tolera 2 letras
    assert _like_name("valentina") and _like_name("balentina") is False and _like_name("valentna")
    assert decide("Valentina, pará.", SPOKEN, during=True) == "stop"
    speech._name_cache = (time.time() + 3600, "")                  # sin nombre: no corta por nombre
    assert not _like_name("aurora")


def test_without_a_remote_stt_it_goes_straight_to_local():
    import asyncio
    from hmi.voice import STT
    stt = STT("", "es")
    assert asyncio.run(stt.remote_ok()) is False
    called = []

    async def local(audio, mime):
        called.append(mime)
        return "hola"

    stt._transcribe_local = local
    assert asyncio.run(stt.transcribe(b"x", "audio/webm")) == "hola" and called == ["audio/webm"]
