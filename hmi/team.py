"""Panel "Equipo": los subagentes del agente principal, sus tareas del kanban y OpenCode.

Lectura
  Perfiles: <HERMES_HOME> (el agente principal) y data/crew/<nombre>/ (profile.yaml con la
  descripción, config.yaml con el modelo). Tareas: <HERMES_HOME>/kanban.db en solo lectura (WAL de SQLite:
  leer no bloquea al despachador de Hermes).

OpenCode
  ~/.config/opencode/opencode.json. Se cambia solo la clave "model" (validada contra `opencode models`),
  con copia previa y escritura atómica; el resto del archivo queda igual.
"""

from __future__ import annotations

import asyncio
import functools
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import tempfile
import time
from pathlib import Path

from . import languages, plain, providers, yamlfile
from .i18n import T
from .config import settings
from .identity import main_label
from .monitor import redact
from .projects import listing as project_listing, project_of

log = logging.getLogger("hmi.team")

ACTIVE = ("running", "claimed", "ready", "todo", "triage", "review", "blocked", "scheduled")
MAX_TEXT = 1500
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_MODEL = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._:/@+-]+$")


def _yaml(path: Path) -> dict:
    try:
        return yamlfile.load(path)
    except Exception:  # noqa: BLE001 — archivo ausente o inválido: sin datos
        return {}


def _model_label(cfg: dict) -> str:
    model = (cfg.get("model") or {}) if isinstance(cfg.get("model"), dict) else {"default": cfg.get("model")}
    name = str(model.get("default") or "")
    name = re.sub(r"-0000\d-of-0000\d\.gguf$|\.gguf$", "", name)
    return name or "?"


def is_profile(path: Path) -> bool:
    """Un perfil real: carpeta visible con config.yaml. Hermes guarda cosas internas (p. ej. ".deleted")
    en la misma carpeta y no son subagentes."""
    return path.is_dir() and not path.name.startswith(".") and (path / "config.yaml").is_file()


def profiles(home: Path | None = None) -> list[dict]:
    """El agente principal y cada subagente, con descripción, modelo y personalidad (primer renglón)."""
    home = home or settings.hermes_home
    out = []
    from . import crew
    entries = [("default", home)] + sorted((n, crew.dir_of(n)) for n in crew.names())
    for name, path in entries:
        meta = _yaml(path / "profile.yaml")
        soul = ""
        try:
            soul = next((ln.strip("#_* ").strip() for ln in (path / "SOUL.md").read_text().splitlines()
                         if ln.strip() and not ln.startswith("#")), "")
        except OSError:
            pass
        out.append({"id": name, "main": name == "default",
                    "name": main_label(home) if name == "default" else name,
                    "description": str(meta.get("description") or "").strip()
                    or (T("Agente principal: coordina al equipo.") if name == "default" else ""),
                    "model": _model_label(cfg := _yaml(path / "config.yaml")),
                    "node": {"url": str(((cfg.get("model") or {}) if isinstance(cfg.get("model"), dict) else {}).get("base_url") or ""),
                             "model": str(((cfg.get("model") or {}) if isinstance(cfg.get("model"), dict) else {}).get("default") or "")},
                    "eyes": _eyes(cfg),
                    "soul": soul[:200]})
    return out


def _db(home: Path) -> sqlite3.Connection | None:
    path = home / "kanban.db"
    if not path.exists():
        return None
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2)
    con.row_factory = sqlite3.Row
    return con


def is_paused(row) -> bool:
    """Pausada = estacionada en "scheduled" sin fecha de despertar: el despachador no la toma hasta que
    alguien la reanude (`hermes kanban unblock`). Con fecha es una tarea programada, no pausada."""
    keys = row.keys() if hasattr(row, "keys") else row
    return row["status"] == "scheduled" and not (row["scheduled_until"] if "scheduled_until" in keys else None)


# buscar claves en el texto de cada tarea es lo que más tarda, y las terminadas ya no cambian
_redact = functools.lru_cache(maxsize=4096)(redact)


def _clip(text, n: int = MAX_TEXT) -> str:
    text = _redact(str(text or "")).strip()
    return text if len(text) <= n else text[: n - 1] + "…"


FINISHED = ("done", "archived")
STUCK = ("blocked", "triage")


def _why(run, task) -> str:
    """Con qué motivo se trabó: lo que quedó en su última ejecución o en la tarea."""
    return str((run["error"] or run["summary"] if run else "") or task["last_failure_error"] or "")


def _has_links(con) -> bool:
    return "child_id" in [c[1] for c in con.execute("PRAGMA table_info(task_links)")]


def _related(con, task_id: str, side: str) -> list[dict]:
    """Tareas unidas a esta por una dependencia: side="parents" (de las que depende) o "children" (las que la esperan)."""
    if not _has_links(con):
        return []
    me, other = ("child_id", "parent_id") if side == "parents" else ("parent_id", "child_id")
    rows = con.execute(f"SELECT t.* FROM task_links l JOIN tasks t ON t.id = l.{other} WHERE l.{me} = ? "
                       "AND t.status != 'archived' ORDER BY t.created_at", (task_id,)).fetchall()
    return [{"id": r["id"], "title": r["title"], "status": r["status"], "assignee": r["assignee"], "paused": is_paused(r),
             "created": r["created_at"], "started": r["started_at"], "completed": r["completed_at"]} for r in rows]


