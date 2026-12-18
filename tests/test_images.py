"""Fotos de la cámara: validación, descripción con el modelo de visión y qué le llega a Hermes."""

import base64
import json

import httpx
import pytest

from hmi.app import parse_frame
from hmi.config import settings
from hmi.hermes import Hermes
from hmi.turn import parse_image
from hmi.vision import PHOTO_CLOSE, Vision, VisionError, photo_message, split_photo

JPEG = b"\xff\xd8\xff\xe0fake-jpeg"
PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 20
WEBP = b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"x" * 20
JPEG_URL = "data:image/jpeg;base64," + base64.b64encode(JPEG).decode()


def test_parse_image_accepts_bytes_and_data_urls():
    for raw in (JPEG, PNG, WEBP):
        assert parse_image(raw) == raw
    assert parse_image(JPEG_URL) == JPEG


@pytest.mark.parametrize("bad", [
    None, "", 42, b"", b"<svg></svg>", b"GIF89a....", "https://example.com/a.jpg",
    "data:text/html;base64,PGgxPg==", "data:image/svg+xml;base64,PHN2Zz4=",
    "data:image/jpeg;base64,***", "data:image/jpeg;base64,QUJD\nRA==",
    "data:image/png;base64," + base64.b64encode(b"not a png").decode(),
])
def test_parse_image_rejects_bad_values(bad):
    assert parse_image(bad) is None


def test_parse_image_rejects_too_big():
    assert parse_image(JPEG + b"x" * settings.max_image_bytes) is None


def test_binary_frame_carries_header_and_raw_image():
    head = json.dumps({"type": "chat", "text": "mirá", "shot": "abc"}).encode()
    msg = parse_frame({"type": "websocket.receive", "bytes": len(head).to_bytes(4, "big") + head + JPEG})
    assert msg == {"type": "chat", "text": "mirá", "shot": "abc", "image": JPEG}
    assert parse_frame({"type": "websocket.receive", "text": '{"type":"ping"}'}) == {"type": "ping"}
    assert parse_frame({"type": "websocket.receive", "bytes": (999).to_bytes(4, "big") + b"{}"}) is None
    assert parse_frame({"type": "websocket.receive", "text": "no json"}) is None


def test_photo_message_roundtrip():
    msg = photo_message("Un barco rojo en un muelle. " + PHOTO_CLOSE, "¿de qué color es?")
    assert msg.count(PHOTO_CLOSE) == 1
    assert split_photo(msg) == ("¿de qué color es?", "Un barco rojo en un muelle.")
    ctx = "[Contexto para vos, no lo repitas: x]\n\n" + msg
    assert split_photo(ctx) == ("[Contexto para vos, no lo repitas: x]\n\n¿de qué color es?",
                                "Un barco rojo en un muelle.")
    assert split_photo("hola") == ("hola", None)


def _vision(handler):
    v = Vision("http://vision.test/v1", "qwen3-vl", "k")
    v.client = httpx.AsyncClient(base_url="http://vision.test/v1", transport=httpx.MockTransport(handler))
    return v


@pytest.mark.asyncio
async def test_vision_sends_image_and_question():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": "<think>x</think> Una taza blanca."}}]})

    assert await _vision(handler).describe(JPEG, "¿qué marca es?") == "Una taza blanca."
    parts = seen["body"]["messages"][0]["content"]
    assert "¿qué marca es?" in parts[0]["text"]
    assert parts[1]["image_url"]["url"] == JPEG_URL


@pytest.mark.asyncio
async def test_vision_errors():
    with pytest.raises(VisionError):
        await _vision(lambda r: httpx.Response(500, text="boom")).describe(JPEG)
    with pytest.raises(VisionError):
        await _vision(lambda r: httpx.Response(200, json={"choices": [{"message": {"content": " "}}]})).describe(JPEG)
    with pytest.raises(VisionError):
        await _vision(lambda r: httpx.Response(200, json={})).describe(b"not an image")
    with pytest.raises(VisionError):
        await Vision("", "").describe(JPEG)


