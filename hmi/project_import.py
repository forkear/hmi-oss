"""Importar un proyecto que ya existe: desde una carpeta de esta máquina o clonando un repositorio.

Reglas (las mismas en los dos casos):
  - El original no se toca nunca. El equipo trabaja en su copia, en ~/equipo/proyectos/<slug>/.
  - La rama principal queda como la dejó su dueño: el equipo trabaja en otra (`hmi`), y se integra con git.
  - Al repositorio no entra nada de la HMI: su guía, sus notas y la vista previa viven en `.hmi/`, excluida con
    .git/info/exclude (no se le cambia el .gitignore a nadie).
  - Los .env vienen (sin ellos la app no arranca) pero nunca van a git; las claves privadas no se copian.
  - De un repositorio ajeno no se trae su configuración de git (ahí se puede hacer ejecutar código): solo los commits.

Desde una carpeta: la app corre en un contenedor que no ve la máquina. Solo ve, de lectura, la carpeta que se eligió al
instalar (HMI_IMPORT_DIR → /importar). Los contenedores de los agentes no la ven.

Lo que hay que recordar de cada importado (de dónde salió, cuál es su rama principal) vive en data/project-imports.json
y no en el proyecto: los agentes pueden escribir en su .git/config y podrían apuntarlo a otra carpeta.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shlex
import shutil
import stat
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path

from .i18n import T
from . import gitsafe, projects
from .config import settings
from .projects import ProjectError

log = logging.getLogger("hmi.import")

Step = Callable[[str], None]         # avisa en qué va: "bring" (traer el código) · "prepare" (preparar la copia)
WORK = "hmi"                         # la rama del equipo
STAGING = ".importando"              # se arma acá y recién completo pasa a ser un proyecto
REGENERATED = {"venv", ".venv", "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox",
               ".nox", ".gradle", projects.META, ".capturas"}
PRIVATE_KEY = re.compile(r"(^id_(rsa|dsa|ecdsa|ed25519)$|\.(pem|key|p12|pfx|jks|keystore)$)", re.I)
ENV_FILE = re.compile(r"^\.env(\..+)?$|^\.envrc$")
ENV_SAMPLE = re.compile(r"(example|sample|template|dist|ejemplo)$", re.I)
MAX_BYTES = 3 * 1024**3              # lo que se copia de una carpeta
MAX_FILES = 200_000
BIG_FILE = 50 * 1024**2              # suelto y sin versionar: se copia pero no entra a git
MAX_ENV = 64 * 1024
CLONE_TIMEOUT = 1200

EXCLUDE = f"""# HMI: lo suyo y lo que no tiene que subirse nunca
/{projects.META}/
/.capturas/
.venv/
node_modules/
__pycache__/
.env
.env.*
!.env.example
!.env.sample
!.env.template
!.env.dist
!.env.ejemplo
.envrc
*.pem
*.key
*.p12
*.pfx
id_rsa
id_ed25519
"""

_lock = threading.Lock()             # de a uno: puede ser pesado
_store = threading.Lock()


# ---------------------------------------------------------------- qué se importó

def _path() -> Path:
    return settings.data_dir / "project-imports.json"


def _load() -> dict:
    try:
        data = json.loads(_path().read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(data: dict) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False, sort_keys=True))
    tmp.replace(p)


def info(slug: str) -> dict | None:
    """{"from": "carpeta"|"git", "source", "base", "work", "at"} o None si el proyecto nació en la HMI."""
    rec = _load().get(slug)
    if not isinstance(rec, dict):
        return None
    return {**rec, "path": str(projects.path_of(slug)), "env": env_names(projects.path_of(slug))}


def _remember(slug: str, rec: dict) -> None:
    with _store:
        data = _load()
        data[slug] = rec
        _save(data)


def forget(slug: str) -> None:
    with _store:
        data = _load()
        if data.pop(slug, None) is not None:
            _save(data)


def seen(slug: str) -> bool:
    """¿Alguna vez se vio la app andando en la vista previa? Hasta entonces, que no arranque no es culpa de una tarea."""
    return bool((_load().get(slug) or {}).get("seen"))


def set_seen(slug: str) -> None:
    with _store:
        data = _load()
        if slug in data and not data[slug].get("seen"):
            data[slug]["seen"] = True
            _save(data)


# ---------------------------------------------------------------- la carpeta de la máquina

def _roots() -> tuple[Path, Path] | None:
    """(cómo se llama en la máquina, dónde la ve la app) o None si no hay ninguna configurada."""
    if not settings.import_dir:
        return None
    host = Path(settings.import_dir).expanduser()
    return host, Path(settings.import_mount) if settings.import_mount else host


def is_hmi(d: Path) -> bool:
    """¿Es el código de la propia HMI? No se ofrece como proyecto: el equipo terminaría cambiando el sistema en el que vive."""
    return (d / "hmi" / "app.py").is_file() and (d / "server.py").is_file()


def _already() -> dict[str, str]:
    """Carpetas que ya se importaron → su proyecto."""
    return {r["source"]: slug for slug, r in _load().items()
            if isinstance(r, dict) and r.get("from") == "carpeta" and r.get("source") and projects.exists(slug)}


def import_root() -> str:
    r = _roots()
    return str(r[0]) if r and r[1].is_dir() else ""


def resolve(text: str) -> Path:
    """La ruta que escribió la persona (como la conoce en su máquina) → dónde la ve la app. Nunca sale de la carpeta."""
    r = _roots()
    if not r or not r[1].is_dir():
        raise ProjectError(T("esta instalación no tiene una carpeta para importar: elegila con ./hmictl "
                             "importar-desde CARPETA"))
    host, mount = r
    text = (text or "").strip()
    if text.startswith("~"):                 # la ~ de la persona, no la del contenedor
        home = next((p for p in (host, *host.parents) if p.parent in (Path("/home"), Path("/Users"))), None)
        text = text.replace("~", str(home), 1) if home else text
    p = Path(text or str(host))
    try:
        rel = p.relative_to(host) if p.is_absolute() else p
    except ValueError:
        raise ProjectError(T("solo se puede importar desde {0}", host)) from None
    base = mount.resolve()
    try:
        target = (base / rel).resolve()
    except (OSError, RuntimeError, ValueError):
        raise ProjectError(T("ruta inválida")) from None
    if target != base and base not in target.parents:
        raise ProjectError(T("solo se puede importar desde {0}", host))
    if any(x.startswith(".") for x in target.relative_to(base).parts):
        raise ProjectError(T("esa es una carpeta oculta: no se importa"))
    if not target.is_dir():
        raise ProjectError(T("esa carpeta no existe"))
    return target


def _host_path(p: Path) -> str:
    host, mount = _roots()
    return str(host / p.relative_to(mount.resolve()))


def browse(text: str = "") -> dict:
    """Las carpetas que hay adentro, para elegir. Marca las que parecen un proyecto."""
    here = resolve(text)
    top = _roots()[1].resolve()
    dirs, already = [], _already()
    try:
        entries = sorted(os.scandir(here), key=lambda e: e.name.lower())
    except OSError:
        raise ProjectError(T("no puedo leer esa carpeta")) from None
    for e in entries:
        try:
            if e.name.startswith(".") or e.name in REGENERATED or not e.is_dir(follow_symlinks=False):
                continue
            d = Path(e.path)
            git = (d / ".git").exists()
            dirs.append({"name": e.name, "path": _host_path(d), "git": git, "tech": technologies(d) if git or _looks(d) else [],
                         "hmi": is_hmi(d), "slug": already.get(_host_path(d), "")})
        except OSError:
            continue
    return {"path": _host_path(here), "parent": _host_path(here.parent) if here != top else None,
            "git": (here / ".git").exists(), "tech": technologies(here), "hmi": is_hmi(here), "dirs": dirs[:300]}


def measure(src: Path, limit: float = 2.5) -> dict:
    """Cuánto se va a copiar. En una carpeta enorme corta a tiempo y dice que es más."""
    files = size = 0
    end = time.monotonic() + limit
    for base, dirs, names in os.walk(src):
        dirs[:] = [d for d in dirs if d not in REGENERATED and d != ".git"]
        for n in names:
            try:
                size += os.lstat(os.path.join(base, n)).st_size
            except OSError:
                continue
            files += 1
        if time.monotonic() > end:
            return {"files": files, "bytes": size, "more": True}
    return {"files": files, "bytes": size, "more": False}


def _looks(d: Path) -> bool:
    return any((d / n).is_file() for n in ("manage.py", "package.json", "pyproject.toml", "requirements.txt", "index.html",
                                           "app.py", "main.py", "go.mod", "composer.json", "pom.xml", "Cargo.toml"))


# ---------------------------------------------------------------- qué es y cómo se ve

def technologies(base: Path) -> list[str]:
    found = []
    kind, _ = detect(base)
    if kind:
        found.append({"django": "Django", "flask": "Flask", "fastapi": "FastAPI", "static": "Web estática"}[kind])
    for name, label in (("package.json", "Node"), ("go.mod", "Go"), ("composer.json", "PHP"), ("pom.xml", "Java"),
                        ("build.gradle", "Java"), ("Cargo.toml", "Rust"), ("Gemfile", "Ruby")):
        if (base / name).is_file() and label not in found:
            found.append(label)
    if any(base.glob("*.sln")) or any(base.glob("*.csproj")):
        found.append(".NET")
    if not found and any((base / n).is_file() for n in ("pyproject.toml", "requirements.txt", "setup.py")):
        found.append("Python")
    return found


def _read(base: Path, f: Path, n: int = 200_000) -> str:
    """Un archivo del proyecto, sin seguir enlaces que lleven afuera."""
    try:
        real = f.resolve()
        if base.resolve() not in real.parents or not real.is_file():
            return ""
        with real.open("rb") as fh:
            return fh.read(n).decode("utf-8", "replace")
    except (OSError, RuntimeError):
        return ""


def _subdirs(base: Path) -> list[Path]:
    try:
        return sorted(p for p in base.iterdir() if p.is_dir() and not p.is_symlink() and not p.name.startswith(".")
                      and p.name not in REGENERATED and not (p / "pyvenv.cfg").exists())[:60]
    except OSError:
        return []


def _setup(base: Path, sub: Path, fallback: str) -> str:
    """Prepara el entorno: .venv en la raíz con las dependencias donde el proyecto las tenga anotadas."""
    pip = ".venv/bin/pip install -q --disable-pip-version-check"
    for d in dict.fromkeys((sub, base)):
        for name in ("requirements.txt", "requirements/local.txt", "requirements/development.txt", "requirements/dev.txt",
                     "requirements/base.txt", "requirements-dev.txt"):
            if (d / name).is_file():
                return f"{projects.VENV} && {pip} -r {shlex.quote(str((d / name).relative_to(base)))}"
        if (d / "pyproject.toml").is_file():
            return f"{projects.VENV} && {pip} {shlex.quote('./' + str(d.relative_to(base)))}"
    return f"{projects.VENV} && {pip} {' '.join(shlex.quote(r) for r in fallback.split())}"


def detect(base: Path) -> tuple[str, dict | None]:
    """(tipo, configuración de la vista previa) según los archivos. ("", None) si no es uno de los que la HMI sabe ver."""
    subs = _subdirs(base)
    for d in [base, *subs]:
        if (d / "manage.py").is_file():
            m = shlex.quote(str((d / "manage.py").relative_to(base)))
            setup = _setup(base, d, projects.KINDS["django"]["requirements"])
            return "django", {"setup": f"{setup} && .venv/bin/python {m} migrate --noinput",
                              "command": f".venv/bin/python {m} runserver 127.0.0.1:$PORT", "ready_timeout": 180}
    for d in [base, *subs]:
        for name in ("main.py", "app.py", "api.py", "server.py", "__init__.py"):
            text = _read(base, d / name)
            mod = ".".join(p for p in (d / name).relative_to(base).with_suffix("").parts if p != "__init__")
            if not mod or not re.fullmatch(r"[A-Za-z_][\w.]*", mod):
                continue
            m = re.search(r"^(\w+)\s*(?::[^=\n]+)?=\s*(?:fastapi\.)?FastAPI\(", text, re.M)
            if m:
                return "fastapi", {"setup": _setup(base, base, projects.KINDS["fastapi"]["requirements"]),
                                   "command": f".venv/bin/python -m uvicorn {mod}:{m[1]} --host 127.0.0.1 --port $PORT",
                                   "ready_timeout": 180}
            if re.search(r"\bFlask\(", text):
                if d != base:                        # la app se arma en un paquete: se entra por la raíz si hay por dónde
                    mod = next((n[:-3] for n in ("app.py", "wsgi.py", "main.py", "run.py")
                                if re.search(r"^(?:app|application)\s*=", _read(base, base / n), re.M)), mod)
                return "flask", {"setup": _setup(base, base, projects.KINDS["flask"]["requirements"]),
                                 "command": f".venv/bin/python -m flask --app {mod} run --host 127.0.0.1 --port $PORT",
                                 "ready_timeout": 180}
    if (base / "package.json").is_file():        # con paso de compilación: el index.html suelto no alcanza
        return "", None
    for d in ("", "public", "www", "site", "src"):
        if (base / d / "index.html").is_file():
            return "static", {"static": d} if d else {}
    return "", None


_ROOT_APP = re.compile(r"^(?:app|application)\s*(?::[^=\n]+)?=|\b(?:Flask|FastAPI)\(", re.M)


def detect_server(base: Path) -> tuple[str, dict]:
    """La app con servidor que hay en la carpeta, o ("", {}). Con un index.html en la raíz pide una seña más (que esté
    en la raíz o entre las dependencias): una herramienta suelta en una subcarpeta no convierte una web en un servidor."""
    kind, cfg = detect(base)
    if kind not in ("django", "flask", "fastapi"):
        return "", {}
    if (base / "index.html").is_file() and not (base / "manage.py").is_file():
        deps = "\n".join(_read(base, base / n) for n in ("requirements.txt", "pyproject.toml")).lower()
        if not re.search(rf"\b{kind}\b", deps) and not any(_ROOT_APP.search(_read(base, base / n))
                                                           for n in ("app.py", "main.py", "api.py", "server.py", "wsgi.py")):
            return "", {}
    return kind, cfg or {}


def env_names(base: Path) -> list[str]:
    try:
        return sorted(p.name for p in base.iterdir()
                      if ENV_FILE.match(p.name) and not ENV_SAMPLE.search(p.name) and p.is_file())
    except OSError:
        return []


# ---------------------------------------------------------------- git del original (solo leer)

def _src_git(src: Path, *args: str, timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *gitsafe.SAFE_OPTS, "--no-optional-locks", "-C", str(src), *args], capture_output=True,
                          text=True, errors="replace", timeout=timeout, stdin=subprocess.DEVNULL,
                          env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"})


def _src_is_git(src: Path) -> bool:
    if not (src / ".git").exists():
        return False
    r = _src_git(src, "rev-parse", "--git-dir")
    if r.returncode != 0:
        if "dubious ownership" in r.stderr:
            raise ProjectError(T("esa carpeta es de otro usuario de la máquina: git no deja leerla"))
        raise ProjectError(T("esa carpeta tiene un .git que no se puede leer: ")
                           + (r.stderr.strip().splitlines() or [T("error de git")])[-1][:200])
    return True


def _uses_lfs(base: Path) -> bool:
    return "filter=lfs" in _read(base, base / ".gitattributes")


def inspect(text: str) -> dict:
    """Qué se va a importar, antes de hacerlo: no cambia nada."""
    src = resolve(text)
    if src == _roots()[1].resolve():
        raise ProjectError(T("elegí la carpeta de un proyecto, no la que los contiene a todos"))
    git = _src_is_git(src)
    out = {"path": _host_path(src), "name": src.name, "git": git, "tech": technologies(src), "env": env_names(src),
           "preview": bool(detect(src)[0]), "branch": "", "commits": 0, "pending": 0, "warnings": [],
           "size": measure(src), "slug": _already().get(_host_path(src), "")}
    if is_hmi(src):
        out["warnings"].append(T("Es el código de la HMI. Podés importarlo, pero los cambios del equipo no se aplican a la que estás usando."))
    if out["size"]["files"] > MAX_FILES or out["size"]["bytes"] > MAX_BYTES:
        out["warnings"].append(T("Es demasiado grande para importarla (más de {0} GB o {1} archivos).", MAX_BYTES // 1024**3, MAX_FILES))
    if git:
        out["branch"] = _src_git(src, "symbolic-ref", "--short", "-q", "HEAD").stdout.strip()
        n = _src_git(src, "rev-list", "--count", "HEAD").stdout.strip()
        out["commits"] = int(n) if n.isdigit() else 0
        st = _src_git(src, "status", "--porcelain", timeout=120)
        out["pending"] = len([ln for ln in st.stdout.splitlines() if ln.strip() and not (     # los .env no van a git
            ln.startswith("??") and ENV_FILE.match(Path(ln[3:].strip('"')).name))])
        tracked = [f for f in _src_git(src, "ls-files", "-z").stdout.split("\0")
                   if ENV_FILE.match(Path(f).name) and not ENV_SAMPLE.search(Path(f).name)]
        if tracked:
            out["warnings"].append(T("{0} ya está dentro de tu repositorio: conviene sacarlo de git.", ', '.join(tracked[:3])))
    if _uses_lfs(src):
        out["warnings"].append(T("Usa Git LFS: todavía no se puede importar desde la carpeta."))
    if (src / ".gitmodules").is_file():
        out["warnings"].append(T("Tiene submódulos de git: no se importan (quedan vacíos)."))
    return out


# ---------------------------------------------------------------- armar la copia

def _g(path: Path, *args: str, check: bool = True, timeout: int = 600) -> str:
    r = subprocess.run(projects._gitcmd(path, *args), capture_output=True, text=True, errors="replace", timeout=timeout,
                       stdin=subprocess.DEVNULL)
    if check and r.returncode != 0:
        raise ProjectError("git: " + ((r.stderr or r.stdout).strip().splitlines() or [T("falló")])[-1][:300])
    return r.stdout


def _free(name: str) -> str:
    return projects.free_slug(projects.clean_name(name))


def _stage(slug: str) -> Path:
    d = projects.root() / STAGING / slug
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True)
    r = subprocess.run(["git", *gitsafe.SAFE_OPTS, "init", "-q", "-b", "importando", str(d)], capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        raise ProjectError(T("no pude crear el repositorio"))
    ex = d / ".git" / "info" / "exclude"
    ex.parent.mkdir(exist_ok=True)
    ex.write_text(EXCLUDE)
    return d


def _overlay(src: Path, dest: Path, with_env: bool) -> dict:
    """Lo que hay en la carpeta (también lo que no se guardó en git) encima de la copia limpia."""
    index = {}
    for rec in _g(dest, "ls-files", "-s", "-z").split("\0"):
        if "\t" in rec:
            head, name = rec.split("\t", 1)
            index[name] = head.split()[0]
    links = {n for n, mode in index.items() if mode == "160000"}
    rep = {"files": 0, "bytes": 0, "skipped": [], "keys": [], "big": []}
    stack = [""]
    while stack:
        rel = stack.pop()
        try:
            entries = list(os.scandir(src / rel))
        except OSError:
            rep["skipped"].append(rel or ".")
            continue
        for e in entries:
            name = f"{rel}/{e.name}" if rel else e.name
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                rep["skipped"].append(name)
                continue
            if stat.S_ISDIR(st.st_mode):
                d = Path(e.path)
                if e.name == ".git" or e.name in REGENERATED or name in links or (d / "pyvenv.cfg").exists():
                    continue
                if (d / ".git").exists():                  # otro repositorio adentro: no es de este proyecto
                    rep["skipped"].append(name + "/")
                    continue
                stack.append(name)
                continue
            if e.name == ".git" or name in index and index[name] == "120000":
                continue
            if stat.S_ISLNK(st.st_mode):
                target = Path(e.path).resolve()
                if src not in target.parents:              # llevaría afuera del proyecto
                    rep["skipped"].append(name)
                    continue
                link = os.readlink(e.path)
                if os.path.isabs(link):
                    rep["skipped"].append(name)
                    continue
                (dest / name).parent.mkdir(parents=True, exist_ok=True)
                (dest / name).unlink(missing_ok=True)
                os.symlink(link, dest / name)
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            if name not in index:
                if PRIVATE_KEY.search(e.name):
                    rep["keys"].append(name)
                    continue
                if not with_env and ENV_FILE.match(e.name) and not ENV_SAMPLE.search(e.name):
                    continue
                if st.st_size > BIG_FILE:
                    rep["big"].append(name)
            rep["files"] += 1
            rep["bytes"] += st.st_size
            if rep["files"] > MAX_FILES or rep["bytes"] > MAX_BYTES:
                raise ProjectError(T("la carpeta es demasiado grande para importarla (más de {0} GB o {1} archivos): sacá "
                                     "datos pesados o cloná el repositorio", MAX_BYTES // 1024**3, MAX_FILES))
            to = dest / name
            _no_links(dest, to.parent)
            to.parent.mkdir(parents=True, exist_ok=True)
            if to.is_symlink():
                to.unlink()
            try:
                shutil.copy2(e.path, to, follow_symlinks=False)
            except PermissionError:
                rep["skipped"].append(name)
                continue
            to.chmod((to.stat().st_mode | 0o600) & 0o777)
            if ENV_FILE.match(e.name):
                to.chmod(0o600)
    for name, mode in index.items():                       # lo que borró sin guardar en git
        if mode != "160000" and not os.path.lexists(src / name) and not set(Path(name).parts) & REGENERATED:
            (dest / name).unlink(missing_ok=True)
    if rep["big"]:
        with (dest / ".git" / "info" / "exclude").open("a") as f:
            f.write("".join("/" + re.sub(r"([\\*?\[\]!# ])", r"\\\1", n) + "\n" for n in rep["big"]))
    return rep


def _no_links(base: Path, d: Path) -> None:
    """Que ninguna carpeta del camino sea un enlace (se escribiría afuera de la copia)."""
    while d != base:
        if d.is_symlink():
            raise ProjectError(T("«{0}» es un enlace en el repositorio y una carpeta en tu copia: no se importa", d.relative_to(base)))
        d = d.parent


def _work_branch(dest: Path) -> str:
    have = set(_g(dest, "for-each-ref", "--format=%(refname:lstrip=2)", "refs/heads").split())
    have |= {b.split("/", 1)[-1] for b in _g(dest, "for-each-ref", "--format=%(refname:lstrip=2)", "refs/remotes").split()}
    return next(n for n in (WORK, *(f"{WORK}-{i}" for i in range(2, 100))) if n not in have)


GUIDE = """# {name}

