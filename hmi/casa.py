"""«Usar todos los días»: publicar un proyecto en la casa de las aplicaciones (casa/), en esta máquina o en otra.

HMI es el taller: acá se arma la ficha (qué necesita la aplicación) y el paquete con el último guardado del proyecto. La casa lo
prueba con una copia de los datos y recién después lo cambia. Publicar es siempre una decisión de una persona: los agentes no pueden.

La conexión queda en data/casa.json (600). La clave trae la huella del certificado de la casa: antes de mandarle nada se mira que
sea ella, así en la red nadie puede hacerse pasar. HMI firma ese certificado con su autoridad, para que los teléfonos que ya confían
en HMI confíen también en las aplicaciones.
"""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import logging
import os
import re
import shlex
import socket
import ssl
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from casa import maquina
from casa.ficha import FichaError, revisar

from . import preview, projects, twofactor
from .config import settings
from .i18n import T

log = logging.getLogger("hmi.casa")

LOCAL = "host.docker.internal"
_KEY = re.compile(r"([A-Za-z0-9_-]{20,60})\.([0-9a-f]{32})")
# Del equipo, no de la aplicación: no se publica
AFUERA = ("AGENTS.md", "NOTAS.md", "NOTES.md", "CLAUDE.md", "revision-visual.md", "hmi-preview.json", "hmi-run.json", ".hmi")
_DB = re.compile(r"\.(db|sqlite3?)$", re.I)
_DIRS = ("media", "uploads", "instance", "data", "datos", "storage")


class CasaError(Exception):
    pass


def _errors() -> dict[str, str]:
    return {
        "clave": T("La casa no acepta esa clave. Mirala de nuevo con ./hmictl casa clave."), "encargado": T("La casa está arrancando: probá en un minuto."),
        "ocupada": T("Ya hay algo en marcha con esa aplicación."), "disco": T("En la máquina de las aplicaciones queda poco lugar en el disco."),
        "sin_puertos": T("No hay lugar para más aplicaciones: quitá alguna que no uses."), "lleno": T("No hay lugar para más aplicaciones: quitá alguna que no uses."),
        "grande": T("El proyecto es demasiado grande para publicarlo (más de 1 GB)."), "sin_index": T("No encontré la página principal (index.html)."),
        "preparar": T("No se pudieron instalar sus dependencias."), "preparar_tardo": T("Preparar la aplicación tardó demasiado."), "se_cerro": T("La aplicación se cerró al arrancar."),
        "da_error": T("La aplicación arranca, pero su página principal da error."), "no_abre": T("La aplicación no llegó a abrir."),
        "guarda": T("No se puede guardar ese archivo de la aplicación."), "base": T("Falló la base de datos."), "datos": T("No se pudieron copiar los datos."),
        "respaldo": T("No se pudo hacer la copia de los datos."), "paquete": T("El paquete del proyecto no se pudo abrir."),
        "sin_servicio": T("En esa máquina falta el servicio que la cuida: corré ahí sudo deploy/instalar-servidor.sh"), "ocupado": T("La máquina ya está con otro pedido."),
        "no_existe": T("Esa aplicación no está publicada."), "version": T("Esa versión ya no está guardada."), "ficha": T("La casa no entiende este proyecto: puede que haya que actualizarla.")}


def message(code: str) -> str:
    return _errors().get(code) or T("Algo falló en la casa ({0}).", code or "?")


# ---------------------------------------------------------------- la conexión

def _path() -> Path:
    return settings.data_dir / "casa.json"


def load() -> dict:
    try:
        d = json.loads(_path().read_text())
        return d if d.get("url") and d.get("key") and d.get("cert") else {}
    except (OSError, ValueError, AttributeError):
        return {}


def _save(d: dict) -> None:
    from .auth import _write_private
    _write_private(_path(), d)


def forget() -> None:
    _path().unlink(missing_ok=True)
    _known_path().unlink(missing_ok=True)


def _known_path() -> Path:
    return settings.data_dir / "casa-en-uso.json"


def _known(slugs: set[str] | None = None) -> set[str]:
    """Las que estaban en uso la última vez que la casa contestó: para no borrar un proyecto en uso si ahora no contesta."""
    try:
        old = {str(x) for x in json.loads(_known_path().read_text())}
    except (OSError, ValueError, TypeError):
        old = set()
    if slugs is not None and slugs != old:
        _known_path().write_text(json.dumps(sorted(slugs)))
    return old if slugs is None else slugs


