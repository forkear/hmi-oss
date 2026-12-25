"""El seguimiento: qué modelo usó cada agente, cuándo cambió y por qué."""

import dataclasses
import time

import pytest

from hmi import model_log as L, nodes, team, usage

DEEP, QWEN = "opencode/deepseek-free", "casa/qwen"


@pytest.fixture
def log(tmp_path, monkeypatch):
    monkeypatch.setattr(usage, "settings", dataclasses.replace(usage.settings, data_dir=tmp_path / "data"))
    monkeypatch.setattr(usage, "sync", lambda force=False: None)
    monkeypatch.setattr(usage, "_server_names", lambda: {"casa": "Malenia"})
    monkeypatch.setattr(team, "provider_urls", lambda: {"casa": "http://192.168.0.5:1/v1"})
    monkeypatch.setattr(L, "_people", lambda: {"ana": "Ana"})
    clock = [time.time() - 40 * 86400]
    monkeypatch.setattr(L.time, "time", lambda: clock[0])

    def use(model, at=None, task="t_1", agent="orion", kind="task"):
        with usage._db() as con:
            n = con.execute("SELECT COUNT(*) FROM uso").fetchone()[0]
            usage._put(con, id=f"u{n}", at=at or clock[0], kind=kind, model=model, agent=agent, task=task, input=100, output=10)

    def later(hours=1):
        clock[0] += hours * 3600
    return type("Log", (), {"use": staticmethod(use), "later": staticmethod(later), "clock": clock})


def kinds(days=0, agent="orion"):
    return [(i["kind"], i["model"], i["side"]) for i in L.report(agent, days)["items"]]


def test_a_replacement_opens_a_branch_and_comes_back(log):
    L.seed("orion", DEEP)
    log.later()
    L.started("orion", "t_1", DEEP, DEEP, DEEP)                              # igual que antes: no es un cambio
    log.use(DEEP)
    log.later()
    L.switched("orion", "t_1", DEEP, QWEN, "quota", "sin cupo; vuelve cerca de las 12:51")
    log.use(QWEN); log.use(QWEN)
    log.later()
    L.started("orion", "t_2", DEEP, DEEP, QWEN, "quota", "sin cupo")         # la siguiente sigue con el reemplazo
    log.later()
    L.started("orion", "t_3", DEEP, DEEP, DEEP)
    assert kinds() == [("back", DEEP, False), ("quota", QWEN, True), ("start", DEEP, False)]
    r = L.report("orion", 0)
    sub = r["items"][1]
    assert (sub["calls"], sub["tokens"], sub["local"], sub["server"]) == (2, 220, True, "Malenia")
    assert "12:51" in sub["why"] and sub["chosen"] == "deepseek-free" and sub["until"] == r["items"][0]["at"]
    assert [m["model"] for m in r["models"]] == [QWEN, DEEP] and r["items"][0]["until"] is None


def test_who_changed_it(log):
    L.chose("orion", DEEP, DEEP, who="ana")
    assert kinds() == []
    L.chose("orion", DEEP, QWEN, "asked", "ana")
    assert kinds() == [("asked", QWEN, False), ("start", DEEP, False)]
    assert L.report("orion", 0)["items"][0]["who"] == "Ana"
    log.later()
    L.started("orion", "t_1", DEEP, DEEP, DEEP)                              # alguien lo cambió por fuera de la app
    assert kinds()[0] == ("choice", DEEP, False)


def test_a_task_with_its_own_model_and_one_that_stops(log):
    L.started("orion", "t_1", DEEP, QWEN, QWEN)
    assert kinds() == [("task", QWEN, True)]
    for _ in range(2):
        L.stopped("orion", "t_2", DEEP, DEEP, "sin cupo")
    assert kinds()[0] == ("none", DEEP, False) and len(kinds()) == 2
    L.started("orion", "t_2", DEEP, DEEP, DEEP)
    assert kinds()[0][0] == "back"


def test_what_happened_before_tracking_comes_from_usage(log):
    for m in (QWEN, QWEN, DEEP, QWEN):
        log.use(m)
        log.later()
    log.use(DEEP, kind="vision")
    log.use(DEEP, agent="nova")
    assert kinds() == [("past", QWEN, False), ("past", DEEP, False), ("past", QWEN, False)]
    L.seed("orion", QWEN)                                                    # venía con el mismo: no es un cambio
    assert len(kinds()) == 3
    log.later()
    L.switched("orion", "t_9", QWEN, DEEP, "down", "apagado")
    assert kinds()[0] == ("down", DEEP, True) and len(kinds()) == 4


def test_the_period_keeps_the_stretch_that_was_already_running(log):
    L.seed("orion", DEEP)
    log.use(DEEP)
    log.later(24)
    L.chose("orion", DEEP, QWEN)
    log.clock[0] += 38 * 86400
    r = L.report("orion", 7)
    assert [i["model"] for i in r["items"]] == [QWEN] and r["models"] == [] and r["order"] == [DEEP, QWEN]
    assert len(L.report("orion", 0)["items"]) == 2