def brief(ids: list[str], home: Path | None = None) -> dict[str, dict]:
    """{id: título y estado} de esas tareas, también las archivadas. Las que se borraron no aparecen."""
    ids = list(dict.fromkeys(ids))
    con = _db(home or settings.hermes_home) if ids else None
    if con is None:
        return {}
    try:
        out = {}
        for i in range(0, len(ids), 500):                # SQLite acepta una cantidad limitada de valores por consulta
            part = ids[i:i + 500]
            for r in con.execute(f"SELECT id, title, status, completed_at FROM tasks WHERE id IN ({','.join('?' * len(part))})", part):
                done = r["status"] == "archived" and r["completed_at"]          # se hizo y después se guardó
                out[r["id"]] = {"title": _clip(r["title"], 200), "status": "done" if done else r["status"]}
        return out
    except sqlite3.Error as e:
        log.warning("kanban: %s", e)
        return {}
    finally:
        con.close()


def dependents(ids: list[str], home: Path | None = None) -> list[dict]:
    """Tareas sin terminar (fuera de `ids`) que esperan a alguna de `ids`."""
    con = _db(home or settings.hermes_home)
    if con is None or not ids:
        return []
    try:
        if not _has_links(con):
            return []
        q = ",".join("?" * len(ids))
        rows = con.execute(f"SELECT DISTINCT t.id, t.title, t.status FROM task_links l JOIN tasks t ON t.id = l.child_id "
                           f"WHERE l.parent_id IN ({q}) AND t.id NOT IN ({q}) AND t.status NOT IN ('done', 'archived')",
                           (*ids, *ids)).fetchall()
        return [{"id": r["id"], "title": r["title"], "status": r["status"]} for r in rows]
    except sqlite3.Error as e:
        log.warning("kanban: %s", e)
        return []
    finally:
        con.close()


def tasks(home: Path | None = None, limit: int = 40) -> list[dict]:
    """Tareas recientes del tablero (las activas primero), con su última ejecución."""
    from . import worker
    con = _db(home or settings.hermes_home)
    if con is None:
        return []
    try:
        until = "scheduled_until" if "scheduled_until" in [c[1] for c in con.execute("PRAGMA table_info(tasks)")] \
            else "NULL AS scheduled_until"
        rows = con.execute(
            "SELECT id, title, body, assignee, status, created_by, created_at, started_at, completed_at, "
            f"workspace_kind, workspace_path, result, last_failure_error, {until} FROM tasks WHERE status != 'archived' "
            "ORDER BY COALESCE(completed_at, started_at, created_at) DESC LIMIT ?", (limit,)).fetchall()
        # dependencias sin terminar: a cuántas espera cada tarea y cuántas la esperan
        waits, needed, after = {}, {}, {}
        if rows and _has_links(con):
            q = ",".join("?" * len(rows))
            ids = [r["id"] for r in rows]
            for child, parent in con.execute(f"SELECT l.child_id, l.parent_id FROM task_links l JOIN tasks p ON p.id = l.parent_id "
                                             f"WHERE l.child_id IN ({q}) AND p.status NOT IN ('done', 'archived')", ids):
                after.setdefault(child, []).append(parent)       # la lista las dibuja debajo de la que esperan
            waits = {k: len(v) for k, v in after.items()}
            for parent, n in con.execute(f"SELECT l.parent_id, COUNT(*) FROM task_links l JOIN tasks c ON c.id = l.child_id "
                                         f"WHERE l.parent_id IN ({q}) AND c.status NOT IN ('done', 'archived') GROUP BY l.parent_id", ids):
                needed[parent] = n
        out = []
        for r in rows:
            run = con.execute("SELECT status, outcome, started_at, ended_at, summary, error FROM task_runs "
                              "WHERE task_id = ? ORDER BY id DESC LIMIT 1", (r["id"],)).fetchone()
            runs = con.execute("SELECT COUNT(*) FROM task_runs WHERE task_id = ?", (r["id"],)).fetchone()[0]
            comments = con.execute("SELECT author, body, created_at FROM task_comments WHERE task_id = ? "
                                   "ORDER BY id DESC LIMIT 3", (r["id"],)).fetchall()
            took = None
            if run and run["started_at"] and run["ended_at"]:
                took = int(run["ended_at"]) - int(run["started_at"])
            out.append({
                "id": r["id"], "title": r["title"], "body": _clip(r["body"], 800), "assignee": r["assignee"],
                "status": r["status"], "now": worker.doing(r["id"], r["status"]), "paused": is_paused(r), "created_by": r["created_by"], "created": r["created_at"],
                "started": r["started_at"], "completed": r["completed_at"],
                "workspace": r["workspace_path"] if r["workspace_kind"] == "dir" else (r["workspace_kind"] or ""),
                "project": project_of(r["workspace_path"]) if r["workspace_kind"] == "dir" else None,
                "summary": _clip((run["summary"] if run else None) or r["result"] or ""),
                "error": _clip((run["error"] if run else None) or r["last_failure_error"] or "", 400),
                "outcome": run["outcome"] if run else None, "took": took, "runs": runs,
                "plain": plain.explain(_why(run, r)) if r["status"] in STUCK else None,
                "waits": waits.get(r["id"], 0), "needed": needed.get(r["id"], 0), "after": after.get(r["id"], []),
                "comments": [{"author": c["author"], "body": _clip(c["body"], 300), "at": c["created_at"]}
                             for c in comments]})
        out.sort(key=lambda t: (t["status"] not in ACTIVE[:2], 0))
        return out
    except sqlite3.Error as e:
        log.warning("kanban: %s", e)
        return []
    finally:
        con.close()