def _address(text: str) -> tuple[str, int]:
    text = text.strip()
    u = urlsplit(text if "://" in text else f"https://{text}")
    try:
        port = u.port or 8490
    except ValueError:
        port = 0
    if u.scheme != "https" or not u.hostname or not port or u.username or not re.fullmatch(r"[A-Za-z0-9.:-]{1,200}", u.hostname):
        raise CasaError(T("Esa dirección no parece la de una casa. Es como https://192.168.1.50:8490"))
    return u.hostname, port


def _peer_cert(host: str, port: int, fp: str) -> str:
    """El certificado de quien atiende, si es el de la clave. Va antes de mandar cualquier cosa."""
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    try:
        with socket.create_connection((host, port), 6) as s, ctx.wrap_socket(s, server_hostname=host) as t:
            der = t.getpeercert(True)
    except (OSError, ssl.SSLError):
        raise CasaError(T("Ahí no contesta nadie. Fijate que la máquina esté prendida y la dirección bien escrita.")) from None
    pub = x509.load_der_x509_certificate(der).public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    if hashlib.sha256(pub).hexdigest()[:32] != fp:
        raise CasaError(T("La clave no es la de esa casa: copiala de nuevo."))
    return ssl.DER_cert_to_PEM_cert(der)


def _client(d: dict, timeout: float = 20) -> httpx.Client:
    """Solo habla con quien tenga exactamente ese certificado."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    ctx.verify_flags &= ~getattr(ssl, "VERIFY_X509_STRICT", 0)
    ctx.load_verify_locations(cadata=d["cert"])
    return httpx.Client(base_url=d["url"], verify=ctx, timeout=httpx.Timeout(timeout, connect=6), trust_env=False,
                        headers={"Authorization": f"Bearer {d['key']}"})


def _ask(method: str, path: str, d: dict | None = None, timeout: float = 20, **kw) -> dict:
    d = d or load()
    if not d:
        raise CasaError(T("Todavía no hay una casa conectada."))
    try:
        with _client(d, timeout) as c:
            out = c.request(method, path, **kw).json()
    except (httpx.HTTPError, ValueError, OSError):
        raise CasaError(T("La casa de las aplicaciones no responde. Lo publicado puede seguir andando igual.")) from None
    if not isinstance(out, dict) or not out.get("ok"):
        out = out if isinstance(out, dict) else {}
        raise CasaError(message(str(out.get("error") or "")))
    return out


def _signable(names: list[str], ca: Path) -> list[str]:
    """Los nombres que admite nuestra autoridad: con uno solo de afuera, el teléfono rechazaría el certificado entero."""
    from cryptography import x509
    try:
        allowed = x509.load_pem_x509_certificate(ca.read_bytes()).extensions.get_extension_for_class(x509.NameConstraints).value.permitted_subtrees or []
    except x509.ExtensionNotFound:
        allowed = None                              # sin límites
    nets = [x.value for x in allowed or [] if isinstance(x, x509.IPAddress)]
    doms = [x.value.lstrip(".") for x in allowed or [] if isinstance(x, x509.DNSName)]
    out = []
    for n in [*names, "127.0.0.1", "localhost"]:
        try:
            ip = ipaddress.ip_address(n)
            ok, n = allowed is None or any(ip in x for x in nets), f"IP:{ip}"
        except ValueError:
            ok = bool(re.fullmatch(r"(\*\.)?[a-z0-9-]+(\.[a-z0-9-]+)*", n, re.I)) and (allowed is None or any(n == d or n.endswith(f".{d}") for d in doms))
            n = f"DNS:{n}"
        if ok and n not in out:
            out.append(n)
    return out


def _sign(csr: str, names: list[str]) -> str:
    """El certificado de la casa, firmado por la autoridad de esta HMI. "" si no hay (detrás de nginx con uno propio)."""
    ca, key = settings.cert_file.parent / "ca.crt", settings.cert_file.parent / "ca.key"
    if not (ca.is_file() and key.is_file()):
        return ""
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        (t / "csr").write_text(csr)
        (t / "ext").write_text(f"subjectAltName={','.join(_signable(names, ca))}\nbasicConstraints=CA:FALSE\nkeyUsage=critical,digitalSignature\n"
                               "extendedKeyUsage=serverAuth\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid,issuer\n")
        r = subprocess.run(["openssl", "x509", "-req", "-in", str(t / "csr"), "-CA", str(ca), "-CAkey", str(key), "-set_serial", str(int.from_bytes(os.urandom(15), "big")),
                            "-days", "800", "-out", str(t / "crt"), "-extfile", str(t / "ext")], capture_output=True, text=True, timeout=30)
        if r.returncode:
            log.warning("casa: no pude firmar el certificado: %s", r.stderr[-300:])
            return ""
        return (t / "crt").read_text()


def connect(address: str, key: str) -> dict:
    host, port = _address(address)
    m = _KEY.fullmatch(key.strip())
    if not m:
        raise CasaError(T("Esa clave está incompleta: copiala entera."))
    old = load()
    d = {"url": f"https://{host}:{port}", "key": m[1], "fp": m[2], "cert": _peer_cert(host, port, m[2])}
    hi = _ask("GET", "/api/hola", d)
    if signed := _sign(str(hi.get("csr") or ""), [str(x) for x in hi.get("nombres") or []]):
        _ask("POST", "/api/certificado", d, json={"certificado": signed})
        d["cert"] = _peer_cert(host, port, m[2])
    d.update(at=time.time(), signed=time.time() if signed else 0)
    _save(d)
    if old and old.get("url") != d["url"]:
        log.info("casa: ahora es %s", d["url"])
    return d


def rekey(key: str) -> dict:
    """Se cambió la clave de la casa que ya usamos (misma huella): se sigue en la misma dirección. Con otra casa no se toca nada."""
    d, m = load(), _KEY.fullmatch(key.strip())
    if not d or not m or d.get("fp") != m[2]:
        raise CasaError(T("Todavía no hay una casa conectada."))
    return connect(d["url"], key)


def renew() -> None:
    """El certificado que firmamos dura 800 días: se renueva solo con tiempo de sobra."""
    d = load()
    if d.get("signed") and d["signed"] < time.time() - 600 * 86400:
        connect(d["url"], f"{d['key']}.{d['fp']}")


# ---------------------------------------------------------------- la ficha de un proyecto

def _keeps(base: Path) -> list[str]:
    """Lo que la persona carga al usarla: las bases SQLite y las carpetas de archivos que el proyecto deja fuera de git."""
    r = subprocess.run(projects._gitcmd(base, "ls-files", "-z", "-o", "-i", "--exclude-standard"), capture_output=True, text=True, errors="replace", timeout=30)
    out = ["db.sqlite3", "media/"]
    for f in r.stdout.split("\0"):
        parts = f.split("/")
        if any(p.startswith(".") or p in ("node_modules", "venv", "__pycache__", "target", "dist", "build") for p in parts[:-1]):
            continue
        d = next((i for i, p in enumerate(parts[:-1]) if p in _DIRS), None)
        if d is not None and d < 3:
            out.append("/".join(parts[:d + 1]) + "/")
        elif _DB.search(f) and len(parts) <= 3:
            out.append(f)
    out = list(dict.fromkeys(out))
    dirs = [x for x in out if x.endswith("/")]
    return [x for x in out if not any(x != d and x.startswith(d) for d in dirs)][:40]


def head(slug: str) -> dict:
    last = projects.history(slug, 1)
    return last[0] if last else {}


def sheet(slug: str) -> dict:
    """La ficha, o CasaError si ese proyecto no es algo que se pueda dejar andando."""
    base, cfg = projects.path_of(slug), preview.config(slug)
    kind = preview.describe(slug).get("kind")
    last = head(slug)
    d = {"v": 1, "slug": slug, "nombre": projects.name_of(slug)[:80], "version": last.get("hash", ""),
         "cambio": re.sub(r"^t_[0-9a-f]+:\s*|\s*\([\w-]+, [^)]*\)$", "", last.get("subject", ""))[:200]}
    if kind == "static":
        d.update(tipo="sitio", carpeta=str(cfg.get("static") or "").strip("/"))
    elif kind == "server":
        cmd = cfg["command"]
        if not isinstance(cmd, str):
            cmd = " ".join(x if "$PORT" in x or "{port}" in x else shlex.quote(x) for x in map(str, cmd))
        if "manage.py runserver" in cmd and "--noreload" not in cmd:
            cmd += " --noreload"                    # nadie va a tocar el código: no hace falta que lo esté mirando
        from . import sandbox
        d.update(tipo="web", comando=cmd.replace("{port}", "$PORT"), preparar=str(cfg.get("setup") or ""), entorno=cfg.get("env") or {},
                 espera=cfg.get("ready_timeout") or 60, guarda=_keeps(base), base="DATABASE_URL" in sandbox.env_file_vars(base))
    else:
        raise CasaError(T("Por ahora se pueden dejar andando las páginas y las aplicaciones web."))
    try:
        return revisar(d)
    except FichaError as e:
        raise CasaError(T("Este proyecto tiene algo que la casa no acepta: {0}", e)) from None


_publishing = threading.Lock()


def publish(slug: str) -> None:
    """Manda el último guardado. Lo que sigue (probar, respaldar, cambiar) lo hace la casa y se ve en `listing`."""
    if not load():
        raise CasaError(T("Todavía no hay una casa conectada."))
    if not projects.exists(slug):
        raise CasaError(T("ese proyecto no existe"))
    d = sheet(slug)
    base = projects.path_of(slug)
    with _publishing, tempfile.NamedTemporaryFile(suffix=".tar") as f:
        r = subprocess.run(projects._gitcmd(base, "archive", "--format=tar", "HEAD", "--", ".", *(f":(exclude,top){x}" for x in AFUERA)),
                           stdout=f, stderr=subprocess.PIPE, timeout=300)
        if r.returncode:
            raise CasaError(message("paquete"))
        f.flush()
        size = os.stat(f.name).st_size
        with open(f.name, "rb") as body:
            _ask("POST", f"/api/apps/{slug}/version", timeout=300, content=body,
                 headers={"X-Ficha": base64.b64encode(json.dumps(d).encode()).decode(), "Content-Length": str(size)})
    log.info("casa: %s publicado (%s, %d KB)", slug, d["version"], size // 1024)


# ---------------------------------------------------------------- las máquinas

def machines() -> list[dict]:
    """La de HMI y, si la casa está en otra, la de la casa."""
    d = load()
    local = bool(d) and urlsplit(d["url"]).hostname == LOCAL
    out = [{"id": "hmi", "casa": local, **maquina.estado(settings.hermes_home.parent)}] if settings.stack else []
    if d and not local:
        m = {"id": "casa", "casa": True, "address": urlsplit(d["url"]).hostname}
        try:
            out.append({**_ask("GET", "/api/maquina", d, timeout=8)["maquina"], **m})
        except (CasaError, KeyError) as e:
            out.append({**m, "error": str(e) if isinstance(e, CasaError) else message("")})
    return out


def machine_do(which: str, order: str) -> None:
    if which == "casa":
        _ask("POST", "/api/maquina", json={"orden": order})
    elif why := maquina.pedir(settings.hermes_home.parent, order):
        raise CasaError(message(why))
    log.info("máquina %s: %s", which, order)


# ---------------------------------------------------------------- lo que se ve

def _job(j: dict | None) -> dict | None:
    if not j:
        return None
    if "error" in j:
        return {"error": message(j["error"]), "detail": str(j.get("detalle") or "")[-4000:], "at": j.get("cuando")}
    return {"step": j.get("paso"), "since": j.get("desde")}


def listing() -> dict:
    d = load()
    if not d:
        return {"connected": False, "apps": []}
    out = {"connected": True, "address": d["url"], "local": urlsplit(d["url"]).hostname == LOCAL}
    try:
        apps = _ask("GET", "/api/apps", d, timeout=8)["apps"]
    except CasaError as e:
        return {**out, "error": str(e), "apps": []}
    _known({a["slug"] for a in apps if a["versiones"]})
    out["apps"] = [{"slug": a["slug"], "name": a["nombre"], "state": a["estado"], "access": a.get("acceso"), "kind": a.get("tipo"), "current": a.get("actual"),
                    "versions": [{"n": v["n"], "hash": v["version"], "subject": v["cambio"], "at": v["cuando"]} for v in a["versiones"]],
                    "backups": [{"id": b["id"], "why": b["motivo"], "at": b["cuando"], "bytes": b["bytes"], "version": b["version"]} for b in a["respaldos"]],
                    "devices": [{"name": x["equipo"], "since": x["desde"], "seen": x["visto"]} for x in a.get("equipos") or []],
                    "project": projects.exists(a["slug"]), "job": _job(a.get("trabajo"))} for a in apps]
    return out


def _url(r: dict, seen_from: str) -> str:
    """La dirección para el navegador. Si la casa está en esta máquina, es la misma con la que se entró a HMI."""
    if r.get("url"):
        return r["url"]
    host = urlsplit(load()["url"]).hostname
    if host == LOCAL:
        host = urlsplit(f"//{seen_from}").hostname or "localhost"
    return f"https://{f'[{host}]' if ':' in host else host}:{r['puerto']}"


def open_url(slug: str, seen_from: str) -> str:
    r = _ask("POST", f"/api/apps/{slug}/pase")
    return f"{_url(r, seen_from)}/?casa_pase={r['pase']}"


def share(slug: str, seen_from: str) -> dict:
    r = _ask("POST", f"/api/apps/{slug}/compartir")
    base = _url(r, seen_from)
    link = f"{base}/?casa_pase={r['pase']}"
    return {"url": base, "link": link, "code": f"{r['codigo'][:4]} {r['codigo'][4:]}", "until": r["vence"], "qr": twofactor.qr(link)}


def purge(slug: str, aware: bool, keep: bool) -> str:
    """Antes de eliminar un proyecto: apaga y borra lo suyo en la casa, y espera a que esté hecho. Devuelve qué pasó, para contarlo.

    `aware`: la persona vio el aviso de que está en uso. `keep`: dejar una última copia de los datos."""
    if not load():
        return ""
    try:
        app = next((a for a in _ask("GET", "/api/apps", timeout=8)["apps"] if a["slug"] == slug), None)
    except CasaError:
        if slug in _known():
            raise CasaError(T("Está en uso, y la casa de las aplicaciones no responde: no se borró nada. Probá cuando esté prendida.")) from None
        return ""
    used = bool(app and app["versiones"])
    if used and not aware:
        raise CasaError(T("Está en uso: no se borró nada. Volvé a tocar Eliminar para ver el aviso completo."))
    try:
        _ask("POST", f"/api/apps/{slug}/quitar", json={"copias": "ultima" if keep else "ninguna"}, timeout=60)
    except CasaError:
        if used:
            raise
        return ""                               # no estaba en uso: lo único que podía haber son copias viejas
    end = time.monotonic() + 600
    while time.monotonic() < end:
        app = next((a for a in _ask("GET", "/api/apps", timeout=20)["apps"] if a["slug"] == slug), None)
        if not app or not app.get("trabajo") and not app["versiones"]:
            _known(_known() - {slug})
            return "used" if used else ""
        if why := (app.get("trabajo") or {}).get("error"):
            raise CasaError(T("No se pudo quitar la aplicación, así que no se borró nada: {0}", message(why)))
        time.sleep(0.5)
    raise CasaError(T("Quitar la aplicación tarda demasiado: el proyecto no se borró. Probá de nuevo en unos minutos."))


ACTIONS = {"off": "apagar", "on": "prender", "remove": "quitar", "backup": "respaldar", "close": "cerrar", "seen": "visto"}


def act(slug: str, action: str, msg: dict) -> dict:
    if action == "publish":
        publish(slug)
    elif action == "back":
        _ask("POST", f"/api/apps/{slug}/volver", json={"n": int(msg.get("n") or 0), "datos": str(msg.get("backup") or "")[:80]})
    elif action == "access":
        _ask("POST", f"/api/apps/{slug}/acceso", json={"acceso": "red" if msg.get("open") else "pase"})
    elif action == "log":
        return {"log": _ask("POST", f"/api/apps/{slug}/registro")["registro"]}
    elif action in ACTIONS:
        _ask("POST", f"/api/apps/{slug}/{ACTIONS[action]}", timeout=60)
    else:
        raise CasaError(T("acción desconocida"))
    return {}


if __name__ == "__main__":          # ./hmictl casa instalar (dirección y clave) o cambiar-clave (la nueva), con HMI en la misma máquina
    import sys
    try:
        rekey(sys.argv[1]) if len(sys.argv) == 2 else connect(sys.argv[1], sys.argv[2])
        print("ok")
    except (CasaError, IndexError) as e:
        sys.exit(str(e))
