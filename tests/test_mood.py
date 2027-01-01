from hmi.mood import TagParser, last_mood, strip_tags


def feed_all(chunks):
    p = TagParser()
    out = []
    for c in chunks:
        out += p.feed(c)
    out += p.finish()
    return out


def test_tags_become_cues_and_text_stays_clean():
    out = feed_all(["[alegria] [saludar] ¡Hola! Qué bueno verte."])
    assert out[0] == ("mood", "joy")
    assert out[1] == ("action", "wave")
    assert "".join(v for k, v in out if k == "text") == "¡Hola! Qué bueno verte."


def test_tag_split_across_chunks():
    out = feed_all(["Hola [ale", "gr", "ia] mundo"])
    assert ("mood", "joy") in out
    assert "".join(v for k, v in out if k == "text") == "Hola mundo"


def test_accents_and_case_are_normalized():
    assert feed_all(["[Cariño]"]) == [("mood", "love")]
    assert feed_all(["[GUIÑAR]"]) == [("action", "wink")]


def test_unknown_brackets_are_kept_as_text():
    out = feed_all(["mirá [esto] y [1, 2]"])
    assert "".join(v for k, v in out if k == "text") == "mirá [esto] y [1, 2]"


def test_strip_tags_and_last_mood():
    text = "[neutral] Hola [saltar] che [tristeza] chau"
    assert strip_tags(text).split() == ["Hola", "che", "chau"]
    assert last_mood(text) == "sad"
    assert last_mood("sin etiquetas") is None


def test_the_robot_moves_from_what_is_said():
    from hmi.hermes import CHANNEL_PROMPT
    from hmi.mood import feel, last_mood
    assert feel("¡Hola, Pablo!") == [("mood", "joy"), ("action", "wave")]
    assert feel("Listo, ya quedó creado.") == [("mood", "joy"), ("action", "celebrate")]
    assert feel("Perdón, no llegué a hacerlo.") == [("mood", "sad")]
    assert feel("Mirá, te lo dejo en el monitor.") == [("action", "present")]
    assert feel("Sí, está.")[0] == ("mood", "joy") and feel("Si querés, seguimos.") == [] and feel("El proyecto tiene tres tareas.") == []
    assert last_mood("Hola. Todo bien. Perdón por la demora.") == "sad" and last_mood("[enojo] Hola.") == "angry"
    assert not [t for t in ("[alegria]", "[neutral]", "[asentir]", "[mostrar]") if t in CHANNEL_PROMPT]          # pedírselas le enseña a fingir
