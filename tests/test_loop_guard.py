"""El freno del chat: el mismo paso idéntico 6 veces seguidas = el agente está trabado."""

from hmi.turn import LOOP_REPEATS, LoopGuard


def test_stops_only_on_identical_consecutive_steps():
    g = LoopGuard()
    step = ("execute_code", "Verificar el estado del equipo")
    assert not any(g.completed(*step) for _ in range(LOOP_REPEATS - 1))
    assert g.completed(*step) and g.count == LOOP_REPEATS


def test_a_different_step_resets_the_count():
    g = LoopGuard(limit=3)
    assert not g.completed("terminal", "ls")
    assert not g.completed("terminal", "ls")
    assert not g.completed("terminal", "cat NOTAS.md")      # avanzó: cuenta de nuevo
    assert not g.completed("terminal", "ls")
    assert not g.completed("terminal", "ls ")               # mismo paso (espacios)
    assert g.completed("terminal", "ls")