{objective}

## Para el equipo
- Proyecto importado: ya tenía su código, su historia y su forma de trabajar. Seguí SUS convenciones, aunque vos lo harías distinto.
- Este archivo y {meta}/NOTAS.md son de la HMI: no forman parte del repositorio del proyecto.
- El estado, el mapa del código y cómo se prueba están en {meta}/NOTAS.md: leelo antes de empezar y actualizalo al terminar.
- No modifiques este archivo: lo mantiene el usuario.
- El equipo trabaja en la rama `{work}`. La principal (`{base}`) la maneja el usuario: no la toques.
- No hace falta hacer commits: el sistema hace uno al cerrar cada tarea.

## Tecnología
{tech}
"""

NOTES = """# Notas de {name}

## Estado
Recién importado: el código es el que ya existía.

## Mapa del código
(Lo completa quien haga el reconocimiento: qué hay en cada carpeta y dónde se toca cada cosa.)

## Cómo se corre y cómo se prueba
(Comandos reales, probados.)

## Convenciones
(Las que usa el proyecto: estilo, nombres, idioma, tests, migraciones.)

## Avances
"""


def _first_paragraph(base: Path) -> str:
    for n in ("README.md", "readme.md", "README.rst", "README.txt", "README"):
        for block in re.split(r"\n\s*\n", _read(base, base / n, 20_000)):
            b = re.sub(r"\s+", " ", re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", block)).strip()
            if len(b) > 30 and not re.match(r"[#<=\-*`|\[]", b):
                return b[:400]
    return ""


def _finish(dest: Path, slug: str, name: str, base_branch: str, objective: str, rec: dict) -> dict:
    """Lo de la HMI (en .hmi/, con su propio git), la rama del equipo y, recién ahí, el proyecto a la vista."""
    if (dest / projects.META).exists() or (dest / projects.META).is_symlink():
        raise ProjectError(T("el proyecto ya tiene una carpeta {0}: la HMI usa ese nombre", projects.META))
    work = _work_branch(dest)
    _g(dest, "switch", "-q", "-c", work)
    if _g(dest, "status", "--porcelain").strip():
        _g(dest, "add", "-A")
        _g(dest, "commit", "-q", "-m", "Cambios sin guardar al momento de importar")
    kind, preview = detect(dest)
    m = dest / projects.META
    m.mkdir()
    objective = (objective or "").strip()[:1000] or _first_paragraph(dest) or "(Describir el objetivo del proyecto.)"
    if objective.startswith("#"):
        objective = objective.lstrip("# ")
    (m / projects.AGENTS).write_text(GUIDE.format(name=name, objective=objective, meta=projects.META, work=work,
                                                  base=base_branch, tech=", ".join(technologies(dest)) or "(por reconocer)"))
    (m / projects.NOTES).write_text(NOTES.format(name=name))
    if preview:
        (m / "preview.json").write_text(json.dumps(preview, indent=2, ensure_ascii=False) + "\n")
    subprocess.run(["git", *gitsafe.SAFE_OPTS, "init", "-q", "-b", "main", str(m)], capture_output=True, timeout=30, check=True)
    _g(m, "add", "-A")
    _g(m, "commit", "-q", "-m", "Proyecto importado")
    if kind:
        projects._set_cfg(dest, "kind", kind)
    final = projects.path_of(slug)
    if final.exists():
        raise ProjectError(T("ya existe el proyecto «{0}»", slug))
    rec = {**rec, "base": base_branch, "work": work, "at": int(time.time())}
    _remember(slug, rec)
    try:
        dest.rename(final)
    except OSError:
        forget(slug)
        raise
    log.info("proyecto %s importado (%s), rama %s sobre %s", slug, rec["from"], work, base_branch)
    return {"slug": slug, "name": name, "path": str(final), "kind": kind, "preview": bool(kind), "tech": technologies(final), **rec}


def _name(text: str, default: str) -> str:
    return (re.sub(r"[\s#]+", " ", text or "").strip() or default)[:80]


def import_folder(text: str, name: str = "", objective: str = "", with_env: bool = True, step: Step = lambda s: None) -> dict:
    """Copia una carpeta de esta máquina (con su historial y también lo que no se guardó en git)."""
    src = resolve(text)
    if src == _roots()[1].resolve():
        raise ProjectError(T("elegí la carpeta de un proyecto, no la que los contiene a todos"))
    name = _name(name, src.name)
    slug = _free(name)
    if not _lock.acquire(blocking=False):
        raise ProjectError(T("ya se está importando otro proyecto: esperá a que termine"))
    try:
        step("bring")
        git = _src_is_git(src)
        if _uses_lfs(src):
            raise ProjectError(T("el proyecto usa Git LFS: todavía no se puede importar desde la carpeta"))
        dest = _stage(slug)
        head = _src_git(src, "rev-parse", "--verify", "-q", "HEAD").stdout.strip() if git else ""
        base = (_src_git(src, "symbolic-ref", "--short", "-q", "HEAD").stdout.strip() if git else "") or "main"
        if head:
            _g(dest, "fetch", "-q", "--update-shallow", "--no-recurse-submodules", str(src), "+refs/heads/*:refs/heads/*",
               "+refs/tags/*:refs/tags/*", "+HEAD:refs/hmi/head", timeout=CLONE_TIMEOUT)
            if _src_git(src, "config", "--local", "--get", "core.autocrlf").stdout.strip() == "true":
                _g(dest, "config", "core.autocrlf", "input")
            if base in _g(dest, "for-each-ref", "--format=%(refname:lstrip=2)", "refs/heads").split("\n"):
                _g(dest, "switch", "-q", base)
            else:                                          # estaba parado en un commit suelto
                _g(dest, "switch", "-q", "-C", base, "refs/hmi/head")
            _g(dest, "update-ref", "-d", "refs/hmi/head")
            url = _src_git(src, "remote", "get-url", "origin").stdout.strip()
            if projects.REMOTE_URL.match(url):             # con una clave adentro de la dirección no pasa: no se copia
                _g(dest, "remote", "add", "origin", url)
        rep = _overlay(src, dest, with_env)
        if not head:
            gi = dest / ".gitignore"
            if not gi.exists() and not gi.is_symlink():
                gi.write_text(projects.GITIGNORE + projects.GITIGNORE_BACKEND + "*.log\n")
            _g(dest, "symbolic-ref", "HEAD", f"refs/heads/{base}")
            _g(dest, "add", "-A")
            _g(dest, "commit", "-q", "--allow-empty", "-m", "Estado al importar")
        step("prepare")
        r = _finish(dest, slug, name, base, objective, {"from": "carpeta", "source": _host_path(src), "git": bool(head)})
        return {**r, "report": rep}
    except (OSError, subprocess.SubprocessError, gitsafe.UnsafeRepo) as e:
        log.exception("importar %s", slug)
        raise ProjectError(T("no pude copiar la carpeta ({0})", type(e).__name__)) from None
    finally:
        shutil.rmtree(projects.root() / STAGING / slug, ignore_errors=True)
        _lock.release()


def repo_name(url: str) -> str:
    return re.sub(r"\.git$", "", re.split(r"[/:]", (url or "").strip().rstrip("/"))[-1])


def clean_url(url: str) -> str:
    """La dirección como la copia la gente (del navegador, sin https, con /tree/main…) → la que entiende git."""
    url = (url or "").strip()
    if re.match(r"^(www\.)?(github|gitlab|bitbucket|codeberg)\.(com|org)/", url, re.I):
        url = "https://" + url
    m = re.match(r"^https?://(?:www\.)?(github\.com|codeberg\.org)/([\w.-]+)/([\w.-]+)(?:[/?#].*)?$", url, re.I)
    url = f"https://{m[1].lower()}/{m[2]}/{m[3]}" if m else url
    if re.match(r"^https://[^/]*@", url):
        raise ProjectError(T("la dirección trae una clave adentro: ponela sin clave y cargá el token en su campo"))
    if not projects.REMOTE_URL.match(url):
        raise ProjectError(T("no reconozco esa dirección: usá https://github.com/usuario/repo.git o "
                             "git@github.com:usuario/repo.git"))
    return url


def _waiting(url: str) -> str:
    """Dónde se guarda la clave de una dirección mientras no hay proyecto: no depende del nombre, que se elige después."""
    return "importar-" + hashlib.sha256(url.encode()).hexdigest()[:12]


def _adopt_key(url: str, slug: str) -> None:
    """La clave que se generó para esa dirección pasa a ser la del proyecto."""
    src, dest = projects.keys_dir(_waiting(url)), projects.keys_dir(slug)
    if (src / "id_ed25519").is_file():
        dest.mkdir(mode=0o700, parents=True, exist_ok=True)
        for f in ("id_ed25519", "id_ed25519.pub"):
            shutil.copy2(src / f, dest / f)


def check(url: str, token: str = "") -> dict:
    """¿Se puede entrar a ese repositorio? No trae nada: solo pregunta. `need`: lo que falta para entrar (token o key)."""
    url = clean_url(url)
    slug = _waiting(url)
    https = url.startswith("https://")
    try:
        if token and https:
            projects.set_token(slug, token, pending=True)
        dest = _stage(slug)
        _g(dest, "remote", "add", "origin", url)
        r = projects._remote_git(dest, "ls-remote", "--symref", "origin", "HEAD", "refs/heads/*", timeout=40)
    except subprocess.TimeoutExpired:
        raise ProjectError(T("el servidor tardó demasiado en responder")) from None
    except (OSError, subprocess.SubprocessError) as e:
        raise ProjectError(T("no pude consultarlo ({0})", type(e).__name__)) from None
    finally:
        (projects.keys_dir(slug) / "token").unlink(missing_ok=True)
        shutil.rmtree(projects.root() / STAGING / slug, ignore_errors=True)
    if r.returncode != 0:
        text = r.stderr or ""
        if https and re.search(r"Authentication failed|could not read Username|error: 40[13]|not found", text, re.I):
            return {"ok": False, "url": url, "need": "token", "message":
                    T("Con ese token no se puede entrar: puede haber vencido o no tener permiso sobre este repositorio.") if token else
                    T("No se puede entrar: o es privado, o la dirección no es esa. Si es privado, hace falta un token.")}
        if not https and "Permission denied" in text:
            return {"ok": False, "url": url, "need": "key", "message": T("El servidor todavía no acepta la clave de este proyecto.")}
        raise ProjectError(projects._remote_error(r))
    heads = re.findall(r"\srefs/heads/(\S+)$", r.stdout, re.M)
    if not heads:
        raise ProjectError(T("ese repositorio está vacío: creá un proyecto nuevo y poné ahí su dirección"))
    m = re.search(r"^ref: refs/heads/(\S+)\s+HEAD", r.stdout, re.M)
    return {"ok": True, "url": url, "name": repo_name(url), "branches": len(heads),
            "branch": m[1] if m and m[1] in heads else next((b for b in ("main", "master") if b in heads), heads[0])}


def clone_key(url: str) -> dict:
    """La clave SSH del proyecto que se va a clonar: se carga en el repositorio antes de importarlo."""
    url = clean_url(url)
    slug = _waiting(url)
    return {"key": projects.public_key(slug) or projects.generate_key(slug, pending=True),
            "service": projects.service_of(url)}


def import_clone(url: str, name: str = "", objective: str = "", token: str = "", env: str = "", step: Step = lambda s: None) -> dict:
    """Clona un repositorio (https con token si es privado, o ssh con la clave del proyecto)."""
    url = clean_url(url)
    if len(env) > MAX_ENV:
        raise ProjectError(T("ese .env es demasiado grande"))
    name = _name(name, repo_name(url))
    slug = _free(name)
    if not _lock.acquire(blocking=False):
        raise ProjectError(T("ya se está importando otro proyecto: esperá a que termine"))
    done = False
    try:
        step("bring")
        if token:
            projects.set_token(slug, token, pending=True)
        _adopt_key(url, slug)
        dest = _stage(slug)
        _g(dest, "remote", "add", "origin", url)
        r = projects._remote_git(dest, "ls-remote", "--symref", "origin", "HEAD", timeout=60)
        if r.returncode != 0:
            raise ProjectError(projects._remote_error(r))
        m = re.search(r"^ref: refs/heads/(\S+)\s+HEAD", r.stdout, re.M)
        r = projects._remote_git(dest, "fetch", "-q", "--tags", "--no-recurse-submodules", "origin", timeout=CLONE_TIMEOUT)
        if r.returncode != 0:
            raise ProjectError(projects._remote_error(r))
        heads = [b.removeprefix("origin/") for b in _g(dest, "for-each-ref", "--format=%(refname:lstrip=2)", "refs/remotes/origin").split()]
        if not heads:
            raise ProjectError(T("ese repositorio está vacío: creá un proyecto nuevo y poné ahí su dirección"))
        base = m[1] if m and m[1] in heads else next((b for b in ("main", "master") if b in heads), heads[0])
        _g(dest, "switch", "-q", "-c", base, "--track", f"origin/{base}")
        if env.strip():
            _write_env(dest, env)
        step("prepare")
        out = _finish(dest, slug, name, base, objective, {"from": "git", "source": url, "git": True})
        done = True
        shutil.rmtree(projects.keys_dir(_waiting(url)), ignore_errors=True)
        warn = [T("Usa Git LFS: los archivos grandes quedan como punteros.")] if _uses_lfs(projects.path_of(slug)) else []
        return {**out, "report": {"warnings": warn}}
    except subprocess.TimeoutExpired:
        raise ProjectError(T("el servidor tardó demasiado en responder")) from None
    except (OSError, subprocess.SubprocessError, gitsafe.UnsafeRepo) as e:
        log.exception("clonar %s", slug)
        raise ProjectError(T("no pude clonarlo ({0})", type(e).__name__)) from None
    finally:
        shutil.rmtree(projects.root() / STAGING / slug, ignore_errors=True)
        if not done:                                       # la clave SSH de la dirección se conserva para reintentar; lo demás no
            shutil.rmtree(projects.keys_dir(slug), ignore_errors=True)
        _lock.release()


# ---------------------------------------------------------------- después de importar

def _write_env(base: Path, text: str) -> None:
    f = base / ".env"
    if f.is_symlink():
        f.unlink()
    fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(text.replace("\r\n", "\n").rstrip("\n") + "\n")
    f.chmod(0o600)


def set_env(slug: str, text: str) -> None:
    """Reemplaza el .env de la copia del equipo (nunca va a git ni se vuelve a mostrar)."""
    if not info(slug):
        raise ProjectError(T("ese proyecto no es importado"))
    if not text.strip() or len(text) > MAX_ENV:
        raise ProjectError(T("pegá el contenido del .env"))
    base = projects.path_of(slug)
    if projects._git(base, "ls-files", "--", ".env", check=False).strip():
        raise ProjectError(T("el .env de este proyecto está dentro de git: sacalo de ahí antes de cargar otro"))
    _write_env(base, text)


def sync(slug: str) -> str:
    """Trae a la rama del equipo lo nuevo de la rama principal del original. Si choca, no deja nada a medias."""
    rec = info(slug)
    if not rec:
        raise ProjectError(T("ese proyecto no es importado"))
    path, base, work = projects.path_of(slug), rec["base"], rec["work"]
    st = projects.git_state(slug)
    if st["branch"] != work:
        raise ProjectError(T("el proyecto no está en la rama «{0}»", work))
    if st["dirty"]:
        raise ProjectError(T("hay cambios sin guardar en la copia: probá cuando termine la tarea"))
    try:
        if rec["from"] == "carpeta":
            src = resolve(rec["source"])
            if not _src_is_git(src):
                raise ProjectError(T("tu carpeta no usa git: no hay de dónde traer lo nuevo"))
            _g(path, "fetch", "-q", "--update-shallow", "--no-recurse-submodules", str(src),
               f"+refs/heads/{base}:refs/heads/{base}", timeout=CLONE_TIMEOUT)
        else:
            r = projects._remote_git(path, "fetch", "-q", "--no-recurse-submodules", "origin",
                                     f"+refs/heads/{base}:refs/remotes/origin/{base}", timeout=300)
            if r.returncode != 0:
                raise ProjectError(projects._remote_error(r))
            _g(path, "update-ref", f"refs/heads/{base}", f"refs/remotes/origin/{base}")
    except subprocess.TimeoutExpired:
        raise ProjectError(T("tardó demasiado en responder")) from None
    n = _g(path, "rev-list", "--count", f"HEAD..refs/heads/{base}").strip()
    if n == "0":
        return T("ya tenía todo lo de {0}", base)
    r = subprocess.run(projects._gitcmd(path, "merge", "-q", "--no-edit", "-m", f"Trae lo nuevo de {base}", f"refs/heads/{base}"),
                       capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL)
    if r.returncode != 0:
        files = _g(path, "diff", "--name-only", "--diff-filter=U", check=False).split("\n")
        _g(path, "merge", "--abort", check=False)
        raise ProjectError(T("lo nuevo de {0} choca con lo del equipo en ", base) + (", ".join(f for f in files[:6] if f) or T("algunos archivos"))
                           + T(": no se tocó nada. Pedile a un agente que lo integre o hacelo a mano"))
    return T("traje {0} {1} de {2}", n, T("cambio") if n == "1" else T("cambios"), base)


def for_branch(base: Path, wt: Path) -> None:
    """La copia de una tarea en paralelo (git worktree) no trae lo que git ignora: la guía de la HMI y los .env."""
    own = projects.meta(base)
    if own == base:
        from . import sandbox
        if sandbox.env_file_vars(base, sandbox.PROJECT_VARS) and not (base / ".env").is_symlink() and not os.path.lexists(wt / ".env"):
            shutil.copy2(base / ".env", wt / ".env")          # la dirección de su base
        return
    shutil.copytree(own, wt / projects.META, ignore=shutil.ignore_patterns(".git"), dirs_exist_ok=True)
    for n in env_names(base):
        if not os.path.lexists(wt / n) and not (base / n).is_symlink():
            shutil.copy2(base / n, wt / n)


def notes_back(base: Path, wt: Path, before: str) -> None:
    """Lo que la tarea en paralelo agregó a las notas vuelve a las del proyecto (que otra pudo haber tocado mientras)."""
    own = projects.meta(base)
    if own == base:
        return
    try:
        new = (wt / projects.META / projects.NOTES).read_text(errors="replace")
        cur = (own / projects.NOTES).read_text(errors="replace")
    except OSError:
        return
    if new == before:
        return
    if cur == before:
        (own / projects.NOTES).write_text(new)
    else:
        old = set(before.splitlines())
        added = [ln for ln in new.splitlines() if ln.strip() and ln not in old]
        if added:
            (own / projects.NOTES).write_text(cur.rstrip("\n") + "\n" + "\n".join(added) + "\n")


# ---------------------------------------------------------------- el equipo arranca

LEARN_TITLE = "Conocer el proyecto"
LEARN = """Primer contacto con un proyecto que ya existía. NO cambies nada del código: solo entenderlo y dejarlo escrito para el resto del equipo.

