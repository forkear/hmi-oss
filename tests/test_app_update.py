"""Actualizar desde la app: lo que se lee del servicio de la máquina y lo que se le pide."""

import dataclasses
import os
import time

import pytest

from hmi import app_update as U


@pytest.fixture
def d(tmp_path, monkeypatch):
    monkeypatch.setattr(U, "settings", dataclasses.replace(U.settings, hermes_home=tmp_path / "hermes", stack=True))
    (tmp_path / "actualizador").mkdir()
    return tmp_path / "actualizador"


def write(d, status, when=None, *more):
    (d / "estado").write_text("\n".join([f"situacion={status}", f"cuando={int(when or time.time())}", *more]) + "\n")


def test_reads_what_is_new(d):
    assert not U.state()["available"]
    write(d, "hay", None, "cambio=Uno = dos", "cambio=Otro", "respaldo=hmi-1")
    s = U.state()
    assert s["available"] and s["status"] == "hay" and s["changes"] == ["Uno = dos", "Otro"]
    write(d, "hay", time.time() - 5 * 86400)
    assert not U.state()["available"]                 # el servicio ya no está


def test_last_full_backup(d):
    assert U.full_backup() is None
    for text, want in (("1766600000\n", 1766600000), ("0", 0), ("ayer", None), ("", None)):
        (d / "completo").write_text(text)
        assert U.full_backup() == want


def test_asking(d):
    with pytest.raises(U.UpdateError):
        U.ask("actualizar")                           # sin servicio
    write(d, "hay")
    with pytest.raises(U.UpdateError):
        U.ask("rm -rf")
    U.ask("actualizar")
    assert (d / "pedido").read_text() == "actualizar\n" and U.state()["status"] == "actualizando"
    with pytest.raises(U.UpdateError):
        U.ask("actualizar")
    os.utime(d / "pedido", (time.time() - 100,) * 2)
    assert U.state()["status"] == "fallo"             # nadie lo tomó


def test_stuck_update_and_owner_only(d):
    write(d, "actualizando", time.time() - 6000)
    assert U.state()["status"] == "fallo"
    from hmi.users import allowed
    assert allowed("dueno", "app_update") and not allowed("lider", "app_update")
