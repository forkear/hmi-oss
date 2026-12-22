"""Hablar con un subagente: su ruta en Hermes, su clave y su voz."""

import asyncio

from hmi import agents, voices
from hmi.hermes import Hermes


def test_key_is_created_once_and_private(tmp_path, monkeypatch):
    monkeypatch.setattr(agents, "profile_dir", lambda name: tmp_path / name)
    env = tmp_path / "dev" / ".env"
    env.parent.mkdir()
    env.write_text("OTRA=1")
    k1 = agents.key_for("dev")
    k2 = agents.key_for("dev")
    assert k1 == k2 and len(k1) >= 32
    text = env.read_text()
    assert text.startswith("OTRA=1\n") and text.count("API_SERVER_KEY=") == 1
    assert env.stat().st_mode & 0o777 == 0o600


def test_urls_and_labels():
    assert agents.url_for("default").endswith(":8642") or "/p/" not in agents.url_for("default")
    assert agents.url_for("dev").endswith("/p/dev")
    from hmi import identity
    assert agents.label("default") == identity.main_label() and agents.label("maria") == "Maria"


def test_client_follows_the_agent():
    h = Hermes("http://127.0.0.1:1", "clave-principal")
    main = h.client
    h.use_agent("dev", "http://127.0.0.1:1/p/dev", "clave-dev-1234567890")
    assert h.client is not main and str(h.client.base_url).rstrip("/").endswith("/p/dev")
    assert h.client.headers["Authorization"] == "Bearer clave-dev-1234567890"
    same = h.client
    h.use_agent("dev", "http://127.0.0.1:1/p/dev", "clave-dev-1234567890")
    assert h.client is same                     # se reusa
    h.use_agent("default")
    assert h.client is main
    asyncio.run(h.close())


class FakeState:
    def __init__(self, data):
        self.data = data

    def update(self, **kw):
        self.data.update(kw)


def test_each_agent_has_its_voice(monkeypatch):
    st = FakeState({"agent": "default", "voice": {"key": "es_MX-claude-high", "speaker": None}})
    st.shared = st.data                              # la voz es de todos (runtime.State.shared)
    monkeypatch.setattr(voices, "_state", lambda: st)
    monkeypatch.setattr(voices, "installed", lambda: {"es_MX-claude-high": 1, "es_ES-davefx-medium": 1})
    assert voices.current("dev")["key"] == "es_MX-claude-high"       # sin elegir: la de Aurora
    voices.save("dev", "es_ES-davefx-medium", None)
    assert voices.current("dev")["key"] == "es_ES-davefx-medium"
    assert voices.current("default")["key"] == "es_MX-claude-high"
    st.data["agent"] = "dev"
    assert voices.current()["key"] == "es_ES-davefx-medium"          # el actual
    assert voices.in_use() == {"es_MX-claude-high", "es_ES-davefx-medium"}
