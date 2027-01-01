"""Los servicios de internet: cómo se les habla, qué modelos muestran, y que nada de la casa salga sin que alguien lo elija."""

import dataclasses
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

from hmi import app_ai, main_model, nodes as N, providers as P, team

CLAUDE = P.KNOWN["anthropic"]["url"]


@pytest.fixture
def service(monkeypatch):
    """Un servicio de mentira en el lugar del de verdad: anota los pedidos y contesta la lista de Anthropic."""
    seen = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            seen.append((self.path, dict(self.headers)))
            good = self.headers.get("x-api-key") == "sk-buena-123"
            body = json.dumps({"data": [
                {"id": "claude-nuevo-9", "display_name": "Claude Nuevo 9", "max_input_tokens": 1000000, "capabilities": {"image_input": {"supported": True}}},
                {"id": "claude-viejo-1", "display_name": "Claude Viejo 1", "max_input_tokens": 200000, "capabilities": {"image_input": {"supported": False}}}]}
                if good else {"error": {"message": "invalid x-api-key"}}).encode()
            self.send_response(200 if good else 401)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}/v1"
    monkeypatch.setitem(P.KNOWN, "anthropic", {**P.KNOWN["anthropic"], "url": url})
    monkeypatch.setitem(P._BY_URL, url, "anthropic")
    N._cache.pop(url, None)
    yield url, seen
    srv.shutdown()


def test_addresses_are_kept_as_they_are():
    assert all(N.norm_url(p["url"]) == p["url"] for p in P.KNOWN.values())       # la de Google no termina en /v1
    assert P.of("http://192.168.1.30:8080/v1") == ""


def test_home_servers_get_the_request_untouched():
    body = {"model": "q", "temperature": 0.2, "max_tokens": 50, "chat_template_kwargs": {"enable_thinking": False}}
    assert P.ask("http://gpu:8080/v1", body) is body


@pytest.mark.parametrize("pid,limit", [("anthropic", "max_tokens"), ("openai", "max_completion_tokens"), ("google", "max_tokens")])
def test_online_services_get_only_what_they_accept(pid, limit):
    body = {"model": "x", "messages": [], "temperature": 0, "top_p": 1, "max_tokens": 50, "chat_template_kwargs": {}}
    out = P.ask(P.KNOWN[pid]["url"], body)
    assert set(out) == {"model", "messages", limit} and out[limit] == P.ROOM and body["max_tokens"] == 50


def test_only_models_that_chat():
    rows = [{"id": "gpt-5", "created": 2}, {"id": "gpt-6", "created": 9}, {"id": "gpt-image-2", "created": 10}, {"id": "text-embedding-3-large", "created": 1}, {"id": "whisper-1"}]
    assert P.models("openai", {"data": rows})[0] == ["gpt-6", "gpt-5"]
    assert P.models("google", {"data": [{"id": "models/gemini-4"}, {"id": "models/gemini-embedding-2"}]})[0] == ["gemini-4"]
    router = [{"id": "a/x", "supported_parameters": ["tools"], "context_length": 9, "architecture": {"input_modalities": ["text", "image"]}}, {"id": "a/y", "supported_parameters": ["seed"]}]
    ids, info = P.models("openrouter", {"data": router})
    assert ids == ["a/x"] and info["a/x"]["vision"] and info["a/x"]["tools"]


def test_check_and_node(service, monkeypatch):
    url, seen = service
    assert P.check("anthropic", "sk-mala-123")[0] == "clave"
    why, ids, _ = P.check("anthropic", "sk-buena-123")
    assert why == "" and ids == ["claude-nuevo-9", "claude-viejo-1"]
    assert "Authorization" not in seen[-1][1]
    monkeypatch.setattr(team, "account_keys", lambda: {"anthropic": "sk-buena-123", "opencode": "otra-clave"})
    monkeypatch.setattr(N, "_saved", lambda: [])
    (n,) = N.online(True)
    assert n.ok and n.account == "anthropic" and n.vision == ["claude-nuevo-9"] and n.info["claude-nuevo-9"]["context"] == 1000000
    assert "sk-buena" not in json.dumps(n.public())
    assert N.find(url) is n and main_model.unfit(n, "claude-nuevo-9") == ""


def test_nothing_goes_out_by_itself(service, monkeypatch):
    """Con una cuenta conectada, ni el modelo para empezar, ni las fotos, ni las aplicaciones la toman solas."""
    monkeypatch.setattr(team, "account_keys", lambda: {"anthropic": "sk-buena-123"})
    monkeypatch.setattr(N, "_saved", lambda: [])
    monkeypatch.setattr(N, "_discovered", lambda: [])
    from hmi import eyes, system
    monkeypatch.setattr(system, "models", lambda: {})
    monkeypatch.setattr(eyes, "_saved", lambda: {})
    monkeypatch.setattr(eyes, "settings", dataclasses.replace(eyes.settings, vision={}))
    assert N.online(True)[0].ok
    assert N.listing(True) == [] and N.vision_models() == [] and main_model.pick(N.listing())[0] == []
    assert eyes.automatic() is None and app_ai._model("texto", True) is None


def test_a_model_opencode_does_not_know_yet():
    have = ["anthropic/claude-opus-4-8", "anthropic/claude-opus-5-5", "anthropic/claude-opus-5-5-fast", "anthropic/claude-opus-4-5-20251101", "anthropic/claude-sonnet-5-5"]
    assert P.closest("anthropic/claude-opus-5-6", have) == "anthropic/claude-opus-5-5"
    assert P.closest("anthropic/claude-sonnet-5-5", have) == "anthropic/claude-sonnet-5-5" and P.closest("openai/gpt-9", have) == ""
