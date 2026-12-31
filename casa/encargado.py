"""El Encargado de la casa: recibe versiones, las prueba, las prende, las vigila, guarda copias y vuelve atrás.

Es el único con el Docker de la máquina, y por eso no tiene red: solo atiende en un socket (`encargado.sock`) a la Puerta,
con una lista cerrada de pedidos. Nadie le pasa argumentos de Docker: los arma él, con lo que dice la ficha (ficha.py).

Cómo queda una aplicación en CASA_HOME:
  apps/<slug>/app.json          qué versión anda, las guardadas, su puerto, su clave de la base
  apps/<slug>/versiones/<n>/    el código de cada versión con sus dependencias; se monta en /app, de solo lectura
  apps/<slug>/datos/            lo que la persona carga: /data
  sitios/<slug>/<n>/            las webs sin servidor: las muestra la Puerta directamente
  respaldos/<slug>/<cuándo>/    datos.tar.gz y base.sql.gz

Publicar una versión nueva de algo que ya se usa (`_publicar_web`):
  1. se prepara y se prende al costado, con una COPIA de los datos; si no anda, la que se usa ni se entera;
  2. se apaga la que está, se guarda una copia y se prende la nueva con los datos de verdad;
  3. si ahí falla, vuelven la versión y los datos de antes.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import socketserver
import subprocess
import tarfile
import threading
import time
from pathlib import Path

from . import maquina, mirar
from .ficha import SLUG, FichaError, revisar

log = logging.getLogger("casa.encargado")

HOME = Path(os.environ.get("CASA_HOME", "/casa"))
UID, GID = int(os.environ.get("CASA_UID", "1000")), int(os.environ.get("CASA_GID", "1000"))
PREFIJO = os.environ.get("CASA_PREFIJO", "casa")               # los nombres en Docker: dos casas en una máquina no se pisan
IMAGEN = os.environ.get("CASA_APP_IMAGE", "casa-app:1")
RED_BASE = os.environ.get("CASA_SUBNET", "10.213.0.0/16")
PUERTOS = os.environ.get("CASA_PUERTOS", "8470-8489")
MEMORIA, CPUS = os.environ.get("CASA_MEMORIA", "1g"), os.environ.get("CASA_CPUS", "2")
TZ = os.environ.get("TZ", "UTC")
PUERTA, PROXY, PG = f"{PREFIJO}-puerta", f"{PREFIJO}-proxy", f"{PREFIJO}-postgres"
AFUERA, ADENTRO = 8999, 8000
MAX_BYTES, MAX_FILES = 1024**3, 100_000
VERSIONES, DIARIOS, PREVIOS = 3, 7, 5                          # cuántas se guardan de cada cosa
PREPARAR = 900
LIBRE = 1024**3                                                # con menos disco que esto no se publica


class Falla(Exception):
    """`codigo` lo traduce HMI; `detalle` es lo que dijo el programa."""

    def __init__(self, codigo: str, detalle: str = ""):
        super().__init__(codigo)
        self.codigo, self.detalle = codigo, detalle[-4000:]


# ---------------------------------------------------------------- Docker

def docker(*args: str, timeout: float = 60, check: bool = False, **kw) -> subprocess.CompletedProcess:
    kw.setdefault("stdin", subprocess.DEVNULL) if "input" not in kw else None
    try:
        r = subprocess.run(["docker", *args], capture_output=True, text=True, errors="replace", timeout=timeout, **kw)
    except subprocess.TimeoutExpired:
        raise Falla("tardo", " ".join(args[:2])) from None
    if check and r.returncode:
        raise Falla("docker", r.stderr.strip())
    return r


def contenedor(slug: str) -> str:
    return f"{PREFIJO}-app-{slug}"


def estado_de(nombre: str) -> str:
    r = docker("inspect", "-f", "{{.State.Status}}", nombre)
    return r.stdout.strip() if r.returncode == 0 else ""


def subred(n: int) -> str:
    """La red chica (/28) número n de CASA_SUBNET: una por aplicación."""
    import ipaddress
    red = ipaddress.ip_network(RED_BASE)
    total = 2 ** (28 - red.prefixlen)
    if n >= total:
        raise Falla("lleno")
    return str(ipaddress.ip_network((int(red.network_address) + n * 16, 28)))


def conectar(slug: str, n: int, base: bool) -> str:
    """La red propia de la aplicación, con la Puerta, la salida a internet y (si la pidió) la base. Nadie más."""
    red = contenedor(slug)
    r = docker("network", "inspect", "-f", "{{range .Containers}}{{.Name}} {{end}}", red)
    if r.returncode:
        docker("network", "create", "--internal", "--subnet", subred(n), "--label", f"casa={PREFIJO}", red, check=True)
    estan = r.stdout.split() if r.returncode == 0 else []
    for quien, alias in ((PUERTA, "puerta"), (PROXY, "proxy"), *(((PG, "postgres"),) if base else ())):
        if quien not in estan:
            docker("network", "connect", "--alias", alias, red, quien)
    return red


def correr_args(slug: str, red: str, codigo: Path, datos: Path, *, nombre: str, env: dict, fijo: bool) -> list[str]:
    args = ["run", "--init", "--name", nombre, "--network", red, "--user", f"{UID}:{GID}", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges", "--memory", MEMORIA, "--cpus", CPUS, "--pids-limit", "512",
            "--ulimit", "core=0", "--label", f"casa={PREFIJO}", "--label", f"casa.app={slug}",
            "--log-opt", "max-size=5m", "--log-opt", "max-file=2",
            "-v", f"{codigo}:/app{':ro' if fijo else ''}", "-v", f"{datos}:/data", "-w", "/app"]
    args += ["-d", "--read-only", "--tmpfs", "/tmp:size=512m", "--restart", "unless-stopped"] if fijo else ["--rm"]
    for k, v in env.items():
        args += ["-e", f"{k}={v}"]
    return args


# ---------------------------------------------------------------- la base de datos

def psql(sql: str, db: str = "postgres") -> str:
    for _ in range(60):
        r = docker("exec", "-i", PG, "psql", "-U", "postgres", "-d", db, "-v", "ON_ERROR_STOP=1", "-qAt", input=sql, timeout=600)
        if r.returncode == 0:
            return r.stdout.strip()
        if not re.search(r"connection to server|not running|starting up|shutting down", r.stderr):
            break
        time.sleep(1)
    raise Falla("base", r.stderr)


def base_de(slug: str) -> str:
    return "a_" + slug.replace("-", "_")


def crear_base(nombre: str, rol: str, clave: str) -> None:
    psql(f"DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{rol}') THEN CREATE ROLE {rol} LOGIN; END IF; END $$;\n"
         f"ALTER ROLE {rol} WITH LOGIN PASSWORD '{clave}' NOSUPERUSER NOCREATEDB NOCREATEROLE;\n"
         "REVOKE CONNECT ON DATABASE postgres FROM PUBLIC;\nREVOKE CONNECT ON DATABASE template1 FROM PUBLIC;\n")
    if psql(f"SELECT 1 FROM pg_database WHERE datname = '{nombre}'") != "1":
        psql(f"CREATE DATABASE {nombre} OWNER {rol};\nREVOKE CONNECT, TEMPORARY ON DATABASE {nombre} FROM PUBLIC;\n"
             f"GRANT CONNECT, TEMPORARY ON DATABASE {nombre} TO {rol};\n")


def borrar_base(nombre: str) -> None:
    psql(f"DROP DATABASE IF EXISTS {nombre} WITH (FORCE);")


def _tubo(origen: list[str], destino: list[str], codigo: str = "base") -> None:
    """origen | destino, sin pasar por la memoria. Si cualquiera de los dos falla, es una falla."""
    a = subprocess.Popen(origen, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    b = subprocess.Popen(destino, stdin=a.stdout, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    a.stdout.close()
    try:
        _, eb = b.communicate(timeout=1800)
        ea = a.stderr.read()
        a.wait(30)
    except subprocess.TimeoutExpired:
        a.kill()
        b.kill()
        raise Falla("tardo", codigo) from None
    if a.returncode or b.returncode:
        raise Falla(codigo, (ea + eb).decode(errors="replace"))


def _psql_de(rol: str, nombre: str) -> list[str]:
    # con el rol de la aplicación: lo que se repone queda a su nombre, y su copia no puede correr nada como administrador
    return ["docker", "exec", "-i", PG, "psql", "-U", rol, "-d", nombre, "-v", "ON_ERROR_STOP=1", "-q"]


def _volcar(nombre: str) -> list[str]:
    return ["docker", "exec", PG, "pg_dump", "-U", "postgres", "--no-owner", "--no-privileges",
            "--exclude-table-data=*.spatial_ref_sys", nombre]         # de PostGIS: viene con la extensión, y la aplicación no la puede escribir


# ---------------------------------------------------------------- mirar los datos (solo leer: casa/mirar.py)

_mirando = threading.BoundedSemaphore(3)                        # que mirar no le saque fuerza a lo que está andando


def _correr_en(base: str):
    def correr(sql: str) -> str:
        try:
            r = docker(*mirar.psql(PG, base, base), input=sql, timeout=15)
        except Falla:
            raise mirar.NoSePuede("consulta") from None
        if r.returncode:
            log.info("mirar %s: %s", base, r.stderr.strip()[-200:])
            raise mirar.NoSePuede("consulta")
        return r.stdout
    return correr


def bases() -> list[dict]:
    """Las de lo publicado: la de Postgres de cada aplicación y los archivos SQLite que guarda."""
    apps, tam = todas(), {}
    if any(a.version() and a.version()["ficha"].get("base") for a in apps):
        tam = {n: int(b) for n, _, b in (x.partition("|") for x in psql("SELECT datname, pg_database_size(datname) FROM pg_database WHERE datname LIKE 'a\\_%'").splitlines())}
    out = []
    for a in apps:
        uno = {"slug": a.slug, "nombre": a.d.get("nombre") or a.slug}
        if base_de(a.slug) in tam:
            out.append({**uno, "motor": "postgres", "archivo": "", "bytes": tam[base_de(a.slug)]})
        if not a.datos.is_dir():
            continue
        vistos = 0
        for base, dirs, files in os.walk(a.datos):
            dirs[:] = [d for d in dirs if d != "node_modules"]
            for f in sorted(files):
                x = Path(base) / f
                if (vistos := vistos + 1) <= 5000 and not x.is_symlink() and x.is_file() and x.stat().st_size and es_sqlite(x):
                    out.append({**uno, "motor": "sqlite", "archivo": str(x.relative_to(a.datos)), "bytes": x.stat().st_size})
    return out[:200]


def ver_base(p: dict) -> dict:
    app, archivo = _app(str(p.get("slug") or "")), str(p.get("archivo") or "")
    pedido = {"archivo": archivo, "tabla": p.get("tabla"), "buscar": str(p.get("buscar") or "")[:200], "orden": p.get("orden"), "baja": bool(p.get("baja")), "pagina": int(p.get("pagina") or 0)}
    if pedido["tabla"] is not None:
        pedido["tabla"] = int(pedido["tabla"])
    if not isinstance(pedido["orden"], int):
        pedido["orden"] = None
    if not _mirando.acquire(timeout=10):
        raise Falla("ocupada")
    try:
        if archivo:                              # en un contenedor que solo ve los datos de esa aplicación
            if not app.datos.is_dir():
                raise mirar.NoSePuede("tabla")
            r = docker("run", "--rm", "-i", "--network", "none", "--user", f"{UID}:{GID}", "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--memory", "256m",
                       "--label", f"casa={PREFIJO}", "-v", f"{app.datos}:/de", IMAGEN, "casa-datos", "mirar", "/de", input=json.dumps(pedido), timeout=30)
            d = json.loads(r.stdout) if r.returncode == 0 else {"error": "consulta"}
            if "error" in d:
                raise mirar.NoSePuede(d["error"])
            return d
        base = base_de(app.slug)
        if psql(f"SELECT 1 FROM pg_database WHERE datname = '{base}'") != "1":
            raise mirar.NoSePuede("tabla")
        correr = _correr_en(base)
        return {"tablas": mirar.tablas(correr)} if pedido["tabla"] is None else mirar.filas(correr, *(pedido[k] for k in ("tabla", "buscar", "orden", "baja", "pagina")))
    except mirar.NoSePuede as e:
        raise Falla(f"mirar_{e}") from None
    finally:
        _mirando.release()


def es_sqlite(p: Path) -> bool:
    try:
        with p.open("rb") as f:
            return f.read(16) == b"SQLite format 3\0"
    except OSError:
        return False


# ---------------------------------------------------------------- una aplicación

class App:
    def __init__(self, slug: str):
        if not SLUG.fullmatch(slug or "") or "--" in slug:
            raise Falla("slug")
        self.slug = slug
        self.dir = HOME / "apps" / slug
        self.d: dict = {}
        with contextlib.suppress(OSError, ValueError):
            self.d = json.loads((self.dir / "app.json").read_text())

    @property
    def existe(self) -> bool:
        return bool(self.d)

    def guardar(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        escribir(self.dir / "app.json", self.d, 0o600)

    def version(self, n: int | None = None) -> dict | None:
        n = self.d.get("actual") if n is None else n
        return next((v for v in self.d.get("versiones", []) if v["n"] == n), None)

    def codigo(self, n: int) -> Path:
        v = self.version(n)
        return (HOME / "sitios" / self.slug if v and v["ficha"]["tipo"] == "sitio" else self.dir / "versiones") / str(n)

    @property
    def datos(self) -> Path:
        return self.dir / "datos"

    def env(self, ficha: dict, base: str) -> dict:
        env = {**ficha["entorno"], "PORT": str(ADENTRO), "HOST": "127.0.0.1", "FLASK_RUN_PORT": str(ADENTRO), "FLASK_RUN_HOST": "127.0.0.1",
               "SECRET_KEY": self.d["secreto"], "CASA_DATOS": "/data", "TZ": TZ,
               # la inteligencia artificial de HMI, que atiende la Puerta (puerta.py). Sin pasar por el proxy: no es internet
               "AI_BASE_URL": "http://puerta:8201/v1", "AI_API_KEY": clave_ia(self.d["secreto"]),
               **{k: "localhost,127.0.0.1,proxy,postgres,puerta" for k in ("NO_PROXY", "no_proxy")}}
        if ficha["base"]:
            rol = base_de(self.slug)
            env["DATABASE_URL"] = f"postgres://{rol}:{self.d['clave_base']}@postgres:5432/{base}"
        return env


def clave_ia(secreto: str) -> str:
    """Con la que la aplicación pide IA. Sale de su secreto: no hay otra cosa que guardar."""
    return "ia_" + hashlib.sha256(f"ia:{secreto}".encode()).hexdigest()[:40]


def escribir(path: Path, d, modo: int = 0o644) -> None:
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, modo)
    with os.fdopen(fd, "w") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.chmod(tmp, modo)
    os.replace(tmp, path)


def carpeta(p: Path) -> Path:
    """Una carpeta de la aplicación: a nombre de su usuario."""
    p.mkdir(parents=True, exist_ok=True)
    os.chown(p, UID, GID)
    return p


def borrar(p: Path) -> None:
    if p.is_symlink():
        p.unlink()
    elif p.exists():
        shutil.rmtree(p, ignore_errors=True)


def desempacar(tar: Path, dest: Path) -> None:
    """El código que mandó HMI. El filtro «data» rechaza rutas y enlaces que salgan de la carpeta."""
    borrar(dest)
    dest.mkdir(parents=True)
    try:
        fd = os.open(tar, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as f, tarfile.open(fileobj=f) as t:
            total = 0
            for i, m in enumerate(t):
                total += m.size
                if total > MAX_BYTES or i > MAX_FILES:
                    raise Falla("grande")
                t.extract(m, dest, filter="data")
    except (tarfile.TarError, OSError) as e:
        borrar(dest)
        raise Falla("paquete", str(e)) from None
    except Falla:
        borrar(dest)
        raise
    for base, dirs, files in os.walk(dest):
        os.chown(base, UID, GID)
        for x in dirs + files:
            os.lchown(os.path.join(base, x), UID, GID)


def datos_en(que: str, de: Path, a: Path) -> None:
    """casa-datos en un contenedor sin red que solo ve esas dos carpetas, con el usuario de la aplicación."""
    archivo = {"guardar": a, "reponer": de}.get(que)
    vols = {de.parent if archivo == de else de: "/de", a.parent if archivo == a else a: "/a"}
    args = ["run", "--rm", "--network", "none", "--user", f"{UID}:{GID}", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--memory", "512m", "--label", f"casa={PREFIJO}"]
    for host, adentro in vols.items():
        args += ["-v", f"{host}:{adentro}"]
    r = docker(*args, IMAGEN, "casa-datos", que, f"/de/{de.name}" if archivo == de else "/de", f"/a/{a.name}" if archivo == a else "/a", timeout=1800)
    if r.returncode:
        raise Falla("datos", r.stderr)


def enlazar(codigo: Path, ficha: dict, datos: Path) -> None:
    """Lo que la aplicación guarda (`guarda`) vive en /data: en su lugar queda un enlace. Se hace antes de correr nada suyo.
    Lo que la versión trae en ese lugar (una carpeta con ejemplos) queda como contenido inicial la primera vez."""
    for r in ficha["guarda"]:
        es_dir, rel = r.endswith("/"), r.strip("/")
        en, dato = codigo / rel, datos / rel
        for p, raiz in ((en, codigo), (dato, datos)):             # que ningún tramo del camino sea un enlace
            q = p.parent
            while q != raiz:
                if q.is_symlink():
                    raise Falla("guarda", rel)
                q = q.parent
        q = datos
        for tramo in Path(rel).parent.parts:
            q = carpeta(q / tramo)
        q = codigo
        for tramo in Path(rel).parent.parts:
            q = carpeta(q / tramo)
        if not dato.exists() and not dato.is_symlink():
            if en.exists() and not en.is_symlink() and en.is_dir() == es_dir:
                shutil.move(en, dato)
            elif es_dir:
                carpeta(dato)
        if en.is_symlink() or en.is_file():
            en.unlink()
        elif en.is_dir():
            shutil.rmtree(en)
        en.symlink_to(f"/data/{rel}")
        os.lchown(en, UID, GID)


def preparar(app: App, ficha: dict, red: str, codigo: Path, datos: Path, base: str) -> str:
    if not ficha["preparar"]:
        return ""
    nombre = contenedor(app.slug) + "-preparar"
    docker("rm", "-f", nombre)
    try:
        r = docker(*correr_args(app.slug, red, codigo, datos, nombre=nombre, env=app.env(ficha, base), fijo=False),
                   IMAGEN, "sh", "-c", ficha["preparar"], timeout=PREPARAR)
    except Falla:
        docker("rm", "-f", nombre)
        raise Falla("preparar_tardo") from None
    if r.returncode:
        raise Falla("preparar", r.stdout[-2000:] + r.stderr[-2000:])
    return r.stdout + r.stderr


SONDA = """import http.client,sys
c=http.client.HTTPConnection('127.0.0.1',int(sys.argv[1]),timeout=5)
c.request('GET','/',headers={'Host':'127.0.0.1:'+sys.argv[1],'X-Forwarded-Proto':'https'})
r=c.getresponse();r.read(1);print(r.status)"""


def prender(app: App, ficha: dict, red: str, codigo: Path, datos: Path, base: str, nombre: str, imagen: str = "") -> None:
    """La prende y espera a que conteste una página. Si no contesta, o contesta con un error suyo, es una falla."""
    docker("rm", "-f", nombre)
    env = {"NODE_ENV": "production", **app.env(ficha, base)}
    docker(*correr_args(app.slug, red, codigo, datos, nombre=nombre, env=env, fijo=True), imagen or IMAGEN, "sh", "-c",
           f'casa-reenvio {AFUERA} "$PORT" & exec sh -c "$1"', "sh", ficha["comando"], check=True)
    fin, ultimo = time.monotonic() + ficha["espera"], ""
    while time.monotonic() < fin:
        estado = docker("inspect", "-f", "{{.State.Status}} {{.RestartCount}}", nombre).stdout.split()
        if not estado or estado[0] != "running" or estado[1] != "0":
            raise Falla("se_cerro", registro(nombre))
        r = docker("exec", nombre, "python3", "-c", SONDA, str(ADENTRO))
        ultimo = r.stdout.strip()
        if ultimo.isdigit():
            if int(ultimo) < 500:
                return
            raise Falla("da_error", f"HTTP {ultimo}\n{registro(nombre)}")
        time.sleep(0.7)
    raise Falla("no_abre", registro(nombre))


def registro(nombre: str, n: int = 60) -> str:
    r = docker("logs", "--tail", str(n), nombre)
    return (r.stdout + r.stderr)[-6000:]


# ---------------------------------------------------------------- respaldos

def respaldar(app: App, motivo: str) -> str:
    """Datos y base, en una carpeta que aparece recién cuando está entera."""
    final = HOME / "respaldos" / app.slug / f"{time.strftime('%Y%m%d-%H%M%S')}-{motivo}"
    tmp = final.with_name("." + final.name)
    borrar(tmp)
    carpeta(tmp)
    try:
        if app.datos.is_dir():
            datos_en("guardar", app.datos, tmp / "datos.tar.gz")
        v = app.version()
        if v and v["ficha"].get("base"):
            with (tmp / "base.sql.gz").open("wb") as f:
                a = subprocess.Popen(_volcar(base_de(app.slug)), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                b = subprocess.run(["gzip", "-5"], stdin=a.stdout, stdout=f, timeout=1800)
                a.stdout.close()
                error = a.stderr.read()
                if a.wait(30) or b.returncode:
                    raise Falla("respaldo", error.decode(errors="replace"))
        escribir(tmp / "info.json", {"version": app.d.get("actual"), "motivo": motivo, "cuando": time.time()}, 0o600)
        tmp.rename(final)
    except (OSError, subprocess.SubprocessError) as e:
        raise Falla("respaldo", str(e)) from None
    finally:
        borrar(tmp)
    todos = sorted(p for p in final.parent.iterdir() if p.is_dir() and not p.name.startswith("."))
    for m, cuantos in (("diario", DIARIOS), ("antes", PREVIOS)):
        for viejo in [p for p in todos if p.name.endswith(f"-{m}")][:-cuantos]:
            borrar(viejo)
    return final.name


def respaldos(slug: str) -> list[dict]:
    out = []
    raiz = HOME / "respaldos" / slug
    for p in sorted(raiz.iterdir(), reverse=True) if raiz.is_dir() else []:
        if not p.name.startswith("."):
            with contextlib.suppress(OSError, ValueError):
                out.append({"id": p.name, **json.loads((p / "info.json").read_text()),
                            "bytes": sum(f.stat().st_size for f in p.iterdir())})
    return out


def reponer(app: App, cual: str) -> None:
    """Los datos como estaban en ese respaldo. La aplicación tiene que estar apagada."""
    p = HOME / "respaldos" / app.slug / cual
    if (p / "datos.tar.gz").is_file():
        datos_en("reponer", p / "datos.tar.gz", carpeta(app.datos))
    if (p / "base.sql.gz").is_file():
        nombre = base_de(app.slug)
        borrar_base(nombre)
        crear_base(nombre, nombre, app.d["clave_base"])
        _tubo(["gzip", "-dc", str(p / "base.sql.gz")], _psql_de(nombre, nombre))


# ---------------------------------------------------------------- todo, para llevarlo a otro disco (deploy/copias.sh)

def exportar(dest: Path) -> list[str]:
    """Un tar con cada aplicación: su ficha con las claves, la versión que se usa y una copia de sus datos hecha recién.
    Devuelve las que no se pudo copiar: una rota no deja sin copia a las demás."""
    mal = []
    with tarfile.open(dest, "w") as t:
        for app in todas():
            with _candados.setdefault(app.slug, threading.Lock()):
                app = App(app.slug)
                v = app.version()
                if not v:
                    continue
                if v["ficha"]["tipo"] == "web":
                    try:
                        copia = HOME / "respaldos" / app.slug / respaldar(app, "copia")
                    except Falla as e:
                        log.warning("exportar %s: %s %s", app.slug, e, e.detalle[-300:])
                        mal.append(app.slug)
                        continue
                    try:
                        t.add(copia, f"{app.slug}/copia")
                    finally:
                        borrar(copia)
                t.add(app.codigo(v["n"]), f"{app.slug}/codigo")
                t.add(app.dir / "app.json", f"{app.slug}/app.json")
        pases = HOME / "puerta" / "pases.json"                 # los teléfonos que ya entraban siguen entrando
        if pases.is_file() and not pases.is_symlink():
            t.add(pases, "pases.json")
    return mal


def importar(tar: Path) -> list[str]:
    """Lo que hizo `exportar`. Una que ya está acá se reemplaza, con su copia de antes guardada. Devuelve las que no se pudo."""
    raiz, mal = HOME / ".importar", []
    borrar(raiz)
    raiz.mkdir(mode=0o700)
    try:
        with tarfile.open(tar) as t:
            t.extractall(raiz, filter="tar")                   # «data» no deja los enlaces a /data y a Python que tiene el código
        for d in sorted(p for p in raiz.iterdir() if p.is_dir() and SLUG.fullmatch(p.name)):
            with _candados.setdefault(d.name, threading.Lock()):
                try:
                    _importar_una(d)
                except Exception as e:  # noqa: BLE001 — una que no anda no frena a las demás
                    log.warning("importar %s: %s %s", d.name, e, getattr(e, "detalle", "")[-300:])
                    mal.append(d.name)
        pases = raiz / "pases.json"
        if pases.is_file() and not (HOME / "puerta" / "pases.json").exists():
            shutil.copyfile(pases, HOME / "puerta" / "pases.json")
            os.chown(HOME / "puerta" / "pases.json", UID, GID)
            os.chmod(HOME / "puerta" / "pases.json", 0o600)
    finally:
        borrar(raiz)
    anunciar()
    return mal


def _importar_una(d: Path) -> None:
    viene, app = json.loads((d / "app.json").read_text()), App(d.name)
    v = next(x for x in viene["versiones"] if x["n"] == viene["actual"])
    v = {**v, "ficha": revisar(v["ficha"])}
    nueva = not app.existe                                     # la que ya está sigue con sus claves y su puerto: solo vuelven el código y los datos
    if nueva:
        with _alta:
            otras = todas()
            puerto = viene.get("puerto") if viene.get("puerto") not in {a.d.get("puerto") for a in otras} else _puerto(app)
            app.d = {"slug": app.slug, "puerto": puerto, "red": _numero(app), "creada": viene.get("creada") or time.time(), "versiones": [], "ultima": 0,
                     **{k: viene[k] for k in ("secreto", "clave_base", "acceso", "nombre")}}
            app.guardar()
    v["n"] = app.d["ultima"] + 1
    app.d["versiones"] = [*app.d["versiones"], v]
    codigo, copia = app.codigo(v["n"]), HOME / "respaldos" / app.slug / f"{time.strftime('%Y%m%d-%H%M%S')}-copia"
    try:
        codigo.parent.mkdir(parents=True, exist_ok=True)
        borrar(codigo)
        shutil.move(d / "codigo", codigo)
        for base, dirs, files in os.walk(codigo):
            os.chown(base, UID, GID)
            for x in dirs + files:
                os.lchown(os.path.join(base, x), UID, GID)
        if v["ficha"]["tipo"] == "sitio":
            docker("rm", "-f", contenedor(app.slug))
        else:
            copia.parent.mkdir(parents=True, exist_ok=True)
            os.chmod(copia.parent, 0o711)
            shutil.move(d / "copia", copia)
            os.chown(copia, UID, GID)
            for x in copia.iterdir():
                os.chown(x, UID, GID)
            if v["ficha"]["base"]:
                crear_base(base_de(app.slug), base_de(app.slug), app.d["clave_base"])
            cambiar(app, v["n"], lambda _: None, copia.name)
    except BaseException:
        borrar(codigo)
        if nueva:
            _desarmar(app)
        raise                                                  # si ya estaba, app.json no se tocó: sigue la de antes
    finally:
        borrar(copia)
    app.d.update(actual=v["n"], ultima=v["n"], apagada=False)
    quedan = sorted(app.d["versiones"], key=lambda x: x["n"])
    for x in quedan[:-VERSIONES]:
        borrar(app.codigo(x["n"]))
    app.d["versiones"] = quedan[-VERSIONES:]
    app.guardar()
    if viene.get("apagada"):
        apagar(app.slug, True)


def orden(cual: str) -> int:
    """`exportar` y `importar`, por la entrada y la salida. Los hace el Encargado que está andando, que es el que sabe qué está ocupado."""
    import socket
    import sys
    f = HOME / f".{cual}.tar"
    try:
        if cual == "importar":
            with f.open("wb") as out:
                shutil.copyfileobj(sys.stdin.buffer, out)
        with socket.socket(socket.AF_UNIX) as s:
            s.connect(str(HOME / "puerta" / "encargado.sock"))
            s.sendall(json.dumps({"op": cual}).encode() + b"\n")
            r = json.loads(s.makefile().readline())
        if not r.get("ok"):
            print(r.get("error"), r.get("detalle") or "", file=sys.stderr)
            return 1
        if cual == "exportar":
            with f.open("rb") as x:
                shutil.copyfileobj(x, sys.stdout.buffer)
            if r["mal"]:
                print("FALTA", *r["mal"], file=sys.stderr)
        else:
            print(" ".join(r["mal"]))
        return 0
    finally:
        f.unlink(missing_ok=True)


# ---------------------------------------------------------------- publicar

def _numero(app: App) -> int:
    usados = {a.d.get("red") for a in todas()}
    return next(n for n in range(100_000) if n not in usados)


def _puerto(app: App) -> int:
    a, _, b = PUERTOS.partition("-")
    usados = {x.d.get("puerto") for x in todas()}
    libre = next((p for p in range(int(a), int(b or a) + 1) if p not in usados), None)
    if libre is None:
        raise Falla("sin_puertos")
    return libre


def todas() -> list[App]:
    raiz = HOME / "apps"
    nombres = sorted(p.name for p in raiz.iterdir() if (p / "app.json").is_file()) if raiz.is_dir() else []
    return [App(n) for n in nombres if SLUG.fullmatch(n)]


def publicar(slug: str, ficha: dict, tar: Path, paso) -> None:
    ficha = revisar(ficha)
    if ficha["slug"] != slug:
        raise Falla("slug")
    if shutil.disk_usage(HOME).free < LIBRE:
        raise Falla("disco")
    app = App(slug)
    nueva = not app.existe
    if nueva:
        with _alta:                                            # dos altas a la vez no se llevan el mismo puerto
            app.d = {"slug": slug, "puerto": _puerto(app), "red": _numero(app), "secreto": secrets.token_urlsafe(40),
                     "clave_base": secrets.token_urlsafe(24), "acceso": "pase", "creada": time.time(), "versiones": [], "ultima": 0}
            app.guardar()
    n = app.d["ultima"] + 1
    v = {"n": n, "ficha": ficha, "cuando": time.time()}
    app.d["versiones"].append(v)                               # todavía no se guarda: codigo() la necesita
    try:
        paso("recibir")
        if ficha["tipo"] == "sitio":
            desempacar(tar, app.codigo(n))
            if not (app.codigo(n) / ficha["carpeta"] / "index.html").is_file():
                raise Falla("sin_index")
            docker("rm", "-f", contenedor(slug))               # si antes tenía servidor
        else:
            _publicar_web(app, v, tar, paso)
    except BaseException:
        borrar(app.codigo(n))
        if nueva:
            _desarmar(app)
        raise
    app.d.update(actual=n, ultima=n, nombre=ficha["nombre"], apagada=False)
    quedan = sorted(app.d["versiones"], key=lambda x: x["n"])
    for x in quedan[:-VERSIONES]:
        borrar(app.codigo(x["n"]))
    app.d["versiones"] = quedan[-VERSIONES:]
    app.guardar()


def _publicar_web(app: App, v: dict, tar: Path, paso) -> None:
    ficha, slug, codigo = v["ficha"], app.slug, app.codigo(v["n"])
    red, rol, prueba = conectar(slug, app.d["red"], ficha["base"]), base_de(slug), contenedor(slug) + "-prueba"
    temporal = app.dir / "datos-prueba"
    base_prueba = f"t_{rol}"
    desempacar(tar, codigo)
    try:
        # 1. al costado, con una copia de los datos
        paso("preparar")
        borrar(temporal)
        carpeta(temporal)
        if app.datos.is_dir():
            datos_en("copiar", app.datos, temporal)
        if ficha["base"]:
            crear_base(rol, rol, app.d["clave_base"])
            borrar_base(base_prueba)
            crear_base(base_prueba, rol, app.d["clave_base"])
            _tubo(_volcar(rol), _psql_de(rol, base_prueba))
        enlazar(codigo, ficha, temporal)
        preparar(app, ficha, red, codigo, temporal, base_prueba)
        paso("probar")
        prender(app, ficha, red, codigo, temporal, base_prueba, prueba)
    finally:
        docker("rm", "-f", prueba)
        borrar(temporal)
        if ficha["base"]:
            with contextlib.suppress(Falla):
                borrar_base(base_prueba)
    cambiar(app, v["n"], paso)


def cambiar(app: App, n: int, paso, datos_de: str = "") -> None:
    """Pasa a la versión n con los datos de verdad. Si no anda, todo vuelve a como estaba."""
    v, antes, nombre = app.version(n), app.version(), contenedor(app.slug)
    ficha, web_antes = v["ficha"], bool(app.version() and app.version()["ficha"]["tipo"] == "web")
    red = conectar(app.slug, app.d["red"], ficha["base"])
    copia = ""
    paso("respaldar")
    docker("stop", "-t", "10", nombre, timeout=40)             # apagada: la copia es exactamente lo último que se cargó
    try:
        if web_antes:
            copia = respaldar(app, "antes")
        paso("cambiar")
        if datos_de:
            reponer(app, datos_de)
        carpeta(app.datos)
        enlazar(app.codigo(n), ficha, app.datos)
        preparar(app, ficha, red, app.codigo(n), app.datos, base_de(app.slug))
        prender(app, ficha, red, app.codigo(n), app.datos, base_de(app.slug), nombre)
    except BaseException as e:
        log.warning("%s: la versión %s no anduvo (%s): vuelvo a la de antes", app.slug, n, e)
        docker("rm", "-f", nombre)
        if web_antes:
            if copia:
                reponer(app, copia)
            prender(app, antes["ficha"], conectar(app.slug, app.d["red"], antes["ficha"]["base"]), app.codigo(antes["n"]),
                    app.datos, base_de(app.slug), nombre)
        raise


def volver(slug: str, n: int, datos_de: str, paso) -> None:
    """A una versión guardada, con los datos de ahora o con los de un respaldo."""
    app = _app(slug)
    v = app.version(n)
    if not v:
        raise Falla("version")
    if datos_de and datos_de not in [r["id"] for r in respaldos(slug)]:
        raise Falla("respaldo")
    if v["ficha"]["tipo"] == "sitio":
        docker("rm", "-f", contenedor(slug))
    else:
        cambiar(app, n, paso, datos_de)
    app.d.update(actual=n, apagada=False)
    app.guardar()


def _app(slug: str) -> App:
    app = App(slug)
    if not app.existe:
        raise Falla("no_existe")
    return app


def _desarmar(app: App, a_fondo: bool = False) -> None:
    """`a_fondo`: si la base no se pudo borrar, avisa y deja la ficha, para poder intentarlo de nuevo."""
    for x in ("", "-prueba", "-preparar"):
        docker("rm", "-f", contenedor(app.slug) + x)
    red = contenedor(app.slug)
    for quien in (PUERTA, PROXY, PG):
        docker("network", "disconnect", "-f", red, quien)
    docker("network", "rm", red)
    if any(v["ficha"].get("base") for v in app.d.get("versiones", [])):
        try:
            borrar_base(base_de(app.slug))
            psql(f"DROP ROLE IF EXISTS {base_de(app.slug)};")
        except Falla:
            if a_fondo:
                raise
    borrar(app.dir)
    borrar(HOME / "sitios" / app.slug)


def quitar(slug: str, copias: str = "todas") -> None:
    """La saca de la casa. De sus copias quedan todas y una última de ahora; solo esa (`ultima`); o nada (`ninguna`).
    Las dos últimas son para cuando se elimina el proyecto: ahí también se limpia lo que quedó de una que ya se había quitado."""
    app, final = App(slug), ""
    if app.existe:
        v = app.version()
        if v and v["ficha"]["tipo"] == "web":
            docker("stop", "-t", "10", contenedor(slug), timeout=40)
            if copias != "ninguna":
                final = respaldar(app, "final")
        _desarmar(app, copias != "todas")
    elif copias == "todas":
        raise Falla("no_existe")
    raiz = HOME / "respaldos" / app.slug
    if copias == "todas" or not raiz.is_dir():
        return
    if copias == "ultima" and not final:
        final = max((p.name for p in raiz.iterdir() if not p.name.startswith(".")), default="")
    for p in list(raiz.iterdir()):
        if p.name != final:
            borrar(p)
    if not final:
        borrar(raiz)


def apagar(slug: str, si: bool) -> None:
    app = _app(slug)
    v = app.version()
    app.d["apagada"] = si
    app.guardar()
    if v and v["ficha"]["tipo"] == "web":
        if si:
            docker("stop", "-t", "10", contenedor(slug), timeout=40)
        else:
            _levantar(app)


def _levantar(app: App, imagen: str = "") -> None:
    v = app.version()
    red = conectar(app.slug, app.d["red"], v["ficha"]["base"])
    prender(app, v["ficha"], red, app.codigo(v["n"]), app.datos, base_de(app.slug), contenedor(app.slug), imagen)


def renovar(slug: str) -> None:
    """La misma versión con los mismos datos, sobre la imagen recién bajada. Si ahí no anda, sigue con la de antes."""
    app = _app(slug)
    antes = docker("inspect", "-f", "{{.Image}}", contenedor(slug)).stdout.strip()
    docker("stop", "-t", "10", contenedor(slug), timeout=40)
    try:
        _levantar(app)
    except Falla:
        if not antes:
            raise
        log.warning("%s no anduvo con la imagen nueva: sigue con la de antes", slug)
        _levantar(app, antes)
        raise


def atrasadas() -> list[str]:
    """Las que están prendidas con una imagen que ya no es la última."""
    ultima = docker("image", "inspect", "-f", "{{.Id}}", IMAGEN, check=True).stdout.strip()
    return [a.slug for a in todas() if not a.d.get("apagada") and (v := a.version()) and v["ficha"]["tipo"] == "web"
            and docker("inspect", "-f", "{{.Image}}", contenedor(a.slug)).stdout.strip() != ultima]


# ---------------------------------------------------------------- lo que se ve, y la vuelta de vigilancia

_alta = threading.Lock()
_candados: dict[str, threading.Lock] = {}
trabajos: dict[str, dict] = {}                                  # slug → {"paso", "desde"} o {"error", "detalle", "cuando"}


def resumen() -> list[dict]:
    r = docker("ps", "-a", "--filter", f"label=casa={PREFIJO}", "--format", "{{.Names}}|{{.State}}")
    vivos = dict(x.split("|", 1) for x in r.stdout.split() if "|" in x)
    out = []
    slugs = {a.slug for a in todas()}
    for app in todas():
        v = app.version()
        web = bool(v and v["ficha"]["tipo"] == "web")
        estado = "apagada" if app.d.get("apagada") else "bien" if v and (not web or vivos.get(contenedor(app.slug)) == "running") else "caida" if v else "nueva"
        out.append({"slug": app.slug, "nombre": app.d.get("nombre") or app.slug, "puerto": app.d["puerto"], "acceso": app.d.get("acceso", "pase"),
                    "tipo": v["ficha"]["tipo"] if v else "", "ia": hashlib.sha256(clave_ia(app.d["secreto"]).encode()).hexdigest() if web else "", "carpeta": v["ficha"].get("carpeta", "") if v else "", "actual": app.d.get("actual"), "estado": estado,
                    "versiones": [{"n": x["n"], "version": x["ficha"]["version"], "cambio": x["ficha"]["cambio"], "cuando": x["cuando"]}
                                  for x in reversed(app.d["versiones"])],
                    "respaldos": respaldos(app.slug)[:12], "trabajo": trabajos.get(app.slug)})
    # una primera publicación que falló no deja aplicación, pero hay que poder contar por qué
    return out + [{"slug": s, "nombre": s, "estado": "nueva", "versiones": [], "respaldos": respaldos(s)[:12], "trabajo": t}
                  for s, t in list(trabajos.items()) if s not in slugs]


def anunciar() -> None:
    """Lo que la Puerta necesita para mostrar las aplicaciones: lo lee de un archivo, así anda aunque yo esté reiniciando."""
    (HOME / "publico").mkdir(parents=True, exist_ok=True)
    with _anuncio:
        escribir(HOME / "publico" / "apps.json", {"cuando": time.time(), "apps": resumen()})


_anuncio = threading.Lock()


def trabajar(slug: str, que, *args) -> None:
    """Una cosa por vez con cada aplicación, y contando por dónde va."""
    lock = _candados.setdefault(slug, threading.Lock())
    if not lock.acquire(blocking=False):
        raise Falla("ocupada")

    def paso(p: str) -> None:
        trabajos[slug] = {"paso": p, "desde": time.time()}
        anunciar()

    def correr() -> None:
        try:
            que(*args, paso)
            trabajos.pop(slug, None)
        except Falla as e:
            trabajos[slug] = {"error": e.codigo, "detalle": e.detalle, "cuando": time.time()}
            log.warning("%s: %s %s", slug, e.codigo, e.detalle[-300:])
        except FichaError as e:
            trabajos[slug] = {"error": "ficha", "detalle": str(e), "cuando": time.time()}
        except Exception as e:  # noqa: BLE001
            log.exception("%s", slug)
            trabajos[slug] = {"error": "interno", "detalle": str(e)[:300], "cuando": time.time()}
        finally:
            lock.release()
            with contextlib.suppress(Exception):
                anunciar()
    try:
        paso("empezar")
    except BaseException:
        lock.release()
        raise
    threading.Thread(target=correr, name=f"casa-{slug}", daemon=True).start()


def ronda() -> None:
    """Cada tanto: que las redes y las aplicaciones estén como tienen que estar, y el respaldo del día."""
    hoy = time.strftime("%Y%m%d")
    for app in todas():
        lock = _candados.setdefault(app.slug, threading.Lock())
        if not lock.acquire(blocking=False):
            continue
        try:
            app = App(app.slug)                                # la de ahora: pudo cambiar mientras se esperaba
            v = app.version()
            if not v or v["ficha"]["tipo"] != "web" or app.d.get("apagada"):
                continue
            conectar(app.slug, app.d["red"], v["ficha"]["base"])
            if estado_de(contenedor(app.slug)) in ("", "exited", "created", "dead"):
                log.warning("%s estaba caída: la prendo", app.slug)
                _levantar(app)
            if time.localtime().tm_hour >= 3 and app.d.get("dia") != hoy:
                respaldar(app, "diario")
                app.d["dia"] = hoy
                app.guardar()
        except Exception as e:  # noqa: BLE001 — una aplicación rota no frena a las demás
            log.warning("ronda: %s: %s %s", app.slug, e, getattr(e, "detalle", "")[-200:])
        finally:
            lock.release()
    anunciar()


# ---------------------------------------------------------------- los pedidos

ENTRADA = re.compile(r"[0-9a-f]{32}")


def _con_paso(f):
    return lambda *a: f(*a[:-1])


def atender(p: dict) -> dict:
    op, slug = p.get("op"), str(p.get("slug") or "")
    if op == "apps":
        return {"apps": resumen()}
    if op == "maquina":
        return {"maquina": maquina.estado(HOME)}
    if op == "maquina_pedir":
        if porque := maquina.pedir(HOME, str(p.get("orden") or "")):
            raise Falla(porque)
        log.info("pedido para la máquina: %s", p["orden"])
        return {"maquina": maquina.estado(HOME)}
    if op == "bases":
        return {"bases": bases()}
    if op == "ver_base":
        return ver_base(p)
    if op == "renovar":
        van = atrasadas()
        for s in van:
            with contextlib.suppress(Falla):                   # ocupada: la próxima vez
                trabajar(s, _con_paso(renovar), s)
        return {"apps": van}
    if op == "exportar":
        return {"mal": exportar(HOME / ".exportar.tar")}
    if op == "importar":
        return {"mal": importar(HOME / ".importar.tar")}
    App(slug)                                                  # valida el nombre
    if op == "publicar":
        if not ENTRADA.fullmatch(str(p.get("archivo") or "")):
            raise Falla("paquete")
        tar = HOME / "entrada" / p["archivo"]
        ficha = revisar(p.get("ficha"))

        def con_tar(*a):
            try:
                publicar(*a)
            finally:
                tar.unlink(missing_ok=True)
        trabajar(slug, con_tar, slug, ficha, tar)
    elif op == "volver":
        trabajar(slug, volver, slug, int(p.get("n") or 0), str(p.get("datos") or ""))
    elif op == "quitar":
        copias = str(p.get("copias") or "todas")
        if copias not in ("todas", "ultima", "ninguna"):
            raise Falla("pedido")
        if copias == "todas":
            _app(slug)
        trabajar(slug, _con_paso(quitar), slug, copias)
    elif op in ("apagar", "prender"):
        trabajar(slug, _con_paso(apagar), slug, op == "apagar")
    elif op == "respaldar":
        trabajar(slug, _con_paso(respaldar), _app(slug), "manual")
    elif op == "acceso":
        if p.get("acceso") not in ("pase", "red"):
            raise Falla("acceso")
        with _candados.setdefault(slug, threading.Lock()):
            app = _app(slug)
            app.d["acceso"] = p["acceso"]
            app.guardar()
        anunciar()
    elif op == "registro":
        _app(slug)
        return {"registro": registro(contenedor(slug), 200)}
    elif op == "visto":                                        # ya se leyó por qué falló
        if "error" in trabajos.get(slug, {}):
            trabajos.pop(slug, None)
            anunciar()
    else:
        raise Falla("op")
    return {}


class Pedido(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        try:
            p = json.loads(self.rfile.readline(200_000))
            out = {"ok": True, **atender(p)}
        except Falla as e:
            out = {"ok": False, "error": e.codigo, "detalle": e.detalle}
        except FichaError as e:
            out = {"ok": False, "error": "ficha", "detalle": str(e)}
        except (ValueError, TypeError, AttributeError):
            out = {"ok": False, "error": "pedido"}
        except Exception:  # noqa: BLE001
            log.exception("pedido")
            out = {"ok": False, "error": "interno"}
        self.wfile.write(json.dumps(out).encode() + b"\n")


class Servidor(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    for d in ("apps", "respaldos"):
        (HOME / d).mkdir(parents=True, exist_ok=True)
        os.chmod(HOME / d, 0o711)
    for d in ("sitios", "publico"):
        (HOME / d).mkdir(parents=True, exist_ok=True)
        os.chmod(HOME / d, 0o755)
    for d in ("entrada", "puerta"):
        carpeta(HOME / d)
        os.chmod(HOME / d, 0o700)
    for viejo in (HOME / "entrada").iterdir():
        viejo.unlink(missing_ok=True)
    sock = HOME / "puerta" / "encargado.sock"
    sock.unlink(missing_ok=True)
    srv = Servidor(str(sock), Pedido)
    os.chown(sock, UID, GID)
    os.chmod(sock, 0o600)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log.info("la casa está abierta: %d aplicación(es)", len(todas()))
    while True:
        with contextlib.suppress(Exception):
            ronda()
        time.sleep(30)


if __name__ == "__main__":
    import sys
    if sys.argv[1:] in (["exportar"], ["importar"]):
        os.umask(0o077)
        sys.exit(orden(sys.argv[1]))
    main()
