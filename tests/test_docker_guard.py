"""Guardián de Docker: deja crear contenedores de trabajo aislados y nada que dé acceso a la máquina."""

import asyncio
import json

import pytest

from hmi import docker_guard as G

H = "/home/ana/hmi"


@pytest.fixture(autouse=True)
def home(monkeypatch):
    monkeypatch.setattr(G, "HOME", H)
    monkeypatch.setattr(G, "IMAGES", ("hmi-sandbox:",))
    monkeypatch.setattr(G, "NETWORKS", {"hmi-sandbox", "none"})
    monkeypatch.setattr(G, "VOLUMES", {"hmi-run"})


def sandbox(**hc):
    return {"Image": "hmi-sandbox:1", "Labels": {"hmi-sandbox": "1"},
            "HostConfig": {"NetworkMode": "hmi-sandbox", "Binds": [f"{H}/equipo/proyectos:{H}/equipo/proyectos"],
                           "CapAdd": ["DAC_OVERRIDE", "CHOWN"], **hc}}


def test_a_normal_work_container_passes():
    G.check_create(sandbox())
    G.check_create(sandbox(Binds=[f"{H}/hermes/profiles/nova/sandboxes/docker/x/home:/root",
                                  f"{H}/hermes/sandboxes/w:/workspace"]))
    G.check_create(sandbox(Binds=["hmi-run:/run/hmi", f"{H}/hermes/skills:/root/.hermes/skills:ro",
                                  f"{H}/data/opencode-team.json:/x/opencode.json:ro"]))


@pytest.mark.parametrize("body,why", [
    ({**sandbox(), "Image": "alpine"}, "imagen"),
    ({**sandbox(), "Labels": {}}, "etiqueta"),
    (sandbox(Privileged=True), "privilegiado"),
    (sandbox(PidMode="host"), "PidMode"),
    (sandbox(NetworkMode="host"), "red"),
    (sandbox(NetworkMode="bridge"), "red"),
    (sandbox(CapAdd=["SYS_ADMIN"]), "capacidades"),
    (sandbox(Devices=[{"PathOnHost": "/dev/sda"}]), "dispositivos"),
    (sandbox(SecurityOpt=["seccomp=unconfined"]), "seguridad"),
    (sandbox(PortBindings={"80/tcp": [{"HostPort": "80"}]}), "puertos"),
    (sandbox(Binds=["/:/host"]), "carpetas de la HMI"),
    (sandbox(Binds=["/var/run/docker.sock:/var/run/docker.sock"]), "carpetas de la HMI"),
    (sandbox(Binds=[f"{H}/equipo/../data:/d"]), "privada"),
    (sandbox(Binds=[f"{H}/data:/d:ro"]), "privada"),
    (sandbox(Binds=[f"{H}/certs:/c:ro"]), "privada"),
    (sandbox(Binds=[f"{H}:/h:ro"]), "entera"),
    (sandbox(Binds=[f"{H}/hermes:/h:ro"]), "entera"),
    (sandbox(Binds=[f"{H}/hermes/skills:/s"]), "solo de lectura"),
    (sandbox(Binds=[f"{H}/hermes/profiles/nova:/p"]), "solo de lectura"),
    (sandbox(Binds=[f"{H}/hermes/profiles/nova/sandboxes/../.env:/e"]), "solo de lectura"),
    (sandbox(Binds=["otro-volumen:/v"]), "volumen"),
    (sandbox(Mounts=[{"Type": "bind", "Source": "/etc", "Target": "/e"}]), "carpetas de la HMI"),
])
def test_dangerous_containers_are_refused(body, why):
    with pytest.raises(G.Denied, match=why):
        G.check_create(body)


def run(coro):
    return asyncio.run(coro)


def test_requests(monkeypatch):
    labels = {"work": {"hmi-sandbox": "1"}, "hmi-hermes": {"hmi.stack": "1"}, "hmi-postgres": {"hmi.stack": "1", "hmi.exec": "1"},
              "ajeno": {}}

    async def fake_labels(cid):
        return labels.get(cid, {})
    monkeypatch.setattr(G, "_labels", fake_labels)
    ok = [("GET", "/v1.47/_ping"), ("GET", "/v1.47/containers/json?all=1"), ("POST", "/v1.47/containers/work/start"),
          ("POST", "/v1.47/containers/work/attach?stream=1"), ("POST", "/v1.47/exec/abc123/start"),
          ("POST", "/v1.47/containers/hmi-hermes/restart"), ("DELETE", "/v1.47/containers/work?force=1"),
          ("POST", "/v1.47/containers/hmi-postgres/exec")]
    for method, target in ok:
        run(G.decide(method, target, b"{}"))
    bad = [("POST", "/v1.47/build"), ("POST", "/v1.47/networks/create"), ("POST", "/v1.47/containers/ajeno/exec"),
           ("POST", "/v1.47/containers/hmi-hermes/exec"), ("DELETE", "/v1.47/containers/hmi-hermes"),
           ("POST", "/v1.47/containers/ajeno/restart"), ("POST", "/v1.47/images/create?fromImage=evil"),
           ("POST", "/v1.47/containers/ajeno/start"), ("POST", "/v1.47/swarm/init")]
    for method, target in bad:
        with pytest.raises(G.Denied):
            run(G.decide(method, target, b"{}"))
    with pytest.raises(G.Denied):
        run(G.decide("POST", "/v1.47/containers/work/exec", json.dumps({"Privileged": True}).encode()))


def test_symlink_out_of_the_hmi_is_refused(tmp_path, monkeypatch):
    home = tmp_path / "hmi"
    (home / "equipo").mkdir(parents=True)
    (home / "equipo" / "atajo").symlink_to("/")
    (home / "equipo" / "ok").mkdir()
    monkeypatch.setattr(G, "HOME", str(home))
    with pytest.raises(G.Denied, match="fuera"):
        G.check_bind(f"{home}/equipo/atajo:/x")
    G.check_bind(f"{home}/equipo/ok:/x")
