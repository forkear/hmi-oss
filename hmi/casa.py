"""«Usar todos los días»: publicar un proyecto en la casa de las aplicaciones (casa/), en esta máquina o en otra.

HMI es el taller: acá se arma la ficha (qué necesita la aplicación) y el paquete con el último guardado del proyecto. La casa lo
prueba con una copia de los datos y recién después lo cambia. Publicar es siempre una decisión de una persona: los agentes no pueden.

Puede haber más de una casa. Cada aplicación vive en una sola, y HMI recuerda en cuál (data/casa-en-uso.json).

Las conexiones quedan en data/casa.json (600). La clave trae la huella del certificado de la casa: antes de mandarle nada se mira que
sea ella, así en la red nadie puede hacerse pasar. Lo común es no copiarla: el QR o el código que muestra Infra la consiguen una sola
vez (casa/vinculo.py). HMI firma ese certificado con su autoridad, para que los teléfonos que ya confían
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
import secrets
import shlex
import socket
import ssl
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from casa import maquina, vinculo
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
        "clave": T("Infra no acepta esa clave. Mirala de nuevo con ./hmictl infra clave."), "encargado": T("Infra está arrancando: probá en un minuto."),
        "codigo": T("Ese código no es, o ya se usó o venció. Mirá el que muestra ahora la pantalla de Infra."), "intentos": T("Demasiados intentos: esperá diez minutos."),
        "ocupada": T("Ya hay algo en marcha con esa aplicación."), "disco": T("En la máquina de las aplicaciones queda poco lugar en el disco."),
        "sin_puertos": T("No hay lugar para más aplicaciones: quitá alguna que no uses."), "lleno": T("No hay lugar para más aplicaciones: quitá alguna que no uses."),
        "grande": T("El proyecto es demasiado grande para publicarlo (más de 1 GB)."), "sin_index": T("No encontré la página principal (index.html)."),
        "preparar": T("No se pudieron instalar sus dependencias."), "preparar_tardo": T("Preparar la aplicación tardó demasiado."), "se_cerro": T("La aplicación se cerró al arrancar."),
        "da_error": T("La aplicación arranca, pero su página principal da error."), "no_abre": T("La aplicación no llegó a abrir."),
        "guarda": T("No se puede guardar ese archivo de la aplicación."), "base": T("Falló la base de datos."), "datos": T("No se pudieron copiar los datos."),
        "respaldo": T("No se pudo hacer la copia de los datos."), "paquete": T("El paquete del proyecto no se pudo abrir."),
        "sin_servicio": T("En esa máquina falta el servicio que la cuida: corré ahí sudo deploy/instalar-servidor.sh"), "ocupado": T("La máquina ya está con otro pedido."),
        "no_existe": T("Esa aplicación no está publicada."), "pedido": T("Infra no entiende este pedido: puede que haya que actualizarla."),
        "mirar_tabla": T("Esa tabla ya no está."), "mirar_consulta": T("No se pudo leer: tardó demasiado o la base no contesta."), "version": T("Esa versión ya no está guardada."), "ficha": T("Infra no entiende este proyecto: puede que haya que actualizarla.")}


def message(code: str) -> str:
    return _errors().get(code) or T("Algo falló en Infra ({0}).", code or "?")


# ---------------------------------------------------------------- la conexión

def _path() -> Path:
    return settings.data_dir / "casa.json"


_lock = threading.RLock()


def houses() -> list[dict]:
    """Las casas conectadas. Antes había una sola, y el archivo era directamente ella."""
    try:
        d = json.loads(_path().read_text())
        return [{"id": "casa", **x} for x in d.get("casas", [d]) if x.get("url") and x.get("key") and x.get("cert")]
    except (OSError, ValueError, AttributeError, TypeError):
        return []


def house(which: str) -> dict:
    d = next((x for x in houses() if x["id"] == which), None)
    if not d:
        raise CasaError(T("Esa Infra ya no está conectada."))
    return d


def _save(all_: list[dict]) -> None:
    from .auth import _write_private
    if all_:
        _write_private(_path(), {"casas": all_})
    else:
        _path().unlink(missing_ok=True)


def forget(which: str) -> None:
    with _lock:
        _save([x for x in houses() if x["id"] != which])
        _note(which, {})


def rename(which: str, name: str) -> None:
    with _lock:
        house(which)
        _save([{**x, "name": " ".join(name.split())[:40]} if x["id"] == which else x for x in houses()])


def unasked() -> bool:
    """Todavía no hay dónde dejar las aplicaciones y nadie dijo «Ahora no»: se ofrece en el inicio."""
    return not houses() and not (settings.data_dir / "infra-despues").exists()


def later() -> None:
    (settings.data_dir / "infra-despues").touch()


def label(d: dict) -> str:
    return d.get("name") or (T("la máquina de HMI") if _local(d) else str(urlsplit(d["url"]).hostname))


def _local(d: dict) -> bool:
    return urlsplit(d["url"]).hostname == LOCAL


def _known_path() -> Path:
    return settings.data_dir / "casa-en-uso.json"


def _known() -> dict[str, tuple[str, bool]]:
    """{proyecto: (en qué casa, si está en uso)}, según la última vez que cada casa contestó. Sirve para saber a cuál pedirle, y
    para no borrar un proyecto en uso si ahora no contesta."""
    try:
        d = json.loads(_known_path().read_text())
        if isinstance(d, list):                     # de cuando había una sola
            first = houses()
            return {str(x): (first[0]["id"], True) for x in d} if first else {}
        return {str(k): (str(v[0]), bool(v[1])) for k, v in d.items()}
    except (OSError, ValueError, TypeError, IndexError, AttributeError):
        return {}


def _note(which: str, apps: dict[str, bool]) -> None:
    """Lo que hay ahora en esa casa: {proyecto: en uso}. Si está en dos, vale la que ya se sabía."""
    with _lock:
        old = _known()
        new = {k: v for k, v in old.items() if v[0] != which}
        for slug, used in apps.items():
            if slug not in new or used and not new[slug][1]:
                new[slug] = (which, used)
        if new != old or not _known_path().exists():
            _known_path().write_text(json.dumps(new))


def _of(slug: str, which: str = "") -> dict:
    """La casa donde vive. Si no se sabe y hay una sola, es esa."""
    if which:
        return house(which)
    all_ = houses()
    if not all_:
        raise CasaError(T("Todavía no hay una Infra conectada."))
    at = _known().get(slug)
    d = next((x for x in all_ if at and x["id"] == at[0]), None) or (all_[0] if len(all_) == 1 else None)
    if not d:
        raise CasaError(message("no_existe"))
    return d


def _address(text: str) -> tuple[str, int]:
    text = text.strip()
    u = urlsplit(text if "://" in text else f"https://{text}")
    try:
        port = u.port or 8490
    except ValueError:
        port = 0
    if u.scheme != "https" or not u.hostname or not port or u.username or not re.fullmatch(r"[A-Za-z0-9.:-]{1,200}", u.hostname):
        raise CasaError(T("Esa dirección no parece la de una Infra. Es como https://192.168.1.50:8490"))
    return u.hostname, port


def _peer(host: str, port: int) -> tuple[str, str]:
    """El certificado de quien atiende y su huella."""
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
    return ssl.DER_cert_to_PEM_cert(der), hashlib.sha256(pub).hexdigest()[:32]


def _peer_cert(host: str, port: int, fp: str) -> str:
    """El certificado de quien atiende, si es el de la clave. Va antes de mandar cualquier cosa."""
    cert, seen = _peer(host, port)
    if seen != fp:
        raise CasaError(T("La clave no es la de esa Infra: copiala de nuevo."))
    return cert


def _pair(host: str, port: int, code: str, fp: str = "") -> str:
    """La clave, a cambio del código que muestra Infra. El código no se manda: solo una prueba de que lo sabemos (casa/vinculo.py)."""
    cert, seen = _peer(host, port)
    if fp and seen != fp:
        raise CasaError(T("Quien contesta en esa dirección no es la Infra del QR. Escaneá el que muestra ahora su pantalla."))
    nonce = secrets.token_hex(16)
    try:
        with _client({"url": f"https://{host}:{port}", "key": "-", "cert": cert}) as c:
            out = c.post("/api/vincular", json={"nonce": nonce, "prueba": vinculo.prueba(code, seen, "hmi", nonce)}).json()
    except (httpx.HTTPError, ValueError, OSError):
        raise CasaError(T("Ahí no contesta nadie. Fijate que la máquina esté prendida y la dirección bien escrita.")) from None
    out = out if isinstance(out, dict) else {}
    if out.get("error") == "clave":                 # de antes de los códigos
        raise CasaError(T("Esa Infra es de una versión anterior: usá la clave larga (./hmictl infra clave) o actualizala."))
    if not out.get("ok"):
        raise CasaError(message(str(out.get("error") or "")))
    key, m = str(out.get("clave") or ""), _KEY.fullmatch(str(out.get("clave") or ""))
    if not m or m[2] != seen or not secrets.compare_digest(str(out.get("prueba") or "").encode(), vinculo.prueba(code, seen, "infra", nonce, key).encode()):
        raise CasaError(T("Quien contestó no es tu Infra. Fijate que la dirección esté bien escrita."))
    return key


def _only(d: dict) -> ssl.SSLContext:
    """Solo habla con quien tenga exactamente ese certificado."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    ctx.verify_flags &= ~getattr(ssl, "VERIFY_X509_STRICT", 0)
    ctx.load_verify_locations(cadata=d["cert"])
    return ctx


