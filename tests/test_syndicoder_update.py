"""Actualizar Syndicoder: deploy/syndicoder.sh con un Docker y un git simulados, su versión y la prueba previa."""

import asyncio
import dataclasses
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from hmi import app_update as U, sandbox, versions as V
from hmi.coders import syndicoder as Y

ROOT = Path(__file__).resolve().parent.parent
A, B, C = "a" * 40, "b" * 40, "c" * 40
DOCKER = r"""#!/usr/bin/env bash
echo "$*" >> "$SIM/docker.log"
case "$*" in
  "image inspect"*hmi.syndicoder*) cat "$SIM/puesto" ;;
  "build "*) [ ! -e "$SIM/no-arma" ] || exit 1; echo "$*" | sed -nE 's/.*SYNDICODER=([0-9a-f]*).*/\1/p' > "$SIM/armado" ;;
  *"syndicoder probar"*) [ ! -e "$SIM/prueba-falla" ] || { echo "no creó el archivo" >&2; exit 1; } ;;
  "tag hmi-sandbox:prueba hmi-sandbox:1") cp "$SIM/armado" "$SIM/puesto" ;;
esac
"""


@pytest.fixture
def sim(tmp_path):
    repo, home, bin_ = tmp_path / "repo", tmp_path / "hmi", tmp_path / "bin"
    (repo / "deploy").mkdir(parents=True)
    for f in ("syndicoder.sh", "lib.sh", "construir.sh"):
        shutil.copy(ROOT / "deploy" / f, repo / "deploy" / f)
    (repo / "deploy/versions").write_text(f"OPENCODE_VERSION=1.0.0\nHERMES_REF=v1.0.5\nHERMES_COMMIT=aaa\nSYNDICODER={A}\n")
    (repo / "deploy/.env").write_text(f"HMI_HOME={home}\nHMI_LANG=es\n")
    (repo / "VERSION").write_text("0.1\n")
    home.mkdir()
    bin_.mkdir()
    (tmp_path / "puesto").write_text(A + "\n")
    for name, text in (("docker", DOCKER), ("git", f"#!/bin/sh\nprintf '{B}\\tHEAD\\n'\n"),
                       ("df", "#!/bin/sh\necho cabecera\necho x 1 1 99999999 1% /\n")):
        (bin_ / name).write_text(text)
        (bin_ / name).chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "SIM": str(tmp_path)}
    env.pop("HMI_HOME", None)

    def run(script, *args):
        r = subprocess.run([str(repo / "deploy" / script), *args], capture_output=True, text=True, env=env, timeout=60)
        dot = dict(ln.split("=", 1) for ln in (repo / "deploy/.env").read_text().splitlines())
        told = home / "actualizador/estado-syndicoder"
        return r, dot, dict(ln.split("=", 1) for ln in told.read_text().splitlines()) if told.exists() else {}
    run.now = lambda: (tmp_path / "puesto").read_text().strip()
    return run, repo, tmp_path


def test_update_keep_it_and_back(sim):
    run, repo, tmp = sim
    r, env, told = run("syndicoder.sh", "actualizar")
    assert r.returncode == 0, r.stdout + r.stderr
    assert run.now() == B == env["SYNDICODER"] and env["SYNDICODER_ANTERIOR"] == A and env["SYNDICODER_BASE"] == A
    assert told["situacion"] == "listo" and told["syndicoder_anterior"] == A
    log = (tmp / "docker.log").read_text()
    assert log.index("syndicoder probar hmi-sandbox:prueba") < log.index("tag hmi-sandbox:prueba hmi-sandbox:1")
    run("construir.sh", "trabajo")                                 # actualizar la HMI no la vuelve atrás…
    assert (tmp / "armado").read_text().strip() == B
    v = repo / "deploy/versions"
    v.write_text(v.read_text().replace(A, C))                      # …salvo que traiga otra, ya probada
    run("construir.sh", "trabajo")
    assert (tmp / "armado").read_text().strip() == C
    r, env, told = run("syndicoder.sh", "volver")
    assert r.returncode == 0 and run.now() == A == env["SYNDICODER"] and "SYNDICODER_ANTERIOR" not in env
    assert run("syndicoder.sh", "volver")[0].returncode == 1


