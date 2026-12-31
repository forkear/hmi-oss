"""OpenCode por dentro: leer lo que responde, ver qué archivos cambió y verificarlos según el tipo de proyecto (sintaxis
JS/Python/JSON, `manage.py check` y tests de Django, pytest, npm test). Lo usa el trabajador (worker.py)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path

from .i18n import T


RUN_TIMEOUT = 20 * 60         # una llamada a OpenCode
CHECK_TIMEOUT = 300           # cada verificación (tests)
class BridgeError(Exception):
    pass



# ---------------------------------------------------------------- correr OpenCode

def _opencode_bin() -> str:
    import shutil
    exe = shutil.which("opencode") or str(Path.home() / ".npm-global" / "bin" / "opencode")
    if not Path(exe).exists():
        raise BridgeError(T("no encontré OpenCode instalado"))
    return exe


def parse_events(lines) -> dict:
    """Eventos JSON de `opencode run --format json` → sesión, texto final, herramientas y cómo terminó."""
    out = {"session": "", "text": [], "tools": [], "finish": "", "errors": []}
    for ln in lines:
        try:
            e = json.loads(ln)
        except (ValueError, TypeError):
            continue
        if not isinstance(e, dict):
            continue
        out["session"] = e.get("sessionID") or out["session"]
        p = e.get("part") or {}
        kind = e.get("type")
        if kind == "error" or p.get("type") == "error":
            err = e.get("error") or p.get("error") or e
            if isinstance(err, dict):              # el motivo suele venir adentro: {"name", "data": {"message"}}
                err = err.get("message") or (err.get("data") or {}).get("message") or err.get("name") or err
            out["errors"].append(str(err)[:400])
        if p.get("type") == "text" and (p.get("text") or "").strip():
            out["text"].append(p["text"].strip())
        elif p.get("type") == "tool":
            st = p.get("state") or {}
            out["tools"].append((p.get("tool") or "?", st.get("status") or ""))
        elif p.get("type") == "step-finish":
            out["finish"] = p.get("reason") or out["finish"]
    return out


def run_opencode(workdir: str, model: str, message: str, session: str = "", title: str = "",
                 timeout: float = RUN_TIMEOUT, agent: str = "", name: str = "", extra_env: dict | None = None,
                 variant: str = "", give_up=None, read: Path | None = None) -> dict:
    """Corre OpenCode en la carpeta de la tarea, dentro del entorno aislado (ver sandbox.py). give_up: ver sandbox.run."""
    from . import i18n, sandbox
    message = i18n.prompt(message)                     # en qué idioma contestar: el de la instalación
    exe = "opencode" if sandbox.enabled() else _opencode_bin()
    cmd = [exe, "run", "--format", "json", *(["--print-logs"] if give_up else []), "--dir", workdir]
    if model:
        cmd += ["-m", model]
    if variant:
        cmd += ["--variant", variant]
    if agent:
        cmd += ["--agent", agent]
    if session:
        cmd += ["--session", session]
    elif title:
        cmd += ["--title", title[:80]]
    cmd.append(message)
    t0 = time.time()
    env = None
    if not sandbox.enabled():                     # sin contenedor: la copia del equipo se suma a la de la máquina
        from .context_limits import team_opencode_config
        team_cfg = team_opencode_config()
        env = {"OPENCODE_CONFIG": str(team_cfg)} if team_cfg else None
    if extra_env:
        env = {**(env or {}), **extra_env}
    try:
        r = sandbox.run(cmd, workdir, timeout=timeout, opencode=True, env=env, give_up=give_up, read=read,
                        name=name or f"hmi-oc-{sandbox.safe_name(Path(workdir).name)}-{os.getpid()}")
    except sandbox.SandboxError as e:
        raise BridgeError(str(e)) from None
    res = parse_events(r.stdout.splitlines())
    res.update(code=r.returncode, timed_out=r.timed_out, seconds=int(time.time() - t0),
               stderr=(r.stderr or "").strip()[-600:])
    return res


# ---------------------------------------------------------------- qué cambió y verificación

def _git(workdir: str, *args: str) -> str:
    from . import gitsafe
    try:
        r = subprocess.run(gitsafe.cmd(workdir, *args), capture_output=True, text=True, timeout=30)
    except gitsafe.UnsafeRepo as e:
        raise BridgeError(str(e)) from None
    return r.stdout if r.returncode == 0 else ""


_SKIP = re.compile(r"(^|/)(\.venv|venv|node_modules|__pycache__|\.git|\.cache|\.pytest_cache|\.mypy_cache|\.ruff_cache|dist|build)(/|$)|\.pyc$|db\.sqlite3")


def _is_git(workdir: str) -> bool:
    return bool(_git(workdir, "rev-parse", "--is-inside-work-tree").strip())


def _walk(workdir: str, limit: int = 5000) -> dict:
    """mtime de cada archivo de la carpeta (para carpetas sin git)."""
    out, base = {}, Path(workdir)
    for p in base.rglob("*"):
        rel = str(p.relative_to(base))
        if _SKIP.search(rel) or not p.is_file():
            continue
        try:
            out[rel] = p.stat().st_mtime_ns
        except OSError:
            continue
        if len(out) >= limit:
            break
    return out


def snapshot(workdir: str) -> dict:
    """Estado de la carpeta para comparar después. Con git: HEAD y archivos modificados o nuevos;
    sin git (tareas sueltas): todos los archivos."""
    if not _is_git(workdir):
        return {"head": "", "files": _walk(workdir), "git": False}
    files = {}
    for ln in _git(workdir, "status", "--porcelain", "--untracked-files=all").splitlines():
        name = ln[3:].strip().strip('"')
        if " -> " in name:
            name = name.split(" -> ")[-1]
        p = Path(workdir) / name
        try:
            files[name] = p.stat().st_mtime_ns if p.is_file() else None
        except OSError:
            files[name] = None
    for p in Path(workdir).glob(".hmi/*"):            # importado: la guía y las notas no están en su git
        if p.is_file():
            files[f".hmi/{p.name}"] = p.stat().st_mtime_ns
    return {"head": _git(workdir, "rev-parse", "HEAD").strip(), "files": files, "git": True}


def changed_files(workdir: str, before: dict) -> list[str]:
    after = snapshot(workdir)
    names = {n for n, m in after["files"].items() if before["files"].get(n, "x") != m}
    if not after.get("git"):
        names |= {n for n in before["files"] if n not in after["files"]}          # borrados
    if after["head"] and before["head"] and after["head"] != before["head"]:
        names |= set(_git(workdir, "diff", "--name-only", before["head"], after["head"]).split())
    return sorted(n for n in names if not _SKIP.search(n))


def _run_check(label: str, cmd: list[str], workdir: str, timeout: int = CHECK_TIMEOUT) -> tuple[bool, str]:
    """Una verificación (tests, sintaxis), dentro del entorno aislado: corre código del proyecto."""
    from . import sandbox
    try:
        r = sandbox.run(cmd, workdir, timeout=timeout)
    except FileNotFoundError:
        return True, ""                                  # herramienta no instalada: no se verifica eso
    except sandbox.SandboxError as e:
        return False, T("{0}: no se pudo verificar ({1})", label, e)
    if r.timed_out:
        return False, T("{0}: tardó más de {1} s", label, timeout)
    if r.returncode == 127:
        return True, ""
    if r.returncode == 0:
        return True, f"{label}: ok"
    tail = "\n".join(((r.stdout or "") + "\n" + (r.stderr or "")).strip().splitlines()[-15:])
    return False, T("{0}: FALLÓ", label) + f"\n{tail}"


def _python(base: Path) -> str:
    return str(base / ".venv" / "bin" / "python") if (base / ".venv" / "bin" / "python").exists() else "python3"


_known: dict[tuple, set[str]] = {}


def known_failures(workdir: str) -> set[str]:
    """Qué verificaciones del proyecto ya fallan ANTES de la tarea (tests rotos de antes, dependencias que faltan). En
    un proyecto que ya existía no es culpa de la tarea: se informa, pero no se le pide que lo arregle."""
    base = Path(workdir)
    key = (str(base.resolve()), _git(workdir, "rev-parse", "HEAD").strip(), (base / ".venv").exists())
    if key not in _known:
        if len(_known) > 50:
            _known.clear()
        _known[key] = {_label(txt) for ok, txt in _project_checks(base, True, True) if not ok}
    return _known[key]


def _label(text: str) -> str:
    return re.split(r": (?:FALLÓ|FAILED|tardó|it took|no se pudo|couldn't)", text, maxsplit=1)[0]


def verify(workdir: str, changed: list[str], known: set[str] | None = None) -> tuple[bool, list[str]]:
    """Verificaciones automáticas. Devuelve (todo bien, renglones del informe). `known`: las que ya fallaban antes."""
    base = Path(workdir)
    py = _python(base)
    checks: list[tuple[bool, str]] = []
    js = [f for f in changed if f.endswith((".js", ".mjs", ".cjs")) and (base / f).is_file()]
    for f in js[:30]:
        checks.append(_run_check(T("sintaxis de {0}", f), ["node", "--check", f], workdir, 30))
    pys = [f for f in changed if f.endswith(".py") and (base / f).is_file()]
    if pys:
        checks.append(_run_check(T("sintaxis de {0} archivo(s) Python", len(pys)), [py, "-m", "py_compile", *pys[:60]], workdir, 60))
    for f in [f for f in changed if f.endswith(".json") and (base / f).is_file()][:20]:
        try:
            json.loads((base / f).read_text())
            checks.append((True, T("JSON válido: {0}", f)))
        except ValueError as e:
            checks.append((False, T("JSON inválido en {0}: {1}", f, e)))
    touched_py = bool(pys) or any(f.endswith(("requirements.txt", "pyproject.toml")) for f in changed)
    touched_js = any(f.endswith((".js", ".ts", ".tsx", ".jsx", ".vue")) for f in changed)
    for ok, txt in _project_checks(base, touched_py, touched_js):
        if not ok and _label(txt) in (known or ()):
            tail = txt.strip().splitlines()[-1][:200]
            checks.append((True, T("{0}: ya no pasaba antes de esta tarea, así que no la frena (conviene mirarlo): {1}", _label(txt), tail)))
        else:
            checks.append((ok, txt))
    checks = [c for c in checks if c[1]]
    return all(ok for ok, _ in checks), [txt for _, txt in checks]


def _project_checks(base: Path, touched_py: bool, touched_js: bool) -> list[tuple[bool, str]]:
    """Las del proyecto entero: check y tests de Django, pytest, npm test."""
    workdir, py = str(base), _python(base)
    checks: list[tuple[bool, str]] = []
    if (base / "manage.py").is_file() and touched_py:
        checks.append(_run_check("manage.py check", [py, "manage.py", "check"], workdir, 120))
        has_tests = any(base.glob("*/tests.py")) and any(len(t.read_text(errors="ignore")) > 80 for t in base.glob("*/tests.py")) \
            or any(base.glob("*/tests/test*.py"))
        if has_tests:
            checks.append(_run_check(T("tests de Django"), [py, "manage.py", "test", "--keepdb" if (base / ".env").is_file() and "DATABASE_URL_TEST" in (base / ".env").read_text(errors="ignore") else "--noinput", "-v", "1"], workdir))
    elif touched_py and (any(base.glob("tests/test_*.py")) or any(base.glob("test_*.py"))):
        checks.append(_run_check("pytest", [py, "-m", "pytest", "-q", "-x"], workdir))
    pkg = base / "package.json"
    if pkg.is_file() and touched_js and not (base / "node_modules").is_dir() and (base / "src" / "server.ts").is_file():
        ok, txt = _run_check("npm install", ["npm", "install", "--no-audit", "--no-fund", "--loglevel=error"], workdir)      # quien programó no las instaló: sin eso no se prueba nada
        if not ok:
            checks.append((ok, txt))
    if pkg.is_file() and (base / "node_modules").is_dir() and touched_js:
        try:
            if "test" in (json.loads(pkg.read_text()).get("scripts") or {}):
                checks.append(_run_check("npm test", ["npm", "test", "--silent"], workdir))
        except ValueError:
            pass
    return [c for c in checks if c[1]]


# ---------------------------------------------------------------- el comando

# ---------------------------------------------------------------- revisar (solo lectura)