def task_detail(task_id: str, home: Path | None = None) -> dict | None:
    """Una tarea completa: pedido, resultado, todos los comentarios y sus ejecuciones."""
    from . import worker
    if not re.match(r"^t_[A-Za-z0-9]{4,40}$", task_id or ""):
        return None
    con = _db(home or settings.hermes_home)
    if con is None:
        return None
    try:
        r = con.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if not r:
            return None
        runs = con.execute("SELECT id, status, outcome, profile, started_at, ended_at, summary, error FROM task_runs "
                           "WHERE task_id = ? ORDER BY id DESC LIMIT 20", (task_id,)).fetchall() \
            if "profile" in [c[1] for c in con.execute("PRAGMA table_info(task_runs)")] else \
            con.execute("SELECT id, status, outcome, NULL AS profile, started_at, ended_at, summary, error FROM task_runs "
                        "WHERE task_id = ? ORDER BY id DESC LIMIT 20", (task_id,)).fetchall()
        comments = con.execute("SELECT author, body, created_at FROM task_comments WHERE task_id = ? ORDER BY id",
                               (task_id,)).fetchall()
        parents, children = _related(con, task_id, "parents"), _related(con, task_id, "children")
        last = runs[0] if runs else None
        return {
            "id": r["id"], "title": r["title"], "body": _clip(r["body"], 8000), "assignee": r["assignee"],
            "status": r["status"], "now": worker.doing(r["id"], r["status"]), "paused": is_paused(r), "created_by": r["created_by"], "created": r["created_at"],
            "started": r["started_at"], "completed": r["completed_at"],
            "workspace": r["workspace_path"] if r["workspace_kind"] == "dir" else (r["workspace_kind"] or ""),
            "project": project_of(r["workspace_path"]) if r["workspace_kind"] == "dir" else None,
            "summary": _clip((last["summary"] if last else None) or r["result"] or "", 6000),
            "error": _clip((last["error"] if last else None) or r["last_failure_error"] or "", 2000),
            "plain": plain.explain(_why(last, r)) if r["status"] in STUCK else None,
            "comments": [{"author": c["author"], "body": _clip(c["body"], 2000), "at": c["created_at"]} for c in comments],
            "runs": [{"id": x["id"], "status": x["status"], "outcome": x["outcome"], "started": x["started_at"],
                      "ended": x["ended_at"], "summary": _clip(x["summary"], 400), "error": _clip(x["error"], 300)}
                     for x in runs],
            "parents": parents, "children": children,
        }
    except sqlite3.Error as e:
        log.warning("kanban: %s", e)
        return None
    finally:
        con.close()


def _notify_mode() -> str:
    from .runtime import state           # import tardío: runtime importa casi todo
    return state.data.get("team_notify") or "principal"


def _coders() -> list[dict]:
    """Con qué se puede programar, y si está instalado."""
    from . import coders
    return [{"id": c.id, "label": c.label, "url": c.url, "command": c.command, "ok": c.id == coders.DEFAULT or c.available()} for c in coders.listing()]


TEAM_LIMIT = 250            # tareas que viajan en el panel (la lista las muestra de a 20)


def team(home: Path | None = None) -> dict:
    """Todo el panel en una llamada: perfiles con su trabajo actual y estadísticas, y tareas recientes."""
    home = home or settings.hermes_home
    from .team_actions import agent_opencode
    items = tasks(home, limit=TEAM_LIMIT)
    # La lista solo muestra título y estado: los textos largos viajan recortados (el detalle de una
    # tarea los pide enteros). Así se pueden mandar muchas tareas sin que el sondeo pese.
    for t in items:
        t["body"] = _clip(t["body"], 240)
        t["summary"] = _clip(t["summary"], 300)
        if t["status"] == "done":
            t["comments"] = []
    people = profiles(home)
    from . import voices
    for p in people:
        mine = [t for t in items if t["assignee"] == p["id"]]
        p["current"] = next(({"id": t["id"], "title": t["title"], "status": t["status"]}
                             for t in mine if t["status"] in ("running", "claimed")), None)
        p["pending"] = sum(t["status"] in ("ready", "todo", "triage", "blocked", "review", "scheduled") for t in mine)
        p["done"] = sum(t["status"] == "done" for t in mine)
        last = next((t for t in mine if t["completed"]), None)
        p["last"] = {"title": last["title"], "at": last["completed"]} if last else None
        p["voice"] = voices.label(**voices.current(p["id"]))
        p["opencode"] = agent_opencode(p["id"]) if not p["main"] else ""
        if not p["main"]:
            from . import coders
            p["coder"] = coders.of(p["id"]).id
        if not p["main"]:                          # lo que se muestra es con lo que programa de verdad
            from .worker import model_for, model_now
            try:
                p["programs"] = model_for(p["id"])
                now = model_now(p["id"])
                if now["why"]:
                    p["trouble"] = {"why": now["why"], "with": short_model(now["id"]) if now["id"] != p["programs"] else ""}
            except Exception:  # noqa: BLE001
                p["programs"] = p.get("programs") or ""
            if p["programs"]:
                p["model"] = re.sub(r"-0000\d-of-0000\d\.gguf$|\.gguf$", "", p["programs"].split("/", 1)[-1])
        try:
            p["runs"] = runs_on(p)
        except Exception:  # noqa: BLE001 — sin este dato la pantalla se ve igual
            log.exception("equipo: no pude saber con qué trabaja %s", p["id"])
        p["class"] = role_of(p)
        if not p["main"]:
            from .team_actions import custom_soul, look_of
            if p["class"] == "custom":
                p["look"] = look_of(p["id"])
            p["own_soul"] = custom_soul(p["id"], p["class"])
        p["waiting"] = sum(t["status"] in ("blocked", "review", "triage") for t in mine)  # espera una decisión tuya
    from .team_actions import ROLES, SOULS, trash_listing
    return {"profiles": people, "tasks": items, "updated": int(time.time()),
            "coders": _coders(),
            "roles": [{"id": k, "label": v["label"], "description": v["description"], "soul": SOULS[k]}
                      for k, v in ROLES.items()],
            "trash": trash_listing(), "projects": project_listing(), "langs_missing": [x["id"] for x in languages.listing() if x.get("mb")],
            "notify": _notify_mode()}


