"""El nombre y la voz de cada agente."""

from hmi import agents, voices


def test_labels():
    from hmi import identity
    assert agents.label("default") == identity.main_label() and agents.label("maria") == "Maria"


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
