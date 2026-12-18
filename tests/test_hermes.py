import json

import httpx
import pytest

from hmi.hermes import Hermes, HermesError, HermesStreamError


def hermes_with(handler) -> Hermes:
    h = Hermes("http://hermes.test", "k")
    h.client = httpx.AsyncClient(base_url="http://hermes.test", transport=httpx.MockTransport(handler))
    return h


def sse(*frames) -> bytes:
    out = []
    for f in frames:
        if isinstance(f, tuple):
            out.append(f"event: {f[0]}\ndata: {json.dumps(f[1])}\n\n")
        elif f == "[DONE]":
            out.append("data: [DONE]\n\n")
        else:
            out.append(f"data: {json.dumps(f)}\n\n")
    return "".join(out).encode()


async def collect(h):
    return [(e.kind, e.data) async for e in h.stream_chat("s1", "hola")]


@pytest.mark.asyncio
async def test_stream_text_tools_and_usage():
    body = sse({"id": "run1", "choices": [{"delta": {"content": "Ho"}}]},
               ("hermes.tool.progress", {"tool": "terminal", "toolCallId": "c1", "status": "running"}),
               {"id": "run1", "choices": [{"delta": {"content": "la"}}], "usage": {"prompt_tokens": 10}},
               "[DONE]")
    events = await collect(hermes_with(lambda r: httpx.Response(200, content=body)))
    assert ("id", "run1") in events
    assert "".join(d for k, d in events if k == "text") == "Hola"
    assert any(k == "tool" for k, _ in events)
    assert ("usage", {"prompt_tokens": 10}) in events
    assert events[-1][0] == "done"


@pytest.mark.asyncio
async def test_error_inside_stream_is_raised():
    body = sse({"id": "r", "choices": [{"delta": {}, "finish_reason": "error"}], "error": {"message": "not_found"}},
               "[DONE]")
    with pytest.raises(HermesStreamError, match="not_found"):
        await collect(hermes_with(lambda r: httpx.Response(200, content=body)))


@pytest.mark.asyncio
async def test_http_error_status_is_raised():
    with pytest.raises(HermesError) as e:
        await collect(hermes_with(lambda r: httpx.Response(401, text="bad key")))
    assert e.value.status == 401


@pytest.mark.asyncio
@pytest.mark.parametrize("status,code,expected", [
    (201, None, True),
    (409, "session_exists", True),
    (409, "session_deleted", False),
    (400, "invalid_session_id", False),
])
async def test_ensure_session(status, code, expected):
    def handler(request):
        assert request.method == "POST" and request.url.path == "/api/sessions"
        assert json.loads(request.content)["source"] == "api_server"
        return httpx.Response(status, json={"error": {"code": code}} if code else {"session": {}})
    assert await hermes_with(handler).ensure_session("s1") is expected


@pytest.mark.asyncio
async def test_ensure_session_without_hermes_raises():
    def handler(request):
        raise httpx.ConnectError("down")
    with pytest.raises(HermesError):
        await hermes_with(handler).ensure_session("s1")


@pytest.mark.asyncio
async def test_approve_names_the_pending_request():
    """Con session authority: la aprobación lleva request_id y execution_generation del run."""
    seen = {}

    def handler(req):
        if req.method == "GET":
            return httpx.Response(200, json={"run_id": "r1", "status": "waiting_for_approval", "execution_generation": 3,
                                             "pending_controls": [{"kind": "clarify", "prompt_id": "c1"},
                                                                  {"kind": "approval", "prompt_id": "p9"}]})
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"run_id": "r1"})

    ok, reason = await hermes_with(handler).approve("r1", "once")
    assert ok and reason == ""
    assert seen["body"] == {"choice": "once", "request_id": "p9", "execution_generation": 3}


@pytest.mark.asyncio
async def test_approve_legacy_without_authority():
    seen = {}

    def handler(req):
        if req.method == "GET":
            return httpx.Response(404, json={"error": {"message": "not found"}})
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={})

    assert (await hermes_with(handler).approve("r1", "deny"))[0]
    assert seen["body"] == {"choice": "deny"}


@pytest.mark.asyncio
async def test_approve_reports_why_it_failed():
    def handler(req):
        if req.method == "GET":
            return httpx.Response(200, json={"execution_generation": 1, "pending_controls": []})
        raise AssertionError("no debería intentar aprobar algo que ya no está pendiente")

    ok, reason = await hermes_with(handler).approve("r1", "once")
    assert not ok and "pendiente" in reason

    def rejecting(req):
        if req.method == "GET":
            return httpx.Response(404)
        return httpx.Response(400, json={"error": {"message": "invalid_params", "code": "invalid_params"}})

    ok, reason = await hermes_with(rejecting).approve("r1", "once")
    assert not ok and "400" in reason and "invalid_params" in reason