def runs_on(p: dict) -> dict | None:
    """Con qué trabaja un agente ahora, para verlo de un vistazo: {"model", "local", "server", "state", "note"}.
    state: ok · sub (otro reemplaza al suyo) · bad (no puede trabajar)."""
    from . import nodes, services, system, worker
    if p["main"]:
        m = system.models().get("main") or {}
        url, model, chosen, why = nodes.norm_url(m["url"]) if m.get("url") else "", m.get("model") or "", "", ""
        n = nodes.find(url) if url else None
        why = T("su servidor no responde") if n and not n.ok else ""
        if not model:
            return None
    else:
        now = worker.model_now(p["id"])
        job = next((j for j in list(worker.jobs.values()) if j.agent == p["id"] and j.model), None)
        mid, chosen, why = (job.model if job else now["id"]), now["chosen"], now["why"]
        if not mid:
            return {"model": "", "local": True, "server": "", "state": "bad", "note": T("sin modelo elegido")}
        spot = nodes.place_of(mid)
        url, model = spot["url"], mid
        n = nodes.find(url) if url else None
    local = bool(url) and not nodes.outside(url)
    out = {"model": short_model(model), "local": local, "server": n.name if n else "", "state": "ok", "note": ""}
    if chosen and model != chosen:
        return {**out, "state": "sub", "id": model, "wants": short_model(chosen), "why": why or T("no atendía"), "note": T("en lugar de {0}: {1}", short_model(chosen), why or T("no atendía"))}
    if why:
        return {**out, "state": "bad", "note": why}
    if not local and not p["main"]:
        sid = services.service_of(model)
        cap = services.limits().get(sid)
        used = (services.spent().get(sid) or {}).get("today", {}).get(cap["unit"], 0) if cap else 0
        out["note"] = T("con cupo · {0}% del tope de hoy", round(100 * used / cap["value"])) if cap else T("con cupo")
    return out


# La "clase" de cada agente (color de su ficha): el rol con que se lo dio de alta, guardado por la HMI; para los
# creados antes, se deduce de su descripción.
# el orden importa: el alma del desarrollador dice "nunca escribas código a mano", así que "dev" va antes que "writer"
def _eyes(cfg: dict) -> dict:
    aux = cfg.get("auxiliary") if isinstance(cfg.get("auxiliary"), dict) else {}
    v = aux.get("vision") if isinstance(aux.get("vision"), dict) else {}
    return {"url": str(v.get("base_url") or ""), "model": str(v.get("model") or "")}


_CLASS_HINTS = [("architect", r"arquitect|architect"), ("designer", r"diseñador/?a? 3d|modela.* 3d|3d designer"), ("vision", r"visi[oó]n|capturas|imágenes|screenshot"), ("security", r"seguridad|vulnerab|auditor|security"), ("research", r"investig|busca.*informaci|fuentes|research"),
                ("dev", r"desarroll|program|opencode|código|develop"), ("writer", r"redact|textos|escrib|writer|copywrit")]


# Lo que la lista muestra de una tarea terminada; el pedido, el resultado y los comentarios se piden al abrirla
_ROW = ("id", "title", "assignee", "status", "created_by", "created", "started", "completed", "project", "took", "runs", "needed", "after", "paused")