@pytest.mark.parametrize("why", ["no-arma", "prueba-falla"])
def test_a_bad_one_changes_nothing(sim, why):
    run, _, tmp = sim
    (tmp / why).touch()
    r, env, told = run("syndicoder.sh", "actualizar")
    assert r.returncode == 1 and run.now() == A and "SYNDICODER" not in env
    assert told["situacion"] == "fallo" and "Seguís con la que tenías" in told["mensaje"]
    assert why == "no-arma" or "no creó el archivo" in told["mensaje"]
    assert "rmi hmi-sandbox:prueba" in (tmp / "docker.log").read_text()


def test_nothing_new(sim):
    run, _, tmp = sim
    (tmp / "puesto").write_text(B)
    r, _, told = run("syndicoder.sh", "actualizar")
    assert r.returncode == 0 and told["situacion"] == "listo" and "build" not in (tmp / "docker.log").read_text()


def test_the_app_asks_and_reads(tmp_path, monkeypatch):
    from hmi.users import allowed
    monkeypatch.setattr(U, "settings", dataclasses.replace(U.settings, hermes_home=tmp_path / "hermes", stack=True))
    d = tmp_path / "actualizador"
    d.mkdir()
    import time
    (d / "estado").write_text(f"situacion=al_dia\ncuando={int(time.time())}\nsyndicoder_anterior={A}\n")
    assert U.tool("syndicoder")["previous"] == A
    U.ask("syndicoder-volver")
    assert U.tool("syndicoder")["status"] == "actualizando" and U.hermes()["status"] == ""
    with pytest.raises(U.UpdateError):
        U.ask("hermes")
    assert all(allowed("dueno", k) and not allowed("lider", k) for k in ("syndicoder_update", "syndicoder_revert"))


def test_its_version_is_a_date(monkeypatch):
    monkeypatch.setattr(V, "settings", dataclasses.replace(V.settings, stack=True))
    monkeypatch.setattr(sandbox, "image_label", lambda n: A)
    d = {"syndicoder_latest": B, "syndicoder_latest_at": 200.0, "syndicoder_dates": {A: 100.0}}
    s = asyncio.run(V._syndicoder(d))
    assert s["new"] and (s["now_at"], s["latest_at"]) == (100.0, 200.0) and s["notes"].endswith(f"/compare/{A}...{B}")
    s = asyncio.run(V._syndicoder({**d, "syndicoder_latest": A}))
    assert not s["new"] and s["now_at"] == 200.0
    monkeypatch.setattr(sandbox, "image_label", lambda n: "")
    assert asyncio.run(V._syndicoder(d))["now"] == "" and not asyncio.run(V._syndicoder(d))["new"]


def test_the_trial_wants_the_file_and_the_journal(monkeypatch):
    out = {}
    monkeypatch.setattr(sandbox, "run_tool", lambda cmd, **k: out.update(k) or sandbox.Result(out["code"], out["said"], ""))
    monkeypatch.setattr(Y, "for_person", lambda: {})
    assert "modelo" in Y.try_out("hmi-sandbox:prueba")
    monkeypatch.setattr(Y, "for_person", lambda: {"SYN_CODER_MODEL": "m"})
    good = json.dumps({"ok": True, "answer": "x"}) + "\n\nHMI-ARCHIVO\nHMI-DIARIO\n"
    for code, said, fine in ((0, good, True), (1, good, False), (0, good.replace("HMI-ARCHIVO", ""), False),
                             (0, good.replace("HMI-DIARIO", ""), False), (0, "cualquier cosa", False)):
        out.update(code=code, said=said)
        assert (Y.try_out("hmi-sandbox:prueba") == "") is fine
    assert out["image"] == "hmi-sandbox:prueba" and out["env"] == {"SYN_CODER_MODEL": "m"}
