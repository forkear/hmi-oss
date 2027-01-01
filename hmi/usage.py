"""Cuántos tokens gasta el equipo: por agente, por proyecto, por modelo y a lo largo del tiempo.

Es un libro propio (data/usage.db), con un renglón por llamada al modelo. Se arma leyendo lo que ya se guarda, y
queda aunque después se borre la tarea, el proyecto o la sesión:

  - OpenCode (programar): su base tiene los tokens y el costo de cada mensaje. La carpeta y la hora dicen de qué
    tarea es, y la tarea dice qué agente y qué proyecto.
  - Hermes (el agente principal, y las tareas de cuando los demás también lo eran): cada sesión tiene su acumulado; se anota lo que
    creció desde la última vez.
  - Lo que la HMI le pide directo a un modelo (reuniones, borradores, mirar imágenes): lo anota `record()`.

Cuatro números, sin mezclar:
  input      texto nuevo que leyó el modelo
  cached     texto que ya tenía leído y se le reenvía en cada paso (cuesta mucho menos): va aparte
  output     lo que escribió, incluido lo que pensó
  cost       en dólares, solo si OpenCode sabe el precio del modelo
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
import sqlite3
import statistics
import threading
import time
from contextvars import ContextVar
from pathlib import Path

from .config import settings

log = logging.getLogger("hmi.usage")

EVERY = 180                 # segundos entre lecturas
MARGIN = 15 * 60            # se relee un poco para atrás: un mensaje se completa después de creado
ENOUGH = 8                  # tareas con un modelo para poder compararlo
KINDS = {"task": "Tareas", "chat": "Charlas", "meeting": "Reuniones", "vision": "Mirar imágenes", "app": "Borradores y resúmenes",
         "other": "Pruebas y otros"}

# quién está usando el modelo cuando la HMI le habla directo: {"kind", "slug", "agent", "task"}
scope: ContextVar[dict] = ContextVar("hmi_usage_scope", default={})

_lock = threading.Lock()
_synced = 0.0

_SCHEMA = """
CREATE TABLE IF NOT EXISTS uso (id TEXT PRIMARY KEY, at INTEGER NOT NULL, kind TEXT NOT NULL, agent TEXT NOT NULL,
  task TEXT NOT NULL, run TEXT NOT NULL, slug TEXT NOT NULL, model TEXT NOT NULL, effort TEXT NOT NULL,
  input INTEGER NOT NULL, cached INTEGER NOT NULL, output INTEGER NOT NULL, calls INTEGER NOT NULL, cost REAL NOT NULL);