def message(have: str = "") -> dict:
    """El equipo para la app. `have`: la firma de lo que esa pantalla ya tiene; si no cambió nada, solo se le avisa."""
    data = team()
    data["tasks"] = [{k: t[k] for k in _ROW if t.get(k)} if t.get("status") in FINISHED else t for t in data.get("tasks") or []]
    now = data.pop("updated", 0)
    sig = hashlib.sha1(json.dumps(data, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:16]
    return {"type": "team", "sig": sig, "same": True} if have == sig else {"type": "team", "sig": sig, "updated": now, **data}


def role_of(p: dict) -> str:
    if p.get("main"):
        return "lead"
    from .team_actions import stored_role
    r = stored_role(p["id"])
    if r:
        return r
    text = f"{p.get('description') or ''} {p.get('soul') or ''}".lower()
    return next((k for k, rx in _CLASS_HINTS if re.search(rx, text)), "custom")


# ---------------------------------------------------------------- OpenCode

def opencode_path() -> Path:
    return Path(os.environ.get("HMI_OPENCODE_CONFIG", str(Path.home() / ".config" / "opencode" / "opencode.json")))


def _opencode_bin() -> str | None:
    return shutil.which("opencode") or next((str(p) for p in [Path.home() / ".npm-global" / "bin" / "opencode"]
                                             if p.exists()), None)


def opencode_available() -> bool:
    """¿Hay OpenCode para el equipo? En el stack vive en la imagen de trabajo, no en la de la app."""
    if settings.stack:
        from . import sandbox
        return sandbox.image_ready()
    return bool(_opencode_bin())


async def _opencode_cmd(args: list[str], timeout: float, give_up=None) -> tuple[int | None, str]:
    """Corre `opencode ARGS` donde vive OpenCode, en una carpeta vacía ({dir} se reemplaza por ella).
    Devuelve (código, salida sin colores); código None si no está o no terminó a tiempo."""
    if settings.stack:
        from . import sandbox
        try:
            r = await asyncio.to_thread(sandbox.run_tool, ["opencode", *args], timeout=timeout, **({"give_up": give_up} if give_up else {}))
        except sandbox.SandboxError as e:
            return None, str(e)
        if r.timed_out:
            return None, ""
        return r.returncode, _ANSI.sub("", r.stdout + r.stderr)
    exe = _opencode_bin()
    if not exe:
        return None, T("OpenCode no está instalado")
    with tempfile.TemporaryDirectory(prefix="hmi-opencode-") as d:
        proc = await asyncio.create_subprocess_exec(exe, *[a.replace("{dir}", d) for a in args],
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, cwd=d)
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), timeout)
        except asyncio.TimeoutError:
            proc.kill()
            return None, ""
    return proc.returncode, _ANSI.sub("", out.decode(errors="replace"))


def opencode_config() -> dict:
    path = opencode_path()
    try:
        cfg = json.loads(path.read_text())
    except (OSError, ValueError) as e:
        return {"available": opencode_available(), "error": T("no pude leer {0}: {1}", path.name, type(e).__name__)}
    providers = []
    for pid, p in (cfg.get("provider") or {}).items():
        if not isinstance(p, dict):
            continue
        providers.append({"id": pid, "name": p.get("name") or pid, "key": bool((p.get("options") or {}).get("apiKey")),
                          "url": (p.get("options") or {}).get("baseURL") or "",
                          "models": [{"id": f"{pid}/{mid}", "name": (m or {}).get("name") or mid,
                                      "context": ((m or {}).get("limit") or {}).get("context")}
                                     for mid, m in (p.get("models") or {}).items()]})
    return {"available": opencode_available(), "model": cfg.get("model") or "", "providers": providers,
            "accounts": accounts(),
            "catalog": [{"id": k, "name": v[0], "keys": v[1], "url": providers_url(k)} for k, v in ACCOUNT_PROVIDERS.items()]}


_models_cache: tuple[float, list[str]] = (0.0, [])


async def opencode_models(refresh: bool = False) -> list[str]:
    """`opencode models` (proveedor/modelo), con caché de 10 minutos."""
    global _models_cache
    if not refresh and _models_cache[1] and time.time() - _models_cache[0] < 600:
        return _models_cache[1]
    code, out = await _opencode_cmd(["models"], 90)
    models = [] if code is None else [ln.strip() for ln in out.splitlines() if _MODEL.match(ln.strip())]
    if models:
        _models_cache = (time.time(), models)
    return models or _models_cache[1] or configured_models()


def configured_models() -> list[str]:
    """Los modelos anotados en opencode.json: lo que se sabe seguro aunque OpenCode no conteste."""
    return [m["id"] for p in opencode_config().get("providers") or [] for m in p["models"]]


class OpenCodeError(Exception):
    pass


def _write_opencode(cfg: dict, raw: str) -> str:
    """Guarda opencode.json de forma atómica con copia previa (se guardan las últimas 10)."""
    path = opencode_path()
    backup = path.with_name(f"{path.name}.bak-{time.strftime('%Y%m%d-%H%M%S')}")
    backup.write_text(raw)
    fd, tmp = tempfile.mkstemp(prefix=".opencode-", dir=path.parent)
    with os.fdopen(fd, "w") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.chmod(tmp, path.stat().st_mode & 0o777)
    os.replace(tmp, path)
    for old in sorted(path.parent.glob(f"{path.name}.bak-*"))[:-10]:      # se guardan las últimas 10
        old.unlink(missing_ok=True)
    return backup.name


# ---------------------------------------------------------------- cuentas (proveedores en internet)
# OpenCode trae el catálogo de modelos de cada proveedor: con la clave guardada en su auth.json, aparecen todos.
ACCOUNT_PROVIDERS = {pid: (p["name"], p["keys"]) for pid, p in providers.KNOWN.items()}


def providers_url(pid: str) -> str:
    return providers.KNOWN[pid]["url"]


