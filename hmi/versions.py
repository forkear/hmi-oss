"""Versiones de las herramientas de las que depende la HMI, y la actualización de OpenCode con vuelta atrás.

Nada se actualiza solo. La app avisa si hay una versión nueva y:

  - OpenCode se actualiza con un botón. Es un solo ejecutable: el nuevo se baja del registro de npm (se comprueba la
    firma sha512 que publica el registro; no se corre ningún instalador) a `sandbox/opencode-bin/<versión>/` y se monta,
    solo de lectura, encima del que trae la imagen de trabajo. Antes de activarlo se prueba con una tarea chiquita sobre
    una COPIA de sus datos. Volver atrás es dejar de montarlo.
  - Hermes vive en la imagen de la app, y la app no puede construir imágenes (ver docker_guard.py): lo actualiza un
    servicio de la máquina (app_update.py), o `./hmictl actualizar hermes`.
  - Syndicoder viene en la imagen de trabajo y se arma acá, porque el autor no publica versiones ni el programa armado: su
    versión es la fecha de su último cambio. Lo cambia el mismo servicio (deploy/syndicoder.sh).

Una versión nueva de OpenCode puede cambiar el formato de su base, y la vieja ya no leerla: antes de activar se guarda
una copia, que al volver atrás se usa solo si el formato cambió.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import logging
import os
import platform
import re
import shutil
import sqlite3
import subprocess
import tarfile
import time
from datetime import datetime
from pathlib import Path

import httpx

from .i18n import T
from . import sandbox
from .config import ROOT, settings

log = logging.getLogger("hmi.versions")

NPM = "https://registry.npmjs.org"
HERMES_API = "https://api.github.com/repos/NousResearch/hermes-agent/releases/latest"
SYNDICODER_API = "https://api.github.com/repos/SampleBias/Syndicoder"
SYNDICODER_WEB = "https://github.com/SampleBias/Syndicoder"
NOTES = {"opencode": "https://github.com/anomalyco/opencode/releases", "hermes": "https://github.com/NousResearch/hermes-agent/releases"}
CHECK_EVERY = 12 * 3600
MAX_DOWNLOAD = 400 * 2**20
COMMIT = re.compile(r"[0-9a-f]{40}")
VERSION = re.compile(r"\d{1,4}\.\d{1,4}\.\d{1,4}")
TEST_PROMPT = "Creá un archivo llamado prueba.txt que contenga solo la palabra listo. No hagas nada más."

busy = ""                     # qué se está haciendo ahora ("" = nada)
_lock = asyncio.Lock()


class VersionError(Exception):
    pass


def key(v: str) -> tuple:
    m = VERSION.search(v or "")
    v = tuple(int(x) for x in m[0].split(".")) if m else (0, 0, 0)
    return (0, *v) if v[0] >= 2000 else v          # las de Hermes por fecha (2026.9.24) son anteriores a la 1.0.0


# ---------------------------------------------------------------- qué está anotado

def _path() -> Path:
    return settings.data_dir / "versions.json"


def _load() -> dict:
    try:
        return json.loads(_path().read_text())
    except (OSError, ValueError):
        return {}


def _save(**changes) -> dict:
    d = {**_load(), **changes}
    tmp = _path().with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1))
    tmp.replace(_path())
    return d


def _bins() -> Path:
    return settings.sandbox_state / "opencode-bin"


def bin_of(version: str) -> Path:
    return _bins() / version / "opencode"


def image_version() -> str:
    """La versión de OpenCode que trae la imagen de trabajo (se pregunta una vez por imagen)."""
    d = _load()
    r = subprocess.run([sandbox._docker(), "image", "inspect", "-f", "{{.Id}}", settings.sandbox_image],
                       capture_output=True, text=True, timeout=20)
    img = r.stdout.strip()
    if r.returncode or not img:
        return ""
    if d.get("image") == img and d.get("image_version"):
        return d["image_version"]
    r = subprocess.run([sandbox._docker(), "run", "--rm", "--network", "none", "--cap-drop", "ALL", "--label", sandbox.LABEL,
                        settings.sandbox_image, "opencode", "--version"], capture_output=True, text=True, timeout=60)
    m = VERSION.search(r.stdout)
    if r.returncode or not m:
        return ""
    _save(image=img, image_version=m[0])
    return m[0]


def active_bin() -> Path | None:
    """El OpenCode elegido desde la app, o None = el que trae la imagen. Lo consulta sandbox.py en cada corrida."""
    if not settings.stack:
        return None
    d = _load()
    v = d.get("opencode") or ""
    if not v or not bin_of(v).is_file():
        return None
    # si la HMI después trajo una imagen con una versión igual o más nueva, gana la de la imagen
    if d.get("image_version") != d.get("opencode_base") and key(d.get("image_version")) >= key(v):
        return None
    return bin_of(v)


def current_opencode() -> str:
    path = active_bin()
    return path.parent.name if path else image_version()


# ---------------------------------------------------------------- qué hay publicado

async def _latest(force: bool = False) -> dict:
    d = _load()
    if not force and time.time() - (d.get("checked") or 0) < CHECK_EVERY:
        return d
    out, errors = {}, []
    async with httpx.AsyncClient(timeout=15, follow_redirects=True) as c:
        try:
            r = await c.get(f"{NPM}/opencode-ai/latest")
            r.raise_for_status()
            v = str(r.json().get("version") or "")
            if VERSION.fullmatch(v):
                out["opencode_latest"] = v
        except (httpx.HTTPError, ValueError) as e:
            errors.append(f"OpenCode ({type(e).__name__})")
        try:
            r = await c.get(HERMES_API)
            r.raise_for_status()
            v = str(r.json().get("tag_name") or "")
            if re.fullmatch(r"v\d+\.\d+\.\d+", v):
                out["hermes_latest"] = v[1:]
        except (httpx.HTTPError, ValueError) as e:
            errors.append(f"Hermes ({type(e).__name__})")
        try:
            out["syndicoder_latest"], out["syndicoder_latest_at"] = await _commit(c, "HEAD")
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
            errors.append(f"Syndicoder ({type(e).__name__})")
    # si no se pudo mirar, se reintenta en una hora y no se pierde lo que se sabía
    return await asyncio.to_thread(lambda: _save(checked=time.time() - (CHECK_EVERY - 3600 if errors else 0),
                                                 check_error=", ".join(errors), **out))


async def _commit(c: httpx.AsyncClient, ref: str) -> tuple[str, float]:
    """(cuál, cuándo) de un cambio de Syndicoder."""
    r = await c.get(f"{SYNDICODER_API}/commits/{ref}")
    r.raise_for_status()
    d = r.json()
    if not COMMIT.fullmatch(str(d["sha"])):
        raise ValueError("commit")
    return d["sha"], datetime.fromisoformat(str(d["commit"]["committer"]["date"])).timestamp()


async def _syndicoder(d: dict) -> dict:
    """La que está puesta y la última, con sus fechas."""
    sandbox._labels.pop("hmi.syndicoder", None)              # recién cambiada, que se vea ya
    now = await asyncio.to_thread(sandbox.image_label, "hmi.syndicoder") if settings.stack else ""
    now, last = now if COMMIT.fullmatch(now) else "", d.get("syndicoder_latest") or ""
    at = d.get("syndicoder_latest_at") if now == last else (d.get("syndicoder_dates") or {}).get(now)
    if now and not at and time.time() - _asked_date.get(now, 0) > 3600:
        _asked_date[now] = time.time()
        try:
            async with httpx.AsyncClient(timeout=8, follow_redirects=True) as c:
                at = (await _commit(c, now))[1]
            await asyncio.to_thread(_save, syndicoder_dates={now: at})
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
            log.info("la fecha de Syndicoder: %s", type(e).__name__)
    return {"now": now, "now_at": at, "latest": last, "latest_at": d.get("syndicoder_latest_at"), "new": bool(now and last and now != last),
            "notes": f"{SYNDICODER_WEB}/compare/{now}...{last}" if now and last and now != last else f"{SYNDICODER_WEB}/commits"}


_asked_date: dict[str, float] = {}


def hermes_version() -> str:
    """La versión de Hermes de esta imagen."""
    exe = settings.hermes_bin or shutil.which("hermes")
    if not exe:
        return ""
    try:
        r = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
                           env={**os.environ, "HERMES_HOME": str(settings.hermes_home)})
    except (OSError, subprocess.SubprocessError):
        return ""
    m = re.search(r"v(\d+\.\d+\.\d+)", r.stdout)
    return m[1] if m else ""


def app_version() -> str:
    try:
        return (ROOT / "VERSION").read_text().strip()
    except OSError:
        return ""


_hermes_now = ""


async def report(force: bool = False) -> dict:
    """Lo que muestra Sistema → Versiones."""
    global _hermes_now
    d = await _latest(force)
    if not _hermes_now:
        _hermes_now = await asyncio.to_thread(hermes_version)
    try:
        oc = await asyncio.to_thread(current_opencode) if settings.stack else ""
    except (sandbox.SandboxError, OSError, subprocess.SubprocessError):
        oc = ""
    d = _load()
    prev = d.get("opencode_previous") or ""
    return {"busy": busy, "app": app_version(), "checked": d.get("checked"), "check_error": d.get("check_error") or "",
            "stack": settings.stack,
            "opencode": {"now": oc, "latest": d.get("opencode_latest") or "", "notes": NOTES["opencode"],
                         "new": bool(oc) and key(d.get("opencode_latest")) > key(oc),
                         "previous": prev if prev and prev != oc and settings.stack else "", "result": d.get("opencode_result")},
            "syndicoder": await _syndicoder(d),
            "hermes": {"now": _hermes_now, "latest": d.get("hermes_latest") or "", "notes": NOTES["hermes"],
                       "new": bool(_hermes_now) and key(d.get("hermes_latest")) > key(_hermes_now)}}


# ---------------------------------------------------------------- bajar

def package() -> str:
    """El paquete de npm con el ejecutable para esta máquina (la imagen de trabajo es Debian: glibc)."""
    arch = {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64", "arm64": "arm64"}.get(platform.machine().lower())
    if not arch:
        raise VersionError(T("no hay OpenCode para {0}", platform.machine()))
    if arch == "x64":
        try:
            if "avx2" not in Path("/proc/cpuinfo").read_text():
                return "opencode-linux-x64-baseline"        # procesadores viejos
        except OSError:
            pass
    return f"opencode-linux-{arch}"


def verify(data: bytes, integrity: str) -> None:
    algo, _, want = (integrity or "").partition("-")
    if algo != "sha512" or not want:
        raise VersionError(T("el registro no publicó la firma de esta versión"))
    if base64.b64encode(hashlib.sha512(data).digest()).decode() != want:
        raise VersionError(T("la descarga no coincide con la firma publicada: no la uso"))


def unpack(data: bytes, dest: Path) -> None:
    """Saca solo el ejecutable (nada más del paquete toca el disco)."""
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        m = next((m for m in tar if m.name == "package/bin/opencode" and m.isfile()), None)
        if m is None:
            raise VersionError(T("el paquete no trae el ejecutable de OpenCode"))
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(".tmp")
        with tar.extractfile(m) as src, open(tmp, "wb") as out:
            shutil.copyfileobj(src, out)
        tmp.chmod(0o755)
        tmp.replace(dest)


async def _download(version: str) -> Path:
    dest = bin_of(version)
    if dest.is_file():
        return dest
    if shutil.disk_usage(settings.data_dir).free < 2 * 2**30:
        raise VersionError(T("quedan menos de 2 GB libres en el disco"))
    try:
        async with httpx.AsyncClient(timeout=60, follow_redirects=True) as c:
            r = await c.get(f"{NPM}/{package()}/{version}")
            r.raise_for_status()
            dist = r.json().get("dist") or {}
            url = str(dist.get("tarball") or "")
            if not url.startswith(f"{NPM}/"):
                raise VersionError(T("dirección de descarga inesperada"))
            buf = bytearray()
            async with c.stream("GET", url) as s:
                s.raise_for_status()
                async for chunk in s.aiter_bytes():
                    buf += chunk
                    if len(buf) > MAX_DOWNLOAD:
                        raise VersionError(T("la descarga es demasiado grande"))
    except (httpx.HTTPError, ValueError) as e:
        raise VersionError(T("no pude bajarla ({0})", type(e).__name__)) from None
    data = bytes(buf)
    await asyncio.to_thread(verify, data, str(dist.get("integrity") or ""))
    await asyncio.to_thread(unpack, data, dest)
    return dest


# ---------------------------------------------------------------- la base de OpenCode

def _db() -> Path:
    return sandbox.opencode_data_dir() / "opencode.db"


def _drop(path: Path) -> None:
    for suffix in ("", "-wal", "-shm"):
        path.with_name(path.name + suffix).unlink(missing_ok=True)


def copy_db(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    _drop(dst)
    a, b = sqlite3.connect(f"file:{src}?mode=ro", uri=True, timeout=30), sqlite3.connect(dst)
    try:
        a.backup(b)
        b.execute("PRAGMA journal_mode=DELETE")          # un solo archivo, sin -wal ni -shm
    finally:
        a.close()
        b.close()


def schema(path: Path) -> list:
    """El formato de la base: tablas y columnas."""
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
    try:
        names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return [(n, sorted((r[1], r[2]) for r in con.execute(f'PRAGMA table_info("{n}")'))) for n in names]
    finally:
        con.close()


def _check_tokens(path: Path, session: str) -> None:
    """Lo que la HMI lee de la base (usage.py, live.py): si cambió, se perderían el consumo y el «en vivo»."""
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
    try:
        con.execute("SELECT id, session_id, time_updated, data FROM part WHERE session_id = ? LIMIT 1", (session,)).fetchall()
        rows = con.execute("SELECT m.time_created, m.time_updated, m.data, s.directory, s.time_updated FROM message m JOIN session s "
                           "ON s.id = m.session_id WHERE s.id = ?", (session,)).fetchall()
    except sqlite3.Error as e:
        raise VersionError(T("cambió el formato de su base y la HMI no la puede leer ({0})", e)) from None
    finally:
        con.close()
    for r in rows:
        d = json.loads(r[2])
        if d.get("role") == "assistant" and (d.get("tokens") or {}).get("output") and d.get("modelID"):
            return
    raise VersionError(T("la HMI ya no podría contar los tokens con esta versión"))


def running() -> int:
    """Cuántos OpenCode están trabajando ahora."""
    r = subprocess.run([sandbox._docker(), "ps", "-q", "--filter", f"label={sandbox.LABEL}", "--filter", "name=hmi-oc-",
                        "--filter", "name=hmi-w-", "--filter", "name=hmi-tool-"],
                       capture_output=True, text=True, timeout=20)
    return len(r.stdout.split())


# ---------------------------------------------------------------- probar, activar y volver

def try_out(path: Path, version: str) -> str:
    """Corre la versión nueva con una copia de los datos y una tarea de verdad, chiquita. VersionError si no sirve."""
    from .opencode_bridge import parse_events
    from .team import opencode_config
    model = opencode_config().get("model") or ""
    if not model:
        raise VersionError(T("falta elegir el modelo de OpenCode para poder probarla"))
    trial = _bins() / f"prueba-{version}"
    shutil.rmtree(trial, ignore_errors=True)
    try:
        (trial / "datos").mkdir(parents=True)
        if _db().is_file():
            copy_db(_db(), trial / "datos" / "opencode.db")
        r = sandbox.run_tool(["opencode", "--version"], timeout=60, opencode=(path, trial / "datos"))
        if version not in r.stdout:
            raise VersionError(T("no arranca: {0}", (r.stderr or r.stdout).strip()[-200:] or T("sin respuesta")))
        why = ""
        for _ in range(2):                     # un modelo chico se puede equivocar una vez
            r = sandbox.run_tool(["sh", "-c", "opencode run --format json --dir \"$1\" -m \"$2\" \"$3\"; c=$?; "
                                 "[ -f \"$1/prueba.txt\" ] && echo HMI-ARCHIVO; exit $c",
                                  "sh", "{dir}", model, TEST_PROMPT], timeout=600, opencode=(path, trial / "datos"))
            res = parse_events(r.stdout.splitlines())
            if r.timed_out:
                why = T("la tarea de prueba no terminó en 10 minutos")
            elif r.returncode or res["errors"]:
                why = T("la tarea de prueba falló: {0}", (res['errors'] or [(r.stderr or '').strip()[-200:] or T("sin motivo")])[0])
            elif not res["session"] or not res["finish"] or not res["tools"]:
                why = T("la HMI no entiende su salida (cambió el formato)")
            elif "HMI-ARCHIVO" not in r.stdout:
                why = T("terminó la tarea de prueba sin crear el archivo pedido")
            else:
                _check_tokens(trial / "datos" / "opencode.db", res["session"])
                return model
        raise VersionError(why)
    finally:
        shutil.rmtree(trial, ignore_errors=True)


def _backup() -> Path:
    return _bins() / "opencode-antes.db"


def activate(version: str) -> None:
    if running():
        raise VersionError(T("hay agentes programando en este momento: probá cuando terminen"))
    before = current_opencode()
    if _db().is_file():
        copy_db(_db(), _backup())
    _save(opencode=version, opencode_base=image_version(), opencode_previous=before)
    keep = {version, before}
    for d in _bins().iterdir():                # queda solo la anterior
        if d.is_dir() and d.name not in keep:
            shutil.rmtree(d, ignore_errors=True)


def go_back() -> tuple[str, bool]:
    """Vuelve a la versión anterior. Devuelve (versión, ¿hubo que recuperar la copia de los datos?)."""
    if running():
        raise VersionError(T("hay agentes programando en este momento: probá cuando terminen"))
    d = _load()
    prev = d.get("opencode_previous") or ""
    img = image_version()
    if not prev or (prev != img and not bin_of(prev).is_file()):
        raise VersionError(T("no hay una versión anterior guardada"))
    restored = False
    if _backup().is_file() and _db().is_file() and schema(_backup()) != schema(_db()):
        fresh = _db().with_suffix(".nueva")
        shutil.copy2(_backup(), fresh)
        _drop(_db())
        fresh.replace(_db())
        restored = True
    _drop(_backup())
    if (now := d.get("opencode") or "") and now != prev:
        shutil.rmtree(_bins() / now, ignore_errors=True)
    _save(opencode="" if prev == img else prev, opencode_base=img, opencode_previous="")
    return prev, restored


async def update_opencode(progress) -> str:
    """Baja, prueba y activa la última versión. `progress(texto)` avisa en qué anda."""
    global busy
    if _lock.locked():
        raise VersionError(T("ya se está actualizando"))
    if not settings.stack:
        raise VersionError(T("acá OpenCode es el de la máquina: actualizalo ahí"))
    async with _lock:
        try:
            async def say(text: str) -> None:
                global busy
                busy = text
                await progress(text)
            await say(T("Buscando la última versión…"))
            d = await _latest(force=True)
            new, now = d.get("opencode_latest") or "", await asyncio.to_thread(current_opencode)
            if not new or key(new) <= key(now):
                raise VersionError(T("ya tenés la última versión ({0})", now) if new else T("no pude consultar cuál es la última versión"))
            await say(T("Bajando OpenCode {0}…", new))
            path = await _download(new)
            await say(T("Probando OpenCode {0} con una tarea chiquita, sin tocar la que usás…", new))
            try:
                await asyncio.to_thread(try_out, path, new)
            except (VersionError, sandbox.SandboxError, sqlite3.Error, OSError) as e:
                await asyncio.to_thread(shutil.rmtree, path.parent, True)
                raise VersionError(T("OpenCode {0} no pasó la prueba, seguís con {1}. Motivo: {2}", new, now, e)) from None
            await say(T("Activando OpenCode {0}…", new))
            await asyncio.to_thread(activate, new)
            text = T("OpenCode quedó en {0}. Si algo anda mal, podés volver a {1}.", new, now)
            _save(opencode_result={"ok": True, "text": text, "at": time.time()})
            log.info("OpenCode: %s → %s", now, new)
            return text
        except VersionError as e:
            _save(opencode_result={"ok": False, "text": str(e), "at": time.time()})
            log.warning("OpenCode: %s", e)
            raise
        finally:
            busy = ""


async def revert_opencode() -> str:
    if _lock.locked():
        raise VersionError(T("se está actualizando: esperá a que termine"))
    async with _lock:
        prev, restored = await asyncio.to_thread(go_back)
        text = T("OpenCode volvió a {0}.", prev) + (T(" El formato de sus datos había cambiado: recuperé la copia de antes de actualizar, así "
                                                  "que se perdió el historial de OpenCode desde entonces (tus proyectos no se tocan).") if restored else "")
        _save(opencode_result={"ok": True, "text": text, "at": time.time()})
        log.info(text)
        return text


def main() -> None:
    r = asyncio.run(report(True))
    print(f"HMI       {r['app']}")
    for name, label in (("opencode", "OpenCode"), ("hermes", "Hermes")):
        t = r[name]
        print(f"{label:<9} {t['now'] or '?'}   " + (T("hay una nueva: {0}  ({1})", t['latest'], t['notes']) if t["new"] else
                                                    T("al día") if t["latest"] and t["now"] else T("no pude consultarla")))
    s, day = r["syndicoder"], lambda at: datetime.fromtimestamp(at).strftime("%Y-%m-%d") if at else "?"
    print(f"Syndicoder {day(s['now_at']) if s['now'] else '?'}   " + (T("hay una nueva: {0}  ({1})", day(s["latest_at"]), s["notes"]) if s["new"] else
                                                                    T("al día") if s["latest"] and s["now"] else T("no pude consultarla")))
    if s["new"]:
        print("\nSyndicoder: " + T("./hmictl actualizar syndicoder"))
    if r["hermes"]["new"]:
        print("\nHermes:   " + T("./hmictl actualizar hermes"))
    if r["opencode"]["new"]:
        print(T("OpenCode: en la app, Más → Actualizaciones"))


if __name__ == "__main__":
    main()