def async_client(d: dict) -> httpx.AsyncClient:
    """Para quedarse esperando los pedidos de sus aplicaciones (app_ai.py)."""
    return httpx.AsyncClient(base_url=d["url"], verify=_only(d), timeout=httpx.Timeout(300, connect=6), trust_env=False,
                             headers={"Authorization": f"Bearer {d['key']}"})


def _client(d: dict, timeout: float = 20) -> httpx.Client:
    return httpx.Client(base_url=d["url"], verify=_only(d), timeout=httpx.Timeout(timeout, connect=6), trust_env=False,
                        headers={"Authorization": f"Bearer {d['key']}"})


def _ask(method: str, path: str, d: dict, timeout: float = 20, **kw) -> dict:
    try:
        with _client(d, timeout) as c:
            out = c.request(method, path, **kw).json()
    except (httpx.HTTPError, ValueError, OSError):
        raise CasaError(T("Infra no responde. Lo publicado puede seguir andando igual.")) from None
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


def connect(address: str, key: str, name: str = "") -> dict:
    """Suma una casa; si ya estaba (es la misma huella), queda con la dirección y la clave nuevas. `key`: la clave o el código corto.
    `address` puede ser el QR entero."""
    qr = vinculo.leer_qr(address)
    host, port = _address(qr[0] if qr else address)
    if code := qr[1] if qr else vinculo.limpio(key):
        key = _pair(host, port, code, qr[2] if qr else "")
    m = _KEY.fullmatch(key.strip())
    if not m:
        raise CasaError(T("Ese código no está bien escrito: son 8 letras y números, como K7M4-9TXQ."))
    d = {"url": f"https://{host}:{port}", "key": m[1], "fp": m[2], "cert": _peer_cert(host, port, m[2])}
    hi = _ask("GET", "/api/hola", d)
    if signed := _sign(str(hi.get("csr") or ""), [str(x) for x in hi.get("nombres") or []]):
        _ask("POST", "/api/certificado", d, json={"certificado": signed})
        d["cert"] = _peer_cert(host, port, m[2])
    d.update(at=time.time(), signed=time.time() if signed else 0)
    with _lock:
        all_ = houses()
        old = next((x for x in all_ if x.get("fp") == m[2]), None)
        ids = {x["id"] for x in all_}
        d["id"] = old["id"] if old else "casa" if not ids else next(i for i in iter(lambda: f"casa-{secrets.token_hex(2)}", None) if i not in ids)
        d["name"] = " ".join(name.split())[:40] or (old or {}).get("name", "")
        _save([d if x is old else x for x in all_] if old else [*all_, d])
    log.info("casa: %s es %s", d["id"], d["url"])
    return d


