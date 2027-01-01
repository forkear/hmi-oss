"""Ver en vivo qué hace un subagente con una tarea: sus pasos en Hermes y, si programa con OpenCode, los
de OpenCode. Solo lectura y solo mientras alguien lo mira (lo pide el HMI con `team_watch`).

De dónde sale
  - kanban.db → task_runs: la última ejecución de la tarea, el perfil y `metadata.worker_session_id`.
  - <perfil>/state.db → messages de esa sesión: cada llamada a herramienta, su resultado y lo que escribe
    el agente, guardados a medida que pasan.
  - ~/.local/share/opencode/opencode.db → sesiones de OpenCode en la carpeta de la tarea y sus partes
    (texto, herramientas con su estado), que OpenCode va actualizando mientras trabaja.

`poll(task_id, cursor)` devuelve solo lo nuevo desde `cursor` (que actualiza) y si la tarea terminó.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
from pathlib import Path

from .config import settings

log = logging.getLogger("hmi.live")

MAX_TEXT = 3000
MAX_ITEMS = 300


def _ro(path: Path) -> sqlite3.Connection | None:
    if not path.is_file():
        return None
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=3)
    con.row_factory = sqlite3.Row
    return con


def _clip(text, n: int = MAX_TEXT) -> str:
    from .monitor import redact
    text = redact(str(text or "")).strip()
    return text if len(text) <= n else text[: n - 1] + "…"


def _short(text: str, workspace: str | None = None) -> str:
    """Rutas más cortas: relativas a la carpeta de la tarea, o con ~ en vez del home."""
    if workspace:
        text = text.replace(workspace.rstrip("/") + "/", "")
    return text.replace(str(Path.home()), "~")


def _result(content) -> str:
    """El texto útil del resultado de una herramienta (muchas devuelven JSON con content/output/stdout)."""
    raw = str(content or "")
    try:
        d = json.loads(raw)
    except ValueError:
        return raw
    if isinstance(d, dict):
        parts = [str(d[k]) for k in ("content", "output", "stdout", "result", "text", "stderr", "error") if d.get(k)]
        if parts:
            return "\n".join(parts)
    return json.dumps(d, ensure_ascii=False, indent=1)[:MAX_TEXT]


def _args(raw) -> tuple[str, dict]:
    """Resumen de una línea de los argumentos de una herramienta (comando, ruta, búsqueda…)."""
    try:
        a = json.loads(raw) if isinstance(raw, str) else (raw or {})
    except ValueError:
        return _clip(raw, 200), {}
    if not isinstance(a, dict):
        return _clip(a, 200), {}
    for k in ("command", "cmd", "path", "file_path", "filePath", "query", "url", "pattern", "code", "prompt", "description"):
        if a.get(k):
            return _clip(" ".join(str(a[k]).split()), 240), a
    return _clip(json.dumps(a, ensure_ascii=False), 240), a


def same(tool, raw) -> str:
    """La marca de una acción entera: dos arreglos distintos del mismo archivo se resumen igual, pero no son lo mismo."""
    return hashlib.sha1(f"{tool} {raw if isinstance(raw, str) else json.dumps(raw, sort_keys=True, ensure_ascii=False)}".encode(errors="replace")).hexdigest()[:16]


def work_folder(task_id: str, workspace: str | None, since: float | None) -> str | None:
    """Dónde trabaja (o trabajó) el que programa: la carpeta del proyecto, o la rama aparte de la tarea si le tocó una."""
    if not workspace:
        return workspace
    from . import worker
    job = worker.jobs.get(task_id)
    if job and job.folder:
        return job.folder
    p = Path(workspace)
    branch = str(p.parent / worker.BRANCHES / f"{p.name}--{task_id}")
    from . import coders
    return branch if any(c.last(branch) >= max((since or 0) - 5, 1) for c in coders.listing()) else workspace


def run_info(task_id: str, home: Path | None = None) -> dict | None:
    home = home or settings.hermes_home
    con = _ro(home / "kanban.db")
    if con is None:
        return None
    try:
        t = con.execute("SELECT id, title, assignee, status, workspace_kind, workspace_path FROM tasks WHERE id = ?",
                        (task_id,)).fetchone()
        if not t:
            return None
        r = con.execute("SELECT profile, status, started_at, ended_at, metadata FROM task_runs WHERE task_id = ? "
                        "ORDER BY id DESC LIMIT 1", (task_id,)).fetchone()
        meta = {}
        if r and r["metadata"]:
            try:
                meta = json.loads(r["metadata"]) or {}
            except ValueError:
                meta = {}
        profile = (r["profile"] if r else None) or t["assignee"]
        session = meta.get("worker_session_id")
        if not session and r and r["status"] == "running":
            # Hermes anota la sesión del agente recién al terminar: mientras trabaja, se busca por el
            # primer mensaje ("# Kanban task <id>: …") entre las sesiones que empezaron con esta ejecución.
            session = find_session(profile, t["id"], r["started_at"], home)
        return {"task": t["id"], "title": t["title"], "status": t["status"], "profile": profile,
                "workspace": work_folder(t["id"], t["workspace_path"], r["started_at"] if r else None) if t["workspace_kind"] == "dir" else None,
                "session": session, "started": (r["started_at"] if r else None),
                "ended": (r["ended_at"] if r else None), "run_status": r["status"] if r else None}
    except sqlite3.Error as e:
        log.warning("en vivo: kanban: %s", e)
        return None
    finally:
        con.close()


def find_session(profile: str, task_id: str, since: float | None, home: Path) -> str | None:
    """La sesión del agente que trabaja en la tarea (la más nueva desde que arrancó esta ejecución)."""
    con = _ro(_state_db(profile, home))
    if con is None:
        return None
    try:
        row = con.execute(
            "SELECT m.session_id FROM messages m JOIN sessions s ON s.id = m.session_id "
            "WHERE m.role = 'user' AND m.content LIKE ? AND s.started_at >= ? ORDER BY s.started_at DESC LIMIT 1",
            (f"# Kanban task {task_id}:%", (since or 0) - 120)).fetchone()
        return row["session_id"] if row else None
    except sqlite3.Error as e:
        log.warning("en vivo: buscando la sesión de %s: %s", task_id, e)
        return None
    finally:
        con.close()


def _state_db(profile: str, home: Path) -> Path:
    if profile in ("", "default", None):
        return home / "state.db"
    old = home / "profiles-archivados" / profile / "state.db"       # tareas de cuando era un perfil de Hermes
    return old if old.is_file() else home / "profiles" / profile / "state.db"


def hermes_steps(profile: str, session: str, after: int, home: Path | None = None, workspace: str | None = None) -> tuple[list[dict], int]:
    """Pasos nuevos de la sesión del agente (mensajes con id > after)."""
    home = home or settings.hermes_home
    con = _ro(_state_db(profile, home))
    if con is None or not session:
        return [], after
    items, last = [], after
    try:
        rows = con.execute("SELECT id, role, content, tool_calls, tool_name, tool_call_id, timestamp FROM messages "
                           "WHERE session_id = ? AND id > ? ORDER BY id LIMIT ?", (session, after, MAX_ITEMS)).fetchall()
        for m in rows:
            last = m["id"]
            ts = m["timestamp"]
            if m["role"] == "assistant":
                if (m["content"] or "").strip():
                    items.append({"id": f"h{m['id']}", "kind": "say", "text": _clip(m["content"], 2000), "ts": ts})
                try:
                    calls = json.loads(m["tool_calls"] or "[]") or []
                except ValueError:
                    calls = []
                for c in calls:
                    fn = (c.get("function") or {}) if isinstance(c, dict) else {}
                    summary, _ = _args(fn.get("arguments"))
                    items.append({"id": f"c{c.get('id') or c.get('call_id')}", "kind": "call", "tool": fn.get("name") or "?",
                                  "args": _short(summary, workspace), "ts": ts})
            elif m["role"] == "tool":
                items.append({"id": f"c{m['tool_call_id']}", "kind": "result", "tool": m["tool_name"] or "?",
                              "text": _short(_clip(_result(m["content"])), workspace), "ts": ts})
        return items, last
    except sqlite3.Error as e:
        log.warning("en vivo: sesión de %s: %s", profile, e)
        return [], after
    finally:
        con.close()


def opencode_db() -> Path:
    """La base de OpenCode del equipo: con el entorno aislado, la suya (sandbox.opencode_data_dir); si no, la de acá."""
    from . import sandbox
    if sandbox.enabled():
        return sandbox.opencode_data_dir() / "opencode.db"
    return Path.home() / ".local" / "share" / "opencode" / "opencode.db"


def opencode_steps(workspace: str | None, since: float | None, after_ms: int) -> tuple[list[dict], int]:
    """Partes de OpenCode (texto y herramientas) actualizadas después de `after_ms`, de sesiones que
    trabajan en la carpeta de la tarea y empezaron durante esta ejecución."""
    if not workspace or not since:
        return [], after_ms
    con = _ro(opencode_db())
    if con is None:
        return [], after_ms
    items, last = [], after_ms
    try:
        sessions = [r["id"] for r in con.execute(
            "SELECT id FROM session WHERE directory = ? AND time_updated >= ?", (workspace, int(since * 1000) - 5000))]
        if not sessions:
            return [], after_ms
        q = ",".join("?" * len(sessions))
        rows = con.execute(f"SELECT id, session_id, time_updated, data FROM part WHERE session_id IN ({q}) "
                           f"AND time_updated > ? ORDER BY time_updated LIMIT ?", (*sessions, after_ms, MAX_ITEMS)).fetchall()
        for r in rows:
            last = max(last, r["time_updated"])
            try:
                d = json.loads(r["data"])
            except ValueError:
                continue
            kind = d.get("type")
            if kind == "text" and (d.get("text") or "").strip():
                items.append({"id": f"o{r['id']}", "kind": "say", "text": _clip(d["text"], 2000), "ts": r["time_updated"] / 1000})
            elif kind == "tool":
                st = d.get("state") or {}
                summary, _ = _args(st.get("input"))
                items.append({"id": f"o{r['id']}", "kind": "call", "tool": d.get("tool") or "?", "args": _short(summary or st.get("title") or "", workspace),
                              "same": same(d.get("tool"), st.get("input")), "status": st.get("status"), "text": _clip(st.get("output") or st.get("error") or ""),
                              "ts": r["time_updated"] / 1000})
        return items, last
    except sqlite3.Error as e:
        log.warning("en vivo: opencode: %s", e)
        return [], after_ms
    finally:
        con.close()


def poll(task_id: str, cursor: dict) -> dict:
    """Lo nuevo de la tarea desde `cursor` ({"msg": id, "oc": ms}); actualiza el cursor."""
    info = run_info(task_id)
    if not info:
        return {"found": False, "items": [], "oc": [], "finished": True}
    steps, cursor["msg"] = hermes_steps(info["profile"], info["session"], cursor.get("msg", 0), workspace=info["workspace"])
    from . import coders, worker
    job = worker.jobs.get(task_id)
    oc: list[dict] = []
    for c in ([coders.get(job.coder)] if job and job.coder else coders.listing()):       # ya terminó: el que haya sido
        mark = "oc" if c.id == coders.DEFAULT else f"oc:{c.id}"
        new, cursor[mark] = c.steps(info["workspace"], info["started"], cursor.get(mark, 0))
        oc += new
    # lo que avisa la HMI: cambió de modelo, espera lugar…
    said = job.said[cursor.get("said", 0):] if job else []
    cursor["said"] = cursor.get("said", 0) + len(said)
    oc = [{"id": f"h{at}", "kind": "say", "text": text, "ts": at} for at, text in said] + oc
    finished = info["status"] not in ("running", "claimed")
    return {"found": True, "items": steps, "oc": oc, "finished": finished, "status": info["status"],
            "agent": info["profile"], "title": info["title"], "has_session": bool(info["session"] or job or any(v for k, v in cursor.items() if k.startswith("oc"))),
            "now": worker.doing(task_id, info["status"])}


def coder_used(task_id: str) -> bool | None:
    """¿En la última ejecución de la tarea se programó en su carpeta (con OpenCode u otro)? None si no se puede saber."""
    info = run_info(task_id)
    if not info or not info["workspace"] or not info["started"]:
        return None
    if not opencode_db().is_file():
        return None
    from . import coders
    return any(c.steps(info["workspace"], info["started"], 0)[0] for c in coders.listing())

