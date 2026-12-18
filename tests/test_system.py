"""Panel Sistema: secretos ocultos, acciones validadas, métricas de una respuesta."""

import pytest

from hmi import system
from hmi.turn import turn_stats


def test_redact_hides_secrets_but_keeps_env_references():
    cfg = {"model": {"api_key": "sk-123", "base_url": "http://x"},
           "auxiliary": {"vision": {"api_key": "${VISION_KEY}"}},
           "telegram": {"bot_token": "123:abc", "allowed": [1, 2]},
           "auth": {"password": "x", "enabled": True}}
    out = system.redact(cfg)
    assert out["model"] == {"api_key": "•••", "base_url": "http://x"}
    assert out["auxiliary"]["vision"]["api_key"] == "${VISION_KEY}"
    assert out["telegram"]["bot_token"] == "•••"
    assert out["auth"] == {"password": "•••", "enabled": True}


@pytest.mark.asyncio
@pytest.mark.parametrize("job_id, action", [("abc", "delete"), ("../etc", "run"), ("", "run"), ("a b", "pause")])
async def test_job_action_rejects_bad_input(job_id, action):
    assert await system.job_action(job_id, action) is False


def test_turn_stats(monkeypatch):
    import hmi.turn as t
    monkeypatch.setattr(t.time, "monotonic", lambda: 12.0)
    s = turn_stats(10.0, 10.5, {"completion_tokens": 150}, False)
    assert s == {"ttft": 0.5, "total": 2.0, "tokens": 150, "tps": 100.0, "tools": False}
    assert turn_stats(10.0, 10.5, {"completion_tokens": 150}, True)["tps"] is None
    assert turn_stats(None, None, None, False) is None
