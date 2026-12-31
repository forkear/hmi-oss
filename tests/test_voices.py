import hashlib
import json
import shutil

import httpx
import pytest

from hmi import runtime, voices
from hmi.config import settings

ONNX = b"modelo-falso" * 100
CFG = b'{"audio": {}}'


def _catalog(md5_onnx=None):
    return {
        "es_AR-daniela-high": {
            "name": "daniela", "quality": "high", "num_speakers": 1, "speaker_id_map": {},
            "language": {"family": "es", "country_english": "Argentina"},
            "files": {
                "es/es_AR/daniela/high/es_AR-daniela-high.onnx":
                    {"size_bytes": len(ONNX), "md5_digest": md5_onnx or hashlib.md5(ONNX).hexdigest()},
                "es/es_AR/daniela/high/es_AR-daniela-high.onnx.json":
                    {"size_bytes": len(CFG), "md5_digest": hashlib.md5(CFG).hexdigest()},
                "es/es_AR/daniela/high/MODEL_CARD": {"size_bytes": 3, "md5_digest": "x"},
            }},
        "es_ES-sharvard-medium": {
            "name": "sharvard", "quality": "medium", "num_speakers": 2, "speaker_id_map": {"M": 0, "F": 1},
            "language": {"family": "es", "country_english": "Spain"},
            "files": {"es/es_ES/sharvard/medium/es_ES-sharvard-medium.onnx": {"size_bytes": 76_000_000}}},
        "en_US-amy-medium": {"name": "amy", "quality": "medium", "language": {"family": "en"}, "files": {}},
        "ja_JP-kokoro-medium": {"name": "kokoro", "language": {"family": "ja"}, "files": {}},      # le falta una pieza: no se ofrece
        "../../etc-passwd-high": {"language": {"family": "es"}, "files": {}},
    }


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    shutil.rmtree(settings.voices_dir, ignore_errors=True)
    settings.voices_dir.mkdir(parents=True)
    voices._catalog, voices._catalog_at = {}, 0.0
    runtime.state.update(voice=None)
    yield
    shutil.rmtree(settings.voices_dir, ignore_errors=True)


def _mock(monkeypatch, catalog):
    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path.endswith("voices.json"):
            return httpx.Response(200, content=json.dumps(catalog).encode())
        if path.endswith(".onnx"):
            return httpx.Response(200, content=ONNX)
        if path.endswith(".onnx.json"):
            return httpx.Response(200, content=CFG)
        if path.endswith("speaker_1.mp3"):
            return httpx.Response(200, content=b"ID3mp3")
        return httpx.Response(404)
    real = httpx.AsyncClient
    monkeypatch.setattr(voices.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))


def _install(key):
    (settings.voices_dir / f"{key}.onnx").write_bytes(ONNX)
    (settings.voices_dir / f"{key}.onnx.json").write_bytes(CFG)


@pytest.mark.asyncio
async def test_catalog_filters_language_and_bad_keys(monkeypatch):
    _mock(monkeypatch, _catalog())
    cat = await voices.catalog()
    assert set(cat) == {"es_AR-daniela-high", "es_ES-sharvard-medium", "en_US-amy-medium"}      # todos los idiomas
    monkeypatch.setattr(voices, "_langs", lambda: {"es"})                                         # HMI_VOICE_LANGS=es
    voices._catalog = {}
    assert set(await voices.catalog()) == {"es_AR-daniela-high", "es_ES-sharvard-medium"}


@pytest.mark.asyncio
async def test_download_verifies_md5_and_installs(monkeypatch):
    _mock(monkeypatch, _catalog())
    seen = []

    async def progress(p):
        seen.append(p)
    await voices.download("es_AR-daniela-high", progress)
    assert (settings.voices_dir / "es_AR-daniela-high.onnx").read_bytes() == ONNX
    assert "es_AR-daniela-high" in voices.installed()
    assert seen and seen == sorted(seen)
    assert not list(settings.voices_dir.glob("*.part"))


@pytest.mark.asyncio
async def test_download_with_bad_md5_leaves_nothing(monkeypatch):
    _mock(monkeypatch, _catalog(md5_onnx="0" * 32))

    async def progress(p):
        pass
    with pytest.raises(voices.VoiceError):
        await voices.download("es_AR-daniela-high", progress)
    assert not list(settings.voices_dir.iterdir())


