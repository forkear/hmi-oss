"""Las máquinas en Estado: la de HMI y la de cada Infra, sin que una apagada demore la pantalla."""

import time

import pytest

from casa import maquina, medir
from hmi import casa, pulse as P

LEJOS = {"id": "c1", "url": "https://10.0.0.9:8490", "key": "k", "cert": "c"}
ACA = {"id": "casa", "url": f"https://{casa.LOCAL}:8490", "key": "k", "cert": "c"}


@pytest.fixture(autouse=True)
def limpio(monkeypatch):
    monkeypatch.setattr(P, "_far", {})
    monkeypatch.setattr(medir, "status", lambda: {"cpu": 7, "temp": 50, "cores": 4, "memory": {"used": 40}})


def espera(id_):
    for _ in range(100):
        if (m := next(x for x in P.machines() if x["id"] == id_))["ok"] is not None:
            return m
        time.sleep(0.02)
    raise AssertionError("no contestó")


def test_en_la_misma_maquina_es_una_sola(monkeypatch):
    monkeypatch.setattr(casa, "houses", lambda: [ACA])
    [m] = P.machines()
    assert (m["id"], m["infra"], m["cpu"], m["cores"]) == ("hmi", True, 7, 4) and m["disk"]["used"] <= 100


def test_infra_en_otra_maquina_trae_lo_suyo(monkeypatch):
    monkeypatch.setattr(casa, "houses", lambda: [LEJOS])
    monkeypatch.setattr(casa, "machine", lambda w: {"disco": 100e9, "libre": 25e9, "uso": {"cpu": 63, "temp": 71, "memory": {"used": 80}}})
    m = espera("c1")
    assert (m["name"], m["cpu"], m["temp"], m["disk"]) == ("Infra", 63, 71, {"used": 75, "free_gb": 25})
    assert P.machines()[0]["infra"] is False
    assert "10.0.0.9" not in str(P.machines())                 # la ve todo el equipo: sin direcciones


def test_infra_sin_actualizar_muestra_lo_que_sabe(monkeypatch):
    monkeypatch.setattr(casa, "houses", lambda: [LEJOS])
    monkeypatch.setattr(casa, "machine", lambda w: {"disco": 100e9, "libre": 50e9, "memoria": 8e9, "memoria_libre": 2e9})
    m = espera("c1")
    assert m["memory"] == {"total_gb": 8.0, "used_gb": 6.0, "used": 75} and "cpu" not in m


def test_una_apagada_no_demora_y_se_dice(monkeypatch):
    def apagada(w):
        time.sleep(0.4)
        raise casa.CasaError("no")
    monkeypatch.setattr(casa, "houses", lambda: [LEJOS, {**LEJOS, "id": "c2", "name": "Taller"}])
    monkeypatch.setattr(casa, "machine", apagada)
    t = time.time()
    assert [(m["name"], m["ok"]) for m in P.machines()] == [("HMI", True), ("Infra 1", None), ("Taller", None)]
    assert time.time() - t < 0.3
    assert espera("c1")["ok"] is False


def test_la_ficha_de_la_maquina_trae_el_uso(tmp_path):
    assert maquina.estado(tmp_path)["uso"]["cpu"] == 7
