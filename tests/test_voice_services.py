"""Servicios de voz: servidor propio (formato OpenAI) y ElevenLabs, con respaldo en Piper, tope y clave guardada."""

import json
import os
import shutil
import stat

import httpx
import pytest

from hmi import runtime, users, voice_services as V, voices
from hmi.config import settings
from hmi.voice import STT


class Fake:
    """Un servidor de mentira: anota lo que le piden y contesta lo que se le diga."""

    def __init__(self):
        self.calls, self.fail, self.has_voices = [], None, True

    def __call__(self, req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content) if req.content else {}
        self.calls.append((req.method, str(req.url), dict(req.headers), body))
        if self.fail:
            return self.fail
        path = req.url.path
        if path.endswith("/audio/voices"):
            return httpx.Response(200, json={"voices": [{"id": "af_bella", "name": "Bella"}, "am_adam"]}) if self.has_voices else httpx.Response(404)
        if path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "qwen"}, {"id": "kokoro"}]})
        if path == "/v2/voices":
            if req.url.params.get("next_page_token") == "p2":
                return httpx.Response(200, json={"voices": [{"voice_id": "bbb222", "name": "Clyde"}], "has_more": False})
            return httpx.Response(200, json={"voices": [{"voice_id": "aaa111", "name": "Rachel", "labels": {"language": "en", "gender": "female"}},
                                                        {"voice_id": "../../x", "name": "Mala"}], "has_more": True, "next_page_token": "p2"})
        return httpx.Response(200, content=b"ID3audio", headers={"content-type": "audio/mpeg"})


@pytest.fixture
def srv(monkeypatch):
    fake = Fake()
    for p in (V._path(), V._usage_path()):
        p.unlink(missing_ok=True)
    V._resting.clear()
    voices._notified.clear()
    monkeypatch.setattr(V, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(fake), timeout=V.TIMEOUT))
    shutil.rmtree(settings.voices_dir, ignore_errors=True)
    settings.voices_dir.mkdir(parents=True)
    for k in ("en_US-amy-medium", "es_AR-daniela-high"):
        (settings.voices_dir / f"{k}.onnx").write_bytes(b"x")
        (settings.voices_dir / f"{k}.onnx.json").write_bytes(b"{}")
    runtime.state.update(voice={"key": "en_US-amy-medium", "speaker": None}, agent_voices={})
    said = []

    async def synth(text, path=None, speaker=None):
        said.append((path.stem, text))
        return b"RIFFpiper"
    monkeypatch.setattr(runtime.tts, "synth", synth)
    fake.piper = said
    yield fake
    shutil.rmtree(settings.voices_dir, ignore_errors=True)
    for p in (V._path(), V._usage_path()):
        p.unlink(missing_ok=True)
    runtime.state.update(voice=None, agent_voices={})


@pytest.mark.asyncio
async def test_own_server_finds_voices_and_model_and_speaks_before_saving(srv):
    r = await V.add("openai", "http://192.168.1.30:8880", name="Kokoro de casa")
    s = V.public()[0]
    assert r["voices"] == 2 and s["url"] == "http://192.168.1.30:8880/v1" and s["model"] == "kokoro"
    assert [v["name"] for v in s["voices"]] == ["Bella", "am_adam"] and not s["external"] and s["cap"] == 0
    assert srv.calls[-1][3] == {"model": "kokoro", "voice": "af_bella", "input": "Hola.", "response_format": "mp3"}
    assert await V.speak(s["voices"][1]["key"], "Buenas") == b"ID3audio"
    assert srv.calls[-1][3]["voice"] == "am_adam"


