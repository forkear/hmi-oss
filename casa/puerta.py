"""La Puerta de la casa: lo único que da a la red. Muestra cada aplicación en su dirección fija, deja entrar a quien tiene un
pase, y recibe de HMI las versiones nuevas (que resuelve el Encargado: acá no hay Docker ni datos de las aplicaciones).

Direcciones: sin dominio, un puerto por aplicación (CASA_PUERTOS), con HTTPS propio. Con CASA_DOMINIO, además, un nombre por
aplicación (<prefijo><slug>.<dominio>) detrás de nginx, que entra por el puerto 8200.

Quién entra: cada aplicación pide un pase, salvo que se elija abrirla a toda la red. El pase lo da HMI: un enlace o un código
que se usa en el dispositivo, y queda una cookie de esa aplicación. Se guarda la huella, nunca el pase.

HMI habla por CASA_API (8490) con la clave de la casa: `Authorization: Bearer`. La primera vez la consigue con un código que sirve
una sola vez, o con su QR (vinculo.py).
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import hmac
import html
import json
import logging
import mimetypes
import os
import re
import secrets
import socket
import ssl
import time
from http.cookiejar import CookieJar, DefaultCookiePolicy
from pathlib import Path

import httpx
from starlette.applications import Starlette
from starlette.requests import ClientDisconnect, Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket

from . import vinculo
from .ficha import SLUG, VERSION, FichaError, revisar

log = logging.getLogger("casa.puerta")

HOME = Path(os.environ.get("CASA_HOME", "/casa"))
API = int(os.environ.get("CASA_API", "8490"))
PUERTOS = os.environ.get("CASA_PUERTOS", "8470-8489")
DOMINIO = os.environ.get("CASA_DOMINIO", "").lower()
NOMBRES = os.environ.get("CASA_NOMBRES", "app-")               # app-<slug>.<dominio>
PREFIJO = os.environ.get("CASA_PREFIJO", "casa")
EN = os.environ.get("HMI_LANG", "es") == "en"
AFUERA = 8999
MAX_TAR = 1024**3
PASE = 400 * 86400                                             # lo máximo que un navegador guarda una cookie
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers", "transfer-encoding", "upgrade", "host", "content-length"}
OCULTO = re.compile(r"(^|/)\.[^/]*(/|$)|(^|/)(node_modules/\.cache|__pycache__)(/|$)")


def L(es: str, en: str) -> str:
    return en if EN else es


def huella(x: str) -> str:
    return hashlib.sha256(x.encode()).hexdigest()


# ---------------------------------------------------------------- qué hay publicado

class Apps:
    def __init__(self):
        self._m, self._d = None, []

    def todas(self) -> list[dict]:
        f = HOME / "publico" / "apps.json"
        with contextlib.suppress(OSError, ValueError):
            m = f.stat().st_mtime_ns
            if m != self._m:
                self._d, self._m = json.loads(f.read_text())["apps"], m
        return self._d

    def de(self, slug: str) -> dict | None:
        return next((a for a in self.todas() if a["slug"] == slug and a.get("puerto")), None)

    def en_puerto(self, port: int) -> dict | None:
        return next((a for a in self.todas() if a.get("puerto") == port), None)


apps = Apps()


# ---------------------------------------------------------------- pases

class Pases:
    """pases.json: {"pases": {huella: {slug, vence, usos}}, "codigos": {…}, "sesiones": {huella: {slug, desde, visto, equipo}}}"""

    def __init__(self):
        self.path = HOME / "puerta" / "pases.json"
        self.d = {"pases": {}, "codigos": {}, "sesiones": {}}
        with contextlib.suppress(OSError, ValueError):
            self.d.update(json.loads(self.path.read_text()))
        self.fallos: dict[str, list[float]] = {}

    def guardar(self) -> None:
        ya = time.time()
        for k in ("pases", "codigos"):
            self.d[k] = {h: x for h, x in self.d[k].items() if x["vence"] > ya}
        self.d["sesiones"] = {h: x for h, x in self.d["sesiones"].items() if x["visto"] > ya - PASE}
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(self.d, f)
        os.replace(tmp, self.path)

    def abrir(self, slug: str) -> str:
        """Para quien ya entró a HMI: vale una vez y por unos minutos."""
        t = secrets.token_urlsafe(24)
        self.d["pases"][huella(t)] = {"slug": slug, "vence": time.time() + 600, "usos": 1}
        self.guardar()
        return t

    def compartir(self, slug: str) -> dict:
        """Para otra persona u otro teléfono: un enlace y un código de 8 números, por 24 horas."""
        t, c, vence = secrets.token_urlsafe(24), f"{secrets.randbelow(10**8):08d}", time.time() + 86400
        # los cinco últimos de cada aplicación: pedir otro no le corta el paso a quien todavía no usó el suyo
        for h, _ in sorted(((h, x["vence"]) for h, x in self.d["codigos"].items() if x["slug"] == slug), key=lambda x: -x[1])[4:]:
            del self.d["codigos"][h]
        self.d["pases"][huella(t)] = {"slug": slug, "vence": vence, "usos": 20}
        self.d["codigos"][huella(f"{slug}:{c}")] = {"slug": slug, "vence": vence}
        self.guardar()
        return {"pase": t, "codigo": c, "vence": vence}

    def usar(self, t: str, slug: str, equipo: str) -> str | None:
        x = self.d["pases"].get(huella(t))
        if not x or x["slug"] != slug or x["vence"] < time.time() or x["usos"] < 1:
            return None
        x["usos"] -= 1
        if not x["usos"]:
            del self.d["pases"][huella(t)]
        return self._sesion(slug, equipo)

    def codigo(self, c: str, slug: str, equipo: str, ip: str) -> str | None:
        """Con freno: 5 intentos por dirección y 30 en total cada 10 minutos. Son cien millones de códigos."""
        ya = time.time()
        for k in list(self.fallos):
            self.fallos[k] = [t for t in self.fallos[k] if t > ya - 600]
            if not self.fallos[k]:
                del self.fallos[k]
        if len(self.fallos.get(ip, [])) >= 5 or len(self.fallos.get(f"app:{slug}", [])) >= 30:
            raise PermissionError
        x = self.d["codigos"].get(huella(f"{slug}:{re.sub(r'[^0-9]', '', c)}"))
        if not x or x["vence"] < ya:
            for k in (ip, f"app:{slug}"):
                self.fallos.setdefault(k, []).append(ya)
            return None
        return self._sesion(slug, equipo)

    def _sesion(self, slug: str, equipo: str) -> str:
        t, ya = secrets.token_urlsafe(32), time.time()
        self.d["sesiones"][huella(t)] = {"slug": slug, "desde": ya, "visto": ya, "equipo": equipo}
        self.guardar()
        return t

    def vale(self, t: str, slug: str) -> bool:
        x = self.d["sesiones"].get(huella(t)) if t else None
        if not x or x["slug"] != slug:
            return False
        if x["visto"] < time.time() - 86400:
            x["visto"] = time.time()
            self.guardar()
        return True

    def cerrar(self, slug: str) -> None:
        for k in ("pases", "codigos", "sesiones"):
            self.d[k] = {h: x for h, x in self.d[k].items() if x["slug"] != slug}
        self.guardar()

    def de(self, slug: str) -> list[dict]:
        return sorted(({k: x[k] for k in ("desde", "visto", "equipo")} for x in self.d["sesiones"].values() if x["slug"] == slug),
                      key=lambda x: -x["visto"])


pases: Pases


def equipo(ua: str) -> str:
    for k, n in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows"), ("Macintosh", "Mac"), ("Linux", "Linux")):
        if k in ua:
            return n
    return "?"


# ---------------------------------------------------------------- la clave y el certificado

def clave() -> str:
    """La que se escribe en HMI: el secreto y la huella del certificado, para que HMI sepa que habla con esta casa."""
    f = HOME / "puerta" / "clave"
    if not f.is_file():
        fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as x:
            x.write(secrets.token_urlsafe(24))
    return f.read_text().strip()


def cambiar_clave() -> None:
    """Otra clave, y la de antes deja de servir en el acto: la puerta la lee en cada pedido. El certificado no cambia."""
    f = HOME / "puerta" / "clave"
    tmp = f.with_name(f".clave.{secrets.token_hex(4)}")
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as x:
        x.write(secrets.token_urlsafe(24))
    tmp.replace(f)


CERT, KEY = HOME / "puerta" / "server.crt", HOME / "puerta" / "server.key"


def _spki() -> bytes:
    from cryptography.hazmat.primitives import serialization
    k = serialization.load_pem_private_key(KEY.read_bytes(), None)
    return k.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)


def nombres() -> list[str]:
    """Con qué direcciones se entra a esta casa (CASA_HOSTS, lo escribe el instalador)."""
    return [x for x in re.split(r"[\s,]+", os.environ.get("CASA_HOSTS", "")) if re.fullmatch(r"[A-Za-z0-9.:-]{1,100}", x)] or ["localhost"]


def _san():
    import ipaddress

    from cryptography import x509
    out = []
    for n in dict.fromkeys([*nombres(), "127.0.0.1", "localhost"]):
        try:
            out.append(x509.IPAddress(ipaddress.ip_address(n)))
        except ValueError:
            out.append(x509.DNSName(n))
    return x509.SubjectAlternativeName(out)


def certificado() -> None:
    """La primera vez, uno propio firmado por sí mismo. Al conectarla, HMI lo firma con su autoridad (ver /api/certificado) y
    los teléfonos que ya confían en HMI confían también en la casa."""
    import datetime

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    if not KEY.is_file():
        k = ec.generate_private_key(ec.SECP256R1())
        fd = os.open(KEY, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        CERT.unlink(missing_ok=True)
    if not CERT.is_file():
        k = serialization.load_pem_private_key(KEY.read_bytes(), None)
        yo = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "HMI casa")])
        ya = datetime.datetime.now(datetime.timezone.utc)
        c = (x509.CertificateBuilder().subject_name(yo).issuer_name(yo).public_key(k.public_key()).serial_number(x509.random_serial_number())
             .not_valid_before(ya - datetime.timedelta(days=1)).not_valid_after(ya + datetime.timedelta(days=800))
             .add_extension(_san(), False).sign(k, hashes.SHA256()))
        CERT.write_bytes(c.public_bytes(serialization.Encoding.PEM))


def pedido_de_firma() -> str:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    k = serialization.load_pem_private_key(KEY.read_bytes(), None)
    c = x509.CertificateSigningRequestBuilder().subject_name(x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "HMI casa")]))
    return c.add_extension(_san(), False).sign(k, hashes.SHA256()).public_bytes(serialization.Encoding.PEM).decode()


def poner_certificado(pem: str) -> None:
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    c = x509.load_pem_x509_certificate(pem.encode())
    if c.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo) != _spki():
        raise ValueError("no es de esta clave")
    tmp = CERT.with_suffix(".tmp")
    tmp.write_text(pem)
    os.replace(tmp, CERT)
    if tls:
        tls.load_cert_chain(CERT, KEY)                          # las conexiones nuevas ya lo usan


def texto_clave() -> str:
    return f"{clave()}.{hashlib.sha256(_spki()).hexdigest()[:32]}"


# ---------------------------------------------------------------- conectarla: un código que sirve una vez (vinculo.py)

VINCULO, CONECTADA = HOME / "puerta" / "vinculo.json", HOME / "puerta" / "conectada"


class Freno:
    """5 intentos por dirección y 30 en total cada 10 minutos."""

    def __init__(self):
        self.fallos: dict[str, list[float]] = {}

    def frenado(self, ip: str) -> bool:
        ya = time.time()
        self.fallos = {k: v for k, x in self.fallos.items() if (v := [t for t in x if t > ya - 600])}
        return len(self.fallos.get(ip, [])) >= 5 or sum(map(len, self.fallos.values())) >= 30

    def fallo(self, ip: str) -> None:
        self.fallos.setdefault(ip, []).append(time.time())


freno = Freno()


def codigo_vigente() -> str:
    with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
        d = json.loads(VINCULO.read_text())
        if d["vence"] > time.time():
            return str(d["codigo"])
    return ""


def codigo_para_mostrar() -> str:
    """El que está, si le queda al menos una hora; si no, otro."""
    with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
        d = json.loads(VINCULO.read_text())
        if d["vence"] > time.time() + 3600:
            return str(d["codigo"])
    c = vinculo.nuevo()
    tmp = VINCULO.with_name(f".vinculo.{secrets.token_hex(4)}")
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
        json.dump({"codigo": c, "vence": time.time() + vinculo.DURA}, f)
    tmp.replace(VINCULO)
    return c


async def vincular(request: Request) -> Response:
    ip = request.client.host if request.client else "?"
    if freno.frenado(ip):
        return JSONResponse({"ok": False, "error": "intentos"}, 429)
    freno.fallo(ip)                                            # se cuenta antes de comprobar: muchos pedidos a la vez no suman intentos
    crudo = b""
    async for x in request.stream():
        crudo += x
        if len(crudo) > 1024:
            return JSONResponse({"ok": False, "error": "pedido"}, 413)
    try:
        d = json.loads(crudo)
        nonce, dada = str(d["nonce"]), str(d["prueba"])
    except (ValueError, KeyError, TypeError):
        return JSONResponse({"ok": False, "error": "pedido"}, 400)
    c, h = codigo_vigente(), texto_clave().rpartition(".")[2]
    bien = await asyncio.to_thread(vinculo.prueba, c or vinculo.nuevo(), h, "hmi", nonce)
    if not c or not re.fullmatch(r"[0-9a-f]{32}", nonce) or not hmac.compare_digest(bien.encode(), dada.encode()) or codigo_vigente() != c:
        await asyncio.sleep(0.5)
        return JSONResponse({"ok": False, "error": "codigo"}, 403)
    try:
        VINCULO.unlink()                                       # una sola vez: de dos a la vez, entra el que lo borra
    except FileNotFoundError:
        return JSONResponse({"ok": False, "error": "codigo"}, 403)
    freno.fallos.pop(ip, None)
    k = texto_clave()
    log.info("se conectó una HMI con el código, desde %s", ip)
    return _r({"ok": True, "clave": k, "prueba": await asyncio.to_thread(vinculo.prueba, c, h, "infra", nonce, k)})


# ---------------------------------------------------------------- lo que pide HMI

async def encargado(**p) -> dict:
    try:
        r, w = await asyncio.wait_for(asyncio.open_unix_connection(str(HOME / "puerta" / "encargado.sock"), limit=2**22), 5)
    except (OSError, asyncio.TimeoutError):
        return {"ok": False, "error": "encargado"}
    try:
        w.write(json.dumps(p).encode() + b"\n")
        await w.drain()
        return json.loads(await asyncio.wait_for(r.readline(), 60))
    except (OSError, ValueError, asyncio.TimeoutError):
        return {"ok": False, "error": "encargado"}
    finally:
        w.close()


def _r(d: dict) -> JSONResponse:
    return JSONResponse(d, 200 if d.get("ok", True) else 409)


def _direccion(app: dict) -> dict:
    """Cómo se entra: por nombre si hay dominio, si no por puerto (la máquina la pone HMI: es la que ve el navegador)."""
    return {"url": f"https://{NOMBRES}{app['slug']}.{DOMINIO}"} if DOMINIO else {"puerto": app["puerto"]}


async def api(request: Request) -> Response:
    if request.url.path == "/api/vincular" and request.method == "POST":
        return await vincular(request)
    dado = request.headers.get("authorization", "")
    if not hmac.compare_digest(dado.encode(), f"Bearer {clave()}".encode()):
        await asyncio.sleep(0.5)
        return JSONResponse({"ok": False, "error": "clave"}, 401)
    if not CONECTADA.exists():                                 # la pantalla de la máquina deja de mostrar el QR
        CONECTADA.touch(0o600)
    partes = request.url.path.strip("/").split("/")[1:]
    if partes == ["hola"]:
        return _r({"ok": True, "ficha": VERSION, "version": os.environ.get("CASA_VERSION", ""), "nombres": nombres(), "dominio": DOMINIO, "csr": pedido_de_firma()})
    if partes == ["certificado"] and request.method == "POST":
        try:
            poner_certificado((await request.json())["certificado"])
        except (ValueError, KeyError, TypeError, ssl.SSLError):
            return _r({"ok": False, "error": "certificado"})
        return _r({"ok": True})
    if partes == ["maquina"]:
        if request.method != "POST":
            return _r(await encargado(op="maquina"))
        try:
            orden = str((await request.json())["orden"])[:20]
        except (ValueError, KeyError, TypeError):
            return _r({"ok": False, "error": "pedido"})
        return _r(await encargado(op="maquina_pedir", orden=orden))
    if partes == ["bases"]:                                    # mirar los datos: solo leer
        if request.method != "POST":
            return _r(await encargado(op="bases"))
        try:
            p = json.loads(await request.body())
            return _r(await encargado(op="ver_base", **{k: p.get(k) for k in ("slug", "archivo", "tabla", "buscar", "orden", "baja", "pagina")}))
        except (ValueError, AttributeError):
            return _r({"ok": False, "error": "pedido"})
    if partes[:1] == ["ia"]:
        return await ia_hmi(request, partes[1:])
    if partes == ["apps"]:
        d = await encargado(op="apps")
        for a in d.get("apps", []):
            if a.get("puerto"):
                a.update(direccion=_direccion(a), equipos=pases.de(a["slug"]))
        return _r(d)
    if len(partes) != 3 or partes[0] != "apps" or not SLUG.fullmatch(partes[1]) or request.method != "POST":
        return JSONResponse({"ok": False, "error": "pedido"}, 404)
    _, slug, que = partes
    if que == "version":
        return _r(await _recibir(request, slug))
    try:
        cuerpo = json.loads(await request.body() or b"{}")
    except ValueError:
        cuerpo = {}
    if que in ("pase", "compartir", "cerrar"):
        if not (a := apps.de(slug)):
            return _r({"ok": False, "error": "no_existe"})
        if que == "cerrar":
            pases.cerrar(slug)
            return _r({"ok": True})
        return _r({"ok": True, **_direccion(a), **({"pase": pases.abrir(slug)} if que == "pase" else pases.compartir(slug))})
    if que not in ("volver", "quitar", "apagar", "prender", "respaldar", "acceso", "registro", "visto"):
        return JSONResponse({"ok": False, "error": "pedido"}, 404)
    d = await encargado(op=que, slug=slug, **{k: cuerpo.get(k) for k in ("n", "datos", "acceso", "copias") if k in cuerpo})
    if que == "quitar" and d.get("ok"):
        pases.cerrar(slug)
    return _r(d)


async def _recibir(request: Request, slug: str) -> dict:
    try:
        ficha = revisar(json.loads(base64.b64decode(request.headers.get("x-ficha", ""))))
    except (ValueError, FichaError) as e:
        return {"ok": False, "error": "ficha", "detalle": str(e)}
    nombre = secrets.token_hex(16)
    f, n = HOME / "entrada" / nombre, 0
    try:
        with f.open("xb") as out:
            async for x in request.stream():
                n += len(x)
                if n > MAX_TAR:
                    raise OverflowError
                out.write(x)
        d = await encargado(op="publicar", slug=slug, ficha=ficha, archivo=nombre)
    except OverflowError:
        d = {"ok": False, "error": "grande"}
    except (OSError, ClientDisconnect):
        d = {"ok": False, "error": "disco"}
    if not d.get("ok"):
        f.unlink(missing_ok=True)
    return d


# ---------------------------------------------------------------- lo que ve la persona

ESTILO = ("body{margin:0;display:grid;place-items:center;min-height:100vh;background:#05060b;color:#e4efff;font:16px -apple-system,system-ui,sans-serif;text-align:center}"
          "main{max-width:34ch;padding:24px}h1{font-size:19px;margin:0 0 8px}p{color:#8796b0;line-height:1.5}"
          "input{font:600 26px ui-monospace,monospace;letter-spacing:.18em;text-align:center;width:11ch;padding:12px;border-radius:12px;border:1px solid #24405c;background:#0a1220;color:#fff}"
          "button{display:block;width:100%;margin-top:14px;font:600 16px system-ui;padding:14px;border:0;border-radius:12px;background:#f5e626;color:#111}")


def pagina(titulo: str, texto: str, status: int, extra: str = "") -> HTMLResponse:
    return HTMLResponse(f"<!doctype html><html lang={'en' if EN else 'es'}><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
                        f"<title>{html.escape(titulo)}</title><style>{ESTILO}</style><main><h1>{html.escape(titulo)}</h1><p>{html.escape(texto)}</p>{extra}</main>",
                        status_code=status, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
                                                     "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'"})


def pedir_codigo(app: dict, error: str = "", status: int = 401) -> HTMLResponse:
    return pagina(app["nombre"], error or L("Escribí el código de 8 números, una sola vez en este dispositivo. Está en HMI: entrá al proyecto y tocá Compartir. Si no usás HMI, pedíselo a quien te pasó esta dirección.",
                                            "Type the 8-digit code, just once on this device. It's in HMI: open the project and tap Share. If you don't use HMI, ask whoever gave you this address."), status,
                  "<form method=post action='/.casa/entrar'><input name=codigo inputmode=numeric autocomplete=one-time-code maxlength=9 required "
                  f"aria-label='{L('Código', 'Code')}'><button>{L('Entrar', 'Enter')}</button></form>")


def _quien(conn) -> tuple[dict | None, int]:
    """(aplicación, puerto público o 0 si se entró por nombre)"""
    port = int((conn.scope.get("server") or ("", 0))[1] or 0)
    if port == 8200:
        host = conn.headers.get("host", "").split(":")[0].lower()
        fin = f".{DOMINIO}"
        slug = host[len(NOMBRES):-len(fin)] if DOMINIO and host.startswith(NOMBRES) and host.endswith(fin) else ""
        return (apps.de(slug) if SLUG.fullmatch(slug) else None), 0
    return apps.en_puerto(port), port


def _cookie(port: int) -> str:
    return f"casa_{port}" if port else "__Host-casa"


def _ip(request: Request, port: int) -> str:
    return (request.headers.get("x-real-ip") if not port else "") or (request.client.host if request.client else "?")


async def entrar(request: Request) -> Response:
    app, port = _quien(request)
    if port == API and request.url.path.startswith("/api/"):
        return await api(request)
    if port == API and request.url.path[:3].lower() == "/v/":  # el QR, leído con la cámara del teléfono y no desde HMI
        return pagina(L("Esta es tu Infra", "This is your Infra"), L("Para conectarla, abrí HMI, andá a Más → Servidores → Agregar un servidor y escaneá el QR desde ahí.",
                                                                      "To connect it, open HMI, go to More → Servers → Add a server and scan the QR code from there."), 200)
    if not app or port == API:
        return pagina(L("Acá no hay nada", "Nothing here"), L("Esa aplicación no está publicada.", "That application isn't published."), 404)
    slug, path = app["slug"], request.url.path

    def con_sesion(t: str, a: str) -> Response:
        r = Response(status_code=303, headers={"Location": a, "Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
        r.set_cookie(_cookie(port), t, max_age=PASE, httponly=True, secure=True, samesite="lax", path="/")
        return r
    if path == "/.casa/entrar" and request.method == "POST":
        if request.headers.get("origin") not in (None, f"https://{request.headers.get('host', '')}"):
            return pedir_codigo(app)
        try:
            cuerpo = (await request.body())[:200].decode(errors="replace")
            t = pases.codigo(cuerpo.partition("codigo=")[2], slug, equipo(request.headers.get("user-agent", "")), _ip(request, port))
        except PermissionError:
            return pedir_codigo(app, L("Demasiados intentos: esperá diez minutos.", "Too many attempts: wait ten minutes."), 429)
        return con_sesion(t, "/") if t else pedir_codigo(app, L("Ese código no es, o ya venció.", "That code is wrong or has expired."))
    dado = request.query_params.get("casa_pase")
    tiene = app["acceso"] == "red" or pases.vale(request.cookies.get(_cookie(port), ""), slug)
    if dado is not None and request.method == "GET":
        limpio = "&".join(p for p in request.url.query.split("&") if not p.startswith("casa_pase="))
        destino = "/" + path.lstrip("/") + (f"?{limpio}" if limpio else "")
        if tiene:
            return Response(status_code=303, headers={"Location": destino, "Cache-Control": "no-store"})
        t = pases.usar(dado, slug, equipo(request.headers.get("user-agent", "")))
        return con_sesion(t, destino) if t else pedir_codigo(app, L("Ese enlace ya no vale. Pedí otro, o escribí el código.", "That link is no longer valid. Ask for another, or type the code."))
    if not tiene:
        return pedir_codigo(app)
    if app["estado"] == "apagada":
        return pagina(app["nombre"], L("Está apagada. Se prende desde HMI.", "It's turned off. Turn it on from HMI."), 503)
    if app["tipo"] == "sitio":
        return archivo(app, path)
    return await pasar(request, app, port)


def archivo(app: dict, path: str) -> Response:
    raiz = (HOME / "sitios" / app["slug"] / str(app["actual"]) / app.get("carpeta", "")).resolve()
    rel = path.lstrip("/")
    f = (raiz / rel).resolve() if "\0" not in rel else raiz.parent
    if f.is_dir() and not path.endswith("/") and rel:
        return Response(status_code=308, headers={"Location": "/" + rel + "/"})
    f = f / "index.html" if f.is_dir() else f
    if OCULTO.search(rel) or raiz not in f.parents or not f.is_file():
        return pagina(L("No encontrado", "Not found"), f"/{rel}"[:200], 404)
    return FileResponse(f, media_type=mimetypes.guess_type(f.name)[0] or "application/octet-stream",
                        headers={"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff", "X-Frame-Options": "SAMEORIGIN"})


# Con puertos, el navegador no separa las cookies: a cada aplicación le llegan solo las suyas, que llevan el prefijo de su puerto
def cookies_de(header: str, port: int) -> str:
    out = []
    for parte in (header or "").split(";"):
        nombre, _, valor = parte.strip().partition("=")
        if port and nombre.startswith(f"c{port}_"):
            out.append(f"{nombre[len(f'c{port}_'):]}={valor}")
        elif not port and nombre and nombre != "__Host-casa":
            out.append(f"{nombre}={valor}")
    return "; ".join(out)


def cookie_propia(valor: str, port: int) -> str | None:
    """El Set-Cookie de la aplicación: sin Domain, con su prefijo, y nunca con el nombre de un pase."""
    cabeza, *attrs = valor.split(";")
    if not port and cabeza.strip().lower().startswith("__host-casa"):
        return None
    attrs = [a for a in attrs if a.strip() and not a.strip().lower().startswith("domain=")]
    return ";".join([f"c{port}_{cabeza.strip()}" if port else cabeza.strip(), *attrs])


# ---------------------------------------------------------------- la inteligencia artificial de HMI para las aplicaciones
#
# La aplicación pide acá (http://puerta:8201, solo desde la red de cada aplicación) y contesta HMI, que es la que se conecta: queda
# esperando en GET /api/ia, se lleva los pedidos, baja cada uno y sube la respuesta. Así Infra no necesita saber dónde está HMI.

IA = int(os.environ.get("CASA_IA", "8201"))                   # el de encargado.py: AI_BASE_URL
IA_MAX, IA_ESPERA, IA_TOMA = 16 * 1024 * 1024, 25, 10       # IA_TOMA: lo que tiene HMI para bajar un pedido
_ia_nuevos: list[dict] = []
_ia: dict[str, dict] = {}
_ia_hay = asyncio.Event()
_ia_visto = -1e9                                               # cuándo estuvo HMI esperando por última vez


def _ia_error(status: int, code: str, es: str, en: str) -> JSONResponse:
    return JSONResponse({"error": {"message": L(es, en), "type": "hmi", "code": code}}, status)


def _ia_sin_hmi() -> JSONResponse:
    return _ia_error(503, "sin_hmi", "HMI no está conectada en este momento: la inteligencia artificial vuelve cuando vuelva.", "HMI isn't connected right now: artificial intelligence will be back when it is.")


async def ia_app(request: Request) -> Response:
    dado = hashlib.sha256(request.headers.get("authorization", "").removeprefix("Bearer ").strip().encode()).hexdigest()
    app = next((a for a in apps.todas() if a.get("ia") and hmac.compare_digest(a["ia"], dado)), None)
    if not app:
        return _ia_error(401, "clave", "Falta la clave: usá AI_API_KEY del entorno.", "The key is missing: use AI_API_KEY from the environment.")
    if time.monotonic() - _ia_visto > IA_ESPERA + 10:
        return _ia_sin_hmi()
    if sum(p["slug"] == app["slug"] for p in _ia.values()) >= 4:
        return _ia_error(429, "ocupada", "Ya hay otros pedidos de esta aplicación en curso: probá en un momento.", "Other requests from this application are in progress: try again in a moment.")
    p = {"id": secrets.token_hex(12), "slug": app["slug"], "metodo": request.method, "ruta": request.url.path[:100], "tipo": request.headers.get("content-type", "")[:300],
         "cuerpo": b"", "bajado": False, "cola": asyncio.Queue(maxsize=16), "empieza": asyncio.get_running_loop().create_future()}
    _ia[p["id"]] = p                                           # cuenta desde ahora: el cuerpo también ocupa memoria
    listo = False
    try:
        partes = []
        n = 0
        async for x in request.stream():
            n += len(x)
            if n > IA_MAX:
                return _ia_error(413, "grande", "Es demasiado grande: achicá la foto o el audio.", "It's too large: make the photo or the audio smaller.")
            partes.append(x)
        p["cuerpo"] = b"".join(partes)
        _ia_nuevos.append(p)
        _ia_hay.set()
        fin, sin_bajar = time.monotonic() + 290, time.monotonic() + IA_TOMA
        while not p["empieza"].done():                         # si HMI se apagó de golpe, se nota enseguida: no lo baja, o deja de preguntar
            ahora = time.monotonic()
            if ahora > fin:
                raise asyncio.TimeoutError
            if (not p["bajado"] and ahora > sin_bajar) or ahora - _ia_visto > IA_ESPERA + 10:
                return _ia_sin_hmi()
            await asyncio.wait([p["empieza"]], timeout=1)
        estado, tipo = p["empieza"].result()
        listo = True
    except (asyncio.TimeoutError, ClientDisconnect):
        return _ia_error(504, "tarda", "El modelo tardó demasiado.", "The model took too long.")
    finally:
        if not listo:
            _ia_soltar(p)

    async def salida():
        try:
            while (x := await asyncio.wait_for(p["cola"].get(), 290)) is not None:
                yield x
        except asyncio.TimeoutError:
            return
        finally:
            _ia_soltar(p)
    return StreamingResponse(salida(), estado, media_type=tipo)


def _ia_soltar(p: dict) -> None:
    _ia.pop(p["id"], None)
    if p in _ia_nuevos:
        _ia_nuevos.remove(p)


async def ia_hmi(request: Request, partes: list[str]) -> Response:
    """Lo que usa HMI, ya con la clave de Infra comprobada."""
    global _ia_visto
    if not partes:
        _ia_visto = time.monotonic()
        if not _ia_nuevos:
            _ia_hay.clear()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(_ia_hay.wait(), IA_ESPERA)
        _ia_visto = time.monotonic()
        salen, _ia_nuevos[:] = list(_ia_nuevos), []
        return _r({"ok": True, "pedidos": [{k: p[k] for k in ("id", "slug", "metodo", "ruta", "tipo")} for p in salen]})
    p = _ia.get(partes[0]) if len(partes) == 1 else None
    if not p:
        return JSONResponse({"ok": False, "error": "no_existe"}, 410)
    if request.method == "GET":
        cuerpo, p["cuerpo"], p["bajado"] = p["cuerpo"], b"", True
        return Response(cuerpo, media_type="application/octet-stream")
    if p["empieza"].done():
        return JSONResponse({"ok": False, "error": "pedido"}, 409)
    try:
        estado = min(max(int(request.headers.get("x-estado", "200")), 200), 599)
    except ValueError:
        estado = 502
    p["empieza"].set_result((estado, request.headers.get("content-type", "application/json")))
    try:
        async for x in request.stream():
            while x and p["id"] in _ia:                        # si la aplicación se fue, no se queda esperando lugar en la cola
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(p["cola"].put(x), 5)
                    break
            if p["id"] not in _ia:
                return JSONResponse({"ok": False, "error": "no_existe"}, 410)
    finally:
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(p["cola"].put(None), 30)
    return _r({"ok": True})


ia = Starlette(routes=[Route("/v1/{p:path}", ia_app, methods=["GET", "POST"])])


_cliente: httpx.AsyncClient | None = None


def destino(app: dict) -> str:
    return f"{PREFIJO}-app-{app['slug']}:{AFUERA}"


async def pasar(request: Request, app: dict, port: int) -> Response:
    global _cliente
    if _cliente is None:                                       # sin guardar cookies: es un solo cliente para todas las personas
        _cliente = httpx.AsyncClient(timeout=httpx.Timeout(connect=5, read=300, write=60, pool=10), trust_env=False,
                                     cookies=CookieJar(DefaultCookiePolicy(allowed_domains=[])))
    host = request.headers.get("host", "")
    propio = request.headers.get("origin") == f"https://{host}"
    h = [(k, v) for k, v in request.headers.items() if k not in HOP and k not in ("cookie", "x-forwarded-for", "x-real-ip", "forwarded", "x-forwarded-host", "x-forwarded-proto")
         and not (propio and k == "origin")]                   # la aplicación se cree en 127.0.0.1 (CSRF de Django)
    if c := cookies_de(request.headers.get("cookie", ""), port):
        h.append(("cookie", c))
    h += [("host", "127.0.0.1:8000"), ("x-forwarded-proto", "https"), ("x-forwarded-host", host), ("x-forwarded-for", _ip(request, port))]
    if n := request.headers.get("content-length"):
        h.append(("content-length", n))
    cuerpo = request.stream() if n or request.headers.get("transfer-encoding") else None
    url = f"http://{destino(app)}{request.scope['raw_path'].decode('latin-1')}" + (f"?{request.url.query}" if request.url.query else "")
    try:
        resp = await _cliente.send(_cliente.build_request(request.method, url, headers=h, content=cuerpo), stream=True)
    except (httpx.HTTPError, ClientDisconnect):
        return pagina(app["nombre"], L("No responde en este momento. Probá en un minuto: si se cayó, vuelve sola.",
                                       "It isn't responding right now. Try again in a minute: if it crashed, it comes back by itself."), 502)

    async def salida():
        try:
            async for x in resp.aiter_raw():
                yield x
        finally:
            await resp.aclose()
    r = StreamingResponse(salida(), status_code=resp.status_code)
    for k, v in resp.headers.multi_items():
        k = k.lower()
        if k == "content-length":
            r.headers[k] = v
        elif k in HOP or k == "server":
            continue
        elif k == "set-cookie":
            if (v := cookie_propia(v, port)) is not None:
                r.headers.append(k, v)
        else:
            r.headers.append(k, v)
    if "x-frame-options" not in r.headers and "content-security-policy" not in r.headers:
        r.headers["X-Frame-Options"] = "SAMEORIGIN"
    return r


async def ws(sock: WebSocket) -> None:
    import websockets
    app, port = _quien(sock)
    host = sock.headers.get("host", "")
    # el navegador manda la cookie también desde otra página: sin mirar el origen, cualquier sitio hablaría con la aplicación
    ajeno = sock.headers.get("origin") not in (None, f"https://{host}")
    if not app or port == API or app["tipo"] != "web" or ajeno or not (app["acceso"] == "red" or pases.vale(sock.cookies.get(_cookie(port), ""), app["slug"])):
        await sock.close(code=4404)
        return
    url = f"ws://{destino(app)}{sock.url.path}" + (f"?{sock.url.query}" if sock.url.query else "")
    protos = [p.strip() for p in sock.headers.get("sec-websocket-protocol", "").split(",") if p.strip()]
    h = {"X-Forwarded-Proto": "https", "X-Forwarded-Host": host}
    if c := cookies_de(sock.headers.get("cookie", ""), port):
        h["Cookie"] = c
    try:
        otro = await websockets.connect(url, subprotocols=protos or None, open_timeout=10, max_size=2**24, additional_headers=h, proxy=None)
    except Exception as e:  # noqa: BLE001
        log.info("%s: websocket rechazado: %s", app["slug"], e)
        await sock.close(code=1011)
        return
    await sock.accept(subprotocol=otro.subprotocol)

    async def baja():
        async for m in otro:
            await (sock.send_bytes(m) if isinstance(m, bytes) else sock.send_text(m))

    async def sube():
        while (m := await sock.receive())["type"] != "websocket.disconnect":
            await otro.send(m["bytes"] if m.get("bytes") is not None else m.get("text") or "")
    tareas = [asyncio.create_task(baja()), asyncio.create_task(sube())]
    try:
        await asyncio.wait(tareas, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tareas:
            t.cancel()
        with contextlib.suppress(Exception):
            await otro.close()
        with contextlib.suppress(Exception):
            await sock.close()


app = Starlette(routes=[Route("/{p:path}", entrar, methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]), WebSocketRoute("/{p:path}", ws)])
tls: ssl.SSLContext | None = None


def _escuchar(port: int) -> socket.socket:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("0.0.0.0", port))
    return s


async def servir() -> None:
    import uvicorn
    global tls

    class Callado(uvicorn.Server):
        @contextlib.contextmanager
        def capture_signals(self):
            yield
    a, _, b = PUERTOS.partition("-")
    comun = {"log_level": "warning", "proxy_headers": False, "lifespan": "off", "server_header": False}
    cfg = uvicorn.Config(app, ssl_certfile=str(CERT), ssl_keyfile=str(KEY), **comun)
    cfg.load()
    tls = cfg.ssl
    tareas = [Callado(cfg).serve(sockets=[_escuchar(p) for p in (API, *range(int(a), int(b or a) + 1))])]
    if DOMINIO:
        tareas.append(Callado(uvicorn.Config(app, **comun)).serve(sockets=[_escuchar(8200)]))
    tareas.append(Callado(uvicorn.Config(ia, **comun)).serve(sockets=[_escuchar(IA)]))
    log.info("la puerta está abierta: aplicaciones en %s, HMI en %s", DOMINIO or PUERTOS, API)
    await asyncio.gather(*tareas)


def main() -> None:
    import sys
    global pases
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    certificado()
    if sys.argv[1:] in (["clave"], ["clave-nueva"]):
        if sys.argv[1] == "clave-nueva":
            cambiar_clave()
        print(texto_clave())
        return
    if sys.argv[1:2] == ["vinculo"] and len(sys.argv) > 2:         # vinculo <dirección de esta máquina> [--pendiente] [--grande]: el código y el QR
        if "--pendiente" in sys.argv and CONECTADA.exists():
            return
        c = codigo_para_mostrar()
        print(vinculo.lindo(c), vinculo.dibujo(vinculo.texto_qr(sys.argv[2], API, c, texto_clave().rpartition(".")[2]), "--grande" in sys.argv), sep="\n")
        return
    if sys.argv[1:] == ["renovar"]:
        d = asyncio.run(encargado(op="renovar"))
        sys.exit(0 if d.get("ok") else str(d.get("error")))
    clave()
    pases = Pases()
    asyncio.run(servir())


if __name__ == "__main__":
    main()
