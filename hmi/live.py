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

import json
import logging
import re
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
                "workspace": t["workspace_path"] if t["workspace_kind"] == "dir" else None,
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
    return home / "state.db" if profile in ("", "default", None) else home / "profiles" / profile / "state.db"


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
                              "status": st.get("status"), "text": _clip(st.get("output") or st.get("error") or ""),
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
    oc, cursor["oc"] = opencode_steps(info["workspace"], info["started"], cursor.get("oc", 0))
    finished = info["status"] not in ("running", "claimed")
    loop = None if finished else loop_info(task_id)
    return {"found": True, "items": steps, "oc": oc, "finished": finished, "status": info["status"], "loop": loop,
            "agent": info["profile"], "title": info["title"], "has_session": bool(info["session"])}


def opencode_used(task_id: str) -> bool | None:
    """¿La última ejecución de la tarea usó OpenCode en su carpeta? None si no se puede saber."""
    info = run_info(task_id)
    if not info or not info["workspace"] or not info["started"]:
        return None
    if not opencode_db().is_file():
        return None
    parts, _ = opencode_steps(info["workspace"], info["started"], 0)
    return bool(parts)


LOOP = 5            # la misma llamada (herramienta + argumentos) tantas veces seguidas = parece trabado
CYCLE_WARN = 3      # la misma secuencia de 2 a 6 llamadas repetida tantas vueltas = parece trabado
CYCLE_MAX = 6       # largo máximo de la secuencia que se busca
DONE_MARK = "SIGUIENTE PASO: el trabajo está hecho"     # lo que responde `equipo programar` cuando OpenCode terminó bien


def _same_call(a, b) -> bool:
    """Misma herramienta y argumentos casi iguales (cambian números, horas…)."""
    import difflib
    if a[0] != b[0]:
        return False
    return a[1] == b[1] or difflib.SequenceMatcher(None, a[1][:600], b[1][:600]).ratio() >= 0.9


def find_loop(seq: list) -> tuple[int, int] | None:
    """seq: llamadas de la más nueva a la más vieja, (herramienta, args, …). Devuelve (período, vueltas)
    si el final de la sesión es la misma llamada repetida LOOP veces (período 1) o la misma secuencia de
    2..CYCLE_MAX llamadas repetida CYCLE_WARN vueltas o más (A B C A B C …, que no tiene dos iguales seguidas)."""
    best = None
    for p in range(1, CYCLE_MAX + 1):
        run = 0                                   # cuántas llamadas seguidas repiten la de p lugares atrás
        while p + run < len(seq) and _same_call(seq[run], seq[run + p]):
            run += 1
        laps = (run + p) // p
        if p > 1 and len({x[1] for x in seq[:p]}) < 2:
            continue                              # "A A" no es un ciclo de 2: ya lo mide el período 1
        need = LOOP if p == 1 else CYCLE_WARN
        if laps >= need and (best is None or laps * p > best[1] * best[0]):
            best = (p, laps)
    return best


# Relecturas: el bucle largo de las tareas de análisis. El agente lee 15-20 archivos o fragmentos, la charla se llena,
# se resume, se olvida de lo leído y vuelve a leer lo mismo. Cada vuelta es larga y no es idéntica (cambia el orden,
# alguna lectura nueva), así que find_loop (ciclos de hasta CYCLE_MAX) no la ve. Se cuenta cuántas lecturas
# distintas se repiten en lo último que hizo.
REREAD_DISTINCT = 6     # lecturas distintas repetidas para que cuente
REREAD_WARN = 2         # …cada una al menos tantas veces: aviso
REREAD_STOP = 3         # …tantas veces: se detiene
_READ_CMD = re.compile(r"^\s*(?:cd [^&;]+(?:&&|;)\s*)?(?:sed -n|cat|head|tail|grep|rg|wc|ls|nl|awk)\b")


def _is_read(name: str, raw) -> bool:
    if name in ("read_file", "search_files"):
        return True
    if name != "terminal":
        return False
    try:
        cmd = str((json.loads(raw) if isinstance(raw, str) else raw or {}).get("command") or "")
    except (ValueError, AttributeError):
        return False
    return bool(_READ_CMD.match(cmd)) and ">" not in cmd.replace("2>&1", "").replace("2>/dev/null", "")


def find_reread(seq: list, window: int = 80) -> tuple[int, int] | None:
    """seq como en find_loop. Devuelve (lecturas distintas repetidas, vueltas) o None."""
    from collections import Counter
    c = Counter((x[0], x[1]) for x in seq[:window] if _is_read(x[0], x[2]))
    reps = sorted((n for n in c.values() if n >= REREAD_WARN), reverse=True)
    if len(reps) < REREAD_DISTINCT:
        return None
    return len(reps), reps[REREAD_DISTINCT - 1]


def loop_info(task_id: str) -> dict | None:
    """Si el agente repite lo mismo al final de su sesión (una llamada o una secuencia corta):
    {"tool", "args", "times", "period", "done", "session"}. done = OpenCode ya había terminado el trabajo."""
    info = run_info(task_id)
    if not info or info["status"] not in ("running", "claimed") or not info["session"]:
        return None
    con = _ro(_state_db(info["profile"], settings.hermes_home))
    if con is None:
        return None
    try:
        rows = con.execute("SELECT tool_calls FROM messages WHERE session_id = ? AND role = 'assistant' AND tool_calls IS NOT NULL "
                           "ORDER BY id DESC LIMIT 80", (info["session"],)).fetchall()
        done = con.execute("SELECT 1 FROM messages WHERE session_id = ? AND role = 'tool' AND instr(content, ?) > 0 LIMIT 1",
                           (info["session"], DONE_MARK)).fetchone() is not None
    except sqlite3.Error:
        return None
    finally:
        con.close()
    seq = []
    for r in rows:
        try:
            calls = json.loads(r["tool_calls"] or "[]") or []
        except ValueError:
            continue
        for c in reversed(calls):                 # dentro de un turno también, de la más nueva a la más vieja
            fn = (c.get("function") or {}) if isinstance(c, dict) else {}
            seq.append((fn.get("name") or "?", str(fn.get("arguments") or "")[:600], fn.get("arguments")))
    found = find_loop(seq[:60])
    if not found:
        rr = find_reread(seq)
        if not rr:
            return None
        files = []
        for name, _, raw in seq:
            if _is_read(name, raw):
                summary, _ = _args(raw)
                short = _short(summary, info["workspace"])
                if short not in files:
                    files.append(short)
        return {"tool": "lectura", "args": f"{rr[0]} lecturas repetidas", "times": rr[1], "period": rr[0], "reread": True,
                "done": done, "session": info["session"], "files": [f[:120] for f in files[:15]]}
    period, times = found
    first = seq[0]
    summary, _ = _args(first[2])
    args = _short(summary, info["workspace"])
    if period > 1:
        tools = sorted({x[0] for x in seq[:period]})
        args = f"ciclo de {period} pasos ({', '.join(tools)}), el último: {args}"
    files = []                                    # lo que ya leyó (para la nota de rescate del reintento)
    for name, _, raw in seq:
        if name == "read_file":
            try:
                path = (json.loads(raw) if isinstance(raw, str) else raw or {}).get("path") or ""
            except (ValueError, AttributeError):
                path = ""
            path = _short(path, info["workspace"]) if path else ""
            if path and path not in files:
                files.append(path)
    return {"tool": first[0], "args": args, "times": times, "period": period, "done": done, "session": info["session"],
            "files": files[:15]}
