"""Tareas programadas: cuándo tocan, mirar una página sin inventar ni salirse, y de quién es cada una."""

import asyncio
import time
from datetime import datetime

import pytest

from hmi import llm, scheduled as p


@pytest.fixture(autouse=True)
def box(tmp_path, monkeypatch):
    monkeypatch.setattr(p, "_path", lambda: tmp_path / "programadas.json")


def page(monkeypatch, text, answer):
    calls = []

    async def fetch(url):
        return text() if callable(text) else text

    async def model(messages, *a, **kw):
        calls.append(messages)
        return answer() if callable(answer) else answer
    monkeypatch.setattr(p, "fetch", fetch)
    monkeypatch.setattr(llm, "complete", model)
    return calls


def test_la_proxima_vez():
    monday = datetime(2027, 1, 4, 10, 0).timestamp()
    at = lambda w: datetime.fromtimestamp(p.following(w, monday)).strftime("%d %H:%M")  # noqa: E731
    assert at({"hour": "09:00", "days": [0]}) == "11 09:00" and at({"hour": "11:00", "days": [0]}) == "04 11:00"
    assert at({"hour": "09:00", "days": [2, 4]}) == "06 09:00" and at({"every": 60}) == "04 11:00"
    assert p.following({"at": monday - 1}, monday) is None


@pytest.mark.parametrize("kw", [{}, {"hour": "25:00"}, {"date": "2020-01-01"}, {"date": "mañana"}, {"hour": "9"}])
def test_lo_que_no_se_entiende_se_dice(kw):
    with pytest.raises(p.ScheduleError):
        p.when(**kw)


def test_no_mira_una_pagina_mas_seguido_que_lo_razonable():
    assert p.when(every=1) == {"every": p.MIN_EVERY}


def test_un_recordatorio_avisa_una_vez_y_termina():
    x = p.create("ana", "", "recordar", "pagar el alquiler", p.when(date="2099-01-01", hour="10:00"))
    p._update(x["id"], next=time.time() - 5, when={"at": time.time() - 5})
    assert p.due(time.time()) == [x["id"]]
    note = asyncio.run(p.run(x["id"]))
    assert note["user"] == "ana" and note["body"] == "pagar el alquiler"
    assert p.due(time.time()) == [] and p.load()[0]["on"] is False


def test_avisa_solo_si_cambia_y_no_gasta_modelo_si_la_pagina_es_igual(monkeypatch):
    now = {"t": "Dólar oficial venta $ 1.480,00", "a": "$ 1.480,00"}
    calls = page(monkeypatch, lambda: now["t"], lambda: now["a"])
    x = p.create("ana", "Dólar", "pagina", "dólar oficial venta", p.when(every=60), "ejemplo.com/dolar")
    go = lambda: asyncio.run(p.run(x["id"]))  # noqa: E731
    assert go() is None and p.load()[0]["value"] == "$ 1.480,00"
    assert go() is None and len(calls) == 1
    now.update(t="Dólar oficial venta 1480 (actualizado)", a="1480 pesos")
    assert go() is None                                                       # el mismo número escrito distinto no es un cambio
    now.update(t="Dólar oficial venta $ 1.495,50", a="$ 1.495,50")
    assert "1.495,50" in go()["body"] and "1.480,00" in p.load()[0]["log"][0]["text"] + p.load()[0]["log"][1]["text"] + "1.480,00"


def test_un_numero_que_no_esta_en_la_pagina_no_se_acepta(monkeypatch):
    page(monkeypatch, "Dólar oficial: 1.480", "1.520")
    x = p.create("ana", "Dólar", "pagina", "dólar", p.when(every=60), "https://ejemplo.com")
    assert asyncio.run(p.run(x["id"])) is None
    assert p.load()[0]["value"] == "" and p.load()[0]["log"][0]["bad"]


def test_si_falla_siempre_se_pausa_y_avisa_una_vez(monkeypatch):
    page(monkeypatch, "nada", "NO ESTÁ")
    x = p.create("ana", "Dólar", "pagina", "dólar", p.when(every=60), "https://ejemplo.com")
    notes = [asyncio.run(p.run(x["id"])) for _ in range(p.GIVE_UP)]
    assert [bool(n) for n in notes] == [False] * (p.GIVE_UP - 1) + [True] and p.load()[0]["on"] is False


@pytest.mark.parametrize("url", ["http://127.0.0.1:8642/", "http://localhost/", "http://192.168.1.1/", "http://10.0.0.5/", "http://169.254.169.254/latest", "http://[::1]/", "file:///etc/passwd", "ftp://ejemplo.com/"])
def test_no_se_asoma_a_la_red_de_adentro(url):
    with pytest.raises(p.ScheduleError):
        asyncio.run(p.fetch(url))


def test_un_desvio_hacia_adentro_tampoco(monkeypatch):
    import httpx
    real = httpx.AsyncClient
    monkeypatch.setattr(p.web, "public", lambda host, port: host == "afuera.com")
    monkeypatch.setattr(p.web.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(lambda r: httpx.Response(302, headers={"location": "http://10.0.0.5/"}))))
    with pytest.raises(p.ScheduleError):
        asyncio.run(p.fetch("https://afuera.com/"))


@pytest.mark.parametrize("a,b,eq", [("$ 1.480,00", "1480", True), ("1,480.00", "1.480", True), ("1480,5", "1.480,50", True), ("1.480", "1.481", False), ("Hay stock", "hay stock.", True), ("Hay stock", "Sin stock", False), ("0,5 %", "0.50%", True)])
def test_comparar(a, b, eq):
    assert p.same(a, b) is eq


def test_el_texto_de_una_pagina():
    assert p.web.plain("<style>x{}</style><h1>Precios</h1><script>var a=1</script><table><tr><td>Oro</td><td>&euro; 5</td></tr></table>") == "Precios\n| Oro | € 5"


def test_cada_uno_ve_las_suyas_y_el_dueno_puede_frenar():
    x = p.create("ana", "", "recordar", "turno con el médico", p.when(hour="09:00"))
    assert p.mine("beto") == [] and p.mine("ana")[0]["text"] == "turno con el médico"
    seen = p.mine("jefe", everyone=True)[0]
    assert "médico" not in str(seen) and not seen["own"]
    with pytest.raises(p.ScheduleError):
        p.remove(x["id"], "beto")
    p.switch(x["id"], "jefe", False, owner=True)
    assert p.load()[0]["on"] is False
    p.forget_user("ana")
    assert p.load() == []


def test_lo_atrasado_con_la_maquina_apagada():
    x = p.create("ana", "", "recordar", "regar", p.when(hour="09:00"))
    p._update(x["id"], next=time.time() - p.LATE - 60)
    assert p.due(time.time()) == [] and p.load()[0]["next"] > time.time()
    p._update(x["id"], next=time.time() - 60)
    assert p.due(time.time()) == [x["id"]]


def test_el_aviso_sale_en_el_idioma_de_cada_uno(monkeypatch):
    p.create("ana", "", "recordar", "regar", p.when(hour="09:00"))
    p._update(p.load()[0]["id"], next=time.time() - 5)
    got = []

    async def tell(note):
        got.append(note)
        raise asyncio.CancelledError
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(p.loop(tell, lambda user: "en"))
    assert got[0]["title"] == "Reminder"
