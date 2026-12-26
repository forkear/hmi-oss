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


def sandbox(**hc):
    return {"Image": "hmi-sandbox:1", "Labels": {"hmi-sandbox": "1"},
            "HostConfig": {"NetworkMode": "hmi-sandbox", "Binds": [f"{H}/equipo/proyectos:{H}/equipo/proyectos"],
                           "CapAdd": ["DAC_OVERRIDE", "CHOWN"], **hc}}


def test_a_normal_work_container_passes():
    G.check_create(sandbox())
    G.check_create(sandbox(Binds=[f"{H}/hermes/profiles/nova/sandboxes/docker/x/home:/root",
                                  f"{H}/hermes/sandboxes/w:/workspace"]))
    G.check_create(sandbox(Binds=[f"{H}/hermes/skills:/root/.hermes/skills:ro",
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

    async def fake_json(path, method="GET"):
        cid = path.split("/")[2]
        return {"Config": {"Labels": labels[cid], "Env": ["CLAVE=x"]}} if cid in labels else None
    monkeypatch.setattr(G, "_upstream_json", fake_json)
    ok = [("GET", "/v1.47/containers/hmi-hermes/json"), ("GET", "/v1.47/containers/no-existe/json"), ("GET", "/v1.47/containers/work/logs?stdout=1"), ("GET", "/v1.47/_ping"), ("GET", "/v1.47/containers/json?all=1"), ("POST", "/v1.47/containers/work/start"),
          ("POST", "/v1.47/containers/work/attach?stream=1"), ("POST", "/v1.47/exec/abc123/start"),
          ("POST", "/v1.47/containers/hmi-hermes/restart"), ("DELETE", "/v1.47/containers/work?force=1"),
          ("POST", "/v1.47/containers/hmi-postgres/exec")]
    for method, target in ok:
        run(G.decide(method, target, b"{}"))
    bad = [("GET", "/v1.47/containers/ajeno/json"), ("GET", "/v1.47/containers/ajeno/logs?stdout=1"), ("POST", "/v1.47/build"), ("POST", "/v1.47/networks/create"), ("POST", "/v1.47/containers/ajeno/exec"),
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


# ---------------------------------------------------------------- lo que Docker lee distinto que este programa

@pytest.mark.parametrize("extra", [
    '"hostconfig": {"Privileged": true}', '"HOSTCONFIG": {"Binds": ["/:/m"]}', '"HostConfig": {"Privileged": true}',
    '"Hostſconfig": {}', '"image": "alpine"', '"networkingconfig": {"EndpointsConfig": {"bridge": {}}}'])
def test_keys_docker_would_also_accept_are_refused(extra):
    body = json.dumps(sandbox())[:-1] + ", " + extra + "}"
    with pytest.raises(G.Denied):
        run(G.decide("POST", "/v1.47/containers/create", body.encode()))


@pytest.mark.parametrize("hc", [
    {"privileged": True}, {"binds": ["/:/m"]}, {"PidMode": "container:hmi-guard"}, {"IpcMode": "container:hmi-guard"},
    {"MaskedPaths": []}, {"ReadonlyPaths": []}, {"Runtime": "otro"}, {"Sysctls": {"kernel.core_pattern": "|/x"}},
    {"CgroupParent": "/x"}, {"SecurityOpt": ['seccomp={"defaultAction":"SCMP_ACT_ALLOW"}']}, {"SecurityOpt": ["label=disable"]},
    {"LogConfig": {"Type": "syslog"}}, {"Binds": [f"{H}/equipo:/x:rw,rshared"]},
    {"Binds": ["hmi-run:/run/hmi"]}, {"Mounts": [{"type": "bind", "source": "/", "Target": "/m", "Source": "hmi-run"}]},
    {"Mounts": [{"Type": "volume", "Source": "hmi-run", "Target": "/m", "VolumeOptions": {"DriverConfig": {"Name": "local"}}}]}])
def test_other_ways_to_the_machine_are_refused(hc):
    with pytest.raises(G.Denied):
        G.check_create(sandbox(**hc))


def test_exec_privileged_in_any_spelling(monkeypatch):
    async def work(_):
        return {"hmi-sandbox": "1"}
    monkeypatch.setattr(G, "_labels", work)
    run(G.decide("POST", "/containers/w/exec", b'{"Cmd": ["ls"], "Privileged": false}'))
    for body in (b'{"privileged": true}', b'{"Privileged": false, "Privileged": true}', b"[]"):
        with pytest.raises(G.Denied):
            run(G.decide("POST", "/containers/w/exec", body))


def talk(tmp_path, monkeypatch, raw):
    """Manda `raw` al guardián y devuelve (lo que contestó, lo que le llegó a Docker)."""
    seen = []

    async def docker(r, w):
        seen.append(await r.readuntil(b"\r\n\r\n"))
        w.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nOK")
        await w.drain()
        w.close()

    async def go():
        monkeypatch.setattr(G, "UPSTREAM", str(tmp_path / "d.sock"))
        a = await asyncio.start_unix_server(docker, str(tmp_path / "d.sock"))
        b = await asyncio.start_unix_server(G.handle, str(tmp_path / "g.sock"))
        r, w = await asyncio.open_unix_connection(str(tmp_path / "g.sock"))
        w.write(raw)
        w.write_eof()
        out = await asyncio.wait_for(r.read(), 5)
        w.close()
        a.close()
        b.close()
        return out
    return run(go()), b"".join(seen)


def test_nothing_rides_behind_a_checked_request(tmp_path, monkeypatch):
    out, seen = talk(tmp_path, monkeypatch, b"GET /_ping HTTP/1.1\r\nHost: d\r\nConnection: Upgrade\r\nUpgrade: tcp\r\n\r\n")
    assert out.endswith(b"OK") and b"Connection: close" in seen and b"pgrade" not in seen
    out, seen = talk(tmp_path, monkeypatch, b"POST /exec/abc/start HTTP/1.1\r\nHost: d\r\nConnection: Upgrade\r\nUpgrade: tcp\r\n\r\n")
    assert b"Connection: Upgrade, close" in seen and b"Upgrade: tcp" in seen


@pytest.mark.parametrize("head", [
    b"Transfer-Encoding: chunked", b"Transfer-Encoding:\r\n chunked", b"Transfer-Encoding : chunked", b"Host: a\r\nHost: b",
    b"X: a\nTransfer-Encoding: chunked", b"Content-Length: 1\r\nContent-Length: 2", b"Content-Length: +1"])
def test_ambiguous_requests_never_reach_docker(tmp_path, monkeypatch, head):
    out, seen = talk(tmp_path, monkeypatch, b"POST /exec/abc/start HTTP/1.1\r\n" + head + b"\r\n\r\n")
    assert b"403" in out and not seen


def test_links_it_cannot_see_are_refused(tmp_path, monkeypatch):
    """`hermes/` es privada (0700): sin poder mirar adentro, un enlace a / pasaba como carpeta que no existe."""
    home = tmp_path / "hmi"
    (home / "hermes/sandboxes").mkdir(parents=True)
    (home / "hermes/sandboxes/x").symlink_to("/")
    monkeypatch.setattr(G, "HOME", str(home))
    for src in ("x", "x/etc", "x/no-existe"):
        with pytest.raises(G.Denied):
            G.check_bind(f"{home}/hermes/sandboxes/{src}:/m")
    G.check_bind(f"{home}/hermes/sandboxes/nueva/home:/root")          # todavía no existe: la crea Docker
    real = G.os.lstat

    def blind(p, **kw):
        if "sandboxes" in str(p):
            raise PermissionError(13, "no")
        return real(p, **kw)
    monkeypatch.setattr(G.os, "lstat", blind)
    with pytest.raises(G.Denied, match="comprobar"):
        G.check_bind(f"{home}/hermes/sandboxes/x:/m")
