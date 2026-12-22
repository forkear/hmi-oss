"""Puente entre un subagente y OpenCode: `equipo programar "<instrucciones>"`.

El subagente (Hermes) coordina y OpenCode programa. El modelo local que coordina se pierde fácil
(no sabe cuándo terminó, verifica a ciegas y entra en bucles), así que este comando hace todo lo
mecánico y le devuelve una respuesta corta con UN siguiente paso:

  1. Sabe en qué tarea está (HERMES_KANBAN_TASK, --tarea o la tarea que corre en esa carpeta), su
     carpeta y el modelo de OpenCode (el de la tarea → el del agente → el predeterminado).
  2. Corre `opencode run --format json` con tiempo máximo. Si OpenCode corta por largo de respuesta,
     le pide que siga en la misma sesión. Reusa la sesión de la tarea entre llamadas (no pierde contexto).
  3. Mira qué archivos cambiaron.
  4. Verifica según lo que cambió y el tipo de proyecto (sintaxis JS/Python/JSON, `manage.py check` y
     tests de Django, pytest, npm test).
  5. Devuelve: qué hizo OpenCode, qué cambió, la verificación y "SIGUIENTE PASO: …" (completar,
     corregir — intento N de 3 — o bloquear).

Estado por tarea (sesión de OpenCode, intentos) en data/opencode-bridge.json.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import time
from pathlib import Path

from .i18n import T

from .config import settings

MAX_FAILS = 3                 # verificaciones fallidas antes de pedir que bloquee
RUN_TIMEOUT = 20 * 60         # una llamada a OpenCode
CHECK_TIMEOUT = 300           # cada verificación (tests)
MAX_CONTINUES = 2             # "seguí" cuando OpenCode corta por largo


class BridgeError(Exception):
    pass


# ---------------------------------------------------------------- tarea, carpeta y modelo

def _kanban() -> sqlite3.Connection:
    con = sqlite3.connect(f"file:{settings.hermes_home / 'kanban.db'}?mode=ro", uri=True, timeout=5)
    con.row_factory = sqlite3.Row
    return con


def resolve_task(task_id: str | None = None, workdir: str | None = None) -> dict:
    """La tarea en la que se está programando: la pedida, la del agente (variable de entorno del
    trabajador del kanban) o la que corre en esta carpeta."""
    task_id = task_id or os.environ.get("HERMES_KANBAN_TASK") or ""
    con = _kanban()
    try:
        cols = "id, title, body, assignee, status, workspace_kind, workspace_path"
        row = None
        if task_id:
            row = con.execute(f"SELECT {cols} FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None and workdir:
            row = con.execute(f"SELECT {cols} FROM tasks WHERE workspace_path = ? AND status IN ('running', 'claimed') "
                              "ORDER BY started_at DESC LIMIT 1", (str(Path(workdir).resolve()),)).fetchone()
    finally:
        con.close()
    if row is None:
        raise BridgeError("no sé en qué tarea estás: pasá --tarea t_xxxx")
    work = row["workspace_path"] if row["workspace_kind"] == "dir" else ""
    if not work or not Path(work).is_dir():
        raise BridgeError(f"la tarea {row['id']} no tiene una carpeta de trabajo")
    return {"id": row["id"], "title": row["title"], "body": row["body"] or "", "agent": row["assignee"] or "",
            "status": row["status"], "workspace": work}


def model_for(task: dict) -> str:
    """El modelo que el usuario eligió para ESA tarea; si no eligió, el que tiene el agente AHORA (así un cambio
    hecho con la tarea pausada o bloqueada vale al retomarla), y si no, el predeterminado de OpenCode.
    Las tareas viejas decían "Modelo de OpenCode para esta tarea: X" con el modelo que tenía el agente al
    crearlas: eso se toma como heredado, no como elección de la tarea."""
    from .team_actions import TASK_MODEL
    m = re.search(re.escape(TASK_MODEL) + r"\s*([\w./:-]+/[\w./:-]+)", task["body"]) \
        or re.search(r"(?<![\w-])-m\s+([\w./:-]+/[\w./:-]+)", task["body"])
    if m:
        return m[1].strip("`\"'")
    from .team import opencode_config
    from .team_actions import agent_opencode
    model = agent_opencode(task["agent"]) if task["agent"] else ""
    return model or opencode_config().get("model") or ""


# ---------------------------------------------------------------- estado por tarea

def _state_path() -> Path:
    return settings.data_dir / "opencode-bridge.json"


def _load() -> dict:
    try:
        return json.loads(_state_path().read_text())
    except (OSError, ValueError):
        return {}


def _save(state: dict) -> None:
    if len(state) > 500:
        state = dict(list(state.items())[-400:])
    tmp = _state_path().with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False))
    tmp.replace(_state_path())


# ---------------------------------------------------------------- correr OpenCode

def _opencode_bin() -> str:
    import shutil
    exe = shutil.which("opencode") or str(Path.home() / ".npm-global" / "bin" / "opencode")
    if not Path(exe).exists():
        raise BridgeError("no encontré OpenCode instalado")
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
                 variant: str = "") -> dict:
    """Corre OpenCode en la carpeta de la tarea, dentro del entorno aislado (ver sandbox.py)."""
    from . import i18n, sandbox
    message = i18n.prompt(message)                     # en qué idioma contestar: el de la instalación
    exe = "opencode" if sandbox.enabled() else _opencode_bin()
    cmd = [exe, "run", "--format", "json", "--dir", workdir]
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
        r = sandbox.run(cmd, workdir, timeout=timeout, opencode=True, env=env,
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
            checks.append(_run_check(T("tests de Django"), [py, "manage.py", "test", "--noinput", "-v", "1"], workdir))
    elif touched_py and (any(base.glob("tests/test_*.py")) or any(base.glob("test_*.py"))):
        checks.append(_run_check("pytest", [py, "-m", "pytest", "-q", "-x"], workdir))
    pkg = base / "package.json"
    if pkg.is_file() and (base / "node_modules").is_dir() and touched_js:
        try:
            if "test" in (json.loads(pkg.read_text()).get("scripts") or {}):
                checks.append(_run_check("npm test", ["npm", "test", "--silent"], workdir))
        except ValueError:
            pass
    return [c for c in checks if c[1]]


# ---------------------------------------------------------------- el comando

FOOTER = ("\n\n---\nTrabajá solo dentro de esta carpeta. Hacé los cambios completos (no dejes pendientes ni TODO), "
          "probá lo que puedas con comandos rápidos y al final respondé en castellano, en pocas líneas: qué archivos "
          "cambiaste, qué hace ahora y cómo se prueba. No hagas commits.")


def program(instructions: str, task_id: str | None = None, workdir: str | None = None, new: bool = False,
            timeout: float = RUN_TIMEOUT) -> str:
    instructions = (instructions or "").strip()
    if len(instructions) < 10:
        raise BridgeError("escribí instrucciones concretas para OpenCode (qué archivos, qué comportamiento, cómo se prueba)")
    task = resolve_task(task_id, workdir or os.environ.get("EQUIPO_CWD") or os.getcwd())
    work = task["workspace"]
    model = model_for(task)
    state = _load()
    st = state.get(task["id"]) or {"session": "", "calls": 0, "fails": 0}
    session = "" if new else st.get("session", "")
    before = snapshot(work)
    res = run_opencode(work, model, instructions + FOOTER, session=session, title=task["title"], timeout=timeout)
    continues = 0
    while res["finish"] == "length" and res["session"] and continues < MAX_CONTINUES and not res["timed_out"]:
        continues += 1
        more = run_opencode(work, model, "Seguí exactamente donde quedaste y terminá lo que falta. Al final, el resumen pedido.",
                            session=res["session"], timeout=timeout)
        res = {**more, "text": res["text"] + more["text"], "tools": res["tools"] + more["tools"],
               "seconds": res["seconds"] + more["seconds"], "session": more["session"] or res["session"]}
    st["session"] = res["session"] or session
    st["calls"] = st.get("calls", 0) + 1
    changed = changed_files(work, before)
    lines = [f"OPENCODE ({model or 'modelo predeterminado'}): "
             + ("se cortó por tiempo" if res["timed_out"] else "terminó" if res["code"] == 0 else f"terminó con error (código {res['code']})")
             + f" en {res['seconds'] // 60} min {res['seconds'] % 60} s, {len(res['tools'])} acciones"
             + (f", sesión {st['session']}" if st["session"] else "") + "."]
    if res["errors"]:
        lines.append("ERRORES DE OPENCODE: " + " | ".join(res["errors"][:3]))
    elif res["code"] not in (0, None) and res["stderr"]:
        lines.append("ERROR: " + res["stderr"][-300:])
    final = (res["text"][-1] if res["text"] else "").strip()
    if final:
        lines.append("RESPUESTA DE OPENCODE:\n" + (final if len(final) <= 1500 else final[:1500] + "…"))
    lines.append("ARCHIVOS CAMBIADOS: " + (", ".join(changed[:25]) + (f" y {len(changed) - 25} más" if len(changed) > 25 else "")
                                           if changed else "ninguno"))
    ok, report = verify(work, changed) if changed else (True, [])
    failed_run = res["timed_out"] or res["code"] not in (0, None) or bool(res["errors"])
    if report:
        lines.append("VERIFICACIÓN AUTOMÁTICA:\n" + "\n".join(f"- {r}" for r in report))
    if ok and not failed_run and changed:
        st["fails"] = 0
        lines.append("SIGUIENTE PASO: el trabajo está hecho y verificado. Completá la tarea YA con kanban_complete y un "
                     "resumen de lo que hizo OpenCode (archivos y cómo se prueba). No vuelvas a verificar ni repitas comandos.")
    else:
        st["fails"] = st.get("fails", 0) + 1
        why = ("OpenCode no cambió ningún archivo" if not changed and not failed_run else
               "OpenCode no terminó bien" if failed_run else "la verificación falló")
        if st["fails"] >= MAX_FAILS:
            lines.append(f"SIGUIENTE PASO: {why} y ya van {st['fails']} intentos. Bloqueá la tarea con kanban_block explicando "
                         "el problema (copiá el error de arriba). No sigas intentando.")
        elif not changed and not failed_run:
            lines.append(f"SIGUIENTE PASO: {why} (intento {st['fails']} de {MAX_FAILS}). Si el pedido ya estaba hecho, completá la "
                         "tarea con kanban_complete explicándolo. Si no, volvé a llamar a `equipo programar` con instrucciones más "
                         "concretas (qué archivo y qué cambiar).")
        else:
            lines.append(f"SIGUIENTE PASO: {why} (intento {st['fails']} de {MAX_FAILS}). Volvé a llamar a `equipo programar` "
                         "pidiéndole a OpenCode que corrija exactamente el error de arriba. No lo arregles a mano.")
    state[task["id"]] = st
    _save(state)
    return "\n".join(lines)


# ---------------------------------------------------------------- revisar (solo lectura)

REVIEW_FOOTER = ("\n\n---\nEsto es una REVISIÓN: solo leés y, si hace falta, corrés comandos que no cambian nada (tests, "
                 "linters, grep). No modifiques ningún archivo. Leé solo lo necesario para responder, de a partes. "
                 "Al final respondé en castellano con un INFORME: primero una frase de conclusión; después cada hallazgo "
                 "en una línea con severidad (crítica, alta, media, baja), archivo:línea, el problema y cómo corregirlo. "
                 "Solo lo que verificaste en el código; si algo no lo pudiste confirmar, decilo. Máximo 400 palabras.")


def review(instructions: str, task_id: str | None = None, workdir: str | None = None, new: bool = False,
           timeout: float = RUN_TIMEOUT) -> str:
    """`equipo revisar`: OpenCode lee y analiza el código (agente `plan`, de solo lectura) y devuelve un informe
    corto. Así el modelo que coordina no lee archivo por archivo hasta perderse (el bucle típico de las
    revisiones: lee todo, se compacta el contexto, olvida lo leído y vuelve a empezar)."""
    instructions = (instructions or "").strip()
    if len(instructions) < 10:
        raise BridgeError("decí qué revisar y qué buscar (archivos o partes, tipo de problemas)")
    task = resolve_task(task_id, workdir or os.environ.get("EQUIPO_CWD") or os.getcwd())
    work = task["workspace"]
    model = model_for(task)
    state = _load()
    key = f"{task['id']}:review"
    st = state.get(key) or {"session": "", "calls": 0}
    before = snapshot(work)
    res = run_opencode(work, model, instructions + REVIEW_FOOTER, session="" if new else st.get("session", ""),
                       title=f"Revisión: {task['title']}", timeout=timeout, agent="plan")
    st["session"] = res["session"] or st.get("session", "")
    st["calls"] = st.get("calls", 0) + 1
    state[key] = st
    _save(state)
    changed = changed_files(work, before)
    report = "\n".join(res["text"][-2:]).strip()
    lines = [f"REVISIÓN DE OPENCODE ({model or 'modelo predeterminado'}): "
             + ("se cortó por tiempo" if res["timed_out"] else "terminó" if res["code"] == 0 else f"terminó con error (código {res['code']})")
             + f" en {res['seconds'] // 60} min {res['seconds'] % 60} s, {len(res['tools'])} lecturas/comandos."]
    if res["errors"]:
        lines.append("ERRORES DE OPENCODE: " + " | ".join(res["errors"][:3]))
    if changed:
        lines.append("ATENCIÓN: cambiaron archivos durante la revisión (no debería): " + ", ".join(changed[:10]))
    if report:
        lines.append("INFORME:\n" + (report if len(report) <= 4000 else report[:4000] + "…"))
        if st["calls"] >= 3:
            lines.append("SIGUIENTE PASO: ya hiciste varias revisiones en esta tarea. Con lo que tenés, completá YA: si la "
                         "tarea pide dejar el informe en un archivo, guardalo con write_file; después kanban_complete con el "
                         "resumen. No sigas leyendo código.")
        else:
            lines.append("SIGUIENTE PASO: si la tarea pide dejar el informe en un archivo, guardá este INFORME con write_file. "
                         "Después completá con kanban_complete y un resumen (conclusión y hallazgos más graves). Si falta "
                         "revisar algo puntual, volvé a llamar a `equipo revisar` diciendo SOLO eso (recuerda lo anterior). "
                         "No leas los archivos a mano.")
    else:
        lines.append("SIGUIENTE PASO: OpenCode no devolvió informe. Volvé a llamar a `equipo revisar` con un pedido más "
                     "acotado (qué archivos, qué buscar). Si vuelve a fallar, bloqueá la tarea con kanban_block copiando el error.")
    return "\n".join(lines)
