"""Entorno aislado: TODO el código de los proyectos corre en contenedores, nunca en esta máquina.

Por qué: un paquete de npm/pip con malware (o un comando que un agente ejecuta porque lo leyó en una página)
corriendo con el usuario de la máquina llega a ~/.hermes (claves, memoria), ~/.ssh, la HMI y la red de la casa.

Cómo (ver sandbox/ y memorias/arquitectura.md, "Sandbox"):
  - Imagen `hmi-sandbox` (Python + Node + git, OpenCode montado de solo lectura), con el mismo usuario y las
    mismas rutas que la máquina: la carpeta del proyecto se ve igual adentro y afuera.
  - Red interna `hmi-sandbox`, sin salida propia: solo el proxy (`hmi-proxy`) sale a internet y corta la
    red local, salvo el servidor del modelo. Sin capacidades, sin escalar privilegios, límites de memoria/CPU/PIDs.
  - Se monta SOLO la carpeta del proyecto (más los cachés de npm/pip y, para OpenCode, su configuración y su base).
  - Nunca se monta el socket de Docker.

Quién lo usa: opencode_bridge (OpenCode y las verificaciones), preview (preparación y servidor de la vista
previa) y la terminal de los subagentes (Hermes con `terminal.backend: docker`, ver agent_terminal_config()).
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from .i18n import T
from .config import settings

log = logging.getLogger("hmi.sandbox")

MEMORY = "2g"
CPUS = "2"
PIDS = "512"
LABEL = "hmi-sandbox=1"


class SandboxError(RuntimeError):
    pass


def enabled() -> bool:
    return settings.sandbox != "off"


def _docker() -> str:
    exe = shutil.which("docker")
    if not exe:
        raise SandboxError(T("Docker no está instalado: el código de los proyectos no se ejecuta sin el entorno aislado"))
    return exe


_ready_at = 0.0


def check() -> None:
    """Imagen, red y proxy listos (se mira cada 60 s). Si falta algo, NO se corre en la máquina: error."""
    global _ready_at
    if time.time() - _ready_at < 60:
        return
    d = _docker()
    img = subprocess.run([d, "image", "inspect", settings.sandbox_image], capture_output=True, timeout=20)
    if img.returncode != 0:
        raise SandboxError(T("falta la imagen {0}: corré sandbox/setup.sh", settings.sandbox_image))
    net = subprocess.run([d, "network", "inspect", settings.sandbox_network], capture_output=True, timeout=20)
    if net.returncode != 0:
        raise SandboxError(T("falta la red {0}: corré sandbox/setup.sh", settings.sandbox_network))
    px = subprocess.run([d, "inspect", "-f", "{{.State.Running}}", "hmi-proxy"], capture_output=True, text=True, timeout=20)
    if px.stdout.strip() != "true":
        up = subprocess.run([d, "start", "hmi-proxy"], capture_output=True, text=True, timeout=30)
        if up.returncode != 0:
            raise SandboxError(T("el proxy del entorno aislado (hmi-proxy) no está corriendo: corré sandbox/setup.sh"))
    _ready_at = time.time()


def allowed_roots() -> list[Path]:
    return [Path.home() / "equipo"]


def _check_workdir(workdir: str | Path) -> Path:
    p = Path(workdir).resolve()
    if not any(p == r or r in p.parents for r in allowed_roots()):
        raise SandboxError(T("{0} no está dentro de las carpetas del equipo: no se monta en el entorno aislado", p))
    if not p.is_dir():
        raise SandboxError(T("no existe la carpeta {0}", p))
    return p


def _state(*parts: str) -> Path:
    p = settings.sandbox_state.joinpath(*parts)
    p.mkdir(parents=True, exist_ok=True)
    return p


def opencode_data_dir() -> Path:
    """Base de OpenCode del equipo (sesiones): separada de la de la máquina. La leen live.py y pulse.py."""
    return _state("opencode")


def opencode_bin() -> Path:
    exe = shutil.which("opencode") or str(Path.home() / ".npm-global" / "bin" / "opencode")
    return Path(exe).resolve()


def safe_name(text: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_.-]+", "-", text).strip("-")[:60] or "x"


def libs_dir(work: str | Path) -> Path:
    """Lo que un proyecto bajó con npm y pip. Cada uno el suyo: uno malicioso podría cambiar un paquete que después instala otro."""
    p, base = Path(work).resolve(), (allowed_roots()[0] / "proyectos").resolve()
    key = p.relative_to(base).parts[0] if base in p.parents else "otro-" + hashlib.sha256(str(p).encode()).hexdigest()[:16]
    return settings.sandbox_state / "cache" / "libs" / key


def forget_libs(work: str | Path) -> None:
    shutil.rmtree(libs_dir(work), ignore_errors=True)


def drop_shared_libs() -> None:
    """Las descargas de cuando eran de todos los proyectos: ya no las usa nadie."""
    for k in ("npm", "pip"):
        shutil.rmtree(settings.sandbox_state / "cache" / k, ignore_errors=True)


def common_mounts(work: Path) -> list[str]:
    home, libs = Path.home(), libs_dir(work)
    from . import languages
    out = []
    for name, inside in (("npm", ".npm"), ("pip", ".cache/pip")):
        (libs / name).mkdir(parents=True, exist_ok=True)
        out += ["-v", f"{libs / name}:{home}/{inside}"]
    return out + languages.mounts()


def limits() -> list[str]:
    """Un archivo solo no puede pasar el tope de disco; lo que ocupa todo junto lo mira disk_guard.py."""
    return ["--ulimit", "core=0", *(["--ulimit", f"fsize={int(settings.disk_cap * 10**9)}"] if settings.disk_cap > 0 else [])]


def opencode_mounts(trial: tuple[Path, Path] | None = None, own: tuple[Path, Path | None] | None = None) -> list[str]:
    """`trial` = (ejecutable, carpeta de datos) para probar otra versión sin tocar la que se usa (versions.py).
    `own` = (carpeta de datos, configuración) para usarlo a mano, sin mezclarse con lo que hacen los agentes."""
    home = Path.home()
    # en el stack, OpenCode ya está en la imagen de trabajo (salvo que se haya elegido otra versión desde la app);
    # si no, el de la máquina
    from . import versions
    exe = trial[0] if trial else versions.active_bin() if settings.stack else opencode_bin()
    out = ["-v", f"{exe}:/usr/local/bin/opencode:ro"] if exe else []
    out += ["-v", f"{trial[1] if trial else own[0] if own else opencode_data_dir()}:{home}/.local/share/opencode",
           "-v", f"{_state('opencode-cache')}:{home}/.cache/opencode"]
    # la copia del equipo (con la memoria elegida en Ajustes del equipo); sin ella, la de la máquina
    from .context_limits import team_opencode_config
    cfg = own[1] if own else team_opencode_config() or home / ".config" / "opencode" / "opencode.json"
    if cfg and cfg.is_file():
        out += ["-v", f"{cfg}:{home}/.config/opencode/opencode.json:ro"]
    return out


def clock() -> list[str]:
    """La hora de la casa: sin esto un contenedor está en UTC, y una aplicación cree que ya es mañana cuando acá es de noche."""
    tz = os.environ.get("TZ", "").strip()
    return ["-e", f"TZ={tz}"] if re.fullmatch(r"[A-Za-z0-9_+/-]{1,64}", tz) else []


_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,60}")


def run_args(workdir: str | Path, *, name: str = "", env: dict | None = None, opencode: bool = False,
             detach: bool = False, memory: str = MEMORY, read: Path | None = None, tty: bool = False,
             keep: "list[Path] | tuple" = (), mounts: "list[str] | tuple" = ()) -> list[str]:
    """Argumentos de `docker run` para correr algo en la carpeta de un proyecto, aislado. `read`: otra carpeta, solo de lectura
    (las skills de la tarea). `tty`: con terminal. `keep`: lo de adentro de la carpeta que no se puede cambiar."""
    work = _check_workdir(workdir)
    args = [_docker(), "run", "--rm", "--init", "--network", settings.sandbox_network,
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--memory", memory, "--cpus", CPUS, "--pids-limit", PIDS, *limits(), "--label", LABEL,
            "--label", f"hmi.since={time.time():.0f}", "--label", f"hmi.work={work}",
            "-v", f"{work}:{work}", "-w", str(work), *common_mounts(work)]
    if opencode:
        args += opencode_mounts()
    args += mounts
    if read:
        args += ["-v", f"{read}:{read}:ro"]
    for p in keep:
        args += ["-v", f"{p.resolve()}:{p}:ro"]
    if tty:
        args.append("-it")
    if name:
        args += ["--name", name]
    if detach:
        args.append("-d")
    args += clock()
    for k, v in (env or {}).items():
        if _ENV_NAME.fullmatch(str(k)):
            args += ["-e", f"{k}={v}"]
    return args + [settings.sandbox_image]


@dataclass
class Result:
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False
    data: bytes = b""


def kill(name: str) -> None:
    with _quiet():
        subprocess.run([_docker(), "kill", name], capture_output=True, timeout=20)


def run(cmd: list[str], workdir: str | Path, *, timeout: float = 300, env: dict | None = None,
        opencode: bool = False, name: str = "", give_up: Callable[[str], bool] | None = None, read: Path | None = None,
        mounts: "list[str] | tuple" = ()) -> Result:
    """Corre `cmd` en la carpeta, aislado, y espera. Con el entorno apagado (HMI_SANDBOX=off) corre acá.
    give_up: mira cada línea de la salida y de los errores, y dice si ya no vale la pena seguir."""
    if not enabled():
        if give_up:
            return _watched(cmd, "", timeout, give_up, cwd=str(workdir), env={**os.environ, **(env or {})})
        try:
            r = subprocess.run(cmd, cwd=str(workdir), capture_output=True, text=True, timeout=timeout,
                               stdin=subprocess.DEVNULL, env={**os.environ, **(env or {})})
            return Result(r.returncode, r.stdout, r.stderr)
        except subprocess.TimeoutExpired as e:
            return Result(-9, _txt(e.stdout), _txt(e.stderr), True)
    check()
    env = {**env_file_vars(Path(workdir), PROJECT_VARS), **(env or {})}
    name = name or f"hmi-run-{os.getpid()}-{int(time.time() * 1000) % 10**9}"
    full = run_args(workdir, name=name, env=env, opencode=opencode, read=read, mounts=mounts) + list(cmd)
    if give_up:
        return _why(name, _watched(full, name, timeout, give_up))
    try:
        r = subprocess.run(full, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        return _why(name, Result(r.returncode, r.stdout, r.stderr))
    except subprocess.TimeoutExpired as e:
        kill(name)
        return Result(-9, _txt(e.stdout), _txt(e.stderr), True)


def _why(name: str, r: Result) -> Result:
    """Si lo detuvo el tope de disco, que quien lo corrió lo sepa."""
    from . import disk_guard
    if why := disk_guard.stopped.pop(name, ""):
        r.stderr = f"{r.stderr.rstrip()}\n{why}\n".lstrip()
    return r


_image_ok = (0.0, False)


def image_ready() -> bool:
    """¿Está la imagen de trabajo? (ahí vive OpenCode en el stack). Se mira cada 60 s."""
    global _image_ok
    if time.time() - _image_ok[0] < 60:
        return _image_ok[1]
    try:
        ok = subprocess.run([_docker(), "image", "inspect", settings.sandbox_image], capture_output=True,
                            timeout=20).returncode == 0
    except (SandboxError, OSError, subprocess.TimeoutExpired):
        ok = False
    _image_ok = (time.time(), ok)
    return ok


_labels: dict[str, tuple[float, str]] = {}


def image_label(name: str) -> str:
    """Una etiqueta de la imagen de trabajo (qué trae adentro). Se mira cada 60 s."""
    at, value = _labels.get(name, (0.0, ""))
    if time.time() - at < 60:
        return value
    try:
        r = subprocess.run([_docker(), "image", "inspect", "--format", '{{index .Config.Labels "' + name + '"}}', settings.sandbox_image],
                           capture_output=True, text=True, timeout=20)
        value = r.stdout.strip() if r.returncode == 0 else ""
    except (SandboxError, OSError, subprocess.TimeoutExpired):
        value = ""
    _labels[name] = (time.time(), "" if value == "<no value>" else value)
    return _labels[name][1]


def run_tool(cmd: list[str], *, timeout: float = 120, opencode: tuple[Path, Path] | None = None,
             give_up: Callable[[str], bool] | None = None, files: dict[str, bytes] | None = None, take: str = "",
             env: dict | None = None, image: str = "") -> Result:
    """Corre una herramienta suelta con OpenCode (`opencode models`, una prueba de modelo) en una
    carpeta vacía que se borra al terminar: no toca ningún proyecto. give_up: mira cada línea y dice si ya no vale la
    pena seguir. files: lo que se deja en la carpeta antes de empezar; take: el archivo que se trae al terminar (`data`)."""
    check()
    d = _state("scratch", f"t-{os.getpid()}-{int(time.time() * 1000) % 10**9}")
    name = f"hmi-tool-{d.name}"
    args = [_docker(), "run", "--rm", "--init", "--network", settings.sandbox_network,
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--memory", MEMORY, "--cpus", CPUS, "--pids-limit", PIDS, *limits(), "--label", LABEL,
            "-v", f"{d}:{d}", "-w", str(d), *opencode_mounts(opencode), "--name", name, *clock(),
            *[x for k, v in (env or {}).items() for x in ("-e", f"{k}={v}")], image or settings.sandbox_image,
            *[str(c).replace("{dir}", str(d)) for c in cmd]]
    try:
        for rel, data in (files or {}).items():
            (d / rel).parent.mkdir(parents=True, exist_ok=True)
            (d / rel).write_bytes(data)
        if give_up:
            return _watched(args, name, timeout, give_up)
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        got = d / take if take else None
        return Result(r.returncode, r.stdout, r.stderr, data=got.read_bytes() if got and got.is_file() and not got.is_symlink() else b"")
    except subprocess.TimeoutExpired as e:
        kill(name)
        return Result(-9, _txt(e.stdout), _txt(e.stderr), True)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _watched(args: list[str], name: str, timeout: float, give_up: Callable[[str], bool], **popen) -> Result:
    """Como subprocess.run, pero mirando cada línea mientras sale. De los errores guarda solo el final."""
    late, lock = threading.Event(), threading.Lock()
    p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, text=True,
                         errors="replace", **popen)

    def cut() -> None:
        if name:
            kill(name)
        p.kill()

    def expire() -> None:
        late.set()
        cut()

    def read(pipe, keep) -> None:
        for line in pipe:
            keep.append(line)
            with lock:
                enough = give_up(line)
            if enough:
                cut()
                break
        for _ in pipe:                      # lo que quede: si nadie lo lee, el proceso no termina
            pass
    out, err = [], deque(maxlen=400)
    timer = threading.Timer(timeout, expire)
    timer.start()
    side = threading.Thread(target=read, args=(p.stderr, err), daemon=True)
    side.start()
    try:
        read(p.stdout, out)
        side.join(20)
        code = p.wait()
    finally:
        timer.cancel()
    return Result(-9 if late.is_set() else code, "".join(out), "".join(err), late.is_set())


def _txt(b) -> str:
    if b is None:
        return ""
    return b.decode(errors="replace") if isinstance(b, bytes) else b


def container_ip(name: str) -> str:
    r = subprocess.run([_docker(), "inspect", "-f",
                        "{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}", name],
                       capture_output=True, text=True, timeout=20)
    return (r.stdout.split() or [""])[0]


class _quiet:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return exc[0] is not None and issubclass(exc[0], (OSError, subprocess.SubprocessError))


# ---------------------------------------------------------------- terminal de los subagentes (Hermes)

# ---------------------------------------------------------------- bases de datos de los proyectos

COMPOSE = Path(__file__).resolve().parent.parent / "sandbox" / "compose.yaml"
PG = "hmi-postgres"


def _pg_admin_password() -> str:
    import secrets
    p = _state() / ("pg-admin-password" if settings.stack else "pg-admin")      # el stack lo pasa como secreto
    if not p.is_file():
        p.write_text(secrets.token_urlsafe(24))
        p.chmod(0o600)
    return p.read_text().strip()


def _psql(sql: str, db: str = "postgres", tries: int = 30) -> subprocess.CompletedProcess:
    """psql como administrador. Reintenta si el servidor no atiende (la primera vez se reinicia al inicializarse)."""
    for _ in range(tries):
        r = subprocess.run([_docker(), "exec", "-i", PG, "psql", "-U", "postgres", "-d", db, "-v", "ON_ERROR_STOP=1",
                            "-qAt"], input=sql, capture_output=True, text=True, timeout=60)
        if r.returncode == 0 or not re.search(r"connection to server|is not running|starting up|shutting down", r.stderr):
            return r
        time.sleep(1)
    return r


def ensure_postgres() -> None:
    """Levanta el Postgres compartido si no está (la primera vez crea su volumen)."""
    d = _docker()
    st = subprocess.run([d, "inspect", "-f", "{{.State.Running}}", PG], capture_output=True, text=True, timeout=20)
    if settings.stack and st.stdout.strip() != "true":
        raise SandboxError(T("el servicio postgres del stack no está corriendo (hmi doctor)"))
    if st.stdout.strip() != "true":
        env = {**os.environ, "PG_ADMIN_PASSWORD": _pg_admin_password()}
        r = subprocess.run([d, "compose", "-f", str(COMPOSE), "--profile", "db", "up", "-d", "postgres"],
                           capture_output=True, text=True, timeout=300, env=env)
        if r.returncode != 0:
            raise SandboxError(T("no pude levantar Postgres: {0}", (r.stderr or r.stdout).strip()[-300:]))
    if _psql("SELECT 1", tries=60).returncode != 0:
        raise SandboxError(T("Postgres no respondió en 60 s"))


def db_name(slug: str) -> str:
    return "p_" + re.sub(r"[^a-z0-9_]", "_", slug.lower())[:40]


_providing = threading.Lock()


def test_name(name: str) -> str:
    """La base de las pruebas de un proyecto: así nunca tocan lo que cargó la persona. Con otro principio, y no con un final,
    para que no sea la de un proyecto que se llame parecido."""
    return "t_" + name[2:]


def _database_exists(name: str) -> bool:
    return _psql(f"SELECT 1 FROM pg_database WHERE datname = '{name}'").stdout.strip() == "1"


def database(slug: str, *also: Path) -> None:
    """La base del proyecto, lista y anotada en su .env (y en `also`: la copia de una tarea en paralelo). Si ya la tiene, no
    cambia la contraseña: puede haber algo andando con esa."""
    from . import projects
    base, keys = projects.path_of(slug), ("DATABASE_URL", "DATABASE_URL_TEST")
    with _providing:
        name = db_name(slug)
        have = env_file_vars(base, keys)
        if not (len(have) == 2 and [v.rpartition("/")[2] for v in have.values()] == [name, test_name(name)] and _database_exists(name) and _database_exists(test_name(name))):
            url = ensure_database(slug)
            have = {keys[0]: url, keys[1]: url.removesuffix(name) + test_name(name)}
        for folder in (base, *also):
            now = env_file_vars(folder, keys)
            for k, v in have.items():
                if now.get(k) != v:
                    write_env_var(folder, k, v)


# Lo que HMI deja en el .env de un proyecto y pasa a sus contenedores
PROJECT_VARS = ("DATABASE_URL", "DATABASE_URL_TEST", "AI_BASE_URL", "AI_API_KEY")
AI_URL = "http://hmi:8790/ia/v1"          # mcp_server.INTERNAL_PORT: el único puerto de HMI al que llegan


def provide(slug: str) -> None:
    """Antes de trabajar en un proyecto o de prenderlo: que tenga lo suyo, la base si la lleva y la clave para la IA."""
    from . import app_ai, preview, projects
    if not enabled() or not projects.exists(slug):
        return
    base = projects.path_of(slug)
    if projects._cfg(base, "db") == "postgres":
        database(slug)
    if settings.stack and preview.config(slug).get("command"):         # con servidor: también puede usar la IA (app_ai.py)
        want = {app_ai.BASE: AI_URL, app_ai.KEY: app_ai.key_for(slug)}
        have = env_file_vars(base, app_ai.VARS)
        if have and have.get(app_ai.BASE) != AI_URL:                   # ya usaba otra, con su propia clave: es suya
            return
        for k, v in want.items():
            if have.get(k) != v:
                write_env_var(base, k, v)


def spare_database(slug: str, url: str) -> str:
    """Una base vacía de un proyecto para usarlo sin tocar sus datos (tryout.py). Se hace de nuevo cada vez."""
    name = db_name(slug)
    spare = "e_" + name[2:]
    r = _psql(f"DROP DATABASE IF EXISTS {spare} WITH (FORCE);\nCREATE DATABASE {spare} OWNER {name};\nREVOKE CONNECT, TEMPORARY ON DATABASE {spare} FROM PUBLIC;\n")
    if r.returncode != 0:
        raise SandboxError(T("no pude crear la base: {0}", r.stderr.strip()[-300:]))
    return url.rpartition("/")[0] + "/" + spare


def drop_spare(slug: str) -> None:
    if enabled():
        try:
            _psql(f"DROP DATABASE IF EXISTS e_{db_name(slug)[2:]} WITH (FORCE);\n", tries=1)
        except (SandboxError, OSError, subprocess.SubprocessError) as e:
            log.info("bases: no pude borrar la de prueba de %s: %s", slug, e)


def drop_database(slug: str) -> None:
    """La de un proyecto eliminado. Si Postgres no está, no es motivo para no poder eliminarlo."""
    if not enabled():
        return
    name = db_name(slug)
    try:
        r = _psql(f"DROP DATABASE IF EXISTS {name} WITH (FORCE);\nDROP DATABASE IF EXISTS {test_name(name)} WITH (FORCE);\nDROP ROLE IF EXISTS {name};\n", tries=3)
        problem = r.stderr.strip()[-200:] if r.returncode else ""
    except (SandboxError, OSError, subprocess.SubprocessError) as e:
        problem = str(e)
    if problem:
        log.warning("bases: no pude borrar la de %s: %s", slug, problem)


def ensure_database(slug: str) -> str:
    """Base y usuario propios del proyecto (nadie más puede entrar). Devuelve DATABASE_URL (red del equipo).
    Cada llamada le pone una contraseña nueva al usuario: la URL vigente es la última que se escribió en .env."""
    import secrets
    ensure_postgres()
    name = db_name(slug)
    pw = secrets.token_urlsafe(18)
    sql = (f"DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{name}') THEN "
           f"CREATE ROLE {name} LOGIN; END IF; END $$;\n"
           f"ALTER ROLE {name} WITH LOGIN PASSWORD '{pw}' NOSUPERUSER NOCREATEDB NOCREATEROLE;\n"
           "REVOKE CONNECT ON DATABASE postgres FROM PUBLIC;\nREVOKE CONNECT ON DATABASE template1 FROM PUBLIC;\n")
    r = _psql(sql)
    if r.returncode != 0:
        raise SandboxError(T("no pude crear el usuario de la base: {0}", r.stderr.strip()[-300:]))
    for db in (name, test_name(name)):
        if not _database_exists(db):
            r = _psql(f"CREATE DATABASE {db} OWNER {name};\nREVOKE CONNECT, TEMPORARY ON DATABASE {db} FROM PUBLIC;\n")
            if r.returncode != 0:
                raise SandboxError(T("no pude crear la base: {0}", r.stderr.strip()[-300:]))
    return f"postgres://{name}:{pw}@postgres:5432/{name}"


def write_env_var(project: Path, key: str, value: str) -> None:
    """Pone KEY=valor en el .env del proyecto (que no va a git) sin tocar las otras líneas."""
    env = project / ".env"
    if any(f.is_symlink() and not f.resolve().is_relative_to(project.resolve()) for f in (env, project / ".gitignore")):
        log.warning("%s: su .env o su .gitignore apuntan afuera del proyecto; no los toco", project.name)
        return
    lines = env.read_text().splitlines() if env.is_file() else []
    lines = [ln for ln in lines if not ln.startswith(f"{key}=")] + [f"{key}={value}"]
    env.write_text("\n".join(lines) + "\n")
    env.chmod(0o600)
    if (project / ".hmi").is_dir():           # importado: su .env ya está excluido (.git/info/exclude), su .gitignore no se toca
        return
    gi = project / ".gitignore"
    have = gi.read_text().splitlines() if gi.is_file() else []
    if ".env" not in [h.strip() for h in have]:
        gi.write_text("\n".join(have + [".env"]) + "\n")


def env_file_vars(project: Path, keys: tuple[str, ...] = ("DATABASE_URL",)) -> dict:
    out = {}
    try:
        for ln in (project / ".env").read_text().splitlines():
            k, sep, v = ln.partition("=")
            if sep and k.strip() in keys:
                out[k.strip()] = v.strip().strip("'\"")
    except OSError:
        pass
    return out