def opencode_auth_path() -> Path:
    """auth.json de OpenCode que usan los agentes: el del entorno aislado si lo hay, si no el de la máquina."""
    from . import sandbox
    if sandbox.enabled():
        return sandbox.opencode_data_dir() / "auth.json"
    return Path.home() / ".local" / "share" / "opencode" / "auth.json"


def _auth() -> dict:
    try:
        data = json.loads(opencode_auth_path().read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def accounts() -> list[dict]:
    """Las cuentas guardadas (nunca la clave)."""
    return [{"id": pid, "name": ACCOUNT_PROVIDERS.get(pid, (pid,))[0]} for pid in sorted(_auth())]


def account_keys() -> dict[str, str]:
    """{servicio: clave}. Solo para el servidor: a la pantalla va accounts()."""
    return {pid: str(d["key"]) for pid, d in _auth().items() if isinstance(d, dict) and d.get("key")}


def _write_auth(data: dict) -> None:
    path = opencode_auth_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=2)
    os.chmod(tmp, 0o600)
    tmp.replace(path)


async def add_account(pid: str, key: str) -> int:
    """Guarda la clave de un proveedor y devuelve cuántos modelos suyos ve OpenCode ahora."""
    global _models_cache
    pid = (pid or "").strip()
    key = (key or "").strip()
    if pid not in ACCOUNT_PROVIDERS:
        raise OpenCodeError(T("proveedor desconocido"))
    if not (8 <= len(key) <= 400) or any(c.isspace() for c in key):
        raise OpenCodeError(T("esa clave no parece válida: pegala completa, sin espacios"))
    if not providers.KNOWN[pid].get("code_only"):
        bad = (await asyncio.to_thread(providers.check, pid, key))[0]
        if bad == "clave":
            raise OpenCodeError(T("{0} no acepta esa clave: fijate que esté entera y que siga activa", ACCOUNT_PROVIDERS[pid][0]))
        if bad:
            raise OpenCodeError(T("no pude hablar con {0}: probá de nuevo en un momento", ACCOUNT_PROVIDERS[pid][0]))
    data = _auth()
    data[pid] = {"type": "api", "key": key}
    await asyncio.to_thread(_write_auth, data)
    _models_cache = (0.0, [])
    log.info("OpenCode: cuenta de %s guardada", pid)
    return sum(m.startswith(f"{pid}/") for m in await opencode_models(True))


async def remove_account(pid: str) -> None:
    global _models_cache
    data = _auth()
    if pid not in data:
        raise OpenCodeError(T("esa cuenta no está guardada"))
    try:
        default = json.loads(opencode_path().read_text()).get("model") or ""
    except (OSError, ValueError):
        default = ""
    if pid != "opencode" and default.startswith(f"{pid}/"):
        raise OpenCodeError(T("su modelo es el predeterminado: elegí otro antes de quitarla"))
    from . import main_model
    if pid in providers.KNOWN and main_model.current()["url"] == providers.KNOWN[pid]["url"]:
        raise OpenCodeError(T("lo usa {0}: primero dale otro modelo", main_label()))
    del data[pid]
    await asyncio.to_thread(_write_auth, data)
    _models_cache = (0.0, [])
    log.info("OpenCode: cuenta de %s quitada", pid)


async def set_opencode_model(model: str, who: str = "") -> str:
    """Cambia el modelo por defecto de OpenCode. Devuelve el anterior."""
    if not _MODEL.match(model or "") or model not in await opencode_models():
        raise OpenCodeError(T("ese modelo no está en la lista de OpenCode"))
    raw = opencode_path().read_text()
    cfg = json.loads(raw)
    before = cfg.get("model") or ""
    if before == model:
        return before
    cfg["model"] = model
    backup = _write_opencode(cfg, raw)
    from . import crew, model_log
    from .team_actions import agent_opencode
    for name in crew.names():                     # los que usan el predeterminado cambian con él
        if not agent_opencode(name):
            model_log.chose(name, before, model, "default", who)
    log.info("OpenCode: modelo por defecto %s → %s (copia %s)", before, model, backup)
    return before


# ---------------------------------------------------------------- servidores de modelos de la red

_URL = re.compile(r"^https?://[A-Za-z0-9.\-]+(:\d{1,5})?(/[A-Za-z0-9._~\-/]*)?$")


def _norm_url(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    if not _URL.match(url):
        raise OpenCodeError(T("la dirección tiene que ser como http://192.168.1.30:8080/v1"))
    return url if url.endswith("/v1") else f"{url}/v1"


async def probe_server(url: str, key: str = "") -> dict:
    """¿Responde ese servidor (llama.cpp, Ollama, LM Studio, vLLM…) y qué modelos tiene? GET <url>/models."""
    import httpx
    url = _norm_url(url)
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    t0 = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(8, connect=4)) as c:
            r = await c.get(f"{url}/models", headers=headers)
    except httpx.HTTPError as e:
        return {"ok": False, "url": url, "error": T("no responde ({0})", type(e).__name__)}
    took = round(time.monotonic() - t0, 2)
    if r.status_code != 200:
        return {"ok": False, "url": url, "error": T("respondió {0}", r.status_code), "took": took}
    try:
        data = r.json().get("data") or []
        models = [str(m.get("id")) for m in data if isinstance(m, dict) and m.get("id")]
    except (ValueError, AttributeError):
        return {"ok": False, "url": url, "error": T("no parece una API compatible con OpenAI"), "took": took}
    clean = [re.sub(r"-0000\d-of-0000\d$", "", m.rsplit("/", 1)[-1].removesuffix(".gguf")) for m in models]
    return {"ok": True, "url": url, "models": sorted(set(clean))[:40], "took": took}


