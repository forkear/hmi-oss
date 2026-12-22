from hmi.conversations import clean_user_text, new_session_id


def test_telegram_voice_json_is_unwrapped():
    assert clean_user_text('{"text": "hola che"}') == "hola che"
    assert clean_user_text('"{"text": "hola che"}"') == "hola che"


def test_resume_block_is_hidden():
    text = "[Contexto para vos, no lo repitas: blah\nmás]\n\nSeguimos?"
    assert clean_user_text(text) == "Seguimos?"


def test_new_session_ids_are_unique_and_prefixed():
    a, b = new_session_id(), new_session_id()
    assert a.startswith("hmi-") and a != b


def test_reloaded_history_keeps_attachments(tmp_path, monkeypatch):
    """Al reabrir la app el historial sale de conversation_history: el adjunto tiene que seguir ahí."""
    import asyncio
    from pathlib import Path
    from hmi import conversations

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    pic = tmp_path / "cache" / "pinguino.jpg"
    pic.parent.mkdir()
    pic.write_bytes(b"jpg")

    async def raw(_sid):
        return [{"role": "user", "content": "mostrame un pingüino"},
                {"role": "assistant", "content": f"[alegria] Acá tenés.\n\nMEDIA:{pic}"},
                {"role": "user", "content": "y un audio"},
                {"role": "assistant", "content": f"[[audio_as_voice]] MEDIA:{tmp_path}/no-existe.ogg"}]

    monkeypatch.setattr(conversations.hermes, "raw_messages", raw)
    items = asyncio.run(conversations.conversation_history("s1"))
    first, second = items[1], items[3]
    assert first["text"] == "Acá tenés." and first["media"][0]["name"] == "pinguino.jpg"
    assert first["media"][0]["kind"] == "image" and first["media"][0]["token"]
    assert second["text"] == "" and second["media"][0]["error"]          # se informa, no desaparece


def test_lo_que_la_hmi_le_cuenta_al_agente_no_se_muestra():
    text = ("[Habla Ana (ana) · Dueño]\n[De Ana (ana) todavía no tenés notas. Corré `equipo persona ana`.]\n"
            "[Estado del equipo ahora (armado por la HMI: vale más que lo que recuerdes de la charla):\n"
            "Agentes: nova (dev) trabajando en «Lista [1] de compras»\n- y 5 más]\n\n")
    assert clean_user_text(text + "Hola [che]\n¿seguimos?") == "Hola [che]\n¿seguimos?"
    assert clean_user_text(text + "[Aviso del equipo]\nTerminó").startswith("[Aviso del equipo]")
    assert clean_user_text("[Lo que sabés de Ana (ana):\n1. Le gusta el mate\nAnotá lo nuevo.]\nDale") == "Dale"
    assert clean_user_text("[De compras]\nleche") == "[De compras]\nleche"
