"""Guardián de Docker: el único del stack con acceso al Docker de la máquina (`python -m hmi.docker_guard`).

Dar el socket de Docker a un contenedor equivale a darle la máquina entera (puede crear un contenedor privilegiado o
montar `/`). La HMI y Hermes necesitan crear los contenedores de trabajo de los agentes, así que hablan con este
guardián, que atiende la API de Docker en su propio socket y deja pasar solo una lista cerrada de pedidos:

  - consultar (ping, versión, listar; inspeccionar los contenedores de la HMI, imágenes, redes, volúmenes, eventos);
  - crear contenedores **de trabajo**: imagen de la lista, con la etiqueta `hmi-sandbox=1`, en la red aislada o sin
    red, sin privilegios, sin dispositivos, sin compartir procesos/red/IPC con la máquina, sin capacidades extra
    salvo las que usa Hermes, y montando solo carpetas de la HMI (fuera de `equipo/`, `sandbox/` y las carpetas de
    trabajo de Hermes, solo de lectura; nunca los datos ni los certificados de la HMI);
  - manejar (arrancar, parar, adjuntarse, ejecutar, copiar, borrar) solo contenedores de trabajo;
  - reiniciar los servicios del stack (para aplicar cambios en Hermes), ejecutar en la base de datos;
  - liberar espacio (`/hmi/cleanup`, un pedido propio que no se reenvía): qué se borra lo decide el guardián, no quien
    lo pide. Son las imágenes sin nombre de la HMI que nadie usa y la caché de construcción de Docker.

Todo lo demás (construir imágenes, crear redes, contenedores privilegiados, montar `/`, `docker run` de cualquier
imagen) se rechaza con 403. Cada pedido se reenvía con `Connection: close`, así cada conexión lleva un solo pedido
revisado (salvo `attach`/`exec`, que después del pedido pasan a ser un canal de datos).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import stat
from pathlib import PurePosixPath
from urllib.parse import quote

log = logging.getLogger("hmi.docker_guard")

UPSTREAM = os.environ.get("HMI_GUARD_UPSTREAM", "/var/run/docker.sock")
LISTEN = os.environ.get("HMI_GUARD_SOCKET", "/run/hmi-docker/docker.sock")
HOME = os.environ.get("HMI_HOME", "").rstrip("/")
IMAGES = tuple(i for i in os.environ.get("HMI_GUARD_IMAGES", "hmi-sandbox:").split(",") if i)
NETWORKS = set(os.environ.get("HMI_GUARD_NETWORKS", "hmi-sandbox,none").split(","))
SANDBOX_LABEL = ("hmi-sandbox", "1")
STACK_LABEL = ("hmi.stack", "1")          # los servicios del stack: se pueden reiniciar
EXEC_LABEL = ("hmi.exec", "1")            # la base de datos: se puede ejecutar psql adentro
CAPS_OK = {"DAC_OVERRIDE", "CHOWN", "FOWNER", "SETUID", "SETGID"}       # las que agrega Hermes a su terminal
MAX_HEAD = 64 * 1024
MAX_BODY = 4 * 1024 * 1024


class Denied(Exception):
    pass


# Docker está escrito en Go: al leer un pedido no distingue mayúsculas («hostconfig» vale como «HostConfig») y, si una
# clave se repite, junta las dos. Acá se miran los nombres exactos, así que un pedido con claves repetidas o escritas de
# otra forma se rechaza: si no, se revisaría una cosa y Docker haría otra.
STRUCT = {
    "": {"Hostname", "Domainname", "User", "AttachStdin", "AttachStdout", "AttachStderr", "ExposedPorts", "Tty", "OpenStdin",
         "StdinOnce", "Env", "Cmd", "Healthcheck", "ArgsEscaped", "Image", "Volumes", "WorkingDir", "Entrypoint",
         "NetworkDisabled", "MacAddress", "OnBuild", "Labels", "StopSignal", "StopTimeout", "Shell", "HostConfig",
         "NetworkingConfig"},
    "NetworkingConfig": {"EndpointsConfig"},
    "Mounts": {"Type", "Source", "Target", "ReadOnly", "Consistency", "BindOptions", "VolumeOptions", "TmpfsOptions"},
    "exec": {"User", "Privileged", "Tty", "ConsoleSize", "AttachStdin", "AttachStderr", "AttachStdout", "Detach", "DetachKeys",
             "Env", "WorkingDir", "Cmd"},
}
# Lo único de HostConfig que puede venir con algún valor. Lo demás (Runtime, Sysctls, CgroupParent, MaskedPaths…) puede dar
# acceso a la máquina: tiene que venir vacío.
HOST_OK = {"Binds", "Mounts", "NetworkMode", "RestartPolicy", "AutoRemove", "CapAdd", "CapDrop", "SecurityOpt", "Tmpfs", "ShmSize",
           "Memory", "MemorySwap", "MemoryReservation", "MemorySwappiness", "NanoCpus", "CpuShares", "CpuPeriod", "CpuQuota",
           "CpusetCpus", "PidsLimit", "Init", "ConsoleSize", "ReadonlyRootfs", "Ulimits", "IpcMode", "CgroupnsMode", "PidMode",
           "UTSMode", "UsernsMode", "LogConfig", "StorageOpt", "Dns", "DnsOptions", "DnsSearch", "OomScoreAdj", "GroupAdd",
           # estos se revisan aparte, con su propio motivo
           "Privileged", "Devices", "DeviceRequests", "DeviceCgroupRules", "VolumesFrom", "Links", "PortBindings", "PublishAllPorts"}
SECURITY_OK = {"no-new-privileges", "no-new-privileges:true", "no-new-privileges=true"}
BIND_OPTS = {"", "ro", "rw", "z", "Z", "cached", "delegated", "consistent", "private", "rprivate"}


def _no_repeats(pairs: list[tuple]) -> dict:
    out: dict = {}
    for k, v in pairs:
        if k in out:
            raise Denied(f"clave repetida: {k}")
        out[k] = v
    return out


def parse(body: bytes) -> dict:
    data = json.loads(body or b"{}", object_pairs_hook=_no_repeats)
    if not isinstance(data, dict):
        raise Denied("cuerpo inválido")
    return data


def _known(obj, allowed: set[str], where: str) -> dict:
    if obj is None:
        return {}
    if not isinstance(obj, dict):
        raise Denied(f"cuerpo inválido: {where}")
    for k in obj:
        if k not in allowed:
            raise Denied(f"opción no permitida: {k}")
    return obj


# ---------------------------------------------------------------- reglas

_HEADER = re.compile(r"([!#$%&'*+.^_`|~0-9A-Za-z-]+):([\t\x20-\x7e\x80-\xff]*)")
_VER = re.compile(r"^/v\d+\.\d+(?=/)")
_ID = r"([A-Za-z0-9][A-Za-z0-9_.-]{0,127})"
READ_ONLY = [re.compile(p) for p in (
    r"^/_ping$", r"^/version$", r"^/info$", r"^/events$",
    r"^/containers/json$",
    r"^/images/json$", r"^/images/.+/json$",
    r"^/networks$", rf"^/networks/{_ID}$", r"^/volumes$", rf"^/volumes/{_ID}$",
    rf"^/exec/{_ID}/json$",
)]
LOOK = re.compile(rf"^/containers/{_ID}/(json|logs|top|stats)$")        # de los de la HMI: los otros llevan sus claves en el entorno
SANDBOX_OPS = re.compile(rf"^/containers/{_ID}/(start|stop|kill|wait|attach|resize|exec|archive|pause|unpause)$")
EXEC_OPS = re.compile(rf"^/exec/{_ID}/(start|resize)$")
RESTART = re.compile(rf"^/containers/{_ID}/restart$")
DELETE = re.compile(rf"^/containers/{_ID}$")


def path_of(target: str) -> str:
    path = target.split("?", 1)[0]
    return _VER.sub("", path, count=1)


def _under(path: str, root: str) -> bool:
    p, r = PurePosixPath(os.path.normpath(path)), PurePosixPath(os.path.normpath(root))
    return p == r or r in p.parents


def _has_link(path: str) -> bool:
    """¿Hay un enlace en el camino? Lo que todavía no existe no puede serlo. Falla si no se puede mirar: ahí
    `os.path.lexists` diría que no existe y el enlace pasaría sin revisar."""
    p = PurePosixPath(path)
    for part in (*reversed(p.parents), p):
        try:
            if stat.S_ISLNK(os.lstat(part).st_mode):
                return True
        except FileNotFoundError:
            return False
    return False


def check_bind(bind: str) -> None:
    """`origen:destino[:opciones]`. Origen: un volumen permitido o una carpeta de la HMI."""
    parts = bind.split(":")
    if len(parts) > 3 or set((parts[2] if len(parts) > 2 else "").split(",")) - BIND_OPTS:
        raise Denied(f"montaje inválido: {bind}")
    if len(parts) < 2:
        raise Denied(f"montaje inválido: {bind}")
    src, opts = parts[0], (parts[2] if len(parts) > 2 else "")
    if not src.startswith("/"):
        raise Denied(f"volumen no permitido: {src}")
    if not HOME or not _under(src, HOME):
        raise Denied(f"solo se pueden montar carpetas de la HMI: {src}")
    src = os.path.normpath(src)               # como lo lee Docker
    # un enlace simbólico adentro de equipo/ que apunte a / no sirve para escaparse: se mira adónde lleva de verdad
    try:
        linked = _has_link(src)
    except OSError:                 # no se puede mirar (permisos, un ciclo de enlaces): no se sabe adónde lleva
        raise Denied(f"no se puede comprobar adónde lleva: {src}") from None
    if linked:
        real, home_real = os.path.realpath(src), os.path.realpath(HOME)
        if not _under(real, home_real):
            raise Denied(f"el enlace lleva fuera de la HMI: {src}")
        src = os.path.join(HOME, os.path.relpath(real, home_real))
    rel = os.path.relpath(os.path.normpath(src), HOME)
    top = rel.split("/", 1)[0]
    if top in ("data", "certs") and not re.match(r"^data/opencode[^/]*\.json$", rel):
        raise Denied(f"carpeta privada de la HMI: {src}")
    # las carpetas de trabajo persistentes que arma Hermes para cada agente (home y workspace de su contenedor)
    writable = top in ("equipo", "sandbox") or bool(re.match(r"^hermes/(profiles/[^/]+/)?sandboxes(/|$)", rel))
    if rel == "." or rel == "hermes":
        raise Denied("no se puede montar la carpeta entera de la HMI ni la de Hermes")
    if not writable and "ro" not in opts.split(","):
        raise Denied(f"fuera de las carpetas de trabajo, solo de lectura: {src}")


def check_create(body: dict) -> None:
    _known(body, STRUCT[""], "contenedor")
    image = str(body.get("Image") or "")
    if not image.startswith(IMAGES):
        raise Denied(f"imagen no permitida: {image}")
    labels = body.get("Labels") or {}
    if labels.get(SANDBOX_LABEL[0]) != SANDBOX_LABEL[1]:
        raise Denied("los contenedores de trabajo llevan la etiqueta hmi-sandbox=1")
    hc = body.get("HostConfig") or {}
    if not isinstance(hc, dict):
        raise Denied("cuerpo inválido: HostConfig")
    for k, v in hc.items():
        # MaskedPaths/ReadonlyPaths: una lista vacía ya destapa /proc y /sys; solo vale que no vengan
        if k not in HOST_OK and (v is not None if k in ("MaskedPaths", "ReadonlyPaths") else v):
            raise Denied(f"opción no permitida: {k}")
    if hc.get("Privileged"):
        raise Denied("contenedor privilegiado")
    for k in ("PidMode", "IpcMode", "UTSMode", "UsernsMode", "CgroupnsMode"):
        if str(hc.get(k) or "") not in ("", "private", "none", "shareable"):       # ni la máquina ni otro contenedor
            raise Denied(f"{k}={hc.get(k)}")
    net = str(hc.get("NetworkMode") or "none")
    if net not in NETWORKS:
        raise Denied(f"red no permitida: {net}")
    extra = set(c.upper().removeprefix("CAP_") for c in (hc.get("CapAdd") or []))
    if extra - CAPS_OK:
        raise Denied(f"capacidades no permitidas: {', '.join(sorted(extra - CAPS_OK))}")
    if hc.get("Devices") or hc.get("DeviceRequests") or hc.get("DeviceCgroupRules"):
        raise Denied("dispositivos de la máquina")
    if any(str(o) not in SECURITY_OK for o in hc.get("SecurityOpt") or []):
        raise Denied("cambia el perfil de seguridad")
    if (hc.get("LogConfig") or {}).get("Type") not in (None, "", "json-file", "local", "none"):
        raise Denied("registro fuera de la máquina")
    if hc.get("VolumesFrom") or hc.get("Links"):
        raise Denied("VolumesFrom/Links")
    if hc.get("PortBindings") or hc.get("PublishAllPorts"):
        raise Denied("los contenedores de trabajo no publican puertos en la máquina")
    for b in hc.get("Binds") or []:
        check_bind(str(b))
    for m in hc.get("Mounts") or []:
        kind = _known(m, STRUCT["Mounts"], "Mounts").get("Type", "volume")
        if kind not in ("bind", "volume", "tmpfs") or m.get("VolumeOptions"):
            raise Denied(f"montaje no permitido: {kind}")
        if str((m.get("BindOptions") or {}).get("Propagation") or "") not in ("", "private", "rprivate") or set(m.get("BindOptions") or {}) - {"Propagation"}:
            raise Denied("opciones de montaje no permitidas")
        if kind == "tmpfs":
            continue
        ro = ":ro" if m.get("ReadOnly") else ""
        check_bind(f"{m.get('Source', '')}:{m.get('Target', '')}{ro}")
    for net_name in (_known(body.get("NetworkingConfig"), STRUCT["NetworkingConfig"], "red").get("EndpointsConfig") or {}):
        if net_name not in NETWORKS:
            raise Denied(f"red no permitida: {net_name}")


def check_exec(body: dict) -> None:
    if _known(body, STRUCT["exec"], "exec").get("Privileged"):
        raise Denied("exec privilegiado")


# ---------------------------------------------------------------- HTTP

async def _upstream_json(path: str, method: str = "GET") -> dict | list | None:
    r, w = await asyncio.open_unix_connection(UPSTREAM)
    try:
        w.write(f"{method} {path} HTTP/1.1\r\nHost: docker\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode())
        await w.drain()
        raw = await r.read()
    finally:
        w.close()
    head, _, body = raw.partition(b"\r\n\r\n")
    if b" 200 " not in head.split(b"\r\n", 1)[0]:
        return None
    if b"chunked" in head.lower():
        body = _dechunk(body)
    try:
        return json.loads(body)
    except ValueError:
        return None


def _dechunk(data: bytes) -> bytes:
    out, i = b"", 0
    while True:
        j = data.find(b"\r\n", i)
        if j < 0:
            return out
        size = int(data[i:j].split(b";")[0] or b"0", 16)
        if size == 0:
            return out
        out += data[j + 2:j + 2 + size]
        i = j + 2 + size + 2


async def _labels(cid: str) -> dict:
    info = await _upstream_json(f"/containers/{cid}/json")
    return ((info or {}).get("Config") or {}).get("Labels") or {}


CLEANUP = "/hmi/cleanup"
_cleaning = asyncio.Lock()


async def _leftovers() -> tuple[list[str], dict]:
    """Las imágenes que la HMI dejó de usar y cuánto se puede recuperar. La actual y la anterior tienen nombre: no entran."""
    flt = quote(json.dumps({"dangling": ["true"], "label": ["hmi.image=1"]}))
    mine = {i["Id"] for i in await _upstream_json(f"/images/json?filters={flt}") or []}
    df = await _upstream_json("/system/df?type=image&type=build-cache") or {}
    old = [i for i in df.get("Images") or [] if i["Id"] in mine and not i.get("Containers")]
    cache = sum(c.get("Size") or 0 for c in df.get("BuildCache") or [] if not c.get("InUse") and not c.get("Shared"))
    return [i["Id"] for i in old], {"images": len(old), "cache": cache,
                                    "bytes": cache + sum(max(0, i["Size"] - max(0, i.get("SharedSize") or 0)) for i in old)}


async def cleanup(method: str) -> dict:
    """GET: cuánto hay para recuperar. POST: lo borra. Sin forzar: Docker se niega a borrar lo que está en uso."""
    if method == "GET":
        return (await _leftovers())[1]
    if method != "POST":
        raise Denied(f"{method} {CLEANUP} no está permitido")
    if _cleaning.locked():
        raise Denied("ya se está limpiando")
    async with _cleaning:
        ids, _ = await _leftovers()
        gone = [i for i in ids if await _upstream_json(f"/images/{i}", "DELETE") is not None]
        pruned = await _upstream_json("/build/prune", "POST")
        log.info("limpieza: %d imágenes, %s bytes de caché", len(gone), (pruned or {}).get("SpaceReclaimed"))
        return {"images": len(gone), "cache": (pruned or {}).get("SpaceReclaimed") or 0, "ok": pruned is not None}


async def decide(method: str, target: str, body: bytes) -> bytes | None:
    """Revisa un pedido. Devuelve el cuerpo a reenviar (igual o sin cambios) o levanta Denied."""
    path = path_of(target)
    if method in ("GET", "HEAD") and any(p.match(path) for p in READ_ONLY):
        return body
    if method == "POST" and path == "/containers/create":
        try:
            check_create(parse(body))
        except ValueError:
            raise Denied("cuerpo inválido") from None
        return body
    m = LOOK.match(path)
    if m and method in ("GET", "HEAD"):
        info = await _upstream_json(f"/containers/{m.group(1)}/json")
        labels = ((info or {}).get("Config") or {}).get("Labels") or {}
        if info and labels.get(STACK_LABEL[0]) != STACK_LABEL[1] and labels.get(SANDBOX_LABEL[0]) != SANDBOX_LABEL[1]:
            raise Denied("solo contenedores de la HMI")
        return body                               # si no existe, que lo diga Docker
    m = SANDBOX_OPS.match(path)
    if m and method in ("POST", "PUT", "GET", "HEAD"):
        labels = await _labels(m.group(1))
        op = m.group(2)
        sandbox = labels.get(SANDBOX_LABEL[0]) == SANDBOX_LABEL[1]
        if not (sandbox or (op == "exec" and labels.get(EXEC_LABEL[0]) == EXEC_LABEL[1])):
            raise Denied("solo contenedores de trabajo")
        if op == "exec":
            try:
                check_exec(parse(body))
            except ValueError:
                raise Denied("cuerpo inválido") from None
        return body
    if method == "POST" and EXEC_OPS.match(path):
        return body
    m = RESTART.match(path)
    if m and method == "POST":
        labels = await _labels(m.group(1))
        if labels.get(STACK_LABEL[0]) == STACK_LABEL[1] or labels.get(SANDBOX_LABEL[0]) == SANDBOX_LABEL[1]:
            return body
        raise Denied("solo servicios del stack o contenedores de trabajo")
    m = DELETE.match(path)
    if m and method == "DELETE":
        if (await _labels(m.group(1))).get(SANDBOX_LABEL[0]) == SANDBOX_LABEL[1]:
            return body
        raise Denied("solo contenedores de trabajo")
    raise Denied(f"{method} {path} no está permitido")


def _deny(writer: asyncio.StreamWriter, why: str) -> None:
    msg = json.dumps({"message": f"hmi-docker-guard: {why}"}).encode()
    writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Type: application/json\r\nConnection: close\r\n"
                 + f"Content-Length: {len(msg)}\r\n\r\n".encode() + msg)


async def _pipe(src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
    try:
        while data := await src.read(65536):
            dst.write(data)
            await dst.drain()
    except (ConnectionError, OSError):
        pass
    finally:
        try:
            if dst.can_write_eof():
                dst.write_eof()
        except (OSError, RuntimeError):
            pass


async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        try:
            head = await reader.readuntil(b"\r\n\r\n")
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            return
        lines = head.decode("latin-1").split("\r\n")
        try:
            method, target, version = lines[0].split(" ", 2)
        except ValueError:
            return
        headers = [ln for ln in lines[1:] if ln]
        # Encabezados bien formados y sin repetir: lo que no se entiende igual acá y en Docker permite colar otro pedido.
        lower: dict[str, str] = {}
        for ln in headers:
            m = _HEADER.fullmatch(ln)
            if not m or m.group(1).lower() in lower:
                _deny(writer, "encabezado inválido")
                return
            lower[m.group(1).lower()] = m.group(2).strip()
        if version not in ("HTTP/1.1", "HTTP/1.0") or not re.fullmatch(r"[A-Z]+", method) \
                or not re.fullmatch(r"/[\x21-\x7e]*", target) or not lower.get("content-length", "0").isdigit():
            _deny(writer, "pedido inválido")
            return
        body = b""
        if "transfer-encoding" in lower:
            if not (method == "PUT" and path_of(target).endswith("/archive")):
                _deny(writer, "cuerpo por partes no permitido")
                return
        elif (n := int(lower.get("content-length", "0") or 0)) > 0:
            if n > MAX_BODY and not path_of(target).endswith("/archive"):
                _deny(writer, "cuerpo demasiado grande")
                return
            body = await reader.readexactly(min(n, MAX_BODY))
        try:
            if target == CLEANUP:
                msg = json.dumps(await cleanup(method)).encode()
                writer.write(f"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\nContent-Length: {len(msg)}\r\n\r\n".encode() + msg)
                await writer.drain()
                return
            body = await decide(method, target, body)
        except Denied as e:
            log.warning("rechazado: %s %s (%s)", method, path_of(target), e)
            _deny(writer, str(e))
            return
        # «close» siempre, también al pasar a canal de datos: si no, detrás de un pedido revisado se podría mandar otro
        # por la misma conexión, sin revisar.
        channel = method == "POST" and (path_of(target).endswith("/attach") or EXEC_OPS.match(path_of(target)))
        upgrade = channel and "upgrade" in lower.get("connection", "").lower()
        out = [ln for ln in headers if ln.split(":", 1)[0].strip().lower() not in ("connection", "content-length", *(() if upgrade else ("upgrade",)))]
        out.append("Connection: Upgrade, close" if upgrade else "Connection: close")
        if body or "content-length" in lower:
            out.append(f"Content-Length: {lower.get('content-length') if path_of(target).endswith('/archive') else len(body)}")
        ur, uw = await asyncio.open_unix_connection(UPSTREAM)
        uw.write(f"{method} {target} {version}\r\n".encode("latin-1") + "\r\n".join(out).encode("latin-1")
                 + b"\r\n\r\n" + body)
        await uw.drain()
        await asyncio.gather(_pipe(reader, uw), _pipe(ur, writer))
        uw.close()
    except (ConnectionError, OSError) as e:
        log.info("conexión cortada: %s", e)
    finally:
        try:
            writer.close()
        except OSError:
            pass


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    if not HOME:
        raise SystemExit("falta HMI_HOME")
    os.makedirs(os.path.dirname(LISTEN), exist_ok=True)
    if os.path.exists(LISTEN):
        os.unlink(LISTEN)
    server = await asyncio.start_unix_server(handle, LISTEN, limit=MAX_HEAD)
    uid, gid = int(os.environ.get("HMI_UID", "0")), int(os.environ.get("HMI_GID", "0"))
    os.chmod(LISTEN, 0o660)
    os.chown(LISTEN, uid, gid)
    log.info("guardián de Docker escuchando en %s (imágenes: %s; redes: %s)", LISTEN, ", ".join(IMAGES), ", ".join(NETWORKS))
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