@pytest.mark.asyncio
async def test_server_that_does_not_list_its_voices(srv):
    srv.has_voices = False
    with pytest.raises(V.ServiceError, match="escribilas"):
        await V.add("openai", "http://10.0.0.5:9000/v1/audio/speech")
    assert V.public() == []
    await V.add("openai", "http://10.0.0.5:9000/v1/audio/speech", voices="ana, beto\nana", model="mi-tts")
    s = V.public()[0]
    assert [v["name"] for v in s["voices"]] == ["ana", "beto"] and s["model"] == "mi-tts"
    assert await V.refresh(s["id"]) == 2


@pytest.mark.asyncio
async def test_elevenlabs_reads_the_account_and_hides_the_key(srv):
    await V.add("elevenlabs", key="sk_secreta123")
    s = V.public()[0]
    assert [v["name"] for v in s["voices"]] == ["Rachel", "Clyde"]          # dos páginas; un id raro no entra
    assert s["external"] and s["cap"] == V.PAID_CAP and s["voices"][0]["info"] == "en, female"
    assert "sk_secreta123" not in json.dumps(V.public()) and "sk_secreta123" not in json.dumps(await voices_listing())
    assert stat.S_IMODE(os.stat(V._path()).st_mode) == 0o600
    await V.speak(s["voices"][0]["key"], "Hello")
    m, url, headers, body = srv.calls[-1]
    assert url.startswith("https://api.elevenlabs.io/v1/text-to-speech/aaa111?") and headers["xi-api-key"] == "sk_secreta123"
    assert body == {"text": "Hello", "model_id": "eleven_flash_v2_5"}


async def voices_listing():
    voices._catalog, voices._catalog_at = {"es_AR-otra-low": {}}, voices.time.monotonic()
    try:
        return {**await voices.listing(), "available": []}
    finally:
        voices._catalog = {}


@pytest.mark.asyncio
@pytest.mark.parametrize("resp,why", [
    (httpx.Response(401, json={"detail": {"status": "quota_exceeded"}}), "crédito"),
    (httpx.Response(401, json={"detail": "x"}), "clave"),
    (httpx.Response(302, headers={"location": "http://malo"}), "desvía"),
    (httpx.Response(200, content=b"<html>", headers={"content-type": "text/html"}), "no devolvió audio"),
    (httpx.Response(500), "error"),
])
async def test_when_the_service_fails_piper_speaks(srv, monkeypatch, resp, why):
    await V.add("elevenlabs", key="sk_secreta123")
    voices.save("nova", V.public()[0]["voices"][0]["key"], None)
    notices = []

    async def broadcast(m):
        notices.append(m["message"])
    monkeypatch.setattr(runtime.hub, "broadcast", broadcast)
    assert await voices.say("Hola equipo.", "nova") == b"ID3audio" and srv.piper == []
    srv.fail = resp
    n = len(srv.calls)
    assert await voices.say("Una.", "nova") == b"RIFFpiper" and await voices.say("Dos.", "nova") == b"RIFFpiper"
    assert srv.piper == [("en_US-amy-medium", "Una."), ("en_US-amy-medium", "Dos.")]
    assert len(srv.calls) == n + 1                       # la segunda no volvió a esperar al servicio caído
    assert len(notices) == 1 and why in notices[0] and "sk_secreta" not in notices[0]
    assert V.used(V.public()[0]["id"]) == len("Hola equipo.") and why in V.public()[0]["problem"]


@pytest.mark.asyncio
async def test_monthly_cap_stops_spending(srv):
    await V.add("elevenlabs", key="sk_secreta123", cap=10)
    s = V.public()[0]
    voices.save("default", s["voices"][0]["key"], None)
    assert await voices.say("12345678") == b"ID3audio"
    n = len(srv.calls)
    assert await voices.say("12345678") == b"RIFFpiper" and len(srv.calls) == n
    V.configure(s["id"], cap=100)
    assert await voices.say("12345678") == b"ID3audio" and V.used(s["id"]) == 16
    with pytest.raises(V.ServiceError):
        V.configure(s["id"], cap="mucho")