def rekey(key: str) -> dict:
    """Se cambió la clave de una casa que ya usamos (misma huella): se sigue en la misma dirección. Con otra no se toca nada."""
    m = _KEY.fullmatch(key.strip())
    d = next((x for x in houses() if m and x.get("fp") == m[2]), None)
    if not d:
        raise CasaError(T("Todavía no hay una Infra conectada."))
    return connect(d["url"], key)


def renew() -> None:
    """El certificado que firmamos dura 800 días: se renueva solo con tiempo de sobra."""
    for d in houses():
        if d.get("signed") and d["signed"] < time.time() - 600 * 86400:
            try:
                connect(d["url"], f"{d['key']}.{d['fp']}")
            except CasaError as e:                  # puede estar apagada: se prueba en el próximo arranque
                log.warning("casa: no pude renovar el certificado de %s: %s", d["id"], e)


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
        raise CasaError(T("Este proyecto tiene algo que Infra no acepta: {0}", e)) from None


_publishing = threading.Lock()


def publish(slug: str, which: str = "") -> None:
    """Manda el último guardado. Lo que sigue (probar, respaldar, cambiar) lo hace la casa y se ve en `listing`."""
    if not houses():
        raise CasaError(T("Todavía no hay una Infra conectada."))
    at = _known().get(slug)
    if which and at and at[1] and at[0] != which and any(x["id"] == at[0] for x in houses()):
        raise CasaError(T("Ya está en uso en {0}. Para mudarla, primero dejá de usarla ahí.", label(house(at[0]))))
    if not which and not at and len(houses()) > 1:
        raise CasaError(T("Elegí en qué servidor va a quedar."))
    to = _of(slug, which)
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
            _ask("POST", f"/api/apps/{slug}/version", to, timeout=300, content=body,
                 headers={"X-Ficha": base64.b64encode(json.dumps(d).encode()).decode(), "Content-Length": str(size)})
    with _lock:
        if (now := _known()).get(slug, ("",))[0] != to["id"]:
            _known_path().write_text(json.dumps({**now, slug: (to["id"], False)}))
    log.info("casa: %s publicado en %s (%s, %d KB)", slug, to["id"], d["version"], size // 1024)


# ---------------------------------------------------------------- las máquinas

def _each(fn, all_: list[dict]) -> list:
    """A todas a la vez: una apagada no demora a las demás."""
    if len(all_) < 2:
        return [fn(d) for d in all_]
    from contextvars import copy_context            # el idioma de quien pregunta
    with ThreadPoolExecutor(min(8, len(all_))) as pool:
        return [f.result() for f in [pool.submit(copy_context().run, fn, d) for d in all_]]


def machine(which: str) -> dict:
    return _ask("GET", "/api/maquina", house(which), timeout=5)["maquina"]


def machines() -> list[dict]:
    """La de HMI y la de cada casa que esté en otra."""
    all_ = houses()

    def one(d: dict) -> dict:
        m = {"id": d["id"], "casa": True, "address": urlsplit(d["url"]).hostname, "name": d.get("name", "")}
        try:
            return {**_ask("GET", "/api/maquina", d, timeout=8)["maquina"], **m}
        except (CasaError, KeyError) as e:
            return {**m, "error": str(e) if isinstance(e, CasaError) else message("")}
    own = [{"id": "hmi", "casa": any(map(_local, all_)), **maquina.estado(settings.hermes_home.parent)}] if settings.stack else []
    return own + _each(one, [d for d in all_ if not _local(d)])


def machine_do(which: str, order: str) -> None:
    if which != "hmi":
        _ask("POST", "/api/maquina", house(which), json={"orden": order})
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


def _app(a: dict, d: dict) -> dict:
    return {"slug": a["slug"], "casa": d["id"], "name": a["nombre"], "state": a["estado"], "access": a.get("acceso"), "kind": a.get("tipo"), "current": a.get("actual"),
            "versions": [{"n": v["n"], "hash": v["version"], "subject": v["cambio"], "at": v["cuando"]} for v in a["versiones"]],
            "backups": [{"id": b["id"], "why": b["motivo"], "at": b["cuando"], "bytes": b["bytes"], "version": b["version"]} for b in a["respaldos"]],
            "devices": [{"name": x["equipo"], "since": x["desde"], "seen": x["visto"]} for x in a.get("equipos") or []],
            "project": projects.exists(a["slug"]), "job": _job(a.get("trabajo"))}


def listing() -> dict:
    """{connected, casas: [{id, name, address, local, error?}], apps, lost: {proyecto: casa que no contesta}}.
    Si una aplicación está en dos casas (se había soltado una y se volvió a conectar), va una vez, y `also` dice en cuál otra."""
    all_ = houses()

    def one(d: dict) -> tuple[dict, list | None]:
        info = {"id": d["id"], "name": d.get("name", ""), "address": d["url"], "local": _local(d)}
        try:
            apps = _ask("GET", "/api/apps", d, timeout=8)["apps"]
        except CasaError as e:
            return {**info, "error": str(e)}, None
        _note(d["id"], {a["slug"]: bool(a["versiones"]) for a in apps})
        return info, [_app(a, d) for a in apps]
    got = _each(one, all_)
    known, apps = _known(), {}
    mine = [a for _, some in got for a in some or []]
    for a in sorted(mine, key=lambda a: (known.get(a["slug"], ("",))[0] != a["casa"], not a["versions"])):
        first = apps.setdefault(a["slug"], a)
        if first is not a and a["versions"]:
            first.setdefault("also", []).append(a["casa"])
    down = {info["id"] for info, some in got if some is None}
    return {"connected": bool(all_), "casas": [info for info, _ in got], "apps": list(apps.values()),
            "lost": {k: v[0] for k, v in known.items() if v[1] and v[0] in down and k not in apps}}


def _url(r: dict, seen_from: str, d: dict) -> str:
    """La dirección para el navegador. Si la casa está en esta máquina, es la misma con la que se entró a HMI."""
    if r.get("url"):
        return r["url"]
    host = urlsplit(d["url"]).hostname
    if host == LOCAL:
        host = urlsplit(f"//{seen_from}").hostname or "localhost"
    return f"https://{f'[{host}]' if ':' in host else host}:{r['puerto']}"


def open_url(slug: str, seen_from: str) -> str:
    d = _of(slug)
    r = _ask("POST", f"/api/apps/{slug}/pase", d)
    return f"{_url(r, seen_from, d)}/?casa_pase={r['pase']}"


def share(slug: str, seen_from: str) -> dict:
    d = _of(slug)
    r = _ask("POST", f"/api/apps/{slug}/compartir", d)
    base = _url(r, seen_from, d)
    link = f"{base}/?casa_pase={r['pase']}"
    return {"url": base, "link": link, "code": f"{r['codigo'][:4]} {r['codigo'][4:]}", "until": r["vence"], "qr": twofactor.qr(link)}


def _find(slug: str, d: dict, timeout: float = 20) -> dict | None:
    return next((a for a in _ask("GET", "/api/apps", d, timeout=timeout)["apps"] if a["slug"] == slug), None)


def purge(slug: str, aware: bool, keep: bool) -> str:
    """Antes de eliminar un proyecto: apaga y borra lo suyo en cada casa, y espera a que esté hecho. Devuelve qué pasó, para contarlo.

    `aware`: la persona vio el aviso de que está en uso. `keep`: dejar una última copia de los datos."""
    todo = []
    for d in houses():                              # primero se mira en todas: o se puede limpiar todo, o no se toca nada
        try:
            app = _find(slug, d, 8)
        except CasaError:
            if _known().get(slug) == (d["id"], True):
                raise CasaError(T("Está en uso, e Infra no responde: no se borró nada. Probá cuando esté prendida.")) from None
            continue
        used = bool(app and app["versiones"])
        if used and not aware:
            raise CasaError(T("Está en uso: no se borró nada. Volvé a tocar Eliminar para ver el aviso completo."))
        todo.append((d, used))
    for d, used in todo:
        _purge_one(slug, d, used, keep)
    return "used" if any(used for _, used in todo) else ""


def _purge_one(slug: str, d: dict, used: bool, keep: bool) -> None:
    try:
        _ask("POST", f"/api/apps/{slug}/quitar", d, json={"copias": "ultima" if keep else "ninguna"}, timeout=60)
    except CasaError:
        if used:
            raise
        return                                      # no estaba en uso: lo único que podía haber son copias viejas
    end = time.monotonic() + 600
    while time.monotonic() < end:
        app = _find(slug, d)
        if not app or not app.get("trabajo") and not app["versiones"]:
            with _lock:
                if (now := _known()).get(slug, ("",))[0] == d["id"]:
                    now.pop(slug)
                    _known_path().write_text(json.dumps(now))
            return
        if why := (app.get("trabajo") or {}).get("error"):
            raise CasaError(T("No se pudo quitar la aplicación, así que no se borró nada: {0}", message(why)))
        time.sleep(0.5)
    raise CasaError(T("Quitar la aplicación tarda demasiado: el proyecto no se borró. Probá de nuevo en unos minutos."))


ACTIONS = {"off": "apagar", "on": "prender", "remove": "quitar", "backup": "respaldar", "close": "cerrar", "seen": "visto"}


def act(slug: str, action: str, msg: dict) -> dict:
    which = str(msg.get("casa") or "")[:10]
    if action == "publish":
        publish(slug, which)
        return {}
    d = _of(slug, which)
    if action == "back":
        _ask("POST", f"/api/apps/{slug}/volver", d, json={"n": int(msg.get("n") or 0), "datos": str(msg.get("backup") or "")[:80]})
    elif action == "access":
        _ask("POST", f"/api/apps/{slug}/acceso", d, json={"acceso": "red" if msg.get("open") else "pase"})
    elif action == "log":
        return {"log": _ask("POST", f"/api/apps/{slug}/registro", d)["registro"]}
    elif action in ACTIONS:
        _ask("POST", f"/api/apps/{slug}/{ACTIONS[action]}", d, timeout=60)
    else:
        raise CasaError(T("acción desconocida"))
    return {}


if __name__ == "__main__":          # ./hmictl infra instalar (dirección y clave) o cambiar-clave (la nueva), con HMI en la misma máquina
    import sys
    try:
        rekey(sys.argv[1]) if len(sys.argv) == 2 else connect(sys.argv[1], sys.argv[2])
        print("ok")
    except (CasaError, IndexError) as e:
        sys.exit(str(e))
