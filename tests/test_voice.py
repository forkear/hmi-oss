from hmi.voice import SentenceSplitter, speakable


def split(chunks, **kw):
    s = SentenceSplitter(**kw)
    out = []
    for c in chunks:
        out += s.feed(c)
    return out + s.flush()


def test_speakable_removes_markdown_urls_and_emoji():
    assert speakable("**Hola** mirá [esto](https://x.com) 😀") == "Hola mirá esto"
    assert speakable("visitá https://example.com ya") == "visitá el enlace ya"
    assert speakable("antes ```python\nprint(1)\n``` después") == "antes después"


def test_sentences_are_grouped_until_min_chars():
    out = split(["Hola. ", "¿Cómo estás vos hoy? ", "Yo bien."], first_min_chars=24)
    assert out == ["Hola. ¿Cómo estás vos hoy?", "Yo bien."]


def test_code_blocks_are_not_spoken():
    out = split(["Te muestro: ```monitor\n# Tabla\n| a |\n``` Listo, ", "ahí lo tenés."])
    assert all("Tabla" not in s for s in out)
    assert out[-1].endswith("ahí lo tenés.")


def test_first_sentence_can_be_short():
    s = SentenceSplitter(first_min_chars=4)
    assert s.feed("¡Hola! Te cuento algo") == ["¡Hola!"]