@pytest.mark.asyncio
async def test_listing_and_speakers(monkeypatch):
    _mock(monkeypatch, _catalog())
    _install("es_AR-daniela-high")
    m = await voices.listing()
    assert [v["key"] for v in m["installed"]] == ["es_AR-daniela-high"]
    assert m["installed"][0]["country"] == "Argentina"
    shar = next(v for v in m["available"] if v["key"] == "es_ES-sharvard-medium")
    assert [s["name"] for s in shar["speakers"]] == ["hombre", "mujer"]
    assert voices.speaker_ok("es_ES-sharvard-medium", "1") == 1
    assert voices.speaker_ok("es_ES-sharvard-medium", 7) is None
    assert voices.speaker_ok("es_AR-daniela-high", 1) is None
    assert await voices.sample("es_ES-sharvard-medium", 1) == b"ID3mp3"


def test_current_falls_back_when_saved_voice_is_gone():
    _install("es_AR-daniela-high")
    runtime.state.update(voice={"key": "es_AR-daniela-high", "speaker": None})
    assert voices.current()["key"] == "es_AR-daniela-high"
    with pytest.raises(voices.VoiceError):
        voices.remove("es_AR-daniela-high")          # la que se está usando no se borra
    runtime.state.update(voice={"key": "es_MX-ald-medium", "speaker": None})
    assert voices.current()["key"] == "es_AR-daniela-high"          # ni la guardada ni la de siempre: la que haya
    _install("es_ES-davefx-medium")
    runtime.state.update(voice={"key": "es_ES-davefx-medium", "speaker": None})
    voices.remove("es_AR-daniela-high")
    assert "es_AR-daniela-high" not in voices.installed()


def test_valid_key_rejects_paths():
    assert voices.valid_key("es_MX-claude-high")
    assert not voices.valid_key("../es_MX-claude-high")
    assert not voices.valid_key("es_MX-claude-high/../../x")


def test_fix_config_normalizes_phoneme_type(tmp_path):
    p = tmp_path / "v.onnx.json"
    p.write_text('{"phoneme_type": "PhonemeType.ESPEAK", "audio": {"sample_rate": 22050}}')
    voices.fix_config(p)
    data = json.loads(p.read_text())
    assert data["phoneme_type"] == "espeak" and data["audio"]["sample_rate"] == 22050
    p.write_text('{"phoneme_type": "espeak"}')
    voices.fix_config(p)
    assert json.loads(p.read_text())["phoneme_type"] == "espeak"


def test_the_voice_follows_the_language():
    st = runtime.state
    mx, en, da = "es_MX-claude-high", "en_US-norman-medium", "es_AR-daniela-high"
    for k in (mx, en, da):
        _install(k)
    st.update(voice={"key": mx, "speaker": None}, agent_voices={"atlas": {"key": da, "speaker": None}}, voice_by_lang={})
    try:
        assert voices.follow("es", "es") == "" and voices.current("default")["key"] == mx
        assert voices.follow("es", "en") == ""
        assert voices.current("default")["key"] == en and voices.current("atlas")["key"] == en      # sin una propia en inglés, como el principal
        _install("en_US-amy-medium")
        voices.save("default", "en_US-amy-medium", None)
        assert voices.follow("en", "es") == ""
        assert voices.current("default")["key"] == mx and voices.current("atlas")["key"] == da        # las que tenía
        voices.follow("es", "en")
        assert voices.current("default")["key"] == "en_US-amy-medium"                                 # y la que eligió en inglés
    finally:
        st.update(voice=None, agent_voices={}, voice_by_lang={})


def test_a_missing_voice_is_asked_for_and_the_old_one_stays():
    st = runtime.state
    _install("es_MX-claude-high")
    st.update(voice={"key": "es_MX-claude-high", "speaker": None}, agent_voices={}, voice_by_lang={})
    try:
        assert voices.follow("es", "en") == "en_US-ljspeech-high"
        assert voices.current("default")["key"] == "es_MX-claude-high"
    finally:
        st.update(voice=None, voice_by_lang={})