def _provider_id(name: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:30]
    return s or "servidor"


async def add_server(name: str, url: str, key: str = "", models: list[str] | None = None) -> dict:
    """Suma un servidor de la red a OpenCode (como proveedor compatible con OpenAI) con sus modelos."""
    name = re.sub(r"\s+", " ", name or "").strip()[:60]
    if len(name) < 2:
        raise OpenCodeError(T("poné un nombre para el servidor"))
    probe = await probe_server(url, key)
    if not probe["ok"]:
        raise OpenCodeError(T("el servidor {0} {1}", probe['url'], probe['error']))
    chosen = [m for m in (models or probe["models"]) if re.fullmatch(r"[A-Za-z0-9._:@+-]{1,120}", m)]
    if not chosen:
        raise OpenCodeError(T("ese servidor no ofrece ningún modelo"))
    raw = opencode_path().read_text()
    cfg = json.loads(raw)
    providers = cfg.setdefault("provider", {})
    pid = _provider_id(name)
    if pid in ("opencode", "local") or (pid in providers and (providers[pid].get("options") or {}).get("baseURL") != probe["url"]):
        pid = f"{pid}-{len(providers) + 1}"
    entry = {"npm": "@ai-sdk/openai-compatible", "name": name, "options": {"baseURL": probe["url"]},
             "models": {m: {"name": m} for m in chosen}}
    if key:
        entry["options"]["apiKey"] = key
    providers[pid] = entry
    backup = _write_opencode(cfg, raw)
    global _models_cache
    _models_cache = (0.0, [])
    log.info("OpenCode: servidor %s (%s) agregado con %d modelos (copia %s)", pid, probe["url"], len(chosen), backup)
    return {"id": pid, "models": [f"{pid}/{m}" for m in chosen]}


from .nodes import NOT_CHAT as _NOT_CHAT, short_model          # noqa: E402 — modelos que no conversan: no programan


async def code_with(url: str, model: str) -> None:
    """El modelo predeterminado para programar, si todavía no hay uno: el de ese servidor."""
    cfg = json.loads(opencode_path().read_text())
    if cfg.get("model"):
        return
    from .nodes import norm_url
    if providers.of(url):
        mine = providers.closest(f"{providers.of(url)}/{model}", await opencode_models(True))
        if mine:
            await set_opencode_model(mine)
        return
    global _models_cache
    _models_cache = (0.0, [])
    for pid, p in (cfg.get("provider") or {}).items():
        if norm_url(str(((p or {}).get("options") or {}).get("baseURL") or "http://x")) == url:
            await set_opencode_model(f"{pid}/{model.rsplit('/', 1)[-1]}")
            return


async def local_swapped(url: str, model: str) -> None:
    """Ese servidor ahora corre otro modelo: el predeterminado y los agentes que usaban el de antes pasan a este, y los nombres viejos se van."""
    from . import crew
    from .nodes import norm_url
    from .team_actions import agent_opencode, set_agent_opencode
    global _models_cache
    raw = opencode_path().read_text()
    cfg = json.loads(raw)
    pid = next((k for k, p in (cfg.get("provider") or {}).items() if norm_url(str(((p or {}).get("options") or {}).get("baseURL") or "http://x")) == url), "")
    if not pid or model not in (cfg["provider"][pid].get("models") or {}):
        return
    _models_cache = (0.0, [])
    new = f"{pid}/{model}"
    if str(cfg.get("model") or "").startswith(f"{pid}/") and cfg["model"] != new:
        await set_opencode_model(new)
    for name in crew.names():
        if (now := agent_opencode(name)).startswith(f"{pid}/") and now != new:
            await set_agent_opencode(name, new)
    raw = opencode_path().read_text()
    cfg = json.loads(raw)
    if set(cfg["provider"][pid]["models"]) != {model}:
        cfg["provider"][pid]["models"] = {model: cfg["provider"][pid]["models"][model]}
        _write_opencode(cfg, raw)
    _models_cache = (0.0, [])


def _model_ok(m: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9._:@+-]{1,120}", m or "")) and not _NOT_CHAT.search(m)


