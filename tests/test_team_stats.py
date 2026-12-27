"""Rendimiento y consejos del equipo."""

from hmi import team_stats as S
from hmi.users import allowed

DAY = 86400


def run(i, task, agent, result="ok", at=1000, mins=5):
    return {"id": f"{task}:{i}", "task": task, "agent": agent, "result": result, "started": at, "ended": at + mins * 60}


def person(id, cls="dev", **kw):
    return {"id": id, "class": cls, "runs": {"state": "ok"}, **kw}


def stat(first, tried, last=0):
    return {"first": first, "tried": tried, "few": tried < S.ENOUGH, "last": last}


def test_first_try_counts_the_first_attempt_of_each_task():
    out = S.agents([run(1, "a", "nova", "bloqueada"), run(2, "a", "orion"), run(3, "b", "nova", mins=9), run(4, "b", "nova", mins=1),
                    run(5, "c", "nova", ""), run(6, "c", "nova", "en curso")])
    nova, orion = out["nova"], out["orion"]
    assert (nova["done"], nova["tried"], nova["first"], nova["stuck"], nova["minutes"]) == (1, 2, 1, 1, 5)
    assert (orion["done"], orion["tried"], orion["first"]) == (1, 0, 0)          # terminó lo que otro empezó: no es «a la primera»
    assert nova["few"]


def test_period_does_not_turn_a_retry_into_a_first_try():
    out = S.agents([run(1, "a", "nova", "falló", at=1000), run(2, "a", "nova", at=9 * DAY)], start=5 * DAY)
    assert out["nova"]["tried"] == 0 and out["nova"]["done"] == 1 and out["nova"]["stuck"] == 0


def test_advice_for_who_does_not_work():
    now = 100 * DAY
    people = [person("aurora", "lead", main=True), person("nuevo"), person("viejo"), person("quieto"), person("activo")]
    stats = {"quieto": stat(1, 1, now - 20 * DAY), "activo": stat(1, 1, now - DAY)}
    out = S.advice(people, [], stats, {"nuevo": 1, "viejo": 30}, now)
    assert out == [{"kind": "never", "agent": "viejo"}, {"kind": "idle", "agent": "quieto", "days": 20}]


def test_advice_to_share_the_load_only_with_someone_free_of_the_same_role():
    tasks = [{"assignee": "nova", "status": "ready"} for _ in range(3)]
    people = [person("nova"), person("vigia", "security")]
    kinds = lambda: [(a["kind"], a.get("to")) for a in S.advice(people, tasks, {}, {}, 0)]      # noqa: E731
    assert kinds() == []
    people.append(person("orion"))
    assert kinds() == [("loaded", "orion")]
    tasks[0]["waits"] = 1                                                        # espera a otra: pasarla no la apura
    assert kinds() == []


def test_advice_compares_only_the_same_role_and_with_enough_tasks():
    people = [person("nova"), person("orion"), person("iris", "vision")]
    out = S.advice(people, [], {"nova": stat(19, 20, 1), "orion": stat(12, 20, 1), "iris": stat(1, 20, 1)}, {}, 2)
    assert out == [{"kind": "peer", "agent": "orion", "rate": 60, "to": "nova", "best": 95}]
    assert S.advice(people, [], {"nova": stat(19, 20, 1), "orion": stat(2, 5, 1)}, {}, 2) == []


def test_advice_about_models_and_who_can_see_it():
    p = person("lince", runs={"state": "sub", "wants": "A", "model": "B", "why": "no responde"})
    assert S.advice([p], [], {}, {}, 0) == [{"kind": "model_sub", "agent": "lince", "wants": "A", "model": "B", "why": "no responde"}]
    assert allowed("observador", "team_stats")


def test_report_reads_the_ledger(tmp_path, monkeypatch):
    import dataclasses, time
    monkeypatch.setattr(S.usage, "settings", dataclasses.replace(S.usage.settings, data_dir=tmp_path, hermes_home=tmp_path))
    monkeypatch.setattr(S.usage, "sync", lambda force=False: None)
    monkeypatch.setattr(S, "_age", lambda name: 30)
    at = int(time.time()) - 2 * DAY
    with S.usage._db() as con:
        for i, (task, agent) in enumerate([("a", "nova"), ("b", "nova"), ("b", "nova")]):
            con.execute("INSERT INTO corrida VALUES (?,?,?,?,?,?,?,?,?)", (f"{task}:{i}", task, "", agent, "", "", at, at + 60, "ok"))
    out = S.report({"profiles": [person("nova"), person("darkbit", "security")], "tasks": []}, 7)
    assert out["done"] == 2 and sum(p["n"] for p in out["series"]["points"]) == 2 and out["agents"]["nova"]["done"] == 2
    assert out["advice"] == [{"kind": "never", "agent": "darkbit"}]
