"""Vista previa de los proyectos del equipo: https://p-<proyecto>.<dominio> (tipo "artifact").

nginx manda todo p-*.<dominio> a este servicio (127.0.0.1:<preview_port>, un segundo servidor dentro del
proceso de la HMI). El nombre dice qué proyecto mostrar:

  - estático (index.html en la raíz, o la carpeta "static" de hmi-preview.json): se sirven los archivos;
    también una versión anterior (un commit), extraída con `git archive` a data/preview-cache/.
  - con servidor (hmi-preview.json con "command" o, sin ese archivo, una app Flask, Django o FastAPI): la HMI lo arranca bajo pedido en un puerto interno
    (127.0.0.1, rango preview_ports) con PORT/HOST en el entorno, lo publica acá y lo apaga tras 30 min
    sin uso. Sus logs quedan en data/preview-logs/<proyecto>.log. En el comando, $PORT o {port} se reemplazan
    por el puerto. Con "setup" (un comando de shell) se prepara antes de arrancar: entorno, dependencias,
    migraciones; solo se vuelve a correr cuando cambian (huella de requirements, package.json, migraciones…).
    Los WebSocket de la app pasan también (Django Channels, recarga en vivo, etc.).

Acceso: al tocar "Abrir" la HMI crea una sesión (12 h, ese proyecto y esa versión) y la dirección la lleva
en el nombre: https://p-<proyecto>--<sesión>.<dominio>. Sin cookies (Safari no las permite dentro del marco
de otro sitio). Cada sesión es un origen propio: el código del proyecto no ve la sesión de la HMI ni otros
proyectos.
"""

from __future__ import annotations

import asyncio
import contextlib
import html
import hmac
import json
import logging
import mimetypes
import os
import re
import secrets
import shlex
import shutil
import signal
import socket
import subprocess
import time
from http.cookiejar import CookieJar, DefaultCookiePolicy
from pathlib import Path

import httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, Response, StreamingResponse
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket

from .i18n import T
from . import projects, sandbox
from .config import settings

log = logging.getLogger("hmi.preview")

TOKEN_LEN = 18            # hex: el nombre p-<slug de hasta 40>--<sesión> entra en los 63 caracteres de DNS
SESSION_TTL = 12 * 3600
IDLE = 30 * 60
CONFIG = "hmi-preview.json"
HASH = re.compile(r"^[0-9a-f]{4,40}$")
# Nunca se sirve: git, entornos, secretos y archivos ocultos.
HIDDEN = re.compile(r"(^|/)\.[^/]*(/|$)|(^|/)(node_modules/\.cache|__pycache__)(/|$)")
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
       "transfer-encoding", "upgrade", "host", "content-length"}


# ---------------------------------------------------------------- nombres y sesiones

def host_for(slug: str, token: str = "") -> str:
    return f"{settings.preview_prefix}{slug}{'--' + token if token else ''}.{settings.preview_domain}"


def url_for(slug: str, token: str = "") -> str:
    return f"https://{host_for(slug, token)}"


def parse_host(host: str) -> tuple[str | None, str]:
    """p-<slug>--<sesión>.<dominio> → (slug, sesión). Los slugs nunca llevan "--"."""
    host = (host or "").split(":")[0].lower()
    if not settings.preview_domain:
        return None, ""
    m = re.fullmatch(rf"{re.escape(settings.preview_prefix)}([a-z0-9](?:[a-z0-9]|-(?!-))*?)(?:--([0-9a-f]{{{TOKEN_LEN}}}))?\.{re.escape(settings.preview_domain.lower())}", host)
    return (m[1], m[2] or "") if m and len(m[1]) <= 40 else (None, "")


def slug_from_host(host: str) -> str | None:
    return parse_host(host)[0]


