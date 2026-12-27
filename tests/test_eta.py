"""Cuánto falta para que arranque lo que espera."""

from hmi import eta, worker

T0 = 1_000_000
TIMES = {"nova": (10, 30), "": (6, 20)}


def go(ready, waiting, working):
    return eta.starts([{"id": i, "assignee": a} for i, a in ready], waiting, working, T0, TIMES)


def test_what_is_left_of_the_one_working():
    assert eta.left((10, 30), T0 - 4 * 60, T0) == 6
    assert eta.left((10, 30), T0 - 12 * 60, T0) == 18            # pasó lo habitual: vale lo que tarda cuando tarda
    assert eta.left((10, 30), T0 - 40 * 60, T0) is None and eta.left(None, T0, T0) is None


def test_the_queue_of_one_agent_adds_up():
    nova = [{"agent": "nova", "node": "a", "started": T0 - 4 * 60}]
    got = go([("t1", "nova"), ("t2", "nova")], {"t1": {"by": "agent"}, "t2": {"by": "agent"}}, nova)
    assert got == {"t1": 6, "t2": 16}


def test_waiting_for_a_place_takes_the_first_that_frees_up():
    both = [{"agent": "nova", "node": "a", "started": T0 - 4 * 60}, {"agent": "iris", "node": "a", "started": T0 - 60}]
    here = {"by": "place", "url": "a"}
    got = go([("t1", "orion"), ("t2", "lince"), ("t3", "vigia")], {"t1": here, "t2": here, "t3": here}, both)
    assert got == {"t1": 5, "t2": 6, "t3": 11}


def test_no_guess_when_there_is_nothing_to_guess_from():
    assert go([("t1", "nova")], {"t1": {"by": ""}}, []) == {}                                    # espera a su modelo
    late = [{"agent": "nova", "node": "a", "started": T0 - 90 * 60}]
    assert go([("t1", "nova")], {"t1": {"by": "agent"}}, late) == {}
    assert eta.text(None) == "" and "5" in eta.text(1) and "15" in eta.text(11) and "min" not in eta.text(200)


def test_it_is_said_next_to_the_reason(monkeypatch):
    monkeypatch.setitem(worker.held, "t_1", {"text": "Nova está con otra tarea", "eta": 7.0})
    monkeypatch.setattr(worker, "_tries", lambda: {})
    assert worker.doing("t_1", "ready")["text"] == "Nova está con otra tarea. Arranca en unos 10 min"
