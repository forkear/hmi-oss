"""Estado del sistema: quién trabaja, en qué, si avanza de verdad, y cómo están los servicios.

Lo usa el panel "Estado" mientras alguien lo mira (`pulse_watch`). Todo es de solo lectura.

Para cada tarea en curso se cruza:
  - kanban.db → la ejecución actual (pid del trabajador, último latido de Hermes, cuándo empezó);
  - <perfil>/state.db → la sesión del agente (pasos, llamadas al modelo, última actividad, última herramienta);
  - opencode.db → si OpenCode está trabajando ahora en la carpeta de la tarea;

Con eso cada tarea en curso tiene un "pulso":
  ok        hizo algo hace poco (o OpenCode está trabajando)
  quieto    no hace nada hace QUIET s: puede estar pensando una respuesta larga
  trabado   no hace nada hace STALL s, o su proceso ya no existe
  espera    no puede avanzar todavía: el servidor de su modelo está ocupado (ver worker.doing)
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import sqlite3
import threading
import time
from pathlib import Path

import httpx

from . import coders, live
from .config import settings

log = logging.getLogger("hmi.pulse")

QUIET = 120          # s sin actividad → "quieto"
STALL = 780          # s sin actividad → "trabado" (antes, a los 600, el trabajador la corta y la retoma: worker.SILENT)
OPEN = ("running", "claimed", "ready", "todo", "triage", "blocked", "review", "scheduled")
RECENT_DONE = 30 * 60
EVENT_KINDS = {     # eventos del tablero que valen la pena (el latido no)
    "created": "creada", "claimed": "tomada", "spawned": "arrancó", "completed": "terminada",
    "blocked": "bloqueada", "unblocked": "desbloqueada", "commented": "comentario", "timed_out": "se pasó de tiempo",
    "gave_up": "se rindió", "crashed": "se cayó", "block_loop_detected": "bucle de bloqueos",
    "terminal_worker_reaped": "proceso terminado", "archived": "archivada", "promoted": "lista para tomar",
    "linked": "encadenada", "decomposed": "dividida",
}
ALARM = ("timed_out", "gave_up", "crashed", "block_loop_detected", "terminal_worker_reaped")


def _ro(path: Path) -> sqlite3.Connection | None:
    if not path.exists():
        return None
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2)
    con.row_factory = sqlite3.Row
    return con


def _alive(pid) -> bool | None:
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return None
    if pid <= 0:
        return None
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _clip(text, n: int = 160) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def _session_stats(profile: str, session: str | None, home: Path) -> dict:
    """Pasos y última actividad de la sesión del agente."""
    if not session:
        return {}
    con = _ro(live._state_db(profile, home))
    if con is None:
        return {}
    try:
        s = con.execute("SELECT message_count, tool_call_count, api_call_count, last_activity_at, "
                        "last_activity_description, started_at FROM sessions WHERE id = ?", (session,)).fetchone()
        last = con.execute("SELECT tool_calls, timestamp FROM messages WHERE session_id = ? AND role = 'assistant' "
                           "AND tool_calls IS NOT NULL ORDER BY id DESC LIMIT 1", (session,)).fetchone()
        newest = con.execute("SELECT MAX(timestamp) FROM messages WHERE session_id = ?", (session,)).fetchone()[0]
    except sqlite3.Error as e:
        log.debug("estado: sesión %s: %s", session, e)
        return {}
    finally:
        con.close()
    out: dict = {}
    if s:
        out = {"messages": s["message_count"] or 0, "tools": s["tool_call_count"] or 0, "calls": s["api_call_count"] or 0,
               "activity": _clip(s["last_activity_description"], 120)}
        stamps = [x for x in (s["last_activity_at"], newest) if isinstance(x, (int, float))]
        if stamps:
            out["last_at"] = max(stamps)
    if last:
        try:
            calls = json.loads(last["tool_calls"] or "[]") or []
            fn = (calls[-1].get("function") or {}) if calls and isinstance(calls[-1], dict) else {}
            summary, _ = live._args(fn.get("arguments"))
            out["tool"] = fn.get("name") or ""
            out["tool_args"] = _clip(summary, 140)
        except (ValueError, AttributeError, IndexError):
            pass
    return out


def _opencode_last(workspace: str | None) -> float:
    """Cuándo escribió algo OpenCode en esa carpeta por última vez (0 = nunca)."""
    if not workspace:
        return 0
    con = _ro(live.opencode_db())
    if con is None:
        return 0
    try:
        row = con.execute("SELECT MAX(time_updated) FROM session WHERE directory = ?", (workspace,)).fetchone()
        return row[0] / 1000 if row and row[0] else 0
    except sqlite3.Error:
        return 0
    finally:
        con.close()


def classify(now: float, run: dict) -> str:
    if run.get("alive") is False:
        return "trabado"
    kind = (run.get("now") or {}).get("kind")
    if kind == "wait":
        return "espera"
    if run.get("opencode") or kind == "check":
        return "ok"
    last = max([x for x in (run.get("last_at"), run.get("heartbeat"), run.get("started")) if x] or [now])
    idle = now - last
    if idle >= STALL:
        return "trabado"
    if idle >= QUIET:
        return "quieto"
    return "ok"


def board(home: Path | None = None) -> dict:
    """Agentes, tareas abiertas (y las terminadas hace poco), su pulso y los últimos eventos del tablero."""
    from . import worker
    from .team import is_paused, profiles, project_of
    home = home or settings.hermes_home
    now = time.time()
    people = [{"id": p["id"], "name": p["name"], "main": p["main"], "model": p["model"],
               "description": p["description"]} for p in profiles(home)]
    out = {"at": now, "agents": people, "tasks": [], "links": [], "events": []}
    con = _ro(home / "kanban.db")
    if con is None:
        return out
    try:
        q = ",".join("?" * len(OPEN))
        until = "scheduled_until" if "scheduled_until" in [c[1] for c in con.execute("PRAGMA table_info(tasks)")] \
            else "NULL AS scheduled_until"
        rows = con.execute(
            f"SELECT id, title, assignee, status, created_at, started_at, completed_at, workspace_kind, workspace_path, "
            f"worker_pid, last_heartbeat_at, current_run_id, consecutive_failures, block_kind, {until} FROM tasks "
            f"WHERE status IN ({q}) OR (status = 'done' AND completed_at >= ?) "
            f"ORDER BY COALESCE(started_at, created_at) DESC LIMIT 60", (*OPEN, now - RECENT_DONE)).fetchall()
        ids = [r["id"] for r in rows]
        if ids:
            qi = ",".join("?" * len(ids))
            out["links"] = [{"from": r["parent_id"], "to": r["child_id"]} for r in con.execute(
                f"SELECT parent_id, child_id FROM task_links WHERE parent_id IN ({qi}) AND child_id IN ({qi})", (*ids, *ids))]
        runs = {}
        for r in rows:
            if r["status"] in ("running", "claimed") and r["current_run_id"]:
                run = con.execute("SELECT profile, started_at, worker_pid, last_heartbeat_at FROM task_runs WHERE id = ?",
                                  (r["current_run_id"],)).fetchone()
                if run:
                    runs[r["id"]] = run
        titles = {r["id"]: r["title"] for r in rows}
        ev = con.execute(
            "SELECT e.task_id, e.kind, e.payload, e.created_at, t.title, t.assignee FROM task_events e "
            "LEFT JOIN tasks t ON t.id = e.task_id WHERE e.kind != 'heartbeat' AND e.kind IN (%s) "
            "ORDER BY e.id DESC LIMIT 40" % ",".join("?" * len(EVENT_KINDS)), tuple(EVENT_KINDS)).fetchall()
    except sqlite3.Error as e:
        log.warning("estado: kanban: %s", e)
        return out
    finally:
        con.close()

    for r in rows:
        ws = r["workspace_path"] if r["workspace_kind"] == "dir" else None
        t = {"id": r["id"], "title": _clip(r["title"], 120), "agent": r["assignee"], "status": r["status"],
             "project": project_of(ws) if ws else None, "created": r["created_at"], "started": r["started_at"],
             "completed": r["completed_at"], "failures": r["consecutive_failures"] or 0, "block": r["block_kind"],
             "paused": is_paused(r), "now": worker.doing(r["id"], r["status"])}
        run = runs.get(r["id"])
        if run:
            info = live.run_info(r["id"], home) or {}
            profile = run["profile"] or r["assignee"]
            stats = _session_stats(profile, info.get("session"), home)
            pid = run["worker_pid"] or r["worker_pid"]
            rd = {"started": run["started_at"], "heartbeat": run["last_heartbeat_at"] or r["last_heartbeat_at"],
                  "pid": pid, "alive": _alive(pid), "session": bool(info.get("session")),
                  "now": t["now"], **stats}
            oc = max(c.last(info.get("workspace") or ws) for c in coders.listing())
            if oc >= (run["started_at"] or 0):
                rd["last_at"] = max(rd.get("last_at") or 0, oc)
            rd["opencode"] = now - oc < 45
            rd["pulse"] = classify(now, rd)
            rd["idle"] = int(now - max([x for x in (rd.get("last_at"), rd.get("heartbeat"), rd.get("started")) if x] or [now]))
            t["run"] = rd
        out["tasks"].append(t)

    by_agent = {}
    for t in out["tasks"]:
        by_agent.setdefault(t["agent"], []).append(t)
    for p in people:
        mine = by_agent.get(p["id"], [])
        cur = next((t for t in mine if t["status"] in ("running", "claimed")), None)
        p["task"] = cur["id"] if cur else None
        p["queued"] = sum(t["status"] in ("ready", "todo", "triage", "scheduled") and not t["paused"] for t in mine)
        p["paused"] = sum(t["paused"] for t in mine)
        p["blocked"] = sum(t["status"] == "blocked" for t in mine)
        p["review"] = sum(t["status"] == "review" for t in mine)
        if cur and cur.get("run"):
            p["state"] = {"ok": "trabajando", "quieto": "quieto", "trabado": "trabado", "espera": "esperando"}[cur["run"]["pulse"]]
        elif cur:
            p["state"] = "arrancando"
        elif p["blocked"]:
            p["state"] = "bloqueado"
        else:
            p["state"] = "libre"

    for e in ev:
        try:
            payload = json.loads(e["payload"] or "{}") or {}
        except ValueError:
            payload = {}
        detail = payload.get("reason") or payload.get("summary") or payload.get("error") or ""
        out["events"].append({"task": e["task_id"], "kind": e["kind"], "label": EVENT_KINDS.get(e["kind"], e["kind"]),
                              "title": _clip(e["title"] or titles.get(e["task_id"]) or e["task_id"], 90),
                              "agent": e["assignee"], "at": e["created_at"], "alarm": e["kind"] in ALARM,
                              "detail": _clip(detail, 200)})
    return out


# ---------------------------------------------------------------- telemetría de la consola
_telemetry: tuple[float, dict] | None = None
TELEMETRY_TTL = 10


def forget() -> None:
    """Cambió algo que muestra la consola (el modelo de un agente): la próxima lectura es nueva."""
    global _telemetry
    _telemetry = None


def telemetry(home: Path | None = None) -> dict:
    """Números de la consola: llamadas al modelo por minuto en la última hora, lo hecho en 24 h y con qué
    modelo trabaja cada uno. Si algo no se puede leer, falta ese dato y el resto sigue."""
    global _telemetry
    if _telemetry and time.time() - _telemetry[0] < TELEMETRY_TTL:
        return _telemetry[1]
    from . import services as net, team, usage
    home = home or settings.hermes_home
    now = int(time.time())
    out: dict = {"hour": [0] * 60, "tokens": None, "calls": None, "done": None, "by": {}, "engines": {}, "roles": {},
                 "hour_by": {}, "day": {"home": [0] * 24, "net": [0] * 24}, "talk": []}
    by = lambda a: out["by"].setdefault(a, {"tokens": 0, "done": 0})      # noqa: E731
    try:
        usage.sync()
        con = usage._ro(usage._path())
        if con:
            try:
                for at, n, agent in con.execute("SELECT at, calls, agent FROM uso WHERE at > ?", (now - 3600,)):
                    i = 59 - min(59, max(0, (now - at) // 60))
                    out["hour"][i] += n
                    if agent:
                        out["hour_by"].setdefault(agent, [0] * 60)[i] += n
                rows = con.execute("SELECT agent, SUM(input + output) AS t, SUM(calls) AS c FROM uso WHERE at > ? GROUP BY agent",
                                   (now - 86400,)).fetchall()
                urls, where = team.provider_urls(), {}
                for model, h, n in con.execute("SELECT model, (? - at) / 3600 AS h, SUM(input + output) FROM uso WHERE at > ? "
                                               "GROUP BY model, h", (now, now - 86400)):
                    if model not in where:
                        where[model] = "net" if net.service_of(model, urls) else "home"
                    out["day"][where[model]][23 - min(23, max(0, h))] += n
            finally:
                con.close()
            out["tokens"], out["calls"] = sum(r["t"] for r in rows), sum(r["c"] for r in rows)
            for r in rows:
                if r["agent"]:
                    by(r["agent"])["tokens"] = r["t"]
    except sqlite3.Error as e:
        log.debug("estado: consumo: %s", e)
    con = _ro(home / "kanban.db")
    if con:
        try:
            for r in con.execute("SELECT assignee, COUNT(*) AS n FROM tasks WHERE status = 'done' AND completed_at > ? GROUP BY assignee",
                                 (now - 86400,)):
                out["done"] = (out["done"] or 0) + r["n"]
                if r["assignee"]:
                    by(r["assignee"])["done"] = r["n"]
            out["done"] = out["done"] or 0
            out["talk"] = _talk(con, now - 86400)
        except sqlite3.Error as e:
            log.debug("estado: terminadas: %s", e)
        finally:
            con.close()
    for p in team.profiles(home):
        try:
            out["roles"][p["id"]] = team.role_of(p)
            out["engines"][p["id"]] = team.runs_on(p)
        except Exception:  # noqa: BLE001
            log.debug("estado: modelo de %s", p["id"], exc_info=True)
    _telemetry = (time.time(), out)
    return out


def _talk(con: sqlite3.Connection, since: float) -> list[dict]:
    """Quién le pasó trabajo a quién: el que creó la tarea (el agente principal, una persona o una reunión) o, si sigue de
    otra, el agente que hizo la anterior."""
    who = {"principal": "default", "reunion": "meeting", "reunion-auto": "meeting", "hmi": "person"}
    cols = [c[1] for c in con.execute("PRAGMA table_info(tasks)")]
    by = "k.created_by" if "created_by" in cols else "NULL"
    pairs: dict[tuple, int] = {}
    for boss, agent, before in con.execute(
            f"SELECT {by}, k.assignee, (SELECT p.assignee FROM task_links l JOIN tasks p ON p.id = l.parent_id "
            "WHERE l.child_id = k.id ORDER BY p.completed_at DESC LIMIT 1) FROM tasks k WHERE k.created_at > ?", (since,)):
        if agent:
            key = (before or who.get(boss or "", boss or "person"), agent)
            pairs[key] = pairs.get(key, 0) + 1
    return [{"from": a, "to": b, "n": n} for (a, b), n in sorted(pairs.items(), key=lambda x: -x[1])]


# ---------------------------------------------------------------- las máquinas: la de HMI y la de cada Infra que esté en otra
_far: dict[str, dict] = {}                # id de la casa → {at, asking, read}
MACHINE_TTL = 5


def _disk(total: int, free: int) -> dict:
    return {"used": round(100 * (total - free) / total), "free_gb": round(free / 1e9)} if total else {}


def _ask_far(which: str) -> None:
    from . import casa
    read: dict = {"ok": False}
    try:
        m = casa.machine(which)
        read = {"ok": True, **(m.get("uso") or {}), "disk": _disk(m.get("disco") or 0, m.get("libre") or 0)}
        if not read.get("memory") and m.get("memoria"):                      # una Infra sin actualizar no manda el resto
            used = m["memoria"] - m.get("memoria_libre", 0)
            read["memory"] = {"total_gb": round(m["memoria"] / 1e9, 1), "used_gb": round(used / 1e9, 1), "used": round(100 * used / m["memoria"])}
    except Exception as e:  # noqa: BLE001
        log.debug("estado: la máquina de %s: %s", which, e)
    _far[which] = {"at": time.time(), "asking": False, "read": read}


def machines() -> list[dict]:
    """Cómo está cada máquina ahora. A las de afuera se les pregunta aparte: una apagada no demora la pantalla."""
    from casa import medir

    from . import casa
    out: list[dict] = []
    try:
        disk = shutil.disk_usage(settings.data_dir)
        houses = casa.houses()
        out.append({"id": "hmi", "name": "HMI", "infra": any(map(casa._local, houses)), "ok": True, **medir.status(), "disk": _disk(disk.total, disk.free)})
        for i, d in enumerate(far := [d for d in houses if not casa._local(d)], 1):
            seen = _far.setdefault(d["id"], {"at": 0, "asking": False, "read": {"ok": None}})
            if not seen["asking"] and time.time() - seen["at"] > MACHINE_TTL:
                seen["asking"] = True
                threading.Thread(target=_ask_far, args=(d["id"],), daemon=True).start()
            out.append({"id": d["id"], "name": d.get("name") or (f"Infra {i}" if len(far) > 1 else "Infra"), "infra": True, **seen["read"]})
    except Exception:  # noqa: BLE001
        log.debug("estado: máquinas", exc_info=True)
    return out


# ---------------------------------------------------------------- carga de los modelos, en vivo
_load: tuple[float, list[dict]] = (0.0, [])
_load_lock = threading.Lock()
_decoded: dict[tuple, tuple] = {}         # (servidor, lugar) → (pedido, tokens escritos) de la lectura anterior
LOAD_TTL = 2


def _seats(n, now: float, before: float) -> tuple[list[dict], float | None] | None:
    """Los lugares de un llama.cpp y a cuántos tokens por segundo escribe. De cada pedido se leen solo los números."""
    from . import nodes
    try:
        r = httpx.get(f"{nodes.base_of(n.url)}/slots", timeout=1.5, headers={"Authorization": f"Bearer {n.key}"} if n.key else {})
        slots = r.json() if r.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        return None
    if not isinstance(slots, list):
        return None
    seats, wrote = [], 0
    for i, s in enumerate(x for x in slots if isinstance(x, dict)):
        nxt = s.get("next_token") or {}
        nxt = (nxt[0] if nxt else {}) if isinstance(nxt, list) else nxt
        done, busy = int(nxt.get("n_decoded") or 0), bool(s.get("is_processing"))
        was = _decoded.get((n.url, i))
        _decoded[(n.url, i)] = (s.get("id_task"), done)
        if busy and was:
            wrote += max(0, done - was[1]) if was[0] == s.get("id_task") else done
        seats.append({"busy": busy, "reading": busy and not done, "used": int(s.get("n_prompt_tokens") or 0) if busy else 0,
                      "max": int(s.get("n_ctx") or 0)})
    gap = now - before
    return seats, round(wrote / gap, 1) if 0 < gap < 15 else None


def load() -> list[dict]:
    """Cada servidor de modelos ahora: si responde, cuántos lugares tiene y cuántos ocupados, quién lo usa y quién espera."""
    global _load
    from . import nodes, worker
    with _load_lock:
        before, now = _load[0], time.time()
        if now - before < LOAD_TTL:
            return _load[1]
        jobs, main, out = list(worker.jobs.values()), nodes._main_url(), []
        for n in nodes.listing():
            here = [j for j in jobs if j.node == n.url]
            d = {"name": n.name, "local": not nodes.outside(n.url), "ok": n.ok, "main": n.url == main, "speed": None,
                 "models": [nodes.short_model(m) for m in n.models[:4]],
                 "agents": sorted({j.agent for j in here if not j.waiting}), "waiting": sorted({j.agent for j in here if j.waiting})}
            live = _seats(n, now, before) if n.ok and n.kind == "llamacpp" else None
            if live:
                d["seats"], d["speed"] = live
            else:                                            # no informa: se cuentan las tareas de la HMI
                total = nodes._sessions(n) if n.ok and d["local"] else 0
                d["seats"] = [{"busy": i < len(d["agents"]), "reading": False, "used": 0, "max": 0} for i in range(total)]
            out.append(d)
        _load = (time.time(), out)
        return out


def alerts(data: dict) -> int:
    """Cuántas cosas andan mal ahora: tareas trabadas."""
    return sum(1 for t in data.get("tasks", []) if (t.get("run") or {}).get("pulse") == "trabado")


# ---------------------------------------------------------------- servicios (con caché: son llamadas de red)
_services: tuple[float, list[dict]] | None = None
SERVICES_TTL = 20


async def _get_ok(url: str, headers: dict | None = None, timeout: float = 2.5) -> bool:
    try:
        async with httpx.AsyncClient(timeout=timeout) as c:
            r = await c.get(url, headers=headers or {})
            return r.status_code < 500
    except httpx.HTTPError:
        return False


async def services(force: bool = False) -> list[dict]:
    """Hermes, los modelos, la memoria, la voz y OpenCode: si contestan."""
    global _services
    if not force and _services and time.time() - _services[0] < SERVICES_TTL:
        return _services[1]
    from . import project_memory, system, team
    from .runtime import stt, tts
    out: list[dict] = []
    try:
        st = await system.status()
    except Exception:  # noqa: BLE001
        st = {"ok": False}
    plats = st.get("platforms") or {}
    out.append({"id": "hermes", "label": "Hermes", "ok": bool(st.get("ok")),
                "detail": st.get("error") or f"gateway {st.get('gateway') or '?'}" + (f" · v{st['version']}" if st.get("version") else "")})
    if "telegram" in plats:
        out.append({"id": "telegram", "label": "Telegram", "ok": plats["telegram"] == "connected", "detail": plats["telegram"] or ""})
    checks = []
    for key, m in (await asyncio.to_thread(system.all_models)).items():
        hdr = {"Authorization": f"Bearer {m['key']}"} if m.get("key") else {}
        checks.append((key, m, _get_ok(f"{m['url']}/models", hdr)))
    emb = project_memory._embedding_cfg()
    emb_url = str(emb.get("base_url") or "").rstrip("/")
    results = await asyncio.gather(*(c[2] for c in checks), _get_ok(f"{emb_url}/models") if emb_url else asyncio.sleep(0),
                                   stt.remote_ok(), return_exceptions=True)
    for (key, m, _), ok in zip(checks, results):
        out.append({"id": f"model-{key}", "label": "Modelo principal" if key == "main" else "Visión",
                    "ok": ok is True, "detail": m["model"]})
    if emb_url:
        out.append({"id": "embeddings", "label": "Memoria (embeddings)", "ok": results[len(checks)] is True,
                    "detail": str(emb.get("model") or "")})
    remote = results[len(checks) + 1] is True
    out.append({"id": "stt", "label": "Oído (STT)", "ok": remote or stt.local_available,
                "detail": "remoto" if remote else ("Whisper local" if stt.local_available else "sin STT")})
    from . import voice_services, voices
    out.append({"id": "tts", "label": "Voz (Piper)", "ok": bool(tts.available or voices.installed()), "detail": ""})
    for s in voice_services.public():
        out.append({"id": f"tts-{s['id']}", "label": s["name"], "ok": not s["problem"], "detail": s["problem"] or "voces"})
    oc = await asyncio.to_thread(team.opencode_available)
    out.append({"id": "opencode", "label": "OpenCode", "ok": oc,
                "detail": ("con los agentes del equipo" if oc else "no está instalado")})
    _services = (time.time(), out)
    return out