class Sessions:
    """Sesiones de vista previa: el código va en el nombre (no en una cookie: Safari no deja guardar
    cookies de otro sitio dentro del marco del HMI). Se guardan en data/ para sobrevivir reinicios."""

    def __init__(self):
        self.items: dict[str, dict] | None = None

    def _path(self) -> Path:
        return settings.data_dir / "preview-sessions.json"

    def _load(self) -> dict:
        # se relee si cambió el archivo (otro proceso, p. ej. un script, pudo crear una sesión)
        try:
            mtime = self._path().stat().st_mtime
        except OSError:
            mtime = None
        if self.items is None or mtime != getattr(self, "_mtime", None):
            try:
                self.items = json.loads(self._path().read_text())
            except (OSError, ValueError):
                self.items = self.items or {}
            self._mtime = mtime
        now = time.time()
        self.items = {k: v for k, v in self.items.items() if isinstance(v, dict) and v.get("e", 0) > now}
        return self.items

    def _save(self) -> None:
        path = self._path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(self.items, f)
        os.replace(tmp, path)
        self._mtime = path.stat().st_mtime

    def create(self, slug: str, version: str) -> str:
        items = self._load()
        token = secrets.token_hex(TOKEN_LEN // 2)
        items[token] = {"s": slug, "v": version, "e": time.time() + SESSION_TTL}
        while len(items) > 200:                       # las más viejas afuera
            items.pop(min(items, key=lambda k: items[k]["e"]))
        self._save()
        return token

    def get(self, token: str, slug: str) -> dict | None:
        item = self._load().get(token) if token else None
        if not item or not hmac.compare_digest(item.get("s", ""), slug):
            return None
        return item


sessions = Sessions()


# ---------------------------------------------------------------- sin dominio: un puerto por vista previa

PORT_COOKIE = "hmi_pv_{port}"


def public_ports() -> list[int]:
    a, _, b = (settings.preview_public or "").partition("-")
    try:
        return list(range(int(a), int(b or a) + 1))
    except ValueError:
        return []


def port_mode() -> bool:
    """Se entra por IP (sin dominio para p-<proyecto>.<dominio>): cada vista previa abierta toma un puerto."""
    return not settings.preview_domain and bool(public_ports())


class Leases:
    """Qué proyecto (y versión) muestra cada puerto público. Un puerto es un origen propio para el navegador:
    el código del proyecto no ve la sesión de la HMI ni los datos de otro proyecto."""

    def __init__(self):
        self.items: dict[int, dict] = {}

    def lease(self, slug: str, version: str) -> int:
        now = time.time()
        for port, it in self.items.items():
            if it["s"] == slug and it["v"] == version:
                it["e"] = now + SESSION_TTL
                return port
        free = [p for p in public_ports() if self.items.get(p, {}).get("e", 0) <= now]
        port = free[0] if free else min(self.items, key=lambda p: self.items[p]["e"])   # el más viejo
        self.items[port] = {"s": slug, "v": version, "e": now + SESSION_TTL}
        return port

    def get(self, port: int) -> dict | None:
        it = self.items.get(port)
        return it if it and it["e"] > time.time() else None


leases = Leases()


def open_url(slug: str, version: str = "", host: str = "") -> str:
    """Dirección para abrir la vista previa: una sesión de 12 h solo para ese proyecto (y versión)."""
    if version and not HASH.match(version):
        version = ""
    if port_mode():
        hostname = (host or "localhost").rsplit(":", 1)[0] if not (host or "").endswith("]") else host
        port = leases.lease(slug, version)
        return f"https://{hostname}:{port}/?hmi_pv={sessions.create(slug, version)}"
    if not settings.preview_domain:
        raise RuntimeError(T("la vista previa no está configurada: falta HMI_PREVIEW_PUBLIC o HMI_PREVIEW_DOMAIN"))
    return url_for(slug, sessions.create(slug, version)) + "/"


def _local_port(scope) -> int:
    server = scope.get("server") or ("", 0)
    return int(server[1] or 0)


def _who(conn) -> tuple[str | None, str, int]:
    """(proyecto, sesión, puerto público o 0) de una petición o un WebSocket."""
    if not port_mode():
        slug, token = parse_host(conn.headers.get("host", ""))
        return slug, token, 0
    port = _local_port(conn.scope)
    lease = leases.get(port)
    if not lease:
        return None, "", port
    return lease["s"], conn.cookies.get(PORT_COOKIE.format(port=port), ""), port


# ---------------------------------------------------------------- qué tipo de proyecto es

def config(slug: str, base: Path | None = None) -> dict:
    """Cómo se ve el proyecto: lo que diga hmi-preview.json o, sin él, lo que digan los archivos de ahora. Un proyecto
    cambia: si empezó como web estática y le sumaron un Flask, se levanta el servidor aunque el index.html de antes
    siga ahí. `base`: la copia de una tarea en curso (rama aparte), que puede ir más adelante que el proyecto."""
    try:
        home = projects.path_of(slug)
    except projects.ProjectError:
        return {}
    base = base or home
    own = projects.meta(home)
    for f in ([own / "preview.json"] if own != home else []) + [base / CONFIG]:      # importado: .hmi/preview.json
        try:
            cfg = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if cfg and isinstance(cfg, dict):
            return cfg
    from .project_import import detect_server
    kind, cfg = detect_server(base)
    return {**cfg, "detected": kind} if kind else {}


def static_root(base: Path, cfg: dict) -> Path | None:
    sub = str(cfg.get("static") or "").strip("/")
    root = (base / sub).resolve() if sub else base.resolve()
    if base.resolve() not in (root, *root.parents):
        return None
    return root if (root / "index.html").is_file() else None


def describe(slug: str) -> dict:
    """{"kind": "static"|"server"|None, "url", "running", "error", …} para la ficha del proyecto."""
    if not projects.exists(slug):
        return {"kind": None}
    cfg = config(slug)
    base = projects.path_of(slug)
    out = {"url": url_for(slug), "config": CONFIG}
    if cfg.get("command"):
        out.update(kind="server", command=cfg["command"] if isinstance(cfg["command"], str) else " ".join(cfg["command"]),
                   **runner.status(slug))
    elif static_root(base, cfg):
        out.update(kind="static")
    else:
        from . import console
        if (own := projects._cfg(base, "kind")) not in ("docs", "cad", "house") and ((run := console.describe(base, projects.lang_of(slug)))["run"] or own == "console"):
            out.update(run, kind="console")
        else:
            out.update(kind=None)
    return out


# ---------------------------------------------------------------- versiones (estáticos)

def version_dir(slug: str, rev: str) -> Path | None:
    """Los archivos del proyecto en ese commit, extraídos una vez a data/preview-cache/<slug>/<hash>."""
    if not HASH.match(rev or ""):
        return None
    base = projects.path_of(slug)
    r = subprocess.run(projects._gitcmd(base, "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}"),
                       capture_output=True, text=True, timeout=10)
    full = r.stdout.strip()
    if r.returncode != 0 or not full:
        return None
    cache = settings.data_dir / "preview-cache" / slug
    dest = cache / full[:12]
    if not dest.is_dir():
        tmp = cache / f".tmp-{full[:12]}-{os.getpid()}"
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        arc = subprocess.run(projects._gitcmd(base, "archive", "--format=tar", full), capture_output=True, timeout=60)
        if arc.returncode != 0:
            shutil.rmtree(tmp, ignore_errors=True)
            return None
        subprocess.run(["tar", "-x", "-C", str(tmp)], input=arc.stdout, check=True, timeout=60)
        tmp.rename(dest)
        for old in sorted((p for p in cache.iterdir() if p.is_dir() and not p.name.startswith(".")),
                          key=lambda p: p.stat().st_mtime)[:-10]:          # se guardan las últimas 10
            shutil.rmtree(old, ignore_errors=True)
    return dest


# ---------------------------------------------------------------- apps con servidor

FORWARD_PORT = 8999          # en el contenedor: sandbox-forward expone la app (que escucha en 127.0.0.1:$PORT)


def _rev(slug: str) -> str:
    """El último cambio guardado del proyecto, leído directo: se pregunta cada vez que se dibuja su ficha."""
    git = projects.path_of(slug) / ".git"
    try:
        head = (git / "HEAD").read_text().strip()
        if not head.startswith("ref: "):
            return head
        ref = git / head[5:]
        if ref.is_file():
            return ref.read_text().strip()
        return next((line.split()[0] for line in (git / "packed-refs").read_text().splitlines() if line.endswith(" " + head[5:])), "")
    except (OSError, projects.ProjectError):
        return ""


def container_name(slug: str) -> str:
    return f"hmi-pv-{sandbox.safe_name(slug)}"


async def _answers(host: str, port: int, http: bool = False) -> bool:
    """¿La app ya atiende? Sin contenedor alcanza con conectar; con contenedor hay que recibir una respuesta HTTP
    (el reenviador acepta la conexión aunque la app todavía no haya abierto su puerto)."""
    try:
        r, w = await asyncio.wait_for(asyncio.open_connection(host, port), 1)
    except (OSError, asyncio.TimeoutError):
        return False
    try:
        if not http:
            return True
        w.write(b"HEAD / HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n")
        await w.drain()
        return bool(await asyncio.wait_for(r.read(5), 2))
    except (OSError, asyncio.TimeoutError):
        return False
    finally:
        w.close()

class Runner:
    """Arranca y apaga las apps de los proyectos (una por proyecto)."""

    def __init__(self):
        self.apps: dict[str, dict] = {}
        self.preparing: set[str] = set()
        self._lock = asyncio.Lock()

    def _ports(self) -> range:
        a, _, b = settings.preview_ports.partition("-")
        return range(int(a), int(b or a) + 1)

    def _free_port(self) -> int:
        used = {a["port"] for a in self.apps.values()}
        for port in self._ports():
            if port in used:
                continue
            with socket.socket() as s:
                try:
                    s.bind(("127.0.0.1", port))
                except OSError:
                    continue
                return port
        raise RuntimeError(T("no hay puertos libres para la vista previa"))

    def logfile(self, slug: str) -> Path:
        return settings.data_dir / "preview-logs" / f"{slug}.log"

    def running(self, slug: str) -> bool:
        a = self.apps.get(slug)
        return bool(a and a["proc"].returncode is None)

    def status(self, slug: str) -> dict:
        a = self.apps.get(slug)
        if slug in self.preparing:
            return {"running": False, "preparing": True}
        if not a:
            return {"running": False}
        if a["proc"].returncode is not None:
            from . import disk_guard
            return {"running": False, "error": disk_guard.stopped.get(a.get("container") or "") or T("la app se cerró (código {0})", a['proc'].returncode)}
        return {"running": True, "port": a["port"], "since": a["started"], "last": a["last"],
                **({"old": True} if self.old(slug) else {})}

    def old(self, slug: str) -> bool:
        """Está prendida con el código de antes: el equipo guardó cambios después de que arrancó."""
        a = self.apps.get(slug)
        return bool(a and a.get("rev") and a["rev"] != _rev(slug))

    def touch(self, slug: str) -> None:
        if slug in self.apps:
            self.apps[slug]["last"] = time.time()

    def tail(self, slug: str, n: int = 120) -> str:
        try:
            lines = self.logfile(slug).read_text(errors="replace").splitlines()[-n:]
        except OSError:
            return ""
        return "\n".join(lines)

    async def start(self, slug: str) -> dict:
        async with self._lock:
            if self.running(slug) and not self.old(slug):
                self.touch(slug)
                return self.status(slug)
            if self.running(slug):
                await self._kill(slug)
            rev = _rev(slug)
            cfg = config(slug)
            cmd = cfg.get("command")
            if not cmd:
                raise RuntimeError(T("el proyecto no tiene {0} con \"command\"", CONFIG))
            argv = shlex.split(cmd) if isinstance(cmd, str) else [str(x) for x in cmd]
            base = projects.path_of(slug)
            await asyncio.to_thread(sandbox.provide, slug)
            port = self._free_port()
            argv = [a.replace("$PORT", str(port)).replace("${PORT}", str(port)).replace("{port}", str(port)) for a in argv]
            env = {"PORT": str(port), "HOST": "127.0.0.1", "FLASK_RUN_PORT": str(port),
                   "FLASK_RUN_HOST": "127.0.0.1", "PYTHONUNBUFFERED": "1"}
            if not sandbox.enabled():
                env = {**os.environ, **env}
                env.pop("VIRTUAL_ENV", None)             # que no herede el entorno de la HMI
            for k, v in (cfg.get("env") or {}).items():
                if re.fullmatch(r"[A-Z][A-Z0-9_]{0,40}", str(k)):
                    env[str(k)] = str(v)
            if sandbox.enabled():
                env.update({k: v for k, v in sandbox.env_file_vars(base, sandbox.PROJECT_VARS).items() if k != "DATABASE_URL_TEST"})
            lf = self.logfile(slug)
            lf.parent.mkdir(parents=True, exist_ok=True)
            if cfg.get("setup"):
                await self._setup(slug, base, str(cfg["setup"]), env, lf, float(cfg.get("setup_timeout") or 900))
            host, target = "127.0.0.1", port
            name = ""
            if sandbox.enabled():
                # En el contenedor la app escucha donde quiera (127.0.0.1 incluido); sandbox-forward la deja ver
                # desde acá en FORWARD_PORT de la IP del contenedor.
                name = container_name(slug)
                await asyncio.to_thread(sandbox.kill, name)
                full = sandbox.run_args(base, name=name, env=env) + \
                    ["sh", "-c", f'sandbox-forward {FORWARD_PORT} "$PORT" & exec "$@"', "sh", *argv]
                target = FORWARD_PORT
            else:
                full = argv
            out = open(lf, "ab")
            out.write(f"\n--- {time.strftime('%Y-%m-%d %H:%M:%S')} arranque: {' '.join(argv)} (puerto {port}"
                      f"{', aislada' if name else ''})\n".encode())
            out.flush()
            try:
                proc = await asyncio.create_subprocess_exec(*full, cwd=str(base), env=None if name else env, stdout=out,
                                                            stderr=out, stdin=asyncio.subprocess.DEVNULL,
                                                            start_new_session=True)
            except (OSError, ValueError) as e:
                out.close()
                raise RuntimeError(T("no pude arrancar «{0}»: {1}", argv[0], e)) from None
            out.close()
            self.apps[slug] = {"proc": proc, "port": target, "host": host, "container": name,
                               "started": time.time(), "last": time.time(), "rev": rev}
            log.info("vista previa: %s arrancó (%s, puerto %d%s)", slug, " ".join(argv), port, ", aislada" if name else "")
            timeout = float(cfg.get("ready_timeout") or 60)
            t0 = time.monotonic()
            while time.monotonic() - t0 < timeout:
                if proc.returncode is not None:
                    raise RuntimeError(T("la app se cerró al arrancar (código {0})", proc.returncode))
                if name and self.apps[slug]["host"] == "127.0.0.1":
                    ip = await asyncio.to_thread(sandbox.container_ip, name)
                    if ip:
                        self.apps[slug]["host"] = ip
                    else:
                        await asyncio.sleep(0.5)
                        continue
                # Con contenedor, el reenviador acepta antes que la app: se pide una página de verdad.
                if await _answers(self.apps[slug]["host"], target, http=bool(name)):
                    return self.status(slug)
                await asyncio.sleep(0.5)
            await self._kill(slug)
            raise RuntimeError(T("la app no abrió el puerto {0} en {1} s (¿lee la variable PORT?)", port, int(timeout)))

    def fingerprint(self, base: Path, setup: str) -> str:
        """Huella de lo que hace falta preparar: el comando de setup, dependencias y migraciones."""
        import hashlib
        h = hashlib.sha256(setup.encode())
        names = ("requirements.txt", "requirements-dev.txt", "requirements/base.txt", "requirements/dev.txt",
                 "requirements/local.txt", "requirements/development.txt", "pyproject.toml", "poetry.lock", "Pipfile.lock",
                 "package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "manage.py")
        files = [base / n for n in names] + sorted(base.glob("*/migrations/*.py")) + sorted(base.glob("*/*/migrations/*.py"))
        for f in files:
            if f.is_file() and ".venv" not in f.parts and "node_modules" not in f.parts:
                h.update(str(f.relative_to(base)).encode())
                h.update(f.read_bytes())
        return h.hexdigest()

    def _state(self) -> Path:
        return settings.data_dir / "preview-state.json"

    async def _setup(self, slug: str, base: Path, setup: str, env: dict, lf: Path, timeout: float) -> None:
        """Corre el "setup" del proyecto si cambió algo desde la última vez (o nunca se corrió)."""
        fp = self.fingerprint(base, setup + env.get("DATABASE_URL", ""))      # con otra base, hay que volver a crear las tablas
        try:
            state = json.loads(self._state().read_text())
        except (OSError, ValueError):
            state = {}
        if state.get(slug) == fp:
            return
        self.preparing.add(slug)
        try:
            with open(lf, "ab") as out:
                out.write(f"\n--- {time.strftime('%Y-%m-%d %H:%M:%S')} preparación: {setup}\n".encode())
                out.flush()
                name = f"{container_name(slug)}-setup"
                if sandbox.enabled():                  # npm/pip install y migraciones: aislados
                    await asyncio.to_thread(sandbox.kill, name)
                    cmd = sandbox.run_args(base, name=name, env=env) + ["sh", "-c", setup]
                else:
                    cmd = ["sh", "-c", setup]
                proc = await asyncio.create_subprocess_exec(*cmd, cwd=str(base), env=None if sandbox.enabled() else env,
                                                            stdout=out, stderr=out,
                                                            stdin=asyncio.subprocess.DEVNULL, start_new_session=True)
                try:
                    code = await asyncio.wait_for(proc.wait(), timeout)
                except asyncio.TimeoutError:
                    if sandbox.enabled():
                        await asyncio.to_thread(sandbox.kill, name)
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(proc.pid, signal.SIGKILL)
                    raise RuntimeError(T("la preparación tardó más de {0} s (mirá los logs)", int(timeout))) from None
            if code != 0:
                raise RuntimeError(T("falló la preparación (código {0}): mirá los logs", code))
            state[slug] = fp
            self._state().write_text(json.dumps(state))
            log.info("vista previa: %s preparada", slug)
        finally:
            self.preparing.discard(slug)

    async def _kill(self, slug: str) -> None:
        a = self.apps.pop(slug, None)
        if a and a.get("container"):
            await asyncio.to_thread(sandbox.kill, a["container"])
        if not a or a["proc"].returncode is not None:
            return
        with contextlib.suppress(ProcessLookupError):
            os.killpg(a["proc"].pid, signal.SIGTERM)
        try:
            await asyncio.wait_for(a["proc"].wait(), 5)
        except asyncio.TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(a["proc"].pid, signal.SIGKILL)
        log.info("vista previa: %s apagada", slug)

    async def stop(self, slug: str) -> None:
        async with self._lock:
            await self._kill(slug)

    async def stop_all(self) -> None:
        for slug in list(self.apps):
            await self.stop(slug)

    async def reap_idle(self) -> None:
        for slug, a in list(self.apps.items()):
            if a["proc"].returncode is not None or time.time() - a["last"] > IDLE:
                await self.stop(slug)


runner = Runner()


# ---------------------------------------------------------------- el servidor de vista previa

def _page(title: str, text: str, status: int) -> HTMLResponse:
    return HTMLResponse(
        "<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
        f"<title>{title}</title><body style='margin:0;display:grid;place-items:center;min-height:100vh;"
        "background:#05060b;color:#e4efff;font:16px -apple-system,system-ui,sans-serif;text-align:center'>"
        f"<div style='max-width:32ch;padding:24px'><p style='font-weight:600;font-size:18px'>{title}</p>"
        f"<p style='color:#8796b0'>{text}</p></div>", status_code=status, headers=_headers())


def _headers(host: str = "") -> dict:
    if port_mode():
        hostname = (host or "").rsplit(":", 1)[0] or "localhost"
        ancestors = f"https://{hostname}:*"
    else:
        ancestors = f"https://*.{settings.preview_domain}"
    return {"Content-Security-Policy": f"frame-ancestors {ancestors}",
            "X-Content-Type-Options": "nosniff",
            # nada sale a otros sitios, pero la app sí recibe el suyo: con no-referrer el navegador manda «Origin: null»
            # en los formularios y Django los rechaza
            "Referrer-Policy": "same-origin",
            "Cache-Control": "no-store"}


async def handle(request: Request) -> Response:
    slug, token, pub = _who(request)
    if not slug or not projects.exists(slug):
        return _page(T("No existe ese proyecto"), T("Revisá el nombre o abrilo desde el HMI."), 404)
    path = request.url.path
    given = request.query_params.get("hmi_pv") if pub else None
    if given:
        # Primera entrada desde el HMI: la sesión pasa a una cookie de este puerto y se saca de la dirección.
        sess = sessions.get(given, slug)
        if not sess or sess.get("v", "") != (leases.get(pub) or {}).get("v"):
            return _page(T("Abrilo desde el HMI"), T("Esta dirección ya no vale: volvé a tocar «Abrir» en el proyecto."), 401)
        query = "&".join(f"{k}={v}" for k, v in request.query_params.multi_items() if k != "hmi_pv")
        r = Response(status_code=303, headers={"Location": path + (f"?{query}" if query else ""), **_headers(request.headers.get("host", ""))})
        r.set_cookie(PORT_COOKIE.format(port=pub), given, max_age=SESSION_TTL, httponly=True, secure=True,
                     samesite="strict", path="/")
        return r
    sess = sessions.get(token, slug)
    if pub and sess and sess.get("v", "") != (leases.get(pub) or {}).get("v"):
        sess = None
    if not sess:
        return _page(T("Abrilo desde el HMI"), T("Esta vista previa solo se ve con tu sesión de la HMI: entrá al proyecto y tocá «Abrir»."), 401)
    version = sess.get("v") or ""
    cfg = config(slug)
    if cfg.get("command") and not version:
        if not runner.running(slug):
            return _page(T("La app está apagada"), T("Prendela desde la ficha del proyecto en el HMI."), 503)
        runner.touch(slug)
        return await _proxy(request, runner.apps[slug]["port"], runner.apps[slug].get("host", "127.0.0.1"), pub)
    base = version_dir(slug, version) if version else projects.path_of(slug)
    if base is None:
        return _page(T("Esa versión no existe"), T("Elegí otra desde el HMI."), 404)
    root = static_root(base, cfg) or (base.resolve() if version else None)
    if root is None:
        return _page(T("Sin vista previa"), T("Este proyecto no tiene index.html ni hmi-preview.json."), 404)
    return _static(root, path, request.headers.get("host", ""))


def _static(root: Path, path: str, host: str = "") -> Response:
    rel = path.lstrip("/")
    if HIDDEN.search(rel):
        return _page(T("No disponible"), T("Ese archivo no se muestra."), 404)
    target = (root / rel).resolve()
    if root not in (target, *target.parents):
        return _page(T("No disponible"), T("Fuera del proyecto."), 404)
    if target.is_dir():
        target = target / "index.html"
    if not target.is_file():
        return _page(T("No encontrado"), html.escape(f"/{rel}"), 404)
    mime = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    return FileResponse(target, media_type=mime, headers=_headers(host))


_client: httpx.AsyncClient | None = None


def _app_cookies(header: str, pub: int) -> str:
    """Con puertos, las cookies son de toda la máquina (el navegador no las separa por puerto): a la app solo le
    llegan las suyas (guardadas con el prefijo de su puerto), nunca la de la HMI ni las de otros proyectos."""
    pre = f"pv{pub}_"
    out = []
    for part in (header or "").split(";"):
        name, _, value = part.strip().partition("=")
        if name.startswith(pre):
            out.append(f"{name[len(pre):]}={value}")
    return "; ".join(out)


def _own_cookie(value: str, pub: int) -> str:
    """Set-Cookie de la app → con el prefijo de su puerto (y sin Domain: queda solo para esta máquina)."""
    head, sep, rest = value.partition(";")
    attrs = [a for a in rest.split(";") if a.strip() and not a.strip().lower().startswith("domain=")] if sep else []
    return ";".join([f"pv{pub}_{head.strip()}", *attrs])


async def _proxy(request: Request, port: int, host: str = "127.0.0.1", pub: int = 0) -> Response:
    global _client
    if _client is None:
        # sin guardar cookies: es un solo cliente para todos, y la sesión de una persona le llegaría a la siguiente
        _client = httpx.AsyncClient(timeout=httpx.Timeout(connect=5, read=300, write=60, pool=10),
                                    cookies=CookieJar(DefaultCookiePolicy(allowed_domains=[])))
    headers = [(k, v) for k, v in request.headers.items() if k.lower() not in HOP and not (pub and k.lower() == "cookie")]
    # Un pedido de la app a sí misma: la app se cree en 127.0.0.1 y no reconocería la dirección de la vista previa como
    # propia (el 403 de CSRF de Django). Los que vienen de otro sitio llevan su Origin tal cual y los rechaza ella.
    if request.headers.get("origin") == f"https://{request.headers.get('host', '')}":
        headers = [(k, v) for k, v in headers if k.lower() != "origin"]
    if pub and (jar := _app_cookies(request.headers.get("cookie", ""), pub)):
        headers.append(("cookie", jar))
    headers += [("host", f"127.0.0.1:{port}"), ("x-forwarded-proto", "https"),
                ("x-forwarded-host", request.headers.get("host", ""))]
    url = f"http://{host}:{port}{request.url.path}" + (f"?{request.url.query}" if request.url.query else "")
    try:
        body = await request.body() if request.method not in ("GET", "HEAD", "OPTIONS") else None
        req = _client.build_request(request.method, url, headers=headers, content=body)
        resp = await _client.send(req, stream=True)
    except httpx.HTTPError as e:
        return _page(T("La app no responde"), T("{0}. Mirá los logs en el HMI.", type(e).__name__), 502)
    out = [(k, v) for k, v in resp.headers.multi_items() if k.lower() not in HOP]
    out = [(k, v) for k, v in out if k.lower() not in ("content-security-policy", "x-frame-options")]
    if pub:
        out = [(k, _own_cookie(v, pub) if k.lower() == "set-cookie" else v) for k, v in out]
    else:       # una app no puede dejar cookies para todo el dominio (le llegarían a la HMI y a los otros proyectos)
        out = [(k, re.sub(r";\s*domain=[^;]*", "", v, flags=re.I) if k.lower() == "set-cookie" else v) for k, v in out]
    extra = _headers(request.headers.get("host", ""))
    extra.pop("Cache-Control")

    async def body():
        try:
            async for chunk in resp.aiter_raw():
                yield chunk
        finally:
            await resp.aclose()
    r = StreamingResponse(body(), status_code=resp.status_code)
    for k, v in out:
        r.headers.append(k, v)
    for k, v in extra.items():
        r.headers[k] = v
    return r


async def ws_handle(ws: WebSocket) -> None:
    """WebSocket de la app (misma sesión que las páginas): se conecta a la app y pasa los mensajes."""
    import websockets
    slug, token, pub = _who(ws)
    sess = sessions.get(token, slug) if slug and projects.exists(slug) else None
    if pub and sess and sess.get("v", "") != (leases.get(pub) or {}).get("v"):
        sess = None
    if not sess or sess.get("v") or not runner.running(slug):
        await ws.close(code=4404)
        return
    port, host = runner.apps[slug]["port"], runner.apps[slug].get("host", "127.0.0.1")
    runner.touch(slug)
    url = f"ws://{host}:{port}{ws.url.path}" + (f"?{ws.url.query}" if ws.url.query else "")
    protos = [p.strip() for p in ws.headers.get("sec-websocket-protocol", "").split(",") if p.strip()]
    origin = ws.headers.get("origin")
    try:
        upstream = await websockets.connect(url, subprotocols=protos or None, origin=origin, open_timeout=10,
                                            max_size=16 * 1024 * 1024,
                                            additional_headers={"X-Forwarded-Proto": "https",
                                                                "X-Forwarded-Host": ws.headers.get("host", "")})
    except Exception as e:  # noqa: BLE001
        log.info("vista previa: websocket de %s rechazado por la app: %s", slug, e)
        await ws.close(code=1011)
        return
    await ws.accept(subprotocol=upstream.subprotocol)

    async def down():                                 # app → navegador
        async for m in upstream:
            runner.touch(slug)
            await (ws.send_bytes(m) if isinstance(m, bytes) else ws.send_text(m))

    async def up():                                   # navegador → app
        while True:
            m = await ws.receive()
            if m["type"] == "websocket.disconnect":
                return
            runner.touch(slug)
            await upstream.send(m["bytes"] if m.get("bytes") is not None else m.get("text") or "")
    tasks = [asyncio.create_task(down()), asyncio.create_task(up())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tasks:
            t.cancel()
        with contextlib.suppress(Exception):
            await upstream.close()
        with contextlib.suppress(Exception):
            await ws.close()


app = Starlette(routes=[Route("/{path:path}", handle, methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]),
                        WebSocketRoute("/{path:path}", ws_handle)])


class _Server:
    """uvicorn dentro del mismo proceso que la HMI (sin tomar las señales: las maneja el principal)."""

    def __init__(self):
        import uvicorn

        class Quiet(uvicorn.Server):
            @contextlib.contextmanager
            def capture_signals(self):
                yield

        self.sockets: list[socket.socket] | None = None
        if port_mode():
            # Sin dominio: HTTPS propio en cada puerto público (mismo certificado que la HMI).
            tls = {"ssl_certfile": str(settings.cert_file), "ssl_keyfile": str(settings.key_file)} if settings.tls else {}
            self.server = Quiet(uvicorn.Config(app, log_level="warning", proxy_headers=False, lifespan="off", **tls))
        else:
            # en el stack escucha en todo el contenedor: compose lo publica solo en 127.0.0.1 de la máquina (para nginx)
            self.server = Quiet(uvicorn.Config(app, host="0.0.0.0" if settings.stack else "127.0.0.1", port=settings.preview_port,
                                               log_level="warning", proxy_headers=False, lifespan="off"))
        self.task: asyncio.Task | None = None
        self.reaper: asyncio.Task | None = None

    def _bind(self) -> list[socket.socket]:
        out = []
        for port in public_ports():
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind((settings.host, port))
            except OSError as e:
                s.close()
                log.warning("vista previa: no pude abrir el puerto %d: %s", port, e)
                continue
            out.append(s)
        return out

    def start(self) -> None:
        if port_mode():
            self.sockets = self._bind()
            self.task = asyncio.create_task(self.server.serve(sockets=self.sockets))
            log.info("vista previa en los puertos %s", settings.preview_public)
        else:
            self.task = asyncio.create_task(self.server.serve())
            log.info("vista previa en 127.0.0.1:%d (https://p-<proyecto>.%s)", settings.preview_port, settings.preview_domain)
        self.reaper = asyncio.create_task(self._reap())

    async def _reap(self) -> None:
        while True:
            await asyncio.sleep(60)
            with contextlib.suppress(Exception):
                await runner.reap_idle()

    async def stop(self) -> None:
        if self.reaper:
            self.reaper.cancel()
        await runner.stop_all()
        self.server.should_exit = True
        if self.task:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self.task, 5)
        if _client:
            await _client.aclose()


server = _Server()
