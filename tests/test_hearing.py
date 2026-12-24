"""Con qué escucha la HMI: elegir un servidor de transcripción, probarlo antes de guardar y volver al Whisper local si falla."""

import json
import os
import stat

import httpx
import pytest

from hmi import hearing as H, runtime, users, voice_services as V, voices
from hmi.config import settings
from hmi.voice import STT

URL = "http://192.168.1.30:8001"


@pytest.fixture
def srv(monkeypatch, tmp_path):
    class Fake:
        def __init__(self):
            self.calls, self.reply, self.notices = [], httpx.Response(200, json={"text": " Hola, así sueno "}), []

        def __call__(self, req):
            self.calls.append((str(req.url), dict(req.headers), req.content))
            if isinstance(self.reply, Exception):
                raise self.reply
            return httpx.Response(self.reply.status_code, headers=self.reply.headers, content=self.reply.content)
    fake = Fake()
    client = lambda: httpx.AsyncClient(transport=httpx.MockTransport(fake), timeout=V.TIMEOUT)      # noqa: E731
    H._path().unlink(missing_ok=True)
    monkeypatch.setattr(V, "_client", client)
    monkeypatch.setattr(voices, "installed", lambda: {"es_AR-daniela-high": tmp_path / "x.onnx"})
    monkeypatch.setattr(H, "_as_browser", lambda wav: (b"WEBM", "voz.webm", "audio/webm"))

    async def synth(text, path=None, speaker=None):
        return b"RIFF"

    async def broadcast(m):
        fake.notices.append(m["message"])
    monkeypatch.setattr(runtime.tts, "synth", synth)
    monkeypatch.setattr(runtime.hub, "broadcast", broadcast)

    def stt(env=""):
        s = STT(env, "es")
        s.client = client()
        s._transcribe_local_sync = lambda audio, mime, lang=None: "local"
        monkeypatch.setattr(runtime, "stt", s)
        return s
    fake.stt = stt
    stt()
    yield fake
    H._path().unlink(missing_ok=True)


@pytest.mark.asyncio
async def test_testing_shows_what_it_heard_and_saves_nothing(srv):
    r = await H.test(URL)
    assert r["heard"] == "Hola, así sueno" and r["said"] == voices.DEMO["es"] and r["seconds"] >= 0
    url, headers, body = srv.calls[0]
    assert url == f"{URL}/v1/audio/transcriptions" and "authorization" not in headers
    assert b"whisper-1" in body and b"WEBM" in body and b'name="language"\r\n\r\nes' in body
    assert not H._path().exists() and H.public()["mode"] == "local"


@pytest.mark.parametrize("url", [URL, URL + "/v1", URL + "/v1/", URL + "/v1/audio/transcriptions"])
@pytest.mark.asyncio
async def test_the_address_can_be_written_in_any_of_the_usual_ways(srv, url):
    await H.use_server(url)
    assert H.public()["url"] == URL + "/v1" and srv.calls[0][0] == URL + "/v1/audio/transcriptions"


@pytest.mark.asyncio
async def test_chosen_server_is_used_at_once_and_local_comes_back(srv):
    stt = srv.stt()
    assert await stt.transcribe(b"x", "audio/webm") == "local" and srv.calls == []
    await H.use_server(URL, "sk-1", "large-v3")
    assert await stt.transcribe(b"x", "audio/webm;codecs=opus") == "Hola, así sueno"
    assert srv.calls[-1][1]["authorization"] == "Bearer sk-1" and b"large-v3" in srv.calls[-1][2]
    n = len(srv.calls)
    await H.use_local()
    assert await stt.transcribe(b"x", "audio/webm") == "local" and len(srv.calls) == n
    assert H.public()["url"] == URL + "/v1"                  # queda escrita para volver


@pytest.mark.asyncio
async def test_the_key_is_hidden_and_never_goes_to_another_address(srv):
    await H.use_server(URL, "sk-secreta")
    assert stat.S_IMODE(os.stat(H._path()).st_mode) == 0o600
    assert "sk-secreta" not in json.dumps(H.public()) and H.public()["has_key"]
    await H.test(URL)                                        # sin reescribirla, misma dirección
    assert srv.calls[-1][1]["authorization"] == "Bearer sk-secreta"
    await H.test("http://192.168.1.99:8001")
    assert "authorization" not in srv.calls[-1][1]


@pytest.mark.parametrize("reply,why", [
    (httpx.ConnectError("x"), "no responde"), (httpx.ReadTimeout("x"), "tardó"),
    (httpx.Response(401), "clave"), (httpx.Response(404), "no transcribe"), (httpx.Response(302, headers={"location": "http://malo"}), "desvía"),
    (httpx.Response(200, content=b"<html>"), "no es una transcripción"), (httpx.Response(200, json=["x"]), "no es una transcripción"),
    (httpx.Response(200, json={"text": " "}), "no entendió"),
])
@pytest.mark.asyncio
async def test_a_server_that_fails_the_test_is_not_saved(srv, reply, why):
    srv.reply = reply
    with pytest.raises(V.ServiceError, match=why):
        await H.use_server(URL)
    assert not H._path().exists()


@pytest.mark.parametrize("url,key", [("", ""), ("ftp://x", ""), ("http://u:p@h", ""), (URL, "con espacio")])
@pytest.mark.asyncio
async def test_odd_data_is_rejected_without_calling(srv, url, key):
    with pytest.raises(V.ServiceError):
        await H.test(url, key)
    assert srv.calls == []


@pytest.mark.asyncio
async def test_if_it_goes_down_local_listens_warns_once_and_retries_later(srv):
    stt = srv.stt()
    await H.use_server(URL)
    good, srv.reply = srv.reply, httpx.ConnectError("x")
    n = len(srv.calls)
    assert [await stt.transcribe(b"x", "audio/webm") for _ in range(3)] == ["local"] * 3
    assert len(srv.calls) == n + 1 and len(srv.notices) == 1 and "no responde" in srv.notices[0]
    assert "no responde" in H.public()["problem"]
    stt.rest = (0, *stt.rest[1:])                            # pasó el minuto y sigue caído: no vuelve a avisar
    assert await stt.transcribe(b"x", "audio/webm") == "local" and len(srv.notices) == 1
    stt.rest, srv.reply = (0, *stt.rest[1:]), good
    assert await stt.transcribe(b"x", "audio/webm") == "Hola, así sueno" and H.public()["problem"] == ""


@pytest.mark.asyncio
async def test_the_environment_variable_still_works_until_something_is_chosen(srv, monkeypatch):
    env = "http://10.0.0.9:9000/otra/ruta"
    monkeypatch.setitem(settings.__dict__, "stt_url", env)
    stt = srv.stt(env)
    assert await stt.transcribe(b"x", "audio/webm") == "Hola, así sueno" and srv.calls[-1][0] == env
    assert H.public()["mode"] == "server" and H.public()["from_env"]
    await H.use_local()
    assert await stt.transcribe(b"x", "audio/webm") == "local" and H.public()["mode"] == "local"


def test_only_the_owner_changes_it():
    assert users.required("stt_save") == users.required("stt_test") == "dueno"
