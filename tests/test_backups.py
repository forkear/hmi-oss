"""Los backups en otro disco: qué discos se ofrecen, guardar y volver a sacar, cuándo toca y qué se pide."""

import dataclasses
import datetime as dt
import json
import shutil
import time

import pytest

from hmi import app_update as U, backup_box as B, backups as K

GB = 10**9
usb = lambda **k: {"path": "/dev/sdc", "tran": "usb", "rm": True, "size": 16 * GB, "model": "DataTraveler", "mountpoints": [None],     # noqa: E731
                   "children": [{"path": "/dev/sdc1", "uuid": "109C-B7C6", "fstype": "vfat", "label": "FOTOS", "size": 16 * GB, "mountpoints": [None], **k}]}
SYSTEM = {"path": "/dev/sda", "tran": "sata", "size": 120 * GB, "children": [
    {"path": "/dev/sda1", "uuid": "aaaa-1", "fstype": "ext4", "mountpoints": ["/boot"]},
    {"path": "/dev/sda5", "uuid": "aaaa-5", "fstype": "crypto_LUKS", "children": [{"path": "/dev/dm-0", "uuid": "aaaa-6", "fstype": "ext4", "mountpoints": ["/"]}]}]}


def seen(*disks, mounts=()):
    return {"discos": {"blockdevices": list(disks)}, "montajes": {"filesystems": list(mounts)}}


def test_only_offers_disks_that_are_not_the_system():
    assert [p["id"] for p in B.places(seen(SYSTEM, usb()))] == ["usb:109C-B7C6"]
    assert B.places(seen(SYSTEM, usb()))[0]["name"] == "FOTOS"
    booted = {**SYSTEM, "tran": "usb", "rm": True}                                   # HMI instalada en un disco USB
    assert B.places(seen(booted)) == []
    for bad in ({"fstype": "iso9660"}, {"fstype": "crypto_LUKS"}, {"uuid": None}, {"uuid": "../x"}, {"ro": True}):
        assert B.places(seen(usb(**bad))) == []
    assert B.places({}) == []


def test_offers_what_is_mounted_apart():
    m = lambda t, s, f="ext4", o="rw": {"target": t, "source": s, "fstype": f, "size": GB, "avail": GB, "options": o}      # noqa: E731
    got = B.places(seen(SYSTEM, usb(mountpoints=["/media/x"]), mounts=[m("/", "/dev/dm-0"), m("/boot", "/dev/sda1"), m("/media/x", "/dev/sdc1", "vfat"), m("/mnt/nas", "nas:/casa", "nfs4"),
                                                                      m("/mnt/solo", "/dev/sdd1", o="ro,x"), m("/etc/x", "/dev/sde1"), m("/run", "tmpfs", "tmpfs"), m("/mnt/a,b", "/dev/sdf1")]))
    assert [p["id"] for p in got] == ["usb:109C-B7C6", "carpeta:/mnt/nas"]           # el USB montado no aparece dos veces


def test_the_key_as_people_write_it():
    k = B.new_key()
    assert B.KEY.fullmatch(k) and B.new_key() != k
    assert B.clean_key(k.lower().replace("-", " ")) == B.clean_key(k.replace("-", "")) == k
    assert B.clean_key(k[:-1]) == B.clean_key("") == ""


@pytest.fixture
def disk(tmp_path, monkeypatch):
    if not shutil.which("gpg"):
        pytest.skip("hace falta gpg")
    (tmp_path / "clave").write_text(B.new_key() + "\n")
    monkeypatch.setattr(B, "KEY_FILE", str(tmp_path / "clave"))
    monkeypatch.setattr(B, "PART", 200_000)
    src, u = tmp_path / "de", tmp_path / "usb"
    (src / "hmi").mkdir(parents=True)
    u.mkdir()
    (src / "hmi" / "datos").write_bytes(bytes(range(256)) * 2000)
    (src / "secreto").write_text("contraseña")
    (u / "foto.jpg").write_text("mía")
    clock = iter(range(1000))
    monkeypatch.setattr(B.time, "strftime", lambda f: f"20260101-{next(clock):06d}")
    return src, u, tmp_path


def test_saves_and_takes_back(disk):
    src, u, tmp = disk
    r = B.save(src, u, "casa-1", 3, {"hmi": "1", "infra": True, "folder": "/h"})
    c = B.copies(u)[0]
    assert r["id"] == c["id"] and len(c["parts"]) == 3 and c["infra"] and r["copies"] == 1
    assert not any(b"contrase" in p.read_bytes() for p in u.rglob("copia.gpg.*"))
    out = tmp / "a"
    out.mkdir()
    B.take(u, c["id"], out)
    assert (out / "hmi/datos").read_bytes() == (src / "hmi/datos").read_bytes() and (out / "secreto").read_text() == "contraseña"
    good = (tmp / "clave").read_text()
    (tmp / "clave").write_text(B.new_key())
    with pytest.raises(B.BoxError) as e:
        B.take(u, c["id"], out)
    assert e.value.code == "clave"
    (tmp / "clave").write_text(good)
    piece = u / B.ROOT / c["id"] / "copia.gpg.001"
    b = bytearray(piece.read_bytes())
    b[500] ^= 1
    piece.write_bytes(b)
    for which, code in ((c["id"], "danada"), ("casa-1/20200101-000000", "no_esta"), ("../../x", "no_esta")):
        with pytest.raises(B.BoxError) as e:
            B.take(u, which, out)
        assert e.value.code == code