def sync_servers(found) -> int:
    """Una sola lista de servidores: cada servidor que responde (nodes.listing) también queda para OpenCode, con
    todos sus modelos. Suma lo que falta; no borra nada (un modelo que ya no está lo puede estar usando un agente).
    Devuelve cuántos servidores cambió."""
    from .nodes import norm_url, NodeError
    path = opencode_path()
    try:
        raw = path.read_text()
        cfg = json.loads(raw)
    except (OSError, ValueError):
        return 0
    providers = cfg.setdefault("provider", {})
    by_url = {}
    for pid, p in providers.items():
        try:
            by_url[norm_url(str(((p or {}).get("options") or {}).get("baseURL") or ""))] = pid
        except NodeError:
            pass
    changed = 0
    for n in found:
        # llama.cpp informa la ruta del archivo: OpenCode lo pide por el nombre (el servidor atiende cualquiera)
        models = [m for m in dict.fromkeys(str(x).rsplit("/", 1)[-1] for x in (n.models or [])) if _model_ok(m)]
        if not n.ok or not models:
            continue
        pid = by_url.get(n.url)
        if pid is None:
            pid = _provider_id(n.name or "servidor")
            if pid in ("opencode", "local") or pid in providers:
                pid = f"{pid}-{len(providers) + 1}"
            providers[pid] = {"npm": "@ai-sdk/openai-compatible", "name": n.name or pid,
                              "options": {"baseURL": n.url, **({"apiKey": n.key} if n.key else {})}, "models": {}}
            by_url[n.url] = pid
        have = providers[pid].setdefault("models", {})
        new = [m for m in models if m not in have]
        junk = [m for m in have if _NOT_CHAT.search(m)]
        rename = n.source == "manual" and n.name and providers[pid].get("name") != n.name   # un solo nombre por máquina
        if new or junk or rename:
            for m in new:
                have[m] = {"name": m}
            for m in junk:
                del have[m]
            if rename:
                providers[pid]["name"] = n.name
            changed += 1
    if changed:
        backup = _write_opencode(cfg, raw)
        global _models_cache
        _models_cache = (0.0, [])
        log.info("OpenCode: %d servidor(es) sincronizados con la lista de servidores (copia %s)", changed, backup)
    return changed


def remove_servers_at(url: str) -> int:
    """Saca de OpenCode los proveedores con esa dirección (al quitar un servidor de la lista)."""
    from .nodes import norm_url, NodeError
    url = norm_url(url)
    try:
        raw = opencode_path().read_text()
        cfg = json.loads(raw)
    except (OSError, ValueError):
        return 0
    providers = cfg.get("provider") or {}
    gone = []
    for pid, p in list(providers.items()):
        try:
            same = norm_url(str(((p or {}).get("options") or {}).get("baseURL") or "")) == url
        except NodeError:
            same = False
        if same:
            if str(cfg.get("model") or "").startswith(f"{pid}/"):
                raise OpenCodeError(T("tiene el modelo predeterminado para programar: elegí otro antes de quitarlo"))
            gone.append(pid)
    for pid in gone:
        del providers[pid]
    if gone:
        _write_opencode(cfg, raw)
        global _models_cache
        _models_cache = (0.0, [])
    return len(gone)


def provider_urls() -> dict[str, str]:
    """{proveedor de OpenCode: dirección} de los servidores de la red (los de internet no tienen)."""
    try:
        cfg = json.loads(opencode_path().read_text())
    except (OSError, ValueError):
        return {}
    return {pid: str(((p or {}).get("options") or {}).get("baseURL") or "")
            for pid, p in (cfg.get("provider") or {}).items()
            if isinstance(p, dict) and str(((p.get("options") or {}).get("baseURL") or "")).startswith("http")}


def remove_server(pid: str) -> None:
    raw = opencode_path().read_text()
    cfg = json.loads(raw)
    providers = cfg.get("provider") or {}
    if pid not in providers:
        raise OpenCodeError(T("ese servidor no existe"))
    if str(cfg.get("model") or "").startswith(f"{pid}/"):
        raise OpenCodeError(T("es el modelo predeterminado: elegí otro antes de quitarlo"))
    del providers[pid]
    backup = _write_opencode(cfg, raw)
    global _models_cache
    _models_cache = (0.0, [])
    log.info("OpenCode: servidor %s quitado (copia %s)", pid, backup)


async def test_opencode_model(model: str, timeout: float = 120) -> dict:
    """Le pide al modelo una respuesta mínima con `opencode run` en una carpeta vacía: ¿responde, en cuánto?"""
    if not _MODEL.match(model or "") or model not in await opencode_models():
        return {"ok": False, "error": T("ese modelo no está en la lista de OpenCode")}
    if not opencode_available():
        return {"ok": False, "error": T("OpenCode no está instalado")}
    t0 = time.monotonic()
    from . import model_down
    refused = model_down.Refused(model)
    code, text = await _opencode_cmd(["run", *(["--print-logs"] if settings.stack else []), "--dir", "{dir}", "-m", model,
                                      "Respondé solamente con la palabra: LISTO"], timeout, refused if settings.stack else None)
    if refused.gave_up:
        if (v := refused.verdict) and v["kind"] != "brief":
            model_down.mark(model, **v)
            return {"ok": False, "error": v["why"][0].upper() + v["why"][1:]}
        return {"ok": False, "error": T("el servicio no lo atiende: {0}", refused.why or T("sin explicación"))}
    text = "\n".join(ln for ln in (text or "").splitlines() if not ln.startswith("timestamp="))
    if code is None:
        return {"ok": False, "error": text or T("no respondió en {0} s", int(timeout))}
    took = round(time.monotonic() - t0, 1)
    text = text.strip()
    ok = code == 0 and "LISTO" in text.upper()
    if ok:
        model_down.clear(model)
    return {"ok": ok, "took": took, "output": _clip(text, 400),
            "error": None if ok else (why[1].strip()[:200] if (why := re.search(r"^Error: (.+)", text, re.M)) else
                                      T("salió con código {0}", code) if code else T("respuesta inesperada"))}