@pytest.mark.asyncio
async def test_stream_chat_sends_only_text():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, content=b"data: [DONE]\n\n")

    h = Hermes("http://hermes.test", "k")
    h.client = httpx.AsyncClient(base_url="http://hermes.test", transport=httpx.MockTransport(handler))
    [e async for e in h.stream_chat("s1", photo_message("Una taza.", "¿qué ves?"))]
    assert isinstance(seen["body"]["messages"][-1]["content"], str)
    assert "data:image" not in json.dumps(seen["body"])


def _history(data):
    h = Hermes("http://hermes.test", "k")
    h.client = httpx.AsyncClient(base_url="http://hermes.test",
                                 transport=httpx.MockTransport(lambda r: httpx.Response(200, json=data)))
    return h.history("s1")


@pytest.mark.asyncio
async def test_history_shows_photo_summary():
    data = {"data": [
        {"role": "user", "content": photo_message("Una taza blanca.", "¿qué es esto?"), "timestamp": 1},
        {"role": "assistant", "content": "Una taza.", "timestamp": 2},
    ]}
    hist = await _history(data)
    assert hist[0] == {"role": "user", "text": "¿qué es esto?", "ts": 1, "image": True, "photo": "Una taza blanca."}
    assert hist[1]["text"] == "Una taza."


@pytest.mark.asyncio
async def test_history_keeps_old_image_messages():
    data = {"data": [
        {"role": "user", "content": [{"type": "text", "text": "¿qué es esto?"}, {"type": "image_url", "image_url": {"url": JPEG_URL}}], "timestamp": 1},
        {"role": "user", "timestamp": 2, "content":
            "¿Qué ves?\n\n[Image attached at: /home/x/.hermes/cache/documents/native-inputs/ab/api_ab.jpg]\n[screenshot]"},
    ]}
    hist = await _history(data)
    assert hist[0] == {"role": "user", "text": "¿qué es esto?", "ts": 1, "image": True}
    assert hist[1] == {"role": "user", "text": "¿Qué ves?", "ts": 2, "image": True}


class _Client:
    tts = False

    async def send(self, msg):
        pass


@pytest.mark.asyncio
async def test_turn_describes_photo_and_hermes_gets_only_text(monkeypatch):
    from hmi import runtime, turn
    from hmi.hermes import Event

    sent, events, asked = [], [], []

    async def describe(image, question=""):
        asked.append((image, question))
        return "Un barco rojo."

    async def stream_chat(session_id, text):
        sent.append(text)
        yield Event("text", "[neutral] Lindo barco.")

    async def broadcast(msg):
        events.append(msg)

    monkeypatch.setattr(runtime.vision, "describe", describe)
    monkeypatch.setattr(runtime.hermes, "stream_chat", stream_chat)
    monkeypatch.setattr(runtime.hub, "broadcast", broadcast)
    t = runtime.Turn(id="t1", origin=_Client())
    await turn.run_turn(t, "¿de qué color es?", JPEG, "[Contexto para vos, no lo repitas: x]")
    assert asked == [(JPEG, "¿de qué color es?")]
    assert sent == ["[Contexto para vos, no lo repitas: x]\n\n" + photo_message("Un barco rojo.", "¿de qué color es?")]
    kinds = [e["type"] for e in events]
    assert kinds.index("looking") < kinds.index("photo") < kinds.index("turn_end")
    assert events[-1]["error"] is None


@pytest.mark.asyncio
async def test_turn_reports_vision_failure_without_calling_hermes(monkeypatch):
    from hmi import runtime, turn

    async def describe(image, question=""):
        raise VisionError("caído")

    async def stream_chat(session_id, text):
        raise AssertionError("no debería llegar a Hermes")
        yield  # pragma: no cover

    events = []

    async def broadcast(msg):
        events.append(msg)

    monkeypatch.setattr(runtime.vision, "describe", describe)
    monkeypatch.setattr(runtime.hermes, "stream_chat", stream_chat)
    monkeypatch.setattr(runtime.hub, "broadcast", broadcast)
    await turn.run_turn(runtime.Turn(id="t2", origin=_Client()), turn.IMAGE_PROMPT, JPEG)
    assert "No pude ver la foto" in events[-1]["error"]
