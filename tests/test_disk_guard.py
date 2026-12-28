"""El tope de disco de los contenedores de trabajo, y las descargas de cada proyecto."""
import os
import time
from types import SimpleNamespace

import pytest

from hmi import disk_guard as D, sandbox

GB = 10**9


def test_lo_que_se_escribio_desde_que_arranco(tmp_path):
    (tmp_path / "viejo").write_bytes(b"x" * 50_000)
    os.symlink("/usr", tmp_path / "enlace")
    since = time.time() + 0.05
    time.sleep(0.1)
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "nuevo").write_bytes(b"x" * 200_000)
    assert 200_000 <= D.written(str(tmp_path), since) < 260_000
    assert D._bytes("683MB (virtual 3GB)") == 683 * 10**6 and D._bytes("12.3kB (virtual 1GB)") == 12_300 and D._bytes("0B (virtual 1GB)") == 0


@pytest.fixture
def disk(monkeypatch):
    s = SimpleNamespace(free=50 * GB, boxes=[], weighed=0, killed=[])

    def weigh():
        s.weighed += 1
        return s.boxes
    monkeypatch.setattr(D, "_free", lambda: {"/": s.free})
    monkeypatch.setattr(D, "weigh", weigh)
    monkeypatch.setattr(sandbox, "kill", s.killed.append)
    monkeypatch.setattr(D, "_last", {})
    monkeypatch.setattr(D, "stopped", {})
    return s


def box(name, own, total=0, since=1):
    return {"name": name, "own": own, "total": total or own, "since": since}


def test_frena_al_que_se_pasa(disk):
    D.tick()
    disk.free -= GB // 2
    D.tick()
    assert not disk.weighed                                  # mientras el disco no baja de verdad, no se mide
    disk.free -= GB
    disk.boxes = [box("tranquilo", GB), box("otro", 3 * GB)]
    assert D.tick() is None and disk.weighed == 1
    disk.free -= 4 * GB
    disk.boxes = [box("tranquilo", GB), box("otro", 7 * GB)]
    assert D.tick()["name"] == "otro" and disk.killed == ["otro"] and "7.0 GB" in D.stopped["otro"]


def test_con_poco_disco_no_espera_al_tope(disk):
    disk.free = 3 * GB
    D.tick()
    disk.free = GB
    disk.boxes = [box("chico", GB // 100), box("grande", 2 * GB)]
    assert D.tick()["name"] == "grande"


def test_en_la_misma_carpeta_se_frena_el_ultimo_que_arranco():
    assert D.pick([box("agente", 0, 6 * GB, since=10), box("terminal", 0, 6 * GB, since=20)], False)["name"] == "terminal"


def test_cada_proyecto_con_sus_descargas(monkeypatch, tmp_path):
    monkeypatch.setattr(sandbox, "allowed_roots", lambda: [tmp_path / "equipo"])
    monkeypatch.setattr(sandbox, "settings", SimpleNamespace(sandbox_state=tmp_path / "s", sandbox_network="n", sandbox_image="i", disk_cap=5, stack=False))
    monkeypatch.setattr(sandbox, "_docker", lambda: "docker")
    a, b = (tmp_path / "equipo" / "proyectos" / x for x in ("tareas", "blog"))
    for p in (a, b):
        (p / "sub").mkdir(parents=True)
    ma, mb = (" ".join(sandbox.run_args(p)) for p in (a, b))
    assert "libs/tareas/pip:" in ma and "libs/blog" not in ma and "libs/blog/npm:" in mb and "fsize=5000000000" in ma
    assert sandbox.libs_dir(a / "sub") == sandbox.libs_dir(a) and sandbox.libs_dir(tmp_path / "equipo" / "x").name.startswith("otro-")
    (tmp_path / "s" / "cache" / "pip").mkdir(parents=True)
    sandbox.drop_shared_libs()
    sandbox.forget_libs(a)
    assert not sandbox.libs_dir(a).exists() and sandbox.libs_dir(b).exists() and not (tmp_path / "s" / "cache" / "pip").exists()
