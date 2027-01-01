"""La prueba de uso: los ejemplos salen del pedido, otro los hace en el navegador y lo que no da vuelve al agente."""

from pathlib import Path

import pytest

from hmi import asked, rumbo, sandbox, tryout, worker

ONE = {"want": "saco la foto", "expect": ["se ve 10"], "say": "", "photos": [["TOTAL 10"]]}


def test_examples_are_cleaned():
    got = tryout.clean([{"quiero": "a", "espero": "b", "fotos": ["uno", "dos"]}, {"quiero": "sin esperado"}, "x", {"quiero": "c", "espero": "d", "audio": "hola", "fotos": [["r"]]}])
    assert [x["photos"] for x in got] == [[["uno", "dos"]], [["r"]]] and got[1]["say"] == "hola"
    assert tryout.clean(None) == [] and len(tryout.clean([{"quiero": "a", "espero": "b"}] * 9)) == tryout.EXAMPLES
    assert tryout._json('dale:\n```json\n[{"a": 1}]\n```', "[") == [{"a": 1}] and tryout._json("nada", "[") is None


@pytest.mark.asyncio
async def test_what_nobody_asked_for_is_taken_out(monkeypatch):
    async def ask(*a):
        return "1. está en el papel: SI\n2. nadie lo pidió: NO\n3. no se sabe: NO"
    monkeypatch.setattr(tryout, "_ask", ask)
    got = await tryout.vet("x", [{**ONE, "expect": ["se ve 10", "dice «Listo»"]}, {**ONE, "expect": ["es de comida"]}])
    assert [x["expect"] for x in got] == [["se ve 10"]]


def test_it_has_no_rules_for_one_kind_of_application():
    """Los ejemplos salen de cada pedido: acá no va nada de un rubro."""
    text = (tryout._EXAMPLES + tryout._VET + tryout._USE + tryout._JUDGE + worker.USED_IT).lower()
    assert not [w for w in ("ticket", "gasto", "plata", "monto", "precio", "turno", "miles") if w in text]


def test_it_runs_a_copy_with_an_empty_database(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "_psql", lambda sql, **k: type("R", (), {"returncode": 0, "stderr": "", "stdout": ""}))
    assert sandbox.spare_database("mi-app", "postgres://p_mi_app:x@postgres:5432/p_mi_app").endswith("@postgres:5432/e_mi_app")
    text = tryout.script(tmp_path, {"command": "node a.js --port $PORT", "setup": "npm install"}, None)
    assert "--exclude=./.env" in text and "cd /tmp/uso" in text and f"--port {tryout.PORT}" in text
    (tmp_path / "public").mkdir()
    assert "--directory /tmp/uso/public" in tryout.script(tmp_path, {}, tmp_path / "public")


class Page:
    """Un navegador de mentira: anota lo que se le pide."""
    def __init__(self):
        self.did = []

    def do(self, order, timeout=0):
        self.did.append(order)
        return {"ok": True, "screen": "[1 botón «Foto»]\nTotal 0", "events": []}


@pytest.mark.parametrize("judge,result", [("Se ve otro valor.\nERROR REAL", "failed"), ("No cumple, pero lo esperado estaba mal.\nFALSA ALARMA", "unknown")])
def test_a_failure_counts_only_if_a_second_look_agrees(monkeypatch, judge, result):
    says = iter(['{"accion": "escribir", "n": 1, "texto": "10"}', '{"accion": "tocar", "n": 1}', '{"accion": "archivo", "nombre": "otra.jpg"}', '{"accion": "fin", "resultado": "fallo", "vi": "Total 0"}', judge])

    async def ask(*a):
        return next(says)
    monkeypatch.setattr(tryout, "_ask", ask)
    b = Page()
    got = tryout._try(b, ONE, "", lambda: False)
    assert got["result"] == result and got["saw"] == "Total 0"
    assert b.did[0]["draw"] == "foto1.jpg" and b.did[-1]["nombre"] == "foto1.jpg"       # la del ejemplo, aunque la nombre mal
    assert "a mano" in got["steps"][0] and "botón «Foto»" in got["steps"][1]
    assert not [d for d in b.did if d.get("accion") == "escribir"]


def _work(monkeypatch, tmp_path, results):
    from hmi import opencode_bridge
    sent, known = [], []

    def run(work, model, message, **k):
        sent.append(message)
        (Path(work) / "a.js").write_text(str(len(sent)))
        return {"session": "s1", "text": ["hecho"], "errors": [], "timed_out": False, "code": 0}
    monkeypatch.setattr(opencode_bridge, "run_opencode", run)
    monkeypatch.setattr(worker, "agent_card", lambda a: {"name": a, "description": "", "soul": "", "role": "dev"})
    monkeypatch.setattr(worker, "model_for", lambda *a: "p/m")
    monkeypatch.setattr(worker, "_watch_loops", lambda *a: None)
    monkeypatch.setattr(worker, "project_kind", lambda s: "app")
    monkeypatch.setattr(worker, "verify", lambda *a: (True, ["anda"]))
    monkeypatch.setattr(asked, "unmet", lambda *a: [])
    monkeypatch.setattr(asked, "_stays_home", lambda m: True)
    monkeypatch.setattr(rumbo, "read", lambda s: {"objetivo": ""})
    left = iter(results)

    def use(task, slug, goal, before, stop, name):
        known.append(before)
        return next(left)
    monkeypatch.setattr(tryout, "run", use)
    return worker.run_task(worker.Job(task="t", agent="nova", node=""), {"id": "t", "title": "x", "slug": "demo", "workspace": str(tmp_path)}), sent, known