1. Leé el README, su AGENTS.md / CLAUDE.md / CONTRIBUTING.md si los tiene, las dependencias y la estructura de carpetas. No leas archivo por archivo: mirá los puntos de entrada y dos o tres módulos representativos.
2. Averiguá cómo se instala, cómo se corre y cómo se testea, y probá esos comandos (entorno en `.venv`, que no va a git). Anotá si los tests pasan hoy, y cuáles ya fallan.
3. Completá `.hmi/NOTAS.md` (es lo único que se escribe): Estado, Mapa del código (carpeta → para qué sirve y dónde se toca cada cosa), Cómo se corre y cómo se prueba (comandos exactos que probaste), Convenciones (estilo, nombres, idioma, tests, migraciones, ramas y mensajes de commit). Corto y concreto: menos de 120 renglones.
4. Si `.hmi/preview.json` no arranca la app, corregí sus comandos `setup` y `command` (la app tiene que escuchar en 127.0.0.1 y en el puerto `$PORT`).

No copies valores de los .env. Tu respuesta final: qué es el proyecto, en qué estado está, si los tests pasan y qué riesgos o cosas raras viste."""


def cloud_agents() -> list[str]:
    """Agentes que programan con un modelo de internet: el código de sus tareas sale de la casa."""
    from .nodes import agent_node, outside
    from .team_actions import existing_profiles
    out = []
    for a in sorted(existing_profiles()):
        try:
            url = agent_node(a)["url"]
            if not url or outside(url):
                out.append(a)
        except Exception:  # noqa: BLE001 — sin configuración legible, no se sabe: no se marca
            continue
    return out


async def start_team(slug: str, agents: list[str], learn: bool = True) -> str:
    """Quiénes trabajan en él y, si se pidió, la primera tarea: conocerlo. Devuelve quién la hace ("" si nadie)."""
    import asyncio
    from . import members, team_actions
    from .worker import READ_ONLY_ROLES
    crew = await asyncio.to_thread(members.set_members, slug, agents)
    if not learn or not crew:
        return ""
    roles = {a: team_actions.stored_role(a) or "" for a in crew}
    can = [a for a in crew if roles[a] not in READ_ONLY_ROLES and roles[a] != "vision"]
    if not can:
        return ""
    who = next((a for a in can if roles[a] == "dev"), can[0])
    await team_actions.assign_task(who, T(LEARN_TITLE), LEARN, project=slug)
    return who
