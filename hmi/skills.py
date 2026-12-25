"""Skills: instrucciones que se le suman al agente principal (Hermes) y a los que programan (OpenCode).

  - Las que instala una persona viven en data/skills/<nombre>/ y su estado en data/skills.json. Nacen apagadas: para
    prenderlas, un Dueño ve el análisis (skill_check.py) y las aprueba. Se aprueba ese contenido exacto (su huella): si
    después cambia algo, queda apagada hasta aprobarla de nuevo.
  - Agente principal: las prendidas se copian a la carpeta de skills de su Hermes. Las que ya trae Hermes se apagan con
    su propia lista (`skills.disabled` en config.yaml). `equipo` no se puede apagar: sin ella no sabe repartir tareas (ni `hermes-agent`, que Hermes exige).
  - Los que programan: cada tarea recibe una copia recién comprobada, de solo lectura, de las que tocan en su proyecto (lo
    general, más lo que ese proyecto cambió), y OpenCode tiene prohibidas todas las demás. Eso incluye las que vengan
    adentro del proyecto (`.opencode/skills`, `.claude/skills`…): se aprueban aparte, y si una se llama igual que una
    instalada se usa la instalada, con un nombre propio en esa tarea (OpenCode, por el nombre, usaría la del proyecto).
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import os
import re
import secrets
import shutil
import stat
import subprocess
import threading
import time
import zipfile
from pathlib import Path

import yaml

from . import skill_check
from .config import settings
from .i18n import T

log = logging.getLogger("hmi.skills")

NAME = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
FIXED = {"equipo", "hermes-agent"}            # del agente principal, siempre prendidas (la segunda la exige Hermes)
RESERVED = {*FIXED, "customize-opencode"}
MAIN_FOLDER = "instaladas"                    # dentro de la carpeta de skills de Hermes
OWN_DIRS = (".opencode/skill", ".opencode/skills", ".claude/skills", ".agents/skills")
MAX_FILES, MAX_SIZE, MAX_TEXT, MAX_PACK = 200, 5_000_000, 200_000, 60
MAX_ZIP, MAX_OPEN = 10_000_000, 60_000_000
STAGE_FOR = 3600
_lock = threading.RLock()


class SkillError(Exception):
    pass


def _lib() -> Path:
    return settings.data_dir / "skills"


def _stage_dir() -> Path:
    return settings.data_dir / "skills-staging"


def _state_file() -> Path:
    return settings.data_dir / "skills.json"


def _load() -> dict:
    try:
        d = json.loads(_state_file().read_text())
    except FileNotFoundError:
        d = {}
    except (OSError, ValueError):
        log.exception("skills.json no se puede leer: todas quedan apagadas")
        d = {}
    return {"skills": d.get("skills") or {}, "projects": d.get("projects") or {}}


def _save(d: dict) -> None:
    f = _state_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1))
    tmp.replace(f)


# ---------------------------------------------------------------- leer una skill

def parse(text: str) -> tuple[str, str, str]:
    """(nombre, descripción, cuerpo) de un SKILL.md. Sin encabezado, nombre y descripción vienen vacíos."""
    m = re.match(r"\ufeff?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(\r?\n|$)", text, re.S)
    if not m:
        return "", "", text
    try:
        d = yaml.safe_load(m[1])
    except yaml.YAMLError:
        d = {k: v.strip().strip("\"'") for k, v in re.findall(r"^(name|description):[ \t]*(.+)$", m[1], re.M)}
    d = d if isinstance(d, dict) else {}
    return str(d.get("name") or "").strip(), re.sub(r"\s+", " ", str(d.get("description") or "")).strip(), text[m.end():]


def slug(text: str) -> str:
    from .projects import slugify
    try:
        return slugify(text)[:64].strip("-")
    except Exception:  # noqa: BLE001 — un nombre sin letras
        return ""


def digest(folder: Path) -> str:
    """La huella del contenido: cambia si cambia, se agrega o se saca un archivo. "" = no está o tiene algo raro."""
    if not (folder / "SKILL.md").is_file():
        return ""
    out = hashlib.sha256()
    try:
        for p in sorted(folder.rglob("*"), key=lambda p: p.relative_to(folder).as_posix()):
            if p.is_symlink():
                return ""
            if p.is_file():
                raw = p.read_bytes()
                out.update(f"{p.relative_to(folder).as_posix()}\0{len(raw)}\0".encode() + raw)
    except OSError:
        return ""
    return out.hexdigest()


def _normal(folder: Path, default: str) -> tuple[str, str]:
    """Deja el SKILL.md como lo piden OpenCode y Hermes (nombre en minúsculas y descripción). Devuelve los dos."""
    f = folder / "SKILL.md"
    text = skill_check.text_of(f)
    if text is None or len(text) > MAX_TEXT:
        raise SkillError(T("el SKILL.md de {0} no es un texto o es demasiado largo", default))
    name, desc, body = parse(text)
    ok = NAME.fullmatch(name) and len(name) <= 64
    good = name if ok else slug(name or default)
    if not good:
        raise SkillError(T("no pude sacarle un nombre a {0}", default))
    if not desc:                                                       # un .md común: su primer renglón la describe
        desc = next((re.sub(r"^[#>*\-\s]+", "", ln).strip() for ln in body.splitlines() if re.sub(r"^[#>*\-\s]+", "", ln).strip()), "")[:300]
        if not desc:
            raise SkillError(T("{0} está vacía", default))
    if not ok or not parse(text)[1]:
        f.write_text(compose(good, desc, body, text))
    return good, desc


def compose(name: str, desc: str, body: str, before: str = "") -> str:
    """Un SKILL.md. De `before` conserva lo demás de su encabezado (licencia, metadatos)."""
    extra = {}
    m = re.match(r"\ufeff?---[ \t]*\r?\n(.*?)\r?\n---", before, re.S)
    if m:
        try:
            got = yaml.safe_load(m[1])
            extra = {k: v for k, v in got.items() if k not in ("name", "description")} if isinstance(got, dict) else {}
        except yaml.YAMLError:
            pass
    return f"---\n{yaml.safe_dump({'name': name, 'description': desc, **extra}, allow_unicode=True, sort_keys=False, width=10_000)}---\n\n{body.strip()}\n"


# ---------------------------------------------------------------- traer: zip, archivo .md, repositorio

def _clean_stage() -> None:
    for d in _stage_dir().glob("*"):
        if time.time() - d.stat().st_mtime > STAGE_FOR:
            shutil.rmtree(d, ignore_errors=True)


def _unzip(raw: bytes, dest: Path) -> None:
    try:
        z = zipfile.ZipFile(io.BytesIO(raw))
        items = [i for i in z.infolist() if not i.is_dir()]
    except (zipfile.BadZipFile, ValueError, NotImplementedError):
        raise SkillError(T("no es un .zip que se pueda abrir")) from None
    if len(items) > 20_000 or sum(i.file_size for i in items) > MAX_OPEN:
        raise SkillError(T("es demasiado grande para ser un paquete de skills"))
    total = 0
    for i in items:
        parts = Path(i.filename.replace("\\", "/")).parts
        if i.filename.startswith(("/", "\\")) or ".." in parts or any(":" in p for p in parts) or "__MACOSX" in parts or stat.S_ISLNK(i.external_attr >> 16):
            continue                       # nada fuera de su carpeta, ni enlaces
        try:
            with z.open(i) as f:
                data = f.read(MAX_OPEN - total + 1)
        except (RuntimeError, zipfile.BadZipFile, NotImplementedError):
            raise SkillError(T("ese .zip está dañado o tiene contraseña")) from None
        total += len(data)
        if total > MAX_OPEN:
            raise SkillError(T("es demasiado grande para ser un paquete de skills"))
        p = dest.joinpath(*parts)
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
        except OSError:
            continue


def _collect(raw_dir: Path, stage: Path, source: dict, default: str) -> dict:
    """Busca los SKILL.md y deja cada skill, ordenada, en la sala de espera. Todavía no se instala nada."""
    (stage / "ok").mkdir(parents=True, exist_ok=True)
    found = sorted((p for p in raw_dir.rglob("SKILL.md") if p.is_file()), key=lambda p: (len(p.parts), str(p)))
    if not found:
        raise SkillError(T("ahí no hay ninguna skill: cada una es una carpeta con un archivo SKILL.md"))
    out, skipped, have = [], [], _load()["skills"]
    tops = [f.parent for f in found]
    for f in found[:MAX_PACK]:
        src = f.parent
        label = src.name if src != raw_dir else default
        inner = [t for t in tops if t != src and src in t.parents]                 # las que están adentro van aparte
        files = [p for p in skill_check.files_of(src) if not any(t in p.parents for t in inner) and ".git" not in p.relative_to(src).parts]
        try:
            if len(files) > MAX_FILES or sum(p.stat().st_size for p in files) > MAX_SIZE:
                raise SkillError(T("{0} es demasiado grande", label))
            tmp = stage / "tmp"
            shutil.rmtree(tmp, ignore_errors=True)
            for p in files:
                to = tmp / p.relative_to(src)
                to.parent.mkdir(parents=True, exist_ok=True)
                to.write_bytes(p.read_bytes())
            name, desc = _normal(tmp, label)
            if name in RESERVED:
                raise SkillError(T("{0} es un nombre reservado de la HMI", name))
            if (stage / "ok" / name).exists():
                raise SkillError(T("{0} está repetida", name))
            tmp.rename(stage / "ok" / name)
        except SkillError as e:
            skipped.append(str(e))
            continue
        r = skill_check.scan(stage / "ok" / name)
        path = "" if src == raw_dir else src.relative_to(raw_dir).as_posix()
        out.append({"name": name, "description": desc[:400], "level": r["level"], "programs": len(r["programs"]), "path": path, "exists": name in have})
    if len(found) > MAX_PACK:
        skipped.append(T("hay {0} skills y se muestran las primeras {1}: pasá el enlace de una carpeta más chica", len(found), MAX_PACK))
    if not out:
        raise SkillError(skipped[0] if skipped else T("ahí no hay ninguna skill"))
    shutil.rmtree(raw_dir, ignore_errors=True)
    shutil.rmtree(stage / "tmp", ignore_errors=True)
    (stage / "info.json").write_text(json.dumps({"source": source, "items": out}))
    return {"stage": stage.name, "items": out, "skipped": skipped}


def _new_stage() -> Path:
    _stage_dir().mkdir(parents=True, exist_ok=True)
    _clean_stage()
    s = _stage_dir() / secrets.token_hex(8)
    s.mkdir(mode=0o700)
    return s


def from_file(filename: str, raw: bytes) -> dict:
    """Un .zip (con una o muchas skills) o un .md suelto."""
    if len(raw) > MAX_ZIP:
        raise SkillError(T("el archivo pesa más de {0} MB", MAX_ZIP // 1_000_000))
    stage, base = _new_stage(), Path(filename.replace("\\", "/")).name[:100]
    try:
        d = stage / "raw"
        d.mkdir()
        if raw[:2] == b"PK":
            _unzip(raw, d)
        elif base.lower().endswith((".md", ".markdown", ".txt")):
            (d / "SKILL.md").write_bytes(raw)
        else:
            raise SkillError(T("tiene que ser un .zip o un archivo .md"))
        stem = Path(base).stem
        return _collect(d, stage, {"kind": "file", "name": base}, "skill" if stem.upper() == "SKILL" else stem)
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise


def split_url(url: str) -> tuple[str, str, str]:
    """(repositorio, rama o versión, carpeta) de lo que se copia del navegador."""
    url = url.strip()
    if re.match(r"^https://[^/]*@", url):
        raise SkillError(T("la dirección trae una clave adentro: ponela sin clave y cargá el token en su campo"))
    m = re.fullmatch(r"(https://[\w.-]+(?::\d+)?/[^\s?#]+?)/?(?:[?#]\S*)?", url)
    if not m:
        raise SkillError(T("no reconozco esa dirección: tiene que empezar con https://"))
    url = m[1]
    m = re.match(r"(.+?)/(?:-/)?(?:tree|blob|src/branch|src/tag|src/commit)/([^/]+)(?:/(.*))?$", url)
    repo, ref, path = (m[1], m[2], m[3] or "") if m else (url, "", "")
    if path.endswith("SKILL.md"):
        path = path[:-len("SKILL.md")]
    path = path.strip("/")
    if ref.startswith("-") or ".." in path.split("/"):
        raise SkillError(T("no reconozco esa dirección: tiene que empezar con https://"))
    return repo, ref, path


def from_repo(url: str, token: str = "") -> dict:
    """De un repositorio git por https: entero o una carpeta. El token se usa esta vez y no se guarda."""
    from . import projects
    repo, ref, path = split_url(url)
    stage = _new_stage()
    try:
        g = stage / "git"
        g.mkdir()
        env = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")}, "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1",
               "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_ALLOW_PROTOCOL": "https"}
        if token:
            env.update(GIT_ASKPASS=str(projects._askpass()), HMI_GIT_TOKEN=token, HMI_GIT_USER=projects._token_user(repo) or token)

        def git(*a: str, timeout: int = 120, text: bool = True) -> subprocess.CompletedProcess:
            return subprocess.run(["git", "-c", "credential.helper=", "-c", "core.hooksPath=/dev/null", *a], cwd=g, env=env, capture_output=True, text=text,
                                  timeout=timeout, stdin=subprocess.DEVNULL)
        git("init", "-q")
        r = git("fetch", "-q", "--depth", "1", "--no-tags", "--no-recurse-submodules", repo, ref or "HEAD")
        if r.returncode != 0:
            if "couldn't find remote ref" in r.stderr:
                raise SkillError(T("en ese repositorio no existe «{0}»", ref))
            raise SkillError(projects._remote_error(r))
        commit = git("rev-parse", "FETCH_HEAD").stdout.strip()
        r = git("archive", "--format=zip", "FETCH_HEAD", *(["--", path] if path else []), text=False)
        if r.returncode != 0:
            raise SkillError(T("en ese repositorio no existe «{0}»", path))
        d = stage / "raw"
        d.mkdir()
        _unzip(r.stdout, d)
        shutil.rmtree(g, ignore_errors=True)
        top = d / path if path else d
        default = Path(path).name or projects_name(repo)
        return _collect(top if top.is_dir() else d, stage, {"kind": "repo", "url": repo, "ref": ref, "path": path, "commit": commit}, default)
    except subprocess.TimeoutExpired:
        shutil.rmtree(stage, ignore_errors=True)
        raise SkillError(T("el servidor tardó demasiado en responder")) from None
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise


def projects_name(repo: str) -> str:
    return re.sub(r"\.git$", "", repo.rstrip("/").rsplit("/", 1)[-1]) or "skill"


# ---------------------------------------------------------------- instalar, editar, aprobar, quitar

def _put(name: str, src: Path, source: dict, by: str) -> None:
    """Reemplaza el contenido. Lo que estaba prendido queda marcado, pero sin aprobar no se usa."""
    with _lock:
        d = _load()
        dest = _lib() / name
        _lib().mkdir(parents=True, exist_ok=True)
        old = _lib() / f".viejo-{name}"
        shutil.rmtree(old, ignore_errors=True)
        if dest.exists():
            dest.rename(old)
        shutil.move(str(src), str(dest))
        shutil.rmtree(old, ignore_errors=True)
        prev = d["skills"].get(name) or {}
        d["skills"][name] = {"source": source, "by": by, "at": int(time.time()), "main": bool(prev.get("main")), "code": bool(prev.get("code")),
                             "approved": prev.get("approved")}
        _save(d)
    sync_main()


def install(stage: str, names: list[str], by: str) -> list[str]:
    s = _stage_dir() / stage
    if not re.fullmatch(r"[0-9a-f]{16}", stage or "") or not (s / "info.json").is_file():
        raise SkillError(T("eso ya venció: volvé a traerlas"))
    info = json.loads((s / "info.json").read_text())
    done = []
    for it in info["items"]:
        if it["name"] in names and (s / "ok" / it["name"]).is_dir():
            src = dict(info["source"])
            if src["kind"] == "repo":
                src["path"] = "/".join(x for x in (src.get("path"), it["path"]) if x)
            _put(it["name"], s / "ok" / it["name"], src, by)
            done.append(it["name"])
    if not done:
        raise SkillError(T("elegí al menos una"))
    shutil.rmtree(s, ignore_errors=True)
    log.info("skills instaladas por %s: %s", by, ", ".join(done))
    return done


def write(name: str, desc: str, body: str, by: str) -> str:
    """Una propia, escrita en la pantalla."""
    good = slug(name)
    if not good:
        raise SkillError(T("ponele un nombre"))
    if good in RESERVED:
        raise SkillError(T("{0} es un nombre reservado de la HMI", good))
    if good in _load()["skills"]:
        raise SkillError(T("ya hay una que se llama {0}", good))
    if not desc.strip() or not body.strip():
        raise SkillError(T("falta para qué sirve o qué tiene que hacer"))
    if len(body) > MAX_TEXT:
        raise SkillError(T("es demasiado larga"))
    s = _new_stage()
    try:
        (s / "x").mkdir()
        (s / "x" / "SKILL.md").write_text(compose(good, re.sub(r"\s+", " ", desc).strip()[:1000], body))
        _put(good, s / "x", {"kind": "own"}, by)
    finally:
        shutil.rmtree(s, ignore_errors=True)
    return good


def edit(name: str, text: str, by: str) -> None:
    """Cambia el SKILL.md. Como todo cambio, pide aprobarla de nuevo."""
    d = _known(name)
    n, desc, body = parse(text)
    if n != name:
        raise SkillError(T("el nombre tiene que seguir siendo {0}", name))
    if not desc or not body.strip():
        raise SkillError(T("falta para qué sirve o qué tiene que hacer"))
    if len(text) > MAX_TEXT:
        raise SkillError(T("es demasiado larga"))
    s = _new_stage()
    try:
        shutil.copytree(_lib() / name, s / "x")
        (s / "x" / "SKILL.md").write_text(text if text.endswith("\n") else text + "\n")
        _put(name, s / "x", {**(d.get("source") or {}), "edited": by}, d.get("by") or by)
    finally:
        shutil.rmtree(s, ignore_errors=True)


def _known(name: str) -> dict:
    d = _load()["skills"].get(name) if NAME.fullmatch(name or "") else None
    if d is None or not (_lib() / name).is_dir():
        raise SkillError(T("esa skill ya no está"))
    return d


def ready(name: str, d: dict) -> bool:
    """¿Está aprobada y sigue siendo la misma que se aprobó?"""
    ok = (d.get("approved") or {}).get("hash")
    return bool(ok) and digest(_lib() / name) == ok


def approve(name: str, seen: str, by: str) -> None:
    """`seen`: la huella de lo que la persona tuvo en pantalla. Si cambió en el medio, no vale."""
    with _lock:
        _known(name)
        now = digest(_lib() / name)
        if not now or now != seen:
            raise SkillError(T("cambió mientras la mirabas: volvé a leerla"))
        d = _load()
        d["skills"][name]["approved"] = {"hash": now, "by": by, "at": int(time.time())}
        _save(d)
    log.info("skill %s aprobada por %s", name, by)
    sync_main()


def switch(name: str, where: str, on: bool) -> None:
    if where not in ("main", "code"):
        raise SkillError(T("acción desconocida"))
    with _lock:
        rec = _known(name)
        if on and not ready(name, rec):
            raise SkillError(T("primero hay que revisarla y aprobarla"))
        if on and where == "main" and name in {s["name"] for s in _bundled()}:
            raise SkillError(T("Hermes ya trae una que se llama {0}", name))
        d = _load()
        d["skills"][name][where] = bool(on)
        _save(d)
    sync_main()


def remove(name: str) -> None:
    with _lock:
        _known(name)
        d = _load()
        d["skills"].pop(name, None)
        for p in d["projects"].values():
            (p.get("lib") or {}).pop(name, None)
        _save(d)
        shutil.rmtree(_lib() / name, ignore_errors=True)
    sync_main()


# ---------------------------------------------------------------- el agente principal (Hermes)

def _hermes() -> Path:
    return settings.hermes_home / "skills"


def _config() -> dict:
    try:
        d = yaml.safe_load((settings.hermes_home / "config.yaml").read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, yaml.YAMLError):
        return {}


def _disabled(cfg: dict) -> list[str]:
    s = cfg.get("skills")
    v = (s if isinstance(s, dict) else {}).get("disabled") or []
    return [v] if isinstance(v, str) else [str(x) for x in v]


def _bundled() -> list[dict]:
    """Las que trae Hermes (y las de la HMI): todo lo de su carpeta que no puso una persona desde acá."""
    out = []
    root = _hermes()
    for f in sorted(root.glob("**/SKILL.md")):
        rel = f.relative_to(root).parts
        if rel[0] == MAIN_FOLDER or any(x.startswith(".") for x in rel):
            continue
        try:
            text = f.read_text(errors="replace")
        except OSError:
            continue
        name, desc, _ = parse(text)
        on = re.search(r"^platforms:[ \t]*\[(.*?)\]", text[:3000], re.M)
        if on and "linux" not in on[1]:                      # solo para Mac o Windows: acá Hermes no la ofrece
            continue
        out.append({"name": name or f.parent.name, "description": desc, "group": rel[0] if len(rel) > 2 else "", "dir": f.parent})
    return out


def bundled_switch(name: str, on: bool) -> None:
    if name in FIXED:
        raise SkillError(T("esa no se puede apagar: la necesita para trabajar"))
    if name not in {s["name"] for s in _bundled()}:
        raise SkillError(T("esa skill ya no está"))
    from . import main_model
    with _lock:
        cfg = _config()
        if not cfg:
            raise SkillError(T("no pude leer la configuración de Hermes"))
        off = [x for x in _disabled(cfg) if x != name] + ([] if on else [name])
        cfg["skills"] = {**(cfg["skills"] if isinstance(cfg.get("skills"), dict) else {}), "disabled": off}
        main_model._put(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False))


def sync_main() -> list[str]:
    """La carpeta de Hermes queda con las aprobadas y prendidas, y nada más. Devuelve las que hubo que apagar solas."""
    with _lock:
        want = {n: d["approved"]["hash"] for n, d in _load()["skills"].items() if d.get("main") and ready(n, d)}
        dest = _hermes() / MAIN_FOLDER
        if not want and not dest.exists():
            return []
        try:
            dest.mkdir(parents=True, exist_ok=True)
            redo = []
            for p in dest.iterdir():
                if p.name in want and not p.is_symlink() and digest(p) == want[p.name]:
                    continue
                redo.append(p.name)
                p.unlink() if p.is_symlink() or p.is_file() else shutil.rmtree(p)
            for n in want:
                if not (dest / n).exists():
                    shutil.copytree(_lib() / n, dest / n)
            return redo
        except OSError:
            log.exception("no pude poner al día las skills de Hermes")
            return []


async def loop(every: float = 60) -> None:
    """Cada tanto: si alguien tocó una skill por afuera de la HMI, se apaga."""
    while True:
        try:
            redo = await asyncio.to_thread(sync_main)
            if redo:
                log.warning("skills de Hermes que no eran las aprobadas, corregidas: %s", ", ".join(redo))
            for d in (settings.sandbox_state / "skills").glob("*"):          # de tareas que se cortaron de golpe
                if time.time() - d.stat().st_mtime > 2 * 86400:
                    shutil.rmtree(d, ignore_errors=True)
        except Exception:  # noqa: BLE001
            log.exception("skills")
        await asyncio.sleep(every)


# ---------------------------------------------------------------- los proyectos

def own_of(base: Path, everywhere: bool = False) -> dict[str, list[Path]]:
    """Las que vienen adentro del proyecto: {nombre: carpetas}. `everywhere`: en cualquier carpeta."""
    base = base.resolve()
    out: dict[str, list[Path]] = {}
    seen: set[str] = set()
    n = 0
    for start in ([base] if everywhere else [base / d for d in OWN_DIRS]):
        for folder, dirs, files in os.walk(start, followlinks=True):
            real = os.path.realpath(folder)
            if real in seen or not (real == str(base) or real.startswith(f"{base}/")):
                dirs[:] = []                    # un enlace en círculo, o que lleva afuera (el contenedor no lo ve)
                continue
            seen.add(real)
            dirs[:] = [d for d in dirs if d not in (".git", ".venv")]
            n += 1
            if n > 20_000:
                break
            if "SKILL.md" in files:
                p = Path(folder) / "SKILL.md"
                try:
                    if not p.resolve().is_relative_to(base):
                        continue
                    name = parse(p.read_text(errors="replace")[:MAX_TEXT])[0]
                except OSError:
                    continue
                out.setdefault(name or p.parent.name, []).append(p.parent)
    return out


def _project_config(base: Path) -> str:
    out = ""
    for f in ("opencode.json", "opencode.jsonc", ".opencode/opencode.json", ".opencode/opencode.jsonc"):
        try:
            if (base / f).is_file():
                out += (base / f).read_text(errors="replace")[:MAX_TEXT]
        except OSError:
            pass
    return out


def _rec(d: dict, project: str) -> dict:
    p = d["projects"].get(project) or {}
    return {"lib": dict(p.get("lib") or {}), "own": dict(p.get("own") or {})}


def set_project(project: str, name: str, value: bool | None) -> None:
    """None = como en general."""
    with _lock:
        rec = _known(name)
        if value and not ready(name, rec):
            raise SkillError(T("primero hay que revisarla y aprobarla"))
        d = _load()
        p = _rec(d, project)
        if value is None:
            p["lib"].pop(name, None)
        else:
            p["lib"][name] = bool(value)
        d["projects"][project] = p
        _save(d)


def set_own(project: str, name: str, seen: str) -> None:
    """Aprueba (con la huella vista) o apaga ("") una que viene en el proyecto."""
    from . import projects
    with _lock:
        d = _load()
        p = _rec(d, project)
        if seen:
            at = own_of(projects.path_of(project)).get(name) or []
            if len(at) != 1:
                raise SkillError(T("hay más de una que se llama {0}: dejá una sola", name) if at else T("esa skill ya no está"))
            if digest(at[0]) != seen:
                raise SkillError(T("cambió mientras la mirabas: volvé a leerla"))
            if name in d["skills"]:
                raise SkillError(T("ya hay una instalada que se llama {0}", name))
            p["own"][name] = seen
        else:
            p["own"].pop(name, None)
        d["projects"][project] = p
        _save(d)


def forget_project(project: str) -> None:
    with _lock:
        d = _load()
        if d["projects"].pop(project, None) is not None:
            _save(d)


def active(project: str, base: Path) -> tuple[dict[str, str], list[str]]:
    """Las que puede usar una tarea en esa carpeta: ({instalada: con qué nombre se le da}, las del proyecto).
    OpenCode las distingue solo por el nombre: si el proyecto trae otra que se llama igual, la instalada va con uno propio."""
    d = _load()
    p = _rec(d, project) if project else {"lib": {}, "own": {}}
    conf = _project_config(base)
    inside = own_of(base)
    names = set(own_of(base, everywhere=True)) if '"skills"' in conf else set(inside)
    unknown = '"skills"' in conf and '"urls"' in conf         # las baja de internet: no se sabe cómo se llaman
    lib = {}
    for n, s in sorted(d["skills"].items()):
        if p["lib"].get(n, bool(s.get("code"))) and ready(n, s):
            as_ = n
            if unknown or n in names:
                as_ = f"{n[:50].strip('-')}-hmi"
                while unknown and as_.endswith("-hmi") or as_ in names or as_ in d["skills"]:
                    as_ = f"{n[:50].strip('-')}-{secrets.token_hex(4)}"
                log.info("skills: en %s hay otra que se llama %s; se usa la instalada, como %s", project or base.name, n, as_)
            lib[n] = as_
    own = [] if unknown else [n for n, h in p["own"].items() if len(inside.get(n) or []) == 1 and digest(inside[n][0]) == h and n not in d["skills"]]
    return lib, own


def for_task(project: str, base: Path, run: str) -> tuple[dict, Path | None]:
    """Para una corrida de OpenCode: (lo que se suma a su configuración, la carpeta con las copias o None)."""
    folder = settings.sandbox_state / "skills" / re.sub(r"[^\w.-]", "-", run)
    shutil.rmtree(folder, ignore_errors=True)
    rules = {"*": "deny"}
    try:
        lib, own = active(project, base)
        ok = {n: s["approved"]["hash"] for n, s in _load()["skills"].items() if n in lib}
        for n, as_ in lib.items():
            to = folder / as_
            shutil.copytree(_lib() / n, to)
            if digest(to) != ok[n]:                          # la copia es lo que se aprobó
                shutil.rmtree(to, ignore_errors=True)
                continue
            if as_ != n:
                text = (to / "SKILL.md").read_text()
                _, desc, body = parse(text)
                (to / "SKILL.md").write_text(compose(as_, desc, body, text))
            rules[as_] = "allow"
        rules.update({n: "allow" for n in own})
    except (OSError, KeyError):
        log.exception("skills: la tarea sigue sin ellas")
        shutil.rmtree(folder, ignore_errors=True)
        return {"permission": {"skill": {"*": "deny"}}}, None
    if not folder.is_dir():
        return {"permission": {"skill": rules}}, None
    return {"permission": {"skill": rules, "external_directory": {f"{folder}/**": "allow"}}, "skills": {"paths": [str(folder)]}}, folder


# ---------------------------------------------------------------- para la pantalla

_scans: dict[tuple[str, str], dict] = {}


def _scan(folder: Path, seen: str = "") -> dict:
    """El análisis de un contenido, guardado por su huella (y el idioma de quien mira)."""
    from . import i18n
    key = (seen or digest(folder), i18n.current())
    if not key[0]:
        return skill_check.scan(folder)
    if key not in _scans:
        if len(_scans) > 300:
            _scans.clear()
        _scans[key] = skill_check.scan(folder)
    return _scans[key]


def _source_text(s: dict) -> str:
    kind = (s or {}).get("kind")
    if kind == "repo":
        return "/".join(x for x in (re.sub(r"^https://", "", s.get("url") or ""), s.get("path")) if x)
    return s.get("name") or T("un archivo") if kind == "file" else T("escrita acá")


def listing(project: str = "") -> dict:
    d = _load()
    items = []
    for n, s in sorted(d["skills"].items()):
        folder = _lib() / n
        if not folder.is_dir():
            continue
        try:
            desc = parse((folder / "SKILL.md").read_text(errors="replace"))[1]
        except OSError:
            desc = ""
        ok = ready(n, s)
        items.append({"name": n, "description": desc[:400], "source": _source_text(s.get("source") or {}), "ready": ok,
                      "changed": bool(s.get("approved")) and not ok, "main": bool(s.get("main")) and ok, "code": bool(s.get("code")) and ok,
                      "level": _scan(folder)["level"] if not ok else ""})
    off = set(_disabled(_config()))
    out = {"items": items, "bundled": [{"name": b["name"], "description": b["description"][:300], "group": b["group"], "fixed": b["name"] in FIXED,
                                        "on": b["name"] in FIXED or b["name"] not in off} for b in _bundled()]}
    if project:
        from . import projects
        p = _rec(d, project)
        base = projects.path_of(project)
        own = own_of(base)
        out.update(project=project, lib={n: v for n, v in p["lib"].items() if n in d["skills"]},
                   own=[{"name": n, "on": len(at) == 1 and p["own"].get(n) == digest(at[0]) and n not in d["skills"], "clash": n in d["skills"], "twice": len(at) > 1,
                         "changed": n in p["own"] and p["own"][n] != digest(at[0]), "path": str(at[0].relative_to(base.resolve()))}
                        for n, at in sorted(own.items())])
    return out


def folder_of(where: str, name: str, project: str = "") -> Path:
    if where == "lib":
        _known(name)
        return _lib() / name
    if where == "main":
        at = [b["dir"] for b in _bundled() if b["name"] == name]
    elif where == "own":
        from . import projects
        at = own_of(projects.path_of(project)).get(name) or []
    else:
        at = []
    if not at:
        raise SkillError(T("esa skill ya no está"))
    return at[0]


def view(where: str, name: str, project: str = "") -> dict:
    """La skill entera, para leerla, con su análisis."""
    folder = folder_of(where, name, project)
    files, room = [], 400_000
    for p in sorted(skill_check.files_of(folder), key=lambda p: (p.name != "SKILL.md", str(p)))[:MAX_FILES]:
        t = skill_check.text_of(p)
        size = p.stat().st_size
        shown = (t or "")[:max(0, room)]
        room -= len(shown)
        files.append({"path": p.relative_to(folder).as_posix(), "size": size, "text": shown if t is not None else None, "cut": t is not None and len(shown) < len(t)})
    text = files[0]["text"] if files else ""
    rec = _load()["skills"].get(name) if where == "lib" else None
    seen = digest(folder)
    out = {"where": where, "name": name, "project": project, "description": parse(text or "")[1], "files": files, "hash": seen, "check": _scan(folder, seen)}
    if rec:
        a = rec.get("approved") or {}
        src = rec.get("source") or {}
        out.update(source=_source_text(src), commit=(src.get("commit") or "")[:10], by=rec.get("by") or "", at=rec.get("at"),
                   approved={"by": a.get("by"), "at": a.get("at")} if a.get("hash") == seen else None, changed=bool(a) and a.get("hash") != seen)
    ai = _ai.get(seen)
    return {**out, "ai": ai} if ai else out


_ai: dict[str, dict] = {}                    # lo que dijo el modelo de cada contenido, mientras dure el servicio


async def analyze(where: str, name: str, project: str = "") -> None:
    folder = await asyncio.to_thread(folder_of, where, name, project)
    seen = await asyncio.to_thread(digest, folder)
    got = await skill_check.explain(folder)
    if seen:
        if len(_ai) > 200:
            _ai.pop(next(iter(_ai)))
        _ai[seen] = got