def _r(**k):
    return {"examples": [ONE], "ok": [], "failed": [], "unknown": [], **{a: [{**ONE, "saw": "Total 0", "steps": ["1. tocar"]}] for a in k}}


def test_what_fails_goes_back_with_the_example_and_is_tried_again(monkeypatch, tmp_path):
    res, sent, known = _work(monkeypatch, tmp_path, [_r(failed=1), _r(ok=1)])
    assert res["ok"] and len(sent) == 2 and "TOTAL 10" in sent[1] and "Total 0" in sent[1]
    assert known == [None, [ONE]] and "anduvo: saco la foto" in res["summary"]


def test_if_it_cannot_be_fixed_the_person_is_told_first(monkeypatch, tmp_path):
    res, sent, _ = _work(monkeypatch, tmp_path, [_r(failed=1)] * 5)
    assert len(sent) == 1 + worker.USE_ROUNDS and res["summary"].startswith("Lo usé como una persona y NO anduvo")


def test_without_a_browser_the_work_goes_on(monkeypatch, tmp_path):
    res, sent, _ = _work(monkeypatch, tmp_path, [None])
    assert res["ok"] and len(sent) == 1 and res["summary"] == "hecho"


def test_a_button_that_does_nothing_is_a_failure_with_its_cause(monkeypatch):
    """Tocar y que no pase nada no es «no pude comprobarlo»: vuelve al agente con lo que contestó el servidor."""
    class Dead(Page):
        def do(self, order, timeout=0):
            out = super().do(order)
            return {**out, "same": True, "net": ['POST /api/x {"a":"1"} → 400 {"error":"falta b"}']} if order.get("accion") == "tocar" else out
    judged = []

    async def ask(system, text, most=0):
        if system == tryout._JUDGE:
            judged.append(text)
            return "No deja.\nERROR REAL"
        return '{"accion": "tocar", "n": 1}'
    monkeypatch.setattr(tryout, "_ask", ask)
    b, x = Dead(), {**ONE, "photos": []}
    got = tryout._try(b, x, "", lambda: False)
    assert got["result"] == "failed" and len(b.did) == 4 and "falta b" in judged[0]
    told = tryout.complaint({**x, **got})
    assert told.count("falta b") == 1 and "la pantalla no cambió" in told


def test_what_travelled_keeps_what_matters():
    net = [f"GET /a?{i} → 200 " + "x" * 100 for i in range(30)] + ["POST /b → 500 mal"]
    assert tryout._last(net).startswith("POST /b") and len(tryout._last(net)) < 1900 and tryout._last([]) == "(nada)"


def test_a_field_that_was_only_pressed_is_not_broken(monkeypatch):
    """Una lista o una fecha no cambian al tocarlas: eso no es un error de la aplicación."""
    class Form(Page):
        def do(self, order, timeout=0):
            super().do(order)
            return {"ok": False, "same": True, "screen": "[1 campo date «Día» tiene «»]", "events": [], "error": "el 1 es un campo"}

    async def ask(system, text, most=0):
        return "No terminó.\nFALSA ALARMA" if system == tryout._JUDGE else '{"accion": "tocar", "n": 1}'
    monkeypatch.setattr(tryout, "_ask", ask)
    b = Form()
    got = tryout._try(b, {**ONE, "photos": []}, "", lambda: False)
    assert got["result"] == "unknown" and len(b.did) == 1 + tryout.STEPS


def test_a_form_is_filled_at_once_and_half_done_is_not_done(monkeypatch):
    says = iter(['{"accion": "fin", "resultado": "anduvo", "vi": "x"}', "NO: falta anotar el segundo",
                 'dale: [{"accion": "escribir", "n": 1, "texto": "a"}, {"accion": "tocar", "n": 1}]',
                 '{"accion": "fin", "resultado": "anduvo", "vi": "Total 10"}', "SI"])

    async def ask(*a):
        return next(says)
    monkeypatch.setattr(tryout, "_ask", ask)
    b = Page()
    got = tryout._try(b, {**ONE, "photos": []}, "", lambda: False)
    assert got["result"] == "ok" and [x["accion"] for x in b.did[1]["varias"]] == ["escribir", "tocar"]
    assert "falta anotar el segundo" in got["steps"][0]
    assert tryout._actions("nada") == {"accion": "esperar"} and tryout._actions('[{"accion": "tocar", "n": 2}]') == {"accion": "tocar", "n": 2}


def test_after_pressing_the_numbers_are_no_longer_good():
    got = tryout._actions('[{"accion": "escribir", "n": 1, "texto": "a"}, {"accion": "tocar", "n": 2}, {"accion": "tocar", "n": 3}]')
    assert [x["n"] for x in got["varias"]] == [1, 2]
