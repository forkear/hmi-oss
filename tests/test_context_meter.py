"""Medidor de contexto: estima el tamaño real (no la suma de todas las llamadas del turno) y se calibra solo."""

import asyncio

from hmi import context_meter as C
from hmi import summarize as S


def test_chars_include_tool_calls():
    ms = [{"role": "user", "content": "hola"}, {"role": "assistant", "content": "", "tool_calls": [{"x": 1}]},
          {"role": "tool", "content": "salida"}]
    assert C.message_chars(ms) == 4 + len('[{"x": 1}]') + 6


def test_calibrate_only_with_one_model_call():
    msgs = [{"role": "user", "content": "x" * 3600}, {"role": "assistant", "content": "ok"}]
    prev = {"sid": "s", "api": 10, "inp": 50000}
    one = {"api_call_count": 11, "input_tokens": 50000 + 21000, "cache_read_tokens": 0}
    # pedido exacto 21000 = fijo + 1000 tokens de mensajes → fijo 20000, promediado con el anterior
    assert C.calibrate(prev, "s", one, msgs, 22000) == 21000
    many = {"api_call_count": 15, "input_tokens": 200000, "cache_read_tokens": 0}
    assert C.calibrate(prev, "s", many, msgs, 22000) == 22000
    assert C.calibrate(prev, "otra", one, msgs, 22000) == 22000
    absurd = {"api_call_count": 11, "input_tokens": 50000 + 500, "cache_read_tokens": 0}
    assert C.calibrate(prev, "s", absurd, msgs, 22000) == 22000


class FakeHermes:
    def __init__(self, sess, msgs):
        self.sess, self.msgs = sess, msgs

    async def get_session(self, sid):
        return self.sess

    async def raw_messages(self, sid):
        return self.msgs


class FakeState:
    def __init__(self):
        self.data = {}

    def update(self, **k):
        self.data.update(k)


def test_measure_uses_messages_not_turn_sum(monkeypatch):
    async def window():
        return 100000
    monkeypatch.setattr(C, "window", window)
    st = FakeState()
    # el turno sumó 1,8 M de tokens en 299 llamadas: eso NO es el contexto
    h = FakeHermes({"api_call_count": 299, "input_tokens": 1800000, "cache_read_tokens": 0},
                   [{"role": "user", "content": "x" * 36000}])
    info = asyncio.run(C.measure(h, st, "s"))
    assert info == {"pct": 32, "tokens": 32000, "window": 100000}
    assert st.data["ctx_calib"] == {"sid": "s", "api": 299, "inp": 1800000}


def test_summary_transcript_and_block():
    items = [{"role": "user", "text": "Arreglá el modo oscuro"},
             {"role": "assistant", "text": "Listo, se lo pedí a Dev.", "tools": [{"tool": "terminal"}, {"tool": "terminal"}]}]
    t = S.transcript(items, "Aurora")
    assert t == "Usuario: Arreglá el modo oscuro\nAurora: Listo, se lo pedí a Dev. [usó: terminal]"
    b = S.context_block("Clima", "- modo oscuro hecho")
    assert "«Clima»" in b and "- modo oscuro hecho" in b and b.startswith("[Contexto para vos")


def test_summary_refuses_tiny_conversations():
    import pytest
    with pytest.raises(S.LLMError):
        asyncio.run(S.summarize([{"role": "user", "text": "hola"}], "Aurora"))