def test_keeps_the_last_ones_and_touches_nothing_else(disk, monkeypatch):
    src, u, _ = disk
    B.save(src, u, "otra-9", 3, {})
    half = u / B.ROOT / "casa-1" / ".parcial-x"
    half.mkdir(parents=True)
    ids = [B.save(src, u, "casa-1", 2, {})["id"] for _ in range(4)]
    assert sorted(c["id"] for c in B.copies(u, "casa-1")) == ids[-2:] and len(B.copies(u, "otra-9")) == 1
    assert (u / "foto.jpg").read_text() == "mía" and not half.exists()
    free = shutil.disk_usage(u)                                                      # sin lugar: borra viejas, nunca la última
    monkeypatch.setattr(B.shutil, "disk_usage", lambda p: free._replace(free=1000))
    with pytest.raises(B.BoxError) as e:
        B.save(src, u, "casa-1", 2, {})
    assert e.value.code == "lleno" and [c["id"] for c in B.copies(u, "casa-1")] == ids[-1:] and len(B.copies(u, "otra-9")) == 1


def test_a_copy_that_was_cut_is_not_a_copy(disk, monkeypatch):
    src, u, _ = disk
    monkeypatch.setattr(B, "_sum", lambda p: "otra")
    with pytest.raises(B.BoxError) as e:
        B.save(src, u, "casa-1", 2, {})
    assert e.value.code == "danada" and B.copies(u) == [] and list((u / B.ROOT / "casa-1").iterdir()) == []


@pytest.fixture
def home(tmp_path, monkeypatch):
    s = dataclasses.replace(K.settings, hermes_home=tmp_path / "hermes", stack=True)
    monkeypatch.setattr(K, "settings", s)
    monkeypatch.setattr(U, "settings", s)
    (tmp_path / "actualizador").mkdir()
    (tmp_path / "actualizador" / "estado").write_text(f"situacion=al_dia\ncuando={int(time.time())}\n")
    d = tmp_path / "copias"
    d.mkdir()
    (d / "discos.json").write_text(json.dumps(seen(SYSTEM, usb())))
    return d


def test_choosing(home):
    for bad in ({"place": "usb:otro"}, {"place": "carpeta:/"}, {}):
        with pytest.raises(K.BackupError):
            K.save({**bad, "on": True})
    K.save({"place": "usb:109C-B7C6", "on": True})
    c, key = K.config(), K.key()
    assert c["on"] and c["name"] == "FOTOS" and c["every"] == 1 and B.KEY.fullmatch(key)
    assert (home / "clave").stat().st_mode & 0o777 == 0o600
    (home / "discos.json").unlink()                                                  # sin el disco enchufado, lo demás se cambia igual
    K.save({"every": 7, "hour": 22, "keep": 3})
    assert (K.config()["every"], K.config()["hour"], K.config()["keep"], K.key()) == (7, 22, 3, key)
    for bad in ({"every": 5}, {"hour": 24}, {"keep": "7"}, {"hour": True}):
        with pytest.raises(K.BackupError):
            K.save(bad)


def test_when_it_is_time(home):
    at = lambda *a: dt.datetime(2026, 3, *a).timestamp()                             # noqa: E731
    conf = lambda **k: (home / "config").write_text("".join(f"{a}={b}\n" for a, b in {"activa": 1, "lugar": "usb:x", "cada": 1, "hora": 3, "desde": int(at(1, 12)), **k}.items()))      # noqa: E731
    conf()
    assert not K.due(at(1, 13), False) and K.due(at(2, 3, 1), True)                  # la primera, esa noche
    (home / "ultimo").write_text(f"cuando={int(at(2, 3, 5))}\n")
    assert not K.due(at(2, 4), False) and K.due(at(3, 3, 1), True)
    assert not K.due(at(3, 15), False)                                               # estaba apagada: no a la tarde
    assert K.due(at(4, 15), False) and not K.due(at(4, 15), True) and K.late(at(4, 15))      # pasó un día: cuando nadie la usa
    conf(cada=7)
    assert not K.due(at(8, 4), False) and K.due(at(9, 4), False)
    conf(activa=0)
    assert not K.due(at(20, 3, 1), False) and not K.late(at(20, 3, 1))
    conf()
    (home / "estado").write_text(f"situacion=fallo\nque=hacer\ncuando={int(at(3, 3, 5))}\npaso=sin_disco\n")
    assert not K.due(at(3, 3, 30), False) and K.due(at(3, 4, 10), False)             # se reintenta en una hora
    assert "enchufado" in K.to_tell(at(3, 3, 30))
    (home / "estado").write_text(f"situacion=fallo\nque=hacer\ncuando={int(at(3, 3, 5))}\npaso=ocupada\n")
    assert K.to_tell(at(3, 3, 30)) == ""                                             # los agentes trabajando no es una falla


def test_asking_to_recover(home):
    which, key = "casa-1/20260101-000001", B.new_key()
    (home / "hay.json").write_text(json.dumps({"copies": [{"id": which}]}))
    for bad in (("usb:x", which, key), ("usb:109C-B7C6", "../x", key), ("usb:109C-B7C6", which, "corta")):
        with pytest.raises(K.BackupError):
            K.recover(*bad)
    K.recover("usb:109C-B7C6", which, key.lower())
    assert (home / "clave-pedido").read_text().strip() == key and K.state()["status"] == "recuperando" and K.running()
    assert (home.parent / "actualizador" / "pedido").read_text().strip() == "copia-recuperar"
    with pytest.raises(U.UpdateError):
        U.ask("actualizar")                                                          # no las dos cosas a la vez


def test_only_the_owner():
    from hmi.users import allowed
    for kind in ("backups", "backups_set", "backups_now", "backups_look", "backups_recover"):
        assert allowed("dueno", kind) and not allowed("lider", kind)