CREATE INDEX IF NOT EXISTS uso_at ON uso (at);
CREATE INDEX IF NOT EXISTS uso_slug ON uso (slug, at);
CREATE TABLE IF NOT EXISTS corrida (id TEXT PRIMARY KEY, task TEXT NOT NULL, title TEXT NOT NULL, agent TEXT NOT NULL,
  slug TEXT NOT NULL, dir TEXT NOT NULL, started INTEGER NOT NULL, ended INTEGER, result TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS esfuerzo (task TEXT NOT NULL, at INTEGER NOT NULL, level TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS marca (k TEXT PRIMARY KEY, v TEXT NOT NULL);
"""


def _path() -> Path:
    return settings.data_dir / "usage.db"


@contextlib.contextmanager
def _db():
    _path().parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(_path(), timeout=10)
    con.row_factory = sqlite3.Row
    try:
        con.executescript(_SCHEMA)
        with con:
            yield con
    finally:
        con.close()


def _ro(path: Path) -> sqlite3.Connection | None:
    if not path.is_file():
        return None
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=3)
        con.row_factory = sqlite3.Row
        return con
    except sqlite3.Error:
        return None


def _mark(con, key: str, default=0):
    r = con.execute("SELECT v FROM marca WHERE k = ?", (key,)).fetchone()
    return json.loads(r["v"]) if r else default


def _set_mark(con, key: str, value) -> None:
    con.execute("INSERT OR REPLACE INTO marca VALUES (?, ?)", (key, json.dumps(value)))


def _put(con, *, id: str, at: int, kind: str, model: str, agent: str = "", task: str = "", run: str = "", slug: str = "",
         effort: str = "", input: int = 0, cached: int = 0, output: int = 0, calls: int = 1, cost: float = 0) -> None:
    con.execute("INSERT OR REPLACE INTO uso VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (id, int(at), kind, agent, task, run, slug, model, effort, max(0, input), max(0, cached), max(0, output), calls, cost))


# ---------------------------------------------------------------- modelos: un solo nombre por modelo

def model_key(url: str, model: str) -> str:
    """«proveedor/modelo» como lo llama OpenCode, para que el mismo modelo sume junto lo use quien lo use."""
    from . import providers
    from .nodes import NodeError, norm_url
    from .team import provider_urls
    if providers.of(url):
        return f"{providers.of(url)}/{model}"
    name = (model or "?").rsplit("/", 1)[-1]
    try:
        want = norm_url(url)
        for pid, u in provider_urls().items():
            if norm_url(u) == want:
                return f"{pid}/{name}"
    except NodeError:
        pass
    host = re.sub(r"^https?://|/.*$", "", url or "")
    return f"{host}/{name}" if host else name


# ---------------------------------------------------------------- lo que la HMI le pide directo a un modelo

def record(url: str, model: str, usage: dict | None, **over) -> None:
    """Anota una llamada (formato OpenAI). Nunca interrumpe a quien llama."""
    try:
        u = usage or {}
        total, out = int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0)
        if not total and not out:
            return
        cached = min(total, int((u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0))
        s = {"kind": "app", **scope.get(), **over}
        now = time.time()
        with _lock, _db() as con:
            _put(con, id=f"hmi:{time.time_ns()}", at=int(now), kind=s["kind"], model=model_key(url, model), agent=s.get("agent") or "",
                 task=s.get("task") or "", slug=s.get("slug") or "", input=total - cached, cached=cached, output=out)
    except Exception as e:  # noqa: BLE001 — contar nunca puede romper una reunión
        log.warning("consumo: no pude anotar una llamada: %s", e)


def set_effort(task: str, level: str) -> None:
    """Con qué esfuerzo empieza a trabajar esa tarea (lo dice el trabajador antes de cada corrida)."""
    try:
        with _lock, _db() as con:
            con.execute("INSERT INTO esfuerzo VALUES (?, ?, ?)", (task, int(time.time()), level or ""))
    except (sqlite3.Error, OSError) as e:
        log.warning("consumo: no pude anotar el esfuerzo de %s: %s", task, e)


# ---------------------------------------------------------------- lectura

def _slug_of(directory: str) -> str:
    """El proyecto de una carpeta, también si es la rama aparte de una tarea o el proyecto ya no existe."""
    from . import projects
    from .worker import BRANCHES
    if not directory:
        return ""
    root, p = projects.root(), Path(directory)
    if p.parent == root / BRANCHES:
        return p.name.rpartition("--")[0]
    try:
        rel = p.relative_to(root)
    except ValueError:
        return ""
    return rel.parts[0] if rel.parts and not rel.parts[0].startswith(".") else ""


# Lo que deja escrito el trabajador (worker._again) cuando devuelve sola una tarea que no salió, y lo que queda cuando
# la detiene una persona: en el tablero, sin esto, se confunden con un reinicio y con un bloqueo del agente.
_RETRY = re.compile(r"(?:El intento \d+ no salió|Attempt \d+ didn't work)")
_STOPPED = re.compile(r"^(?:Detenida por el usuario|Stopped by the user)")


def _retries(kb) -> dict[str, list[int]]:
    """tarea → cuándo la HMI la reintentó sola porque el trabajo no salió."""
    out: dict[str, list[int]] = {}
    with contextlib.suppress(sqlite3.Error):
        for r in kb.execute("SELECT task_id, body, created_at FROM task_comments WHERE body LIKE '%intento%' OR body LIKE '%ttempt%'").fetchall():
            if _RETRY.search(r["body"] or ""):
                out.setdefault(r["task_id"], []).append(int(r["created_at"]))
    return out


def _result(status: str, outcome: str, text: str, retried: bool = False) -> str:
    """ok, bucle, bloqueada, falló, en curso. «»: la pausó o la cortó una persona o un reinicio (no cuenta)."""
    if (outcome or status) in ("reclaimed", "scheduled"):
        return "falló" if retried else ""
    if _STOPPED.match(text.strip()):
        return ""
    from .context_stats import outcome_of
    return outcome_of(status, outcome, text)


def _sync_runs(con) -> None:
    kb = _ro(settings.hermes_home / "kanban.db")
    if kb is None:
        return
    try:
        again = _retries(kb)
        for r in kb.execute("SELECT r.id, r.task_id, r.profile, r.status, r.outcome, r.started_at, r.ended_at, r.summary, r.error, "
                            "t.title, t.workspace_kind, t.workspace_path FROM task_runs r JOIN tasks t ON t.id = r.task_id "
                            "WHERE r.started_at IS NOT NULL").fetchall():
            work = r["workspace_path"] if r["workspace_kind"] == "dir" else ""
            ended = r["ended_at"] or 0
            retried = any(-5 <= at - ended <= 120 for at in again.get(r["task_id"], ()))      # el comentario va enseguida del corte
            con.execute("INSERT OR REPLACE INTO corrida VALUES (?,?,?,?,?,?,?,?,?)",
                        (f"{r['task_id']}:{r['id']}", r["task_id"], r["title"] or "", r["profile"] or "", _slug_of(work or ""), work or "",
                         int(r["started_at"]), int(r["ended_at"]) if r["ended_at"] else None,
                         _result(r["status"] or "", r["outcome"] or "", f"{r['summary'] or ''} {r['error'] or ''}", retried)))
    finally:
        kb.close()


class _Runs:
    """A qué ejecución corresponde una carpeta (o un agente) en un momento."""

    def __init__(self, con):
        from .worker import BRANCHES
        self.branches = f"/{BRANCHES}/"
        self.by_dir, self.by_task, self.by_agent = {}, {}, {}
        for r in con.execute("SELECT * FROM corrida ORDER BY started").fetchall():
            self.by_dir.setdefault(r["dir"], []).append(r)
            self.by_task.setdefault(r["task"], []).append(r)
            self.by_agent.setdefault(r["agent"], []).append(r)
        self.levels = {}
        for e in con.execute("SELECT * FROM esfuerzo ORDER BY at").fetchall():
            self.levels.setdefault(e["task"], []).append((e["at"], e["level"]))

    @staticmethod
    def _at(rows, at: float):
        # la última que empezó antes y no había terminado (con un respiro: el último mensaje cierra después)
        return next((r for r in reversed(rows or []) if r["started"] - 5 <= at and (r["ended"] is None or at <= r["ended"] + 60)), None)

    def of_dir(self, directory: str, at: float):
        if self.branches in directory:                 # rama aparte: el nombre lleva la tarea
            return self._at(self.by_task.get(directory.rpartition("--")[2]), at)
        return self._at(self.by_dir.get(directory), at)

    def of_agent(self, agent: str, at: float):
        return self._at(self.by_agent.get(agent), at)

    def level(self, task: str, at: float) -> str:
        return next((lv for t, lv in reversed(self.levels.get(task, [])) if t <= at + 5), "")


def _sync_opencode(con, runs: _Runs) -> None:
    from .context_stats import _opencode_dbs
    for path in _opencode_dbs():
        oc = _ro(path)
        if oc is None:
            continue
        key = f"opencode:{path}"
        last = top = _mark(con, key)
        try:
            for m in oc.execute("SELECT m.id, m.time_created, m.time_updated, m.data, s.directory FROM message m "
                                "JOIN session s ON s.id = m.session_id WHERE m.time_updated >= ?", (last - MARGIN * 1000,)):
                top = max(top, m["time_updated"])
                try:
                    d = json.loads(m["data"])
                except ValueError:
                    continue
                tk = d.get("tokens") or {}
                cache = tk.get("cache") or {}
                new, out = int(tk.get("input") or 0) + int(cache.get("write") or 0), int(tk.get("output") or 0) + int(tk.get("reasoning") or 0)
                if d.get("role") != "assistant" or not (new or out or cache.get("read")):
                    continue
                at = m["time_created"] / 1000
                run = runs.of_dir(m["directory"] or "", at)
                slug = run["slug"] if run else _slug_of(m["directory"] or "")
                _put(con, id=f"oc:{m['id']}", at=int(at), kind="task" if run else "other", agent=run["agent"] if run else "",
                     task=run["task"] if run else "", run=run["id"] if run else "", slug=slug,
                     model=f"{d.get('providerID') or '?'}/{d.get('modelID') or '?'}", effort=runs.level(run["task"], at) if run else "",
                     input=new, cached=int(cache.get("read") or 0), output=out, cost=float(d.get("cost") or 0))
        except sqlite3.Error as e:
            log.warning("consumo: OpenCode: %s", e)
        finally:
            oc.close()
        _set_mark(con, key, top)


def _hermes_dbs() -> list[tuple[str, Path]]:
    home = settings.hermes_home
    out = [("", home / "state.db")]
    for base in ("profiles", "profiles-archivados"):
        out += [(p.parent.name, p) for p in sorted((home / base).glob("*/state.db"))]
    return out


def _sync_hermes(con, runs: _Runs) -> None:
    """Cada sesión de Hermes tiene su acumulado: se anota lo que creció desde la última lectura."""
    for agent, path in _hermes_dbs():
        db = _ro(path)
        if db is None:
            continue
        key = f"hermes:{agent}"
        seen = _mark(con, key, {})
        first = not seen
        try:
            for s in db.execute("SELECT id, model, billing_base_url, started_at, last_activity_at, input_tokens, cache_read_tokens, "
                                "cache_write_tokens, output_tokens, api_call_count FROM sessions"):
                now = [int(s["input_tokens"] or 0) + int(s["cache_write_tokens"] or 0), int(s["cache_read_tokens"] or 0),
                       int(s["output_tokens"] or 0), int(s["api_call_count"] or 0)]
                old = seen.get(s["id"]) or [0, 0, 0, 0]
                if any(n < o for n, o in zip(now, old)):       # el contador volvió a empezar
                    old = [0, 0, 0, 0]
                new, cached, out, calls = (n - o for n, o in zip(now, old))
                if not (new or cached or out):
                    continue
                seen[s["id"]] = now
                start = float(s["started_at"] or time.time())
                # la primera lectura no sabe cuándo se gastó cada parte: va al último momento de la sesión
                at = float(s["last_activity_at"] or start) if first or old == [0, 0, 0, 0] else time.time()
                run = runs.of_agent(agent, start) if agent else None
                _put(con, id=f"he:{agent}:{s['id']}:{now[0] + now[1]}:{now[2]}", at=int(at), kind="task" if run else "chat",
                     agent=agent or "default", task=run["task"] if run else "", run=run["id"] if run else "", slug=run["slug"] if run else "",
                     model=model_key(s["billing_base_url"] or "", s["model"] or "?"), input=new, cached=cached, output=out, calls=calls or 1)
        except sqlite3.Error as e:
            log.info("consumo: Hermes (%s): %s", agent or "principal", e)
        finally:
            db.close()
        _set_mark(con, key, seen)


def sync(force: bool = False) -> None:
    """Pone el libro al día. Barata: lee solo lo nuevo."""
    global _synced
    if not force and time.time() - _synced < 15:
        return
    with _lock:
        try:
            with _db() as con:
                _sync_runs(con)
                runs = _Runs(con)
                _sync_opencode(con, runs)
                _sync_hermes(con, runs)
            _synced = time.time()
        except (sqlite3.Error, OSError) as e:
            log.warning("consumo: no pude actualizar: %s", e)


async def loop() -> None:
    import asyncio
    while True:
        try:
            await asyncio.to_thread(sync)
        except Exception:  # noqa: BLE001
            log.exception("consumo")
        await asyncio.sleep(EVERY)


# ---------------------------------------------------------------- informes

def _sum(rows) -> dict:
    out = {"input": 0, "cached": 0, "output": 0, "calls": 0, "cost": 0.0}
    for r in rows:
        for k in out:
            out[k] += r[k]
    out["cost"] = round(out["cost"], 4)
    return out


def _group(rows, key) -> list[dict]:
    groups: dict = {}
    for r in rows:
        groups.setdefault(key(r), []).append(r)
    out = [{"key": k, **_sum(v)} for k, v in groups.items()]
    return sorted(out, key=lambda g: -(g["input"] + g["output"]))


def _series(rows, tz: int, days: int, since: int = 0) -> dict:
    """Tokens por día (o por semana si es largo), con los días vacíos en cero. `tz`: minutos de getTimezoneOffset()."""
    if not rows:
        return {"step": 1, "points": []}
    day = lambda at: (at - tz * 60) // 86400                    # noqa: E731
    first, last = min(day(r["at"]) for r in rows), max(day(r["at"]) for r in rows)
    if days:                                                    # el período pedido entero, hasta hoy
        last = day(int(time.time()))
        first = min(first, max(last - days + 1, day(since)))     # sin los días de antes de que hubiera datos
    step = 1 if last - first < 45 else 7
    first -= (first + 3) % 7 if step == 7 else 0                # semanas de lunes a domingo
    buckets = {first + i * step: [0, 0] for i in range((last - first) // step + 1)}
    for r in rows:
        b = buckets.get(first + (day(r["at"]) - first) // step * step)
        if b:
            b[0] += r["input"]
            b[1] += r["output"]
    return {"step": step, "points": [{"day": d, "input": v[0], "output": v[1]} for d, v in sorted(buckets.items())]}


def _models(rows, runs) -> list[dict]:
    """Cada modelo (y esfuerzo) con cómo le fue: para decidir cuál conviene."""
    per_run: dict[str, dict] = {}
    for r in rows:
        if r["run"]:
            m = per_run.setdefault(r["run"], {})
            k = (r["model"], r["effort"])
            m[k] = m.get(k, 0) + r["output"] + (0 if r["id"].startswith("he:") else 1e12)     # el que programa gana al que coordina
    who = {run: max(m, key=m.get) for run, m in per_run.items()}
    first: dict[str, str] = {}
    for x in runs:                                               # en orden: la primera vez que se intentó cada tarea
        if x["result"] and x["result"] != "en curso":
            first.setdefault(x["task"], x["id"])
    out = []
    for g in _group(rows, lambda r: (r["model"], r["effort"])):
        model, effort = g.pop("key")
        mine = [x for x in runs if who.get(x["id"]) == (model, effort) and x["result"] and x["result"] != "en curso"]
        tasks = {x["task"] for x in mine}
        ids = {x["id"] for x in mine}
        spent: dict[str, int] = {}
        for r in rows:
            if r["run"] in ids:
                spent[r["task"]] = spent.get(r["task"], 0) + r["input"] + r["output"]
        done = {x["task"] for x in mine if x["result"] == "ok"}
        minutes = [(x["ended"] - x["started"]) / 60 for x in mine if x["ended"]]
        out.append({"model": model, "effort": effort, **g, "tasks": len(tasks), "runs": len(mine), "done": len(done),
                    "first": sum(x["id"] == first.get(x["task"]) and x["result"] == "ok" for x in mine),
                    "tried": sum(x["id"] == first.get(x["task"]) for x in mine),
                    "loops": sum(x["result"] == "bucle" for x in mine), "blocked": sum(x["result"] == "bloqueada" for x in mine),
                    "failed": sum(x["result"] == "falló" for x in mine),
                    "minutes": round(statistics.median(minutes), 1) if minutes else None,
                    "per_task": int(statistics.median([spent.get(t, 0) for t in done])) if done else None,
                    "few": len(tasks) < ENOUGH})
    return out


def report(slug: str = "", agent: str = "", days: int = 30, tz: int = 0) -> dict:
    """Todo lo que muestra la pantalla de consumo. Sin proyecto ni agente: el equipo entero."""
    sync()
    where, args = ["at >= ?"], [int(time.time()) - days * 86400 if days else 0]
    rwhere, rargs = ["started >= ?"], list(args)
    for col, val in (("slug", slug), ("agent", agent)):
        if val:
            where.append(f"{col} = ?"); args.append(val)
            rwhere.append(f"{col} = ?"); rargs.append(val)
    with _lock, _db() as con:
        rows = con.execute(f"SELECT * FROM uso WHERE {' AND '.join(where)} ORDER BY at", args).fetchall()
        runs = con.execute(f"SELECT * FROM corrida WHERE {' AND '.join(rwhere)} ORDER BY started", rargs).fetchall()
        since = con.execute("SELECT MIN(at) AS a FROM uso").fetchone()["a"]
    titles = {x["task"]: x["title"] for x in runs}
    ended = [x for x in runs if x["result"] and x["result"] != "en curso"]
    done = {x["task"] for x in ended if x["result"] == "ok"}
    tasks = [{"task": g.pop("key"), **g} for g in _group([r for r in rows if r["task"]], lambda r: r["task"])]
    for t in tasks:
        t["title"] = titles.get(t["task"], "")
    names, servers = _project_names(), _server_names()
    prjs = [{**g, "name": names.get(g["key"], g["key"]), "exists": g["key"] in names} for g in _group([r for r in rows if r["slug"]], lambda r: r["slug"])]
    return {"slug": slug, "agent": agent, "days": days, "since": since, "total": _sum(rows), "series": _series(rows, tz, days, since or 0),
            "models": [{**m, "server": servers.get(m["model"].split("/")[0], "")} for m in _models(rows, runs)], "agents": _group([r for r in rows if r["agent"]], lambda r: r["agent"]),
            "projects": prjs, "kinds": [{**g, "label": KINDS.get(g["key"], g["key"])} for g in _group(rows, lambda r: r["kind"])],
            "top": tasks[:5], "tasks": {"done": len(done), "tried": len({x["task"] for x in ended}),
                                        "minutes": round(sum((x["ended"] - x["started"]) for x in ended if x["ended"]) / 60),
                                        "first": min((x["started"] for x in runs), default=None),
                                        "last": max((x["ended"] or 0 for x in runs), default=None)}}


def _server_names() -> dict[str, str]:
    from .team import opencode_config
    try:
        return {p["id"]: p["name"] for p in opencode_config().get("providers") or []}
    except Exception:  # noqa: BLE001
        return {}


def _project_names() -> dict[str, str]:
    from . import projects
    try:
        return {p["slug"]: p["name"] for p in projects.listing()}
    except Exception:  # noqa: BLE001
        return {}
