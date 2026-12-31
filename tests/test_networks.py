"""Las redes internas no pueden pisar la de la casa: la máquina quedaría sin acceso."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DOCKER = r'''#!/usr/bin/env bash
case "$*" in
  "network ls -q") [ ! -s "$FALSO/redes" ] || cut -d' ' -f1 "$FALSO/redes" ;;
  "network inspect"*) shift 4; f=1; for n in "$@"; do s="$(grep "^$n " "$FALSO/redes" 2>/dev/null | cut -d' ' -f2)"; [ -z "$s" ] || { echo "$s"; f=0; }; done; exit $f ;;
esac
'''


@pytest.fixture
def choose(tmp_path):
    if not shutil.which("bash"):
        pytest.skip("hace falta bash")
    (tmp_path / "deploy").mkdir()
    (tmp_path / "bin").mkdir()
    for name, text in {"docker": DOCKER, "ip": '#!/bin/sh\ncat "$FALSO/rutas"\n'}.items():
        (tmp_path / "bin" / name).write_text(text)
        (tmp_path / "bin" / name).chmod(0o755)

    def run(routes=("192.168.1.0/24 dev eth0",), nets="", env="", calls="fijar_red R hmi-x 172.31.248.0/24 10.214.{0..19}.0/24"):
        (tmp_path / "rutas").write_text("default via 192.168.1.1 dev eth0\n" + "\n".join(routes) + "\n")
        (tmp_path / "redes").write_text(nets)
        (tmp_path / "deploy/.env").write_text(env)
        r = subprocess.run(["bash", "-c", f'set -euo pipefail; . "{ROOT}/deploy/lib.sh"; LEER=env_de PONER=poner_env MUDAR=0; {calls}; echo "mudar=$MUDAR"; cat deploy/.env'],
                           cwd=tmp_path, env={"PATH": f"{tmp_path}/bin:{os.environ['PATH']}", "FALSO": str(tmp_path)}, capture_output=True, text=True, timeout=20)
        assert r.returncode == 0, r.stderr
        return dict(x.split("=", 1) for x in r.stdout.split())
    return run


def test_a_new_installation_gets_a_small_unusual_range(choose):
    assert choose() == {"mudar": "0", "R": "172.31.248.0/24"}


@pytest.mark.parametrize("routes,nets", [
    (["172.31.0.0/16 dev eth0"], ""),                      # la red de la casa
    (["172.16.0.0/12 via 10.8.0.1 dev tun0"], ""),         # la de una VPN
    ([], "otra 172.31.0.0/16\n"),                          # la de otro programa con Docker
])
def test_it_skips_what_is_taken(choose, routes, nets):
    assert choose(routes, nets)["R"] == "10.214.0.0/24"


def test_a_vpn_for_the_whole_internet_does_not_take_everything(choose):
    assert choose(["0.0.0.0/1 dev tun0", "128.0.0.0/1 dev tun0"])["R"] == "172.31.248.0/24"


def test_a_network_that_bothers_nobody_stays(choose):
    assert choose(nets="hmi-x 172.24.0.0/16\n") == {"mudar": "0", "R": "172.24.0.0/16"}


@pytest.mark.parametrize("routes,mine", [
    ([], "192.168.16.0/20"),                               # tapaba un wifi en 192.168.20.x que esta máquina no ve
    (["172.24.5.0/24 dev eth0"], "172.24.0.0/16"),
])
def test_one_that_can_lock_you_out_is_moved(choose, routes, mine):
    assert choose(routes, f"hmi-x {mine}\n") == {"mudar": "1", "R": "172.31.248.0/24"}
    assert choose(routes, f"hmi-x {mine}\n", f"R={mine}\n")["R"] == ("172.31.248.0/24" if routes else mine)     # pedida a propósito: se respeta si no choca


def test_two_never_get_the_same(choose):
    r = choose(["172.31.0.0/16 dev eth0"], calls="fijar_red A a 172.31.248.0/24 10.214.{0..19}.0/24; fijar_red B b 172.31.249.0/24 10.214.{0..19}.0/24")
    assert (r["A"], r["B"]) == ("10.214.0.0/24", "10.214.1.0/24")


def test_no_network_is_left_for_docker_to_choose():
    import yaml
    for f in ("deploy/compose.yaml", "casa/compose.yaml"):
        for name, n in yaml.safe_load((ROOT / f).read_text())["networks"].items():
            assert n["ipam"]["config"][0]["subnet"], f"{f}: {name}"
