"""Mérito de los subagentes: eventos con decaimiento, peso del voto acotado y votos ponderados en las reuniones."""

import time

from hmi import meeting, merit


def _clean():
    merit._path().unlink(missing_ok=True)


def test_weight_is_bounded_and_neutral_without_history():
    _clean()
    assert merit.weight("nadie") == 1.0
    assert merit.weight("default") == 1.0
    assert merit.weight_for(1000) == merit.W_MAX
    assert merit.weight_for(-1000) == merit.W_MIN
    assert 1.0 < merit.weight_for(3) < merit.W_MAX


def test_praise_counts_more_and_old_events_fade():
    _clean()
    merit.add("dev", "elogio", "t_aaaaaa", "quedó lindo")
    merit.add("maria", "primer_intento", "t_bbbbbb", ts=time.time() - 90 * 86400)       # tres vidas medias
    assert merit.score("dev") == 3.0
    assert 0 < merit.score("maria") <= merit.POINTS["primer_intento"] / 8 + 0.01       # tres vidas medias
    assert merit.weight("dev") > merit.weight("maria") >= 1.0
    s = merit.summary("dev")
    assert s["praise"] == 1 and s["recent"][0]["label"] == "elogio tuyo"


def test_invalid_agent_or_kind_is_ignored():
    _clean()
    assert merit.add("default", "elogio") is None           # el principal no compite
    assert merit.add("dev", "inventado") is None
    assert merit.add("../x", "elogio") is None


def test_sweep_counts_first_try_once():
    _clean()
    tasks = [{"id": "t_1a2b3c", "assignee": "dev", "status": "done", "runs": 1, "title": "x", "completed": time.time()},
             {"id": "t_4d5e6f", "assignee": "dev", "status": "done", "runs": 3, "title": "y", "completed": time.time()},
             {"id": "t_7a8b9c", "assignee": "dev", "status": "blocked", "runs": 1, "title": "z"}]
    assert len(merit.sweep(tasks)) == 1
    assert merit.sweep(tasks) == []
    assert merit.score("dev") == merit.POINTS["primer_intento"]


def test_rank_weights_votes_by_merit():
    props = [{"n": 0, "votes": [{"score": 5, "w": 1.5}, {"score": 1, "w": 0.75}]},
             {"n": 1, "votes": [{"score": 3}, {"score": 3}]}]
    ranked = meeting.rank(props)
    assert [p["n"] for p in ranked] == [0, 1]
    assert ranked[0]["score"] == round((5 * 1.5 + 1 * 0.75) / 2.25, 1)


def test_level_only_goes_up_with_xp():
    from hmi import merit as M
    assert M.level(0, {}) == {"level": 1, "xp": 0, "from": 0, "to": 50}
    assert M.level(5, {})["level"] == 2                       # 50 XP
    lv = M.level(82, {"primer_intento": 20, "elogio": 1, "critica": 3, "bucle": 2})
    assert lv["xp"] == 820 + 100 + 40 and lv["level"] == 6    # críticas y bucles no restan experiencia
    assert lv["from"] <= lv["xp"] < lv["to"]


def test_class_from_stored_role_or_description(monkeypatch):
    from hmi import team
    import hmi.team_actions as TA
    monkeypatch.setattr(TA, "stored_role", lambda n: "writer" if n == "ana" else "")
    assert team.role_of({"id": "ana"}) == "writer"
    assert team.role_of({"id": "x", "description": "Seguridad informática: audita vulnerabilidades"}) == "security"
    assert team.role_of({"id": "y", "description": "Desarrollador de software con OpenCode"}) == "dev"
    assert team.role_of({"id": "z", "description": "Hace planillas"}) == "custom"
    assert team.role_of({"id": "default", "main": True}) == "lead"