@pytest.mark.asyncio
async def test_removing_a_service_returns_each_agent_to_its_piper_voice(srv):
    await V.add("openai", "http://192.168.1.30:8880")
    s = V.public()[0]
    voices.save("nova", "es_AR-daniela-high", None)
    voices.save("nova", s["voices"][0]["key"], None)
    voices.save("nova", s["voices"][1]["key"], None)     # cambiar de voz en el servicio no pierde el respaldo
    assert voices.backup("nova")["key"] == "es_AR-daniela-high"
    assert voices.label(**voices.current("nova")) == "am_adam · 192.168.1.30:8880"
    with pytest.raises(voices.VoiceError):
        voices.remove("es_AR-daniela-high")
    V.remove(s["id"])
    assert voices.current("nova")["key"] == "es_AR-daniela-high"


@pytest.mark.asyncio
@pytest.mark.parametrize("url", ["ftp://x", "http://x y", "javascript:1", "", "http://u:p@h/v1", "http://api.openai.com/v1"])
async def test_odd_addresses_are_rejected(srv, url):
    with pytest.raises(V.ServiceError):
        await V.add("openai", url)
    assert srv.calls == []


def test_what_leaves_the_network():
    for u in ("http://192.168.1.3/v1", "http://10.1.1.1/v1", "http://gpu/v1", "http://voz.lan:80/v1", "http://host.docker.internal/v1", "http://172.20.0.3/v1"):
        assert not V.external({"kind": "openai", "url": u}), u
    for u in ("https://api.openai.com/v1", "http://8.8.8.8/v1", "http://172.40.0.1/v1"):
        assert V.external({"kind": "openai", "url": u}), u


def test_who_can_do_what():
    for k in ("voice_service_add", "voice_service_remove", "voice_service_set", "voice_service_refresh", "voice_download"):
        assert users.required(k) == "dueno"
    assert users.required("agent_voice") == "lider" and users.required("speech_lang") == "dev"


@pytest.mark.asyncio
async def test_each_person_is_heard_in_their_language(monkeypatch):
    stt = STT("", "es")
    seen = []
    monkeypatch.setattr(stt, "_transcribe_local_sync", lambda a, m, lang=None: seen.append(lang) or "x")
    for lang in ("", "en", "auto"):
        monkeypatch.setattr(runtime, "who", lambda lang=lang: {"username": "a", "lang": lang})
        await stt.transcribe(b"", "audio/webm")
    assert seen == ["es", "en", None]


def test_other_languages_are_not_taken_for_noise():
    from hmi.speech import decide, is_noise_transcript
    for t in ("yes", "Привет, как дела", "你好", "Bonjour"):
        assert not is_noise_transcript(t), t
    for t in ("eh", "mm", "Thanks for watching!", "..."):
        assert is_noise_transcript(t), t
    assert decide("Сделай новую задачу", "", False) == "reply" and decide("wait wait", "hello", True) == "stop"


def test_an_agent_has_one_voice_for_everybody(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"people": {"": {"session_id": "a", "voice": {"key": "v-duenio"}, "agent_voices": {"nova": {"key": "n-duenio"}}},
                                           "ana": {"session_id": "b", "voice": {"key": "v-ana"}, "agent_voices": {"nova": {"key": "n-ana"}, "iris": {"key": "i-ana"}}}}}))
    monkeypatch.setattr(runtime.State, "path", path)
    st = runtime.State()                                 # antes quedaba por persona
    assert st.shared == {"voice": {"key": "v-duenio"}, "agent_voices": {"nova": {"key": "n-duenio"}, "iris": {"key": "i-ana"}}}
    tok = runtime.current_user.set("ana")
    try:
        st.update(voice={"key": "nueva"}, agent="iris")
        assert st.data["agent"] == "iris" and "voice" not in st.data
    finally:
        runtime.current_user.reset(tok)
    again = runtime.State()
    assert again.shared["voice"] == {"key": "nueva"} and again.data.get("agent") is None
