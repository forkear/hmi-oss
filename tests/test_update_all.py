"""Un botón para todo: en orden, sigue después de reiniciarse, y lo que no sale no frena al resto."""

import asyncio
import dataclasses
import json
import time

import pytest

from hmi import app_update as U, update_all as A, versions


@pytest.fixture
def box(tmp_path, monkeypatch):
    """El servicio de la máquina, de mentira: toma el pedido y contesta lo que diga `says`."""
    for m in (A, U):
        monkeypatch.setattr(m, "settings", dataclasses.replace(m.settings, hermes_home=tmp_path / "hermes", data_dir=tmp_path, stack=True))
    d = tmp_path / "actualizador"
    d.mkdir()

    class Box:
        new = {"hermes": True, "syndicoder": True, "opencode": True}
        says, done, machine, ended = {}, [], {"id": "hmi", "servicio": True, "pendientes": 3, "sistema": "Debian", "situacion": "bien", "cuando": 1, "mensaje": ""}, 0

        def write(self, name, status, text=""):
            (d / name).write_text(f"situacion={status}\ncuando={int(time.time())}\nmensaje={text}\navance=10\nhasta=50\ndura=30\n")

        def serve(self):
            p = d / "pedido"
            if p.exists():
                w = p.read_text().strip()
                p.unlink()
                self.done.append(w)
                self.write("estado" if w == "actualizar" else f"estado-{w}", *self.says.get(w, ("listo", "Quedó")))

    b = Box()
    b.says, b.done, b.new = {}, [], dict(Box.new)
    b.write("estado", "hay")

    async def report(force=False):
        return {"stack": True, **{k: {"new": v} for k, v in b.new.items()}}

    async def opencode(progress):
        b.done.append("opencode")
        return "Quedó"

    def order(which, what):
        b.done.append(f"{which} {what}")
        b.machine.update(pendientes=0, cuando=int(time.time()))
    monkeypatch.setattr(versions, "report", report)
    monkeypatch.setattr(versions, "update_opencode", opencode)
    monkeypatch.setattr(versions, "running", lambda: 0)
    monkeypatch.setattr(A.backups, "running", lambda: False)
    monkeypatch.setattr(A.casa, "machines", lambda: [b.machine])
    monkeypatch.setattr(A.casa, "own_machine", lambda: b.machine)
    monkeypatch.setattr(A.casa, "machine_do", order)
    monkeypatch.setattr(A, "EVERY", 0.01)
    b.machine = dict(Box.machine)
    return b


async def finish(b):
    async def tell():
        b.ended += 1

    async def service():
        while True:
            b.serve()
            await asyncio.sleep(0.005)
    s = asyncio.create_task(service())
    try:
        if A.running():
            A.resume(tell)
        else:
            await A.start(tell)
        await asyncio.wait_for(A._task, 20)
    finally:
        s.cancel()
    return {x["id"]: x["status"] for x in A.state()["steps"]}


def test_everything_in_order(box):
    got = asyncio.run(finish(box))
    assert box.done == ["actualizar", "hermes", "syndicoder", "opencode", "hmi actualizar"] and set(got.values()) == {"ok"}
    assert not A.running() and box.ended == 1


def test_one_that_fails_does_not_stop_the_rest(box):
    box.says["syndicoder"] = ("fallo", "No se pudo armar")
    got = asyncio.run(finish(box))
    assert got["syndicoder"] == "failed" and got["opencode"] == got["system:hmi"] == "ok"
    assert next(s for s in A.state()["steps"] if s["id"] == "syndicoder")["message"] == "No se pudo armar"


def test_hermes_waits_if_hmi_could_not(box):
    box.says["actualizar"] = ("fallo", "No arrancó")
    got = asyncio.run(finish(box))
    assert got["hmi"] == "failed" and got["hermes"] == "skipped" and "hermes" not in box.done and got["system:hmi"] == "ok"


def test_goes_on_after_the_app_restarts(box, tmp_path):
    """HMI se reinicia en medio de su propia actualización: la nueva lee cómo salió y sigue, sin volver a pedirla."""
    steps = [{"id": "hmi", "name": "HMI", "where": "", "status": "running", "since": int(time.time()) - 5, "message": ""},
             {"id": "hermes", "name": "Hermes", "where": "", "status": "pending", "message": ""},
             {"id": "opencode", "name": "OpenCode", "where": "", "status": "pending", "message": ""}]
    (tmp_path / "update_all.json").write_text(json.dumps({"running": True, "started": int(time.time()) - 60, "lang": "es", "steps": steps}))
    box.write("estado", "actualizando", "Instalo la versión nueva")
    s = A.state()
    assert s["running"] and s["message"] == "Instalo la versión nueva" and (s["bar"]["from"], s["bar"]["to"]) == (10, 50)
    box.write("estado", "listo", "HMI actualizada.")
    box.new["opencode"] = False                                 # la HMI nueva ya lo trajo
    assert set(asyncio.run(finish(box)).values()) == {"ok"} and box.done == ["hermes"]


def test_an_old_one_is_not_picked_up_again(box, tmp_path):
    (tmp_path / "update_all.json").write_text(json.dumps({"running": True, "started": 1000, "steps": [{"id": "hermes", "name": "Hermes", "status": "pending"}]}))
    A.resume(None)
    assert not A.running() and A.state()["steps"][0]["status"] == "failed" and box.done == []


def test_not_with_agents_working_nor_twice_nor_for_nothing(box, monkeypatch, tmp_path):
    with monkeypatch.context() as m:
        m.setattr(versions, "running", lambda: 2)
        with pytest.raises(U.UpdateError, match="trabajando"):
            asyncio.run(A.start(None))
    box.new = dict.fromkeys(box.new, False)
    box.write("estado", "al_dia")
    box.machine["pendientes"] = 0
    with pytest.raises(U.UpdateError, match="nada"):
        asyncio.run(A.start(None))
    (tmp_path / "update_all.json").write_text(json.dumps({"running": True, "steps": []}))
    with pytest.raises(U.UpdateError, match="ya se"):
        asyncio.run(A.start(None))


def test_only_the_owner():
    from hmi.users import allowed
    assert allowed("dueno", "update_all") and not allowed("lider", "update_all")
