"""El trabajador de la HMI: corre las tareas de los agentes del equipo (crew.py).

Por cada tarea lista de uno de esos agentes, cuando su servidor de modelos tiene lugar:
  1. la toma del tablero de Hermes (`kanban claim`): queda "trabajando", igual que las de Hermes;
  2. arma el pedido (quién es el agente, la tarea, lo que dejaron las anteriores y los comentarios) y corre OpenCode
     en el entorno aislado, en la carpeta del proyecto (el rumbo, AGENTS.md, OpenCode lo lee solo);
  3. mientras trabaja, mira sus pasos: si repite lo mismo, lo corta;
  4. VERIFICA CON CÓDIGO, no con otro modelo: sintaxis, tests y, si el proyecto muestra algo, la app arranca y carga en
     el navegador sin errores. Si falla, le devuelve los errores en la misma sesión (hasta MAX_ROUNDS vueltas);
  5. cierra la tarea con el resumen (o la bloquea con el motivo) y deja la verificación como comentario.
El guardado en git, los avisos y la memoria siguen siendo los de siempre (el vigía del equipo, en app.py).

Los agentes de solo lectura (seguridad, revisión) corren con el agente "plan" de OpenCode: no cambian archivos, y su
resultado es el informe.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import sqlite3
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import styles
from .i18n import T
from .config import settings

log = logging.getLogger("hmi.worker")

TICK = 5                    # segundos entre vueltas del despachador
MAX_ROUNDS = 3              # vueltas de corregir después de una verificación fallida
RUN_TIMEOUT = 25 * 60       # una corrida de OpenCode; si a esa altura sigue avanzando, puede llegar hasta MAX_RUN
MAX_RUN = 60 * 60
MOVING = 10 * 60            # «sigue avanzando»: escribió algo, o hizo cosas nuevas, en este último rato
USE_ROUNDS = 2              # vueltas de corregir lo que no anduvo al usarlo
SAME_WAY = 3                # el mismo problema tantas vueltas seguidas: insistir no lo arregla
SHORT_WAITS = 3             # veces que se le hace caso a un «esperá un momento» antes de cambiar de modelo
PLACE_WAIT = 600            # esperar lugar en el servidor del modelo que reemplaza al suyo; después vuelve a la cola
SILENT = 600                # sin ninguna señal de OpenCode: se corta y se retoma
RETRIES = 2                 # reintentos solos de una tarea que no salió, antes de pedir ayuda
MODEL_WAITS = 10            # veces que vuelve a la cola a esperar un modelo que atiende y se cae
NEEDS_YOU = 900             # sin modelo por algo que arregla una persona: a los tantos segundos se avisa
CLAIM_TTL = 4 * 3600        # que el despachador de Hermes no la dé por abandonada mientras trabaja
SAME_FAULT = 18             # revisiones de los planos seguidas con el mismo problema (a las 5, 10 y 15 ya se le dio una salida)
LOOP_TIMES = 5              # la misma acción seguida tantas veces = trabado
READ_ONLY_ROLES = {"security", "review", "research"}

PERSONA = """Sos {name}, del equipo de software. {description}

{soul}"""

WRITE_RULES = """
---
Cómo trabajar:
- Trabajá solo dentro de esta carpeta (el proyecto). El AGENTS.md del proyecto tiene su rumbo: respetalo (sobre todo
  "Fuera de alcance").
- Hacé el pedido completo, sin dejar TODO ni partes para después. Probá lo que puedas con comandos rápidos.
- Al terminar, agregá 2 a 4 renglones al final de NOTAS.md: qué hiciste y qué conviene saber para seguir.
- No hagas commits (los hace el sistema) ni cambies AGENTS.md.
- Tu última respuesta, en castellano y corta: qué cambiaste, qué hace ahora y cómo se prueba."""

IMPORTED_RULES = """
---
Este proyecto ya existía antes de que llegara el equipo:
- Leé primero .hmi/AGENTS.md (el rumbo) y .hmi/NOTAS.md (mapa del código, cómo se corre y se prueba, convenciones).
- Seguí sus convenciones y hacé el cambio más chico que resuelva el pedido: sin reformatear, renombrar ni actualizar
  dependencias que no te pidieron. Si tiene tests, sumá o ajustá los de lo que cambies.
- No cambies de rama. No copies valores de los .env en el código, las notas ni tu respuesta."""

READ_RULES = """
---
Esto es una revisión: solo leés y, si hace falta, corrés comandos que no cambian nada (tests, linters, grep). No
modifiques archivos. Tu última respuesta es el INFORME en castellano: primero una frase de conclusión; después cada
hallazgo en una línea con severidad (crítica, alta, media, baja), archivo:línea, el problema y cómo corregirlo. Solo
lo que verificaste. Máximo 400 palabras."""


# ---------------------------------------------------------------- una rama por tarea
# Si otra tarea ya trabaja en el mismo proyecto, esta trabaja en una copia aparte (git worktree, rama tarea/<id>) y al
# terminar bien se integra al proyecto. Sola, trabaja en la carpeta del proyecto como siempre.

BRANCHES = ".ramas"
MERGE_WAIT = 40 * 60        # esperar a que el proyecto quede sin cambios a medio hacer para integrar


def _git(path: Path, *args: str, check: bool = True) -> str:
    from .projects import _git as g
    return g(path, *args, check=check)


def _read(f: Path) -> str:
    try:
        return f.read_text(errors="replace")
    except OSError:
        return ""


def shares_project(base: Path, task_id: str, agent: str) -> bool:
    """Si otra tarea trabaja en ese proyecto, o está por arrancar con otro agente: cada una va en su rama, así ninguna
    espera a que la otra deje la carpeta limpia para integrar."""
    if str(base) in busy_workspaces(task_id):
        return True
    con = _kanban()
    if con is None:
        return False
    try:
        rows = con.execute("SELECT workspace_path FROM tasks WHERE status = 'ready' AND workspace_kind = 'dir' "
                           "AND id != ? AND assignee != ?", (task_id, agent)).fetchall()
    except sqlite3.Error:
        return False
    finally:
        con.close()
    return any(r["workspace_path"] and Path(r["workspace_path"]).resolve() == base for r in rows)


def busy_workspaces(exclude: str) -> set[str]:
    con = _kanban()
    if con is None:
        return set()
    try:
        rows = con.execute("SELECT id, workspace_path FROM tasks WHERE status IN ('running', 'claimed') "
                           "AND workspace_kind = 'dir'").fetchall()
    finally:
        con.close()
    out = {str(Path(r["workspace_path"]).resolve()) for r in rows if r["id"] != exclude and r["workspace_path"]}
    return out | {j.workspace for j in jobs.values() if j.task != exclude and j.workspace}


def working_in(base: Path) -> list[str]:
    """Los agentes que están trabajando ahora en esa carpeta."""
    base, con, rows = base.resolve(), _kanban(), []
    if con is not None:
        try:
            rows = con.execute("SELECT assignee, workspace_path FROM tasks WHERE status IN ('running', 'claimed')").fetchall()
        except sqlite3.Error:
            pass
        finally:
            con.close()
    out = {r["assignee"] for r in rows if r["workspace_path"] and Path(r["workspace_path"]).resolve() == base}
    return sorted(out | {j.agent for j in list(jobs.values()) if j.workspace and Path(j.workspace) == base})


def open_branch(base: Path, task_id: str, resume: bool = False) -> Path:
    """`resume`: sigue la rama del intento anterior, si quedó."""
    from . import projects
    wt = projects.root() / BRANCHES / f"{base.name}--{task_id}"
    wt.parent.mkdir(exist_ok=True)
    if wt.exists():
        _git(base, "worktree", "remove", "--force", str(wt), check=False)
    _git(base, "worktree", "prune", check=False)
    if resume and _git(base, "branch", "--list", f"tarea/{task_id}", check=False).strip():
        _git(base, "worktree", "add", "-q", str(wt), f"tarea/{task_id}")
    else:
        _git(base, "branch", "-D", f"tarea/{task_id}", check=False)
        _git(base, "worktree", "add", "-q", "-b", f"tarea/{task_id}", str(wt), "HEAD")
    from .project_import import for_branch
    for_branch(base, wt)
    return wt


_merging: dict[str, threading.Lock] = {}          # por proyecto: de a una integración por vez
_merging_guard = threading.Lock()


def _merge_lock(base: Path) -> threading.Lock:
    with _merging_guard:
        return _merging.setdefault(str(base), threading.Lock())


def _notes_union(base: Path) -> None:
    """Todas las tareas agregan su renglón al final de las notas: que git junte los dos en vez de dar un choque.
    Va en .git/info (no en el proyecto)."""
    from . import projects
    f = base / ".git" / "info" / "attributes"
    if any(p.is_symlink() for p in (f, f.parent, f.parent.parent)):       # el proyecto lo pudo cambiar: no escribir afuera
        return
    line = f"/{projects.NOTES} merge=union"
    text = _read(f)
    if line not in text.splitlines():
        f.parent.mkdir(exist_ok=True)
        f.write_text(text + ("" if not text or text.endswith("\n") else "\n") + line + "\n")


def _commit_branch(wt: Path, task: dict, agent: str, how: str = "hecha") -> None:
    if _git(wt, "status", "--porcelain", check=False).strip():
        _git(wt, "add", "-A")
        title = re.sub(r"\s+", " ", task.get("title") or "")[:90]
        _git(wt, "commit", "-q", "-m", f"{task['id']}: {title} ({agent}, {how})")


def bring_changes(base: Path, wt: Path, task: dict, agent: str) -> list[str]:
    """Trae a la rama lo que otras tareas ya integraron. Devuelve los archivos que chocan (quedan marcados en la
    carpeta de la tarea, para que quien la hizo los resuelva); [] si se juntó solo."""
    _commit_branch(wt, task, agent)
    _notes_union(base)
    head = _git(base, "rev-parse", "HEAD").strip()
    try:
        _git(wt, "merge", "-q", "--no-edit", "-m", f"{task['id']}: suma lo último del proyecto", head)
        return []
    except Exception:  # noqa: BLE001 — sin archivos en conflicto fue otro problema: lo dice close_branch
        files = unmerged(wt)
        if not files:
            _git(wt, "merge", "--abort", check=False)
        return files


def unmerged(wt: Path) -> list[str]:
    return [f for f in _git(wt, "diff", "--name-only", "--diff-filter=U", check=False).splitlines() if f.strip()]


_MARKS = re.compile(r"^(?:<{7}|>{7})(?: |$)", re.M)


def leftover_marks(wt: Path, files: list[str]) -> list[str]:
    """Los archivos donde quedaron marcas de choque sin resolver."""
    return [f for f in files if (wt / f).is_file() and _MARKS.search(_read(wt / f))]


CLASH = """Tu trabajo en esta tarea ya está hecho, pero mientras tanto otra tarea del proyecto cambió los mismos archivos. \
Estos quedaron con las dos versiones marcadas (<<<<<<<, =======, >>>>>>>):
{files}

Lo ÚNICO que tenés que hacer ahora es juntarlas: dejá cada archivo funcionando con lo de las dos (lo tuyo y lo de la \
otra tarea), sin marcas y sin perder nada de ninguna. No uses git: del commit se encarga el sistema.

Para saber qué buscaba tu tarea, este fue el pedido original:

{body}"""


def close_branch(base: Path, wt: Path, task: dict, agent: str, ok: bool, notes: str = "") -> str:
    """Integra la rama al proyecto (si salió bien) y borra la copia. Devuelve "" o el problema. `notes`: las notas de
    un importado como estaban al empezar (no están en git: lo agregado vuelve aparte)."""
    branch = f"tarea/{task['id']}"
    problem = ""
    try:
        if ok:
            from .project_import import notes_back
            notes_back(base, wt, notes)
            _commit_branch(wt, task, agent)
            deadline = time.time() + MERGE_WAIT
            while _git(base, "status", "--porcelain", check=False).strip() and time.time() < deadline:
                time.sleep(20)                       # otra tarea tiene cambios a medio hacer: se integra cuando termine
            _notes_union(base)
            with _merge_lock(base):
                try:
                    _git(base, "merge", "-q", "--no-ff", "--no-edit", "-m", f"Integra {task['id']}: {task.get('title', '')[:80]}", branch)
                except Exception as e:  # noqa: BLE001
                    _git(base, "merge", "--abort", check=False)
                    problem = (T("el trabajo quedó en la rama {0} pero no se pudo integrar al proyecto ({1}): choca con "
                                 "cambios de otra tarea. Reintentala para que lo rehaga sobre lo nuevo.", branch, e))
        else:                                         # lo hecho queda en la rama, para el próximo intento
            _git(wt, "merge", "--abort", check=False)
            try:
                _commit_branch(wt, task, agent, "a medias")
            except Exception as e:  # noqa: BLE001
                log.warning("trabajador: no pude guardar lo hecho en %s: %s", task["id"], e)
    finally:
        _git(base, "worktree", "remove", "--force", str(wt), check=False)
        if ok and not problem:
            _git(base, "branch", "-d", branch, check=False)
    return problem


@dataclass
class Job:
    task: str
    agent: str
    node: str
    started: float = field(default_factory=time.time)
    container: str = ""
    workspace: str = ""
    stop: threading.Event = field(default_factory=threading.Event)
    why_stopped: str = ""
    coder: str = ""                      # con qué herramienta programa (ver coders/)
    model: str = ""                      # con cuál trabaja ahora (puede cambiar a mitad de la tarea)
    cut: dict | None = None              # su modelo llegó al tope por día mientras trabajaba
    problem: str = ""                    # se quedó sin modelo para seguir: por qué…
    lost: str = ""                       # …y qué clase de problema es (ver model_down)
    waiting: bool = False                # cambió de modelo y espera lugar en ese servidor
    folder: str = ""                     # dónde trabaja de verdad: el proyecto o su rama aparte
    step: str = "start"                  # start · work (OpenCode) · check (verificación) · rest (el servicio pidió esperar)
    run_at: float = 0                    # cuándo empezó esta corrida de OpenCode
    late: bool = False                   # se cortó por tiempo, y ya no avanzaba
    silent: bool = False                 # se cortó porque OpenCode no daba señales
    think: str = ""                      # pensaba de más y se cortaba: con este nivel sigue la tarea (ver effort.less)
    moved: str = ""                      # su servidor estaba lleno y trabaja en otro: por qué
    halted: bool = False                 # la detuvo una persona
    said: list = field(default_factory=list)      # avisos de la HMI sobre la corrida: [(cuándo, texto)]

    def say(self, text: str) -> None:
        self.said.append((time.time(), text))
        log.info("trabajador: %s %s: %s", self.task, self.agent, text)


jobs: dict[str, Job] = {}            # tarea → trabajo en curso


held: dict[str, dict] = {}           # tarea en la cola → {"text", "since", "needs"}: por qué todavía no arranca


def _who(url: str, but: str = "") -> str:
    return ", ".join(sorted({j.agent.capitalize() for j in list(jobs.values()) if j.node == url and not j.waiting and j.task != but}))


def _server(url: str) -> str:
    from .nodes import find
    return getattr(find(url), "name", "") or url


def doing(task_id: str, status: str) -> dict | None:
    """En qué está una tarea abierta: {"kind": "wait"|"check"|"work", "text"}. Lo muestran igual la lista, el detalle y
    el mapa de Estado: el tablero solo sabe que está «tomada»."""
    job = jobs.get(task_id)
    if job and status in ("running", "claimed"):
        if job.waiting:
            who = _who(job.node, task_id)
            return {"kind": "wait", "text": T("Espera lugar en {0}: lo está usando {1}", _server(job.node), who) if who
                    else T("Espera lugar en {0}", _server(job.node))}
        if job.step == "rest":
            return {"kind": "wait", "text": T("El servicio pidió esperar un poco")}
        if job.step in ("check", "use"):
            return {"kind": "check", "text": T("Usándolo como una persona, para ver si anda") if job.step == "use" else T("Verificando el trabajo")}
        from . import eta
        times = eta.usual().get(job.agent) or eta.usual().get("")
        return {"kind": "work", "text": "", **({"usual": max(1, round(times[0]))} if times else {})}
    if status != "ready":
        return None
    from . import eta
    h = held.get(task_id) or {}
    why, n = h.get("text", ""), (_tries().get(task_id) or {}).get("n", 0)
    again = T("Intento {0} de {1}", n + 1, RETRIES + 1) if n else ""
    soon = eta.text(h.get("eta"))
    text = ". ".join(x for x in (again, why, soon[:1].upper() + soon[1:]) if x)
    return {"kind": "wait", "text": text} if text else None


# ---------------------------------------------------------------- reintentos
_tries_lock = threading.Lock()


def _tries() -> dict[str, dict]:
    """tarea → {"n": intentos que no salieron, "waits", "why", "branch", "fresh"}. Se olvida al terminar o bloquearse."""
    try:
        d = json.loads((settings.data_dir / "retries.json").read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _set_try(task_id: str, value: dict | None) -> None:
    with _tries_lock:
        d = _tries()
        if value is None and task_id not in d:
            return
        d.pop(task_id, None)
        if value is not None:
            d[task_id] = value
        p = settings.data_dir / "retries.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False))
        tmp.replace(p)


async def _again(job: Job, task: dict, res: dict, branched: bool) -> bool:
    """La tarea no salió: vuelve sola a la cola, con lo hecho guardado. False = ya se intentó bastante: que decida
    una persona. Si lo que faltó fue el modelo no gasta un intento: arranca cuando haya con qué (ver pick)."""
    from .team_actions import run_hermes
    if job.halted or res["reason"] == "detenida" or res.get("final"):
        return False
    old = _tries().get(task["id"]) or {}
    if old.get("n") and res.get("sig") and res["sig"] == old.get("sig"):       # otra vez lo mismo: que lo sepa una persona ya
        return False
    n, waits = old.get("n", 0), old.get("waits", 0)
    if res.get("wait"):
        waits += 1
        note = T("Vuelve a la cola y sigue sola cuando haya un modelo: {0}", job.problem or res["reason"])
    else:
        n += 1
        note = T("El intento {0} no salió: {1}. Lo reintenta solo.", n, res["reason"])
    if n > RETRIES or waits > MODEL_WAITS:
        return False
    _set_try(task["id"], {"n": n, "waits": waits, "why": res["reason"][:1500], "branch": branched, "fresh": bool(res.get("fresh")),
                          "think": job.think, "sig": res.get("sig") or ""})
    said = "".join(f"{text}\n" for _, text in job.said)
    try:
        await run_hermes("kanban", "reclaim", task["id"])
    except Exception as e:  # noqa: BLE001
        log.warning("trabajador: no pude devolver %s a la cola: %s", task["id"], e)
        _set_try(task["id"], old or None)
        return False
    log.info("trabajador: %s %s: %s", task["id"], job.agent, note[:300])
    try:
        await run_hermes("kanban", "comment", task["id"], said + note, "--author", job.agent)
    except Exception as e:  # noqa: BLE001 — es solo el comentario
        log.warning("trabajador: no pude comentar %s: %s", task["id"], e)
    return True


# ---------------------------------------------------------------- qué hay para hacer

def _kanban() -> sqlite3.Connection | None:
    path = settings.hermes_home / "kanban.db"
    if not path.exists():
        return None
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=3)
    con.row_factory = sqlite3.Row
    return con


def ready_tasks(agents: set[str]) -> list[dict]:
    if not agents:
        return []
    con = _kanban()
    if con is None:
        return []
    try:
        q = ",".join("?" * len(agents))
        rows = con.execute(f"SELECT id, title, body, assignee, priority, created_at FROM tasks WHERE status = 'ready' "
                           f"AND claim_lock IS NULL AND assignee IN ({q}) ORDER BY priority DESC, created_at", (*agents,)).fetchall()
        return [dict(r) for r in rows]
    except sqlite3.Error as e:
        log.warning("tablero: %s", e)
        return []
    finally:
        con.close()


def running_by_node() -> dict[str, int]:
    """Tareas trabajando ahora en cada servidor, por la dirección del servidor de su agente."""
    from .nodes import agent_node, norm_url, NodeError
    con = _kanban()
    if con is None:
        return {}
    try:
        rows = con.execute("SELECT id, assignee, body FROM tasks WHERE status IN ('running', 'claimed')").fetchall()
    except sqlite3.Error:
        rows = []
    finally:
        con.close()
    out: dict[str, int] = {}
    for r in rows:
        if r["id"] in jobs:                                  # se sabe dónde está: puede haber cambiado de modelo
            out[jobs[r["id"]].node] = out.get(jobs[r["id"]].node, 0) + 1
            continue
        try:
            url = agent_node(r["assignee"] or "", r["body"] or "")["url"]
            url = norm_url(url) if url else ""
        except (NodeError, Exception):  # noqa: BLE001
            continue
        out[url] = out.get(url, 0) + 1
    return out


def node_slots() -> dict[str, int]:
    """Cuántas tareas puede atender cada servidor a la vez (sus sesiones, menos la que queda para la charla)."""
    from .nodes import slots
    try:
        return slots()
    except Exception:  # noqa: BLE001
        return {}


def open_slots() -> dict[str, int]:
    """node_slots, más el lugar de la charla cuando nadie la usa (ver sharing.py)."""
    from . import sharing
    out = node_slots()
    try:
        url = sharing.lent()
    except Exception:  # noqa: BLE001 — prestar es una mejora: sin eso se trabaja como siempre
        log.exception("trabajador: no pude ver si se presta el lugar de la charla")
        url = ""
    if out.get(url):
        out[url] += 1
    return out


def pick(ready: list[dict]) -> list[dict]:
    """Las que pueden arrancar ya: una por agente, y en cada servidor hasta sus lugares libres. De las demás anota en
    `held` qué esperan."""
    from . import eta, model_down, sharing
    from .nodes import place, place_of, short_model, NodeError
    from .team_actions import TASK_MODEL
    waiting: dict[str, dict] = {}

    def hold(t: dict, text: str, needs: bool = False, by: str = "", url: str = "") -> None:
        waiting[t["id"]] = {"text": text, "needs": needs, "by": by, "url": url, "since": (held.get(t["id"]) or {}).get("since") or time.time(),
                            "told": (held.get(t["id"]) or {}).get("told", False)}
    slots, busy = open_slots(), running_by_node()
    busy_agents = {j.agent for j in jobs.values()}
    out = []
    for t in ready:
        a = t["assignee"]
        if t["id"] in jobs:
            continue
        if a in busy_agents:
            hold(t, T("{0} está con otra tarea", a.capitalize()), by="agent")
            continue
        try:
            now = place(a, t.get("body") or "")
        except (NodeError, Exception):  # noqa: BLE001
            continue
        url, stuck = now["url"], now.get("why") if now["id"] == now.get("chosen") else ""
        if stuck:                                                # no atiende y no hay reemplazo: espera a que vuelva
            kind = (model_down.down(now["id"]) or {}).get("kind", "")
            hold(t, T("Espera a su modelo: {0}", stuck), needs=kind not in ("quota", "limit"))
            continue
        moved = ""
        if url and busy.get(url, 0) >= slots.get(url, 1):
            free = {u: n - busy.get(u, 0) for u, n in slots.items()}
            if other := sharing.elsewhere(now["id"], free, TASK_MODEL in (t.get("body") or "")):
                moved = T("{0} está ocupado: trabajo con {1} en {2}", _server(url), short_model(other), _server(place_of(other)["url"]))
                now, url = {"id": other}, place_of(other)["url"]
        if url and busy.get(url, 0) >= slots.get(url, 1):        # url "": modelo de internet, sin cupo de servidor
            who = ", ".join(x for x in [_who(url), *(o["assignee"].capitalize() for o in out if o["node"] == url)] if x)
            hold(t, T("Espera lugar en {0}: lo está usando {1}", _server(url), who) if who else T("Espera lugar en {0}", _server(url)),
                 by="place", url=url)
            continue
        busy[url] = busy.get(url, 0) + 1
        busy_agents.add(a)
        out.append({**t, "node": url, "model": now["id"], "moved": moved,
                    "instead": moved or (T("{0}: trabajo con {1}", now["why"], short_model(now["id"])) if now.get("why") else "")})
    try:
        now = time.time()
        for tid, wait in eta.starts(ready, waiting, [{"agent": j.agent, "node": j.node, "started": j.started} for j in list(jobs.values())], now).items():
            waiting[tid]["eta"] = wait
    except Exception:  # noqa: BLE001 — es solo una idea de cuánto falta
        log.exception("trabajador: no pude estimar las esperas")
    held.clear()
    held.update(waiting)
    return out


# ---------------------------------------------------------------- el pedido

def _yaml(path: Path) -> dict:
    from . import yamlfile
    try:
        return yamlfile.load(path)
    except (OSError, ValueError):
        return {}


def agent_card(name: str) -> dict:
    from .team_actions import profile_dir, stored_role
    d = profile_dir(name)
    try:
        soul = re.sub(r"<!-- hmi:[\s\S]*?-->[\s\S]*?(?=\n#|\Z)", "", (d / "SOUL.md").read_text()).strip()
    except OSError:
        soul = ""
    return {"name": name, "description": str(_yaml(d / "profile.yaml").get("description") or ""),
            "soul": soul[:2500], "role": stored_role(name) or ""}


def read_only(card: dict) -> bool:
    return card["role"] in READ_ONLY_ROLES and not card.get("writes")


def project_kind(slug: str) -> str:
    from . import projects
    try:
        return projects._cfg(projects.path_of(slug), "kind") if slug else ""
    except (projects.ProjectError, OSError):
        return ""


def sandbox_vars(folder: Path) -> dict:
    from . import sandbox
    return sandbox.env_file_vars(folder, sandbox.PROJECT_VARS)


def _knows_ai(folder: Path) -> bool:
    """¿Sus reglas ya le cuentan que hay inteligencia artificial?"""
    from .projects import AGENTS, META
    for f in (folder / META / AGENTS, folder / AGENTS):
        try:
            if "AI_BASE_URL" in f.read_text(errors="replace"):
                return True
        except OSError:
            pass
    return False


def _slug_at(workspace: str) -> str:
    """El proyecto al que pertenece una carpeta de trabajo (también la copia de una tarea en paralelo)."""
    from . import projects
    try:
        parts = Path(workspace).resolve().relative_to(projects.root().resolve()).parts
        slug = parts[1].rsplit("--", 1)[0] if parts[0] == BRANCHES else parts[0]
    except (ValueError, IndexError, OSError):
        return ""
    return slug if projects.SLUG.match(slug) else ""


def _known(task: dict) -> str:
    """Lo que se sabe del negocio y del proyecto que viene al caso de esta tarea."""
    from . import knowledge
    try:
        return knowledge.for_task(task.get("title") or "", task.get("body") or "", _slug_at(task.get("workspace") or ""))
    except Exception:  # noqa: BLE001 — es un extra: nunca frena una tarea
        log.exception("lo que sabemos, para la tarea %s", task.get("id"))
        return ""


def build_prompt(task: dict, card: dict) -> str:
    """Quién es, qué hay que hacer, lo que dejaron las tareas anteriores y lo que se comentó."""
    parts = [PERSONA.format(name=card["name"].capitalize(), description=card["description"], soul=card["soul"]).strip(),
             f"\n# Tarea {task['id']}: {task['title']}\n\n{task.get('body') or ''}".rstrip()]
    done_parents = [p for p in task.get("parents") or [] if p.get("status") == "done" and p.get("summary")]
    if done_parents:
        parts.append("\n## Lo que dejaron las tareas anteriores\n" + "\n".join(
            f"- «{p['title']}»: {p['summary'][:700]}" for p in done_parents[:8]))
    notes = [c for c in task.get("comments") or [] if c.get("author") not in (card["name"], "hmi")]
    if notes:
        parts.append("\n## Comentarios (tenelos en cuenta: si piden cambios, eso es lo que hay que hacer)\n" + "\n".join(
            f"- {c['author']}: {c['body'][:800]}" for c in notes[-6:]))
    if known := _known(task):
        parts.append(known)
    from .projects import AGENTS, AI, META, PHOTOS
    here = Path(task.get("workspace") or "/nada")
    if not read_only(card) and "AI_BASE_URL" in sandbox_vars(here) and not _knows_ai(here):         # de antes de que existiera
        parts.append("\n## Lo que esta aplicación puede usar\n" + AI)
    if not read_only(card) and (look := styles.reminder(here)):
        parts.append("\n## El aspecto\n" + look)
    shots = sorted(f.name for f in (Path(task.get("workspace") or "/nada") / PHOTOS).glob("*.*"))[:12]
    if shots:
        parts.append(f"\n## Fotos de referencia\nLa persona dejó en `{PHOTOS}/`: {', '.join(shots)}. Antes de empezar miralas con la herramienta mirar, con "
                     "preguntas concretas (qué forma tiene, qué partes, qué medidas o texto se leen, proporción entre los lados). Una foto no dice "
                     "cuánto mide algo: usá las medidas del pedido y calculá el resto por proporción, marcado como supuesto.")
    if (Path(task.get("workspace") or "/nada") / META / AGENTS).is_file():          # importado: lo de la HMI está aparte
        parts.append(IMPORTED_RULES + (READ_RULES if read_only(card) else WRITE_RULES).replace(
            "El AGENTS.md del proyecto", ".hmi/AGENTS.md").replace("final de NOTAS.md", "final de .hmi/NOTAS.md").replace(
            "ni cambies AGENTS.md", "ni cambies .hmi/AGENTS.md ni el AGENTS.md del proyecto"))
    else:
        parts.append(READ_RULES if read_only(card) else WRITE_RULES)
    return "\n".join(parts)


def model_for(agent: str, body: str = "") -> str:
    """El modelo de OpenCode: el elegido para la tarea; si no, el del agente («Programa con»); si no, el
    predeterminado del equipo."""
    from .team import opencode_config
    from .team_actions import TASK_MODEL, agent_opencode
    m = re.search(re.escape(TASK_MODEL) + r"\s*([\w./:-]+/[\w./:-]+)", body or "")
    chosen = m[1] if m else agent_opencode(agent)
    if chosen:
        return chosen
    return opencode_config().get("model") or ""


def model_now(agent: str, body: str = "") -> dict:
    """Con qué modelo puede trabajar ahora: {"id", "chosen", "why"}. Si el elegido no atiende (sin cupo, apagado, con
    poco contexto), el que lo reemplaza y por qué; si no hay reemplazo, el elegido y por qué no puede."""
    from . import model_down
    chosen = model_for(agent, body)
    why = model_down.problem(chosen) if chosen else ""
    other = model_down.substitute(chosen, free_places()) if why else ""
    return {"id": other or chosen, "chosen": chosen, "why": why}


def free_places() -> dict[str, int]:
    """Lugares libres por servidor, contando los trabajos de este trabajador."""
    out = open_slots()
    for j in list(jobs.values()):
        if j.node in out:
            out[j.node] -= 1
    return out


_places = threading.Lock()


def _take_place(job: Job, url: str) -> bool:
    """Espera lugar en ese servidor sin soltar la tarea (nadie nuevo entra antes: ver pick)."""
    with _places:
        job.node, job.waiting = url, bool(url)
    end, told = time.time() + PLACE_WAIT, False
    while url:
        with _places:
            here = sum(j.node == url and not j.waiting for j in list(jobs.values()) if j is not job)
            if here < open_slots().get(url, 1):
                job.waiting = False
                return True
        if not told:
            job.say(T("Espera lugar en {0}. Sigue sola apenas se libere.", _server(url)))
            told = True
        if time.time() > end or job.stop.wait(TICK):
            job.waiting = False
            return False
    return True


def _trouble(refused, res: dict) -> tuple[str, str]:
    """(clase, detalle) si la corrida se cortó por el modelo y no por el trabajo; ("", "") si no."""
    from . import model_down
    for text in ([refused.why] if refused.gave_up else []) + list(res.get("errors") or []):
        if kind := model_down.kind_of(text):
            return kind, text
    if refused.gave_up:
        return "down", refused.why
    if res.get("timed_out") and not res.get("text") and not res.get("tools"):
        return "down", T("no contestó nada en {0} min", RUN_TIMEOUT // 60)
    return "", ""


def _tell_people(title: str, text: str, task: str) -> None:
    """Aviso a los teléfonos: esto no se arregla esperando (cargar saldo, cambiar la clave)."""
    from . import push
    try:
        asyncio.run(push.notify_all(title, text, {"kind": "task", "task": task}))
    except Exception:  # noqa: BLE001 — sin avisos se trabaja igual
        log.exception("trabajador: no pude avisar")


def _change_model(job: Job, v: dict, tried: set[str]) -> str:
    """Anota que el modelo no atiende y pasa la tarea a otro ("" = no hay con qué seguir)."""
    from . import model_down, model_log, nodes, team_requests
    why = v["why"] or T("el modelo no atiende")
    known = model_down.down(job.model)
    if not v.get("only_this"):                    # es de esta tarea: el modelo sigue sirviendo para las demás
        model_down.mark(job.model, v["kind"], why, v["until"])
    if v["kind"] in ("balance", "key") and not known:
        _tell_people(T("Un modelo de internet necesita tu atención"), f"{nodes.short_model(job.model)}: {why}", job.task)
    other = model_down.substitute(job.model, free_places(), tried)
    if not other:
        job.problem, job.lost = why, v["kind"]
        model_log.stopped(job.agent, job.task, model_for(job.agent), job.model, why)
        return ""
    model_log.switched(job.agent, job.task, model_for(job.agent), other, v["kind"], why)
    before, after = nodes.short_model(job.model), nodes.short_model(other)
    text = (T("{0} {1}. Sigo con {2}.", before, why, after) if v["kind"] == "limit"
            else T("{0}: {1}. Sigo con {2}.", before, why, after) if v.get("only_this")
            else T("{0} dejó de atender: {1}. Sigue con {2}.", before, why, after))
    job.say(text)
    team_requests.add_news(T("{0}, en la tarea {1}: ", job.agent.capitalize(), job.task) + text)
    job.model = other
    tried.add(other)
    return other if _take_place(job, nodes.place_of(other)["url"]) else ""


# ---------------------------------------------------------------- correr y verificar

WRITES = {"edit", "write", "patch", "multiedit", "apply_patch"}


def _moving(steps: list[tuple[float, tuple]], now: float) -> bool:
    """¿Sigue avanzando? steps: [(cuándo, (herramienta, sobre qué))] de lo que fue terminando, en orden."""
    known, new = set(), 0
    for at, what in steps:
        if now - at <= MOVING:
            if what[0] in WRITES:
                return True
            new += what not in known
        known.add(what)
    return new >= 3


def _alike(problems: list[str]) -> str:
    """Para saber si dos intentos fallaron igual: el problema sin números (tiempos, renglones, cantidades)."""
    return re.sub(r"\d+", "#", " | ".join(sorted(set(problems))).lower())[:600]


def _watch_loops(job: Job, workspace: str) -> None:
    """Mira los pasos del que programa mientras trabaja; si repite la misma acción o no da señales, corta la corrida."""
    from . import coders, mcp_server, sandbox, services
    after, looks = 0, 0
    calls: list[tuple] = []
    counted: set[str] = set()
    steps: list[tuple[float, tuple]] = []
    given = 0.0                                   # a qué corrida ya se le dio más tiempo
    seen, using = time.time(), {}                 # última señal, y en qué anda cada herramienta
    while not job.stop.wait(10):
        looks += 1
        if looks % 3 == 0 and not job.waiting and not job.cut:
            try:
                job.cut = services.over(job.model)
            except Exception:  # noqa: BLE001 — contar nunca frena un trabajo
                log.exception("trabajador: no pude mirar el tope")
            if job.cut and job.container:
                sandbox.kill(job.container)
        before, coder = after, coders.get(job.coder)        # puede cambiar a mitad de la tarea
        items, after = coder.steps(workspace, job.started, after)
        using.update({it["id"]: it.get("status") for it in items if it.get("kind") == "call"})
        if job.waiting or job.step != "work":
            seen = time.time()
            using.clear()
        elif after != before or any(s in ("running", "pending") for s in using.values()):    # un comando largo no es silencio
            seen = time.time()
        elif time.time() - seen > SILENT and not job.silent:
            job.silent, seen = True, time.time()
            log.warning("trabajador: %s %s: %s sin señales hace %d s: lo corto", job.task, job.agent, coder.label, SILENT)
            if job.container:
                sandbox.kill(job.container)
        for it in items:
            if it.get("kind") == "call" and it.get("status") in ("completed", "error") and it["id"] not in counted:
                counted.add(it["id"])
                calls.append((it.get("tool"), it.get("args"), it.get("same")))      # el resumen solo nombra el archivo
                steps.append((time.time(), calls[-1]))
        if job.step == "work" and not job.waiting and not job.late and job.run_at and time.time() - job.run_at > RUN_TIMEOUT:
            if not _moving(steps, time.time()):
                job.late = True
                log.warning("trabajador: %s %s: %d min y ya no avanza: lo corto", job.task, job.agent, RUN_TIMEOUT // 60)
                if job.container:
                    sandbox.kill(job.container)
            elif given != job.run_at:
                given = job.run_at
                job.say(T("Lleva {0} min y sigue avanzando: le doy más tiempo.", RUN_TIMEOUT // 60))
        tail = calls[-LOOP_TIMES:]
        turns = mcp_server.stuck(job.task)       # cada edición es distinta, pero el problema es el mismo
        if turns >= SAME_FAULT or (len(tail) == LOOP_TIMES and len(set(tail)) == 1):
            job.why_stopped = (T("lleva {0} revisiones con el mismo problema en los planos", turns) if turns >= SAME_FAULT
                               else T("repetía lo mismo ({0}: {1})", tail[0][0], str(tail[0][1])[:80]))
            mcp_server.forget_stuck(job.task)
            log.warning("trabajador: %s %s: %s", job.task, job.agent, job.why_stopped)
            if job.container:
                sandbox.kill(job.container)
            calls.clear()
            using.clear()


def verify(workspace: str, changed: list[str], card: dict, slug: str = "", known: set[str] | None = None) -> tuple[bool, list[str]]:
    """Verificación por código. Solo lectura: no hay nada que verificar del código (el resultado es el informe)."""
    from . import capture, project_import, projects
    from .opencode_bridge import verify as checks
    if read_only(card):
        return True, []
    ok, lines = checks(workspace, changed, known) if changed else (True, [])
    base = Path(workspace)
    slug = slug or (base.name if base.parent.resolve() == projects.root().resolve() else "")
    kind = project_kind(slug)
    if changed and kind in ("cad", "docs", "house", "console"):
        from . import deliverables
        dok, more = deliverables.check(base, kind, changed)
        ok, lines = ok and dok, lines + more
    web = changed and slug and kind not in ("house", "console") and any(
        f.endswith((".html", ".js", ".css", ".py", ".jsx", ".ts", ".tsx", ".vue", ".json")) for f in changed)
    if web:
        try:
            sm = capture.smoke(base, slug)
        except Exception as e:  # noqa: BLE001 — sin navegador o sin contenedores: no se prueba eso
            sm = {"ok": True, "problems": [], "skipped": True}
            log.info("trabajador: sin prueba de humo en %s: %s", base.name, e)
        if not sm.get("skipped"):
            if sm["ok"]:
                lines.append(T("la app arranca y carga en el navegador sin errores"))
                if known is not None:
                    project_import.set_seen(slug)
            elif known is not None and not project_import.seen(slug):
                # importado y nunca se la vio andar acá (falta una base, un servicio…): no es culpa de la tarea
                lines.append(T("la app todavía no arranca en la vista previa, desde antes de esta tarea (no la frena): ")
                             + sm["problems"][0].strip().splitlines()[-1][:200])
            else:
                ok = False
                lines += [T("prueba en el navegador: {0}", p) for p in sm["problems"]]
    return ok, lines


SCREEN = (".html", ".js", ".mjs", ".css", ".py", ".jsx", ".ts", ".tsx", ".vue", ".svelte", ".php", ".sql")
FAILED = re.compile(r"FALLÓ|FAILED|prueba en el navegador|browser test|inválido|invalid", re.I)      # renglones del informe
MCP_HOST = "hmi"            # el servicio de la HMI visto desde los contenedores de trabajo


# Lo que OpenCode preguntaría a una persona. Acá no hay nadie: da el pedido por rechazado y corta la tarea en ese punto
# («The user rejected permission»). /tmp es del contenedor y se borra con él; el resto de afuera del proyecto (su
# configuración, claves, otros proyectos) se niega, que para el agente es un error más y sigue trabajando.
PERMISSIONS = {
    "external_directory": {"*": "deny", "/tmp": "allow", "/tmp/*": "allow", "/tmp/**": "allow"},
    "read": {"*": "allow", "*.env": "deny", "*.env.*": "deny", "*.env.example": "allow"},
    "doom_loop": "allow",                  # repetir lo mismo lo corta _watch_loops, que además le explica por qué
}


AGAIN = """

Esta tarea ya se intentó y no salió: {why}
No empieces de cero: mirá qué quedó hecho en la carpeta (git status, git log, git diff) y seguí desde ahí. Si lo que falló fue la \
forma de hacerlo, probá otra."""
CUT_SHORT = """Tu respuesta anterior se cortó por larga y lo que no escribiste en un archivo se perdió. No vuelvas a pensar la solución \
completa: tomá la primera que sirva y escribí ya los archivos, en una versión simple. Después mejorala por partes, con cambios chicos, \
y cerrá con el resumen corto."""
ASKED_FOR = """El trabajo anda, pero al compararlo con el pedido parece que falta esto. Resolvelo ahora. Si algún punto ya está hecho o no se puede, \
no lo fuerces: decilo claro en tu resumen, con el motivo. Terminá con el resumen corto de todo lo que quedó, contando solo lo que de verdad está:
"""
USED_IT = """Usé lo que hiciste como lo usaría la persona que lo pidió, con la inteligencia artificial de verdad y datos inventados, y esto no dio lo que tenía \
que dar. Las pruebas que escribiste pasan, así que no alcanzan. Buscá la causa de cada uno: en lo que viajó se ve qué mandó la pantalla y qué contestó el servidor, \
así que fijate en qué paso el dato deja de estar bien. Arreglá la causa para \
cualquier dato parecido, no solo para este ejemplo. Sumá una prueba que falle sin el arreglo. Si un ejemplo pide algo que no corresponde, decilo en tu resumen. Terminá \
con el resumen corto de todo lo que quedó:
"""
OUT_OF_TIME = """Se acabó el tiempo de esta vuelta y no quedó terminado. No sigas por donde venías. Mirá qué quedó hecho en la carpeta (git status, \
git diff), elegí la parte más chica del pedido que falta, terminala y probala; recién después pasá a la siguiente. Evitá los comandos que tardan \
o que no terminan solos. Cerrá con el resumen corto de lo que quedó hecho y lo que falta."""
OTHER_WAY = """

Es la segunda vez seguida que da exactamente este problema: lo que venís probando no lo arregla. Antes de tocar nada, leé el error completo y \
el archivo que nombra, y pensá otra causa. Después resolvelo de otra forma, más simple."""
CARRY_ON = """El modelo que venía haciendo esta tarea dejó de responder y seguís vos (o volvió, y seguís). Mirá qué quedó hecho en la carpeta (git
status, git diff), completá lo que falte del pedido y cerrá con el resumen corto."""


MOVED_IN = """

Otro programador ya empezó esta tarea y seguís vos: mirá qué quedó hecho en la carpeta (git status, git diff) antes de tocar nada."""


def _last_error(stderr: str) -> str:
    lines = [ln.strip() for ln in stderr.splitlines() if ln.strip() and not ln.startswith(("timestamp=", "See 'docker"))]
    return lines[-1][:300] if lines else T("sin explicación")


def _no_model(job: Job) -> str:
    return T("{0}, y no hay otro modelo para seguir. Elegile otro a {1} o reintentala más tarde.",
             job.problem or T("no hubo lugar en el servidor para seguir con otro modelo"), job.agent.capitalize())


def run_config(workspace: str, key: str, extra: dict | None = None) -> tuple[dict, Path | None]:
    """Para esta corrida, OpenCode suma el servidor MCP de la HMI con la clave de la tarea (captura, mirar imágenes,
    base de datos). Va en la variable OPENCODE_CONFIG_CONTENT (se combina con la configuración del equipo): no queda
    ningún archivo. La conexión pasa por el proxy de los contenedores, que deja pasar solo ese puerto de la HMI."""
    from . import mcp_server
    # oauth: False — si no, OpenCode intenta un registro OAuth que en el contenedor falla y da el servidor por caído
    mcp = {"hmi": {"type": "remote", "url": f"http://{MCP_HOST}:{mcp_server.INTERNAL_PORT}/mcp", "enabled": True,
                   "oauth": False, "headers": {"Authorization": f"Bearer {key}"}}}
    extra = dict(extra or {})
    more = extra.pop("permission", {})                     # las skills de la tarea: lo que pueden usar y dónde está
    rules = {k: {**PERMISSIONS.get(k, {}), **more[k]} if k in more and isinstance(PERMISSIONS.get(k, {}), dict) else v
             for k, v in {**more, **PERMISSIONS}.items()}
    return {"OPENCODE_CONFIG_CONTENT": json.dumps({"mcp": mcp, "permission": rules, **extra})}, None


def _ready_lang(job: Job, slug: str) -> str:
    """Go, Rust, Java y C# se instalan la primera vez que un proyecto los usa: el agente no empieza hasta que esté. Devuelve por
    qué no se puede empezar, o vacío."""
    from . import console, languages, projects, sandbox
    lang = projects.lang_of(slug) or console.language(Path(job.folder or job.workspace))
    if need := languages.missing(lang):
        job.say(T("Instalando {0}: es la primera vez que se usa.", need["label"]))
        failed: list[str] = []

        def install() -> None:
            try:
                languages.ensure(lang)
            except languages.LanguageError as e:
                failed.append(str(e))
        waiting = threading.Thread(target=install, daemon=True)
        waiting.start()
        while waiting.is_alive():
            if job.stop.is_set():                       # la descarga sigue: sirve para la próxima
                return "detenida"
            waiting.join(0.5)
        if failed:
            log.warning("trabajador: %s: %s", job.task, failed[0])
            if sandbox.enabled():
                return failed[0]
            job.say(failed[0])                          # sin entorno aislado puede estar en la máquina: que pruebe
    return ""


def _use(job: Job, task: dict, changed: list[str], card: dict, kind: str, before: dict | None) -> dict | None:
    """Usa lo que quedó, si es algo que se usa en una pantalla (tryout.py). None si no hay nada que usar."""
    from . import asked, rumbo, tryout
    if read_only(card) or kind in ("house", "console", "cad", "docs") or not task.get("slug") or not any(f.endswith(SCREEN) for f in changed):
        return None
    if not asked._stays_home(job.model):
        return None
    job.step = "use"
    try:
        goal = rumbo.read(task["slug"]).get("objetivo") or ""
    except Exception:  # noqa: BLE001 — sin objetivo escrito se prueba igual
        goal = ""
    return tryout.run(task, task["slug"], goal, before and before["examples"], job.stop.is_set, job.container)


def _used(r: dict) -> list[str]:
    """Qué se probó usándolo, para quien lo pidió: lo que anduvo, lo que no, y lo que no se pudo ver."""
    out = []
    for key, text in (("ok", T("Lo usé como una persona y anduvo")), ("failed", T("Lo usé como una persona y NO anduvo")), ("unknown", T("No pude comprobarlo usándolo"))):
        out += [f"{text}: {x['want'][:200]}" + (f" ({x['saw'][:200]})" if key != "ok" else "") for x in r[key]]
    return out


def run_task(job: Job, task: dict) -> dict:
    """Corre la tarea entera (bloqueante: va en un hilo). {"ok", "summary", "report", "reason"}."""
    from . import asked, coders, tryout, effort, model_down, model_log, nodes, project_import, sandbox, sharing, usage
    from .team_actions import TASK_MODEL
    from .opencode_bridge import changed_files, known_failures, snapshot
    workspace = task["workspace"]
    card = agent_card(job.agent)
    kind = project_kind(task.get("slug") or "")
    card["writes"] = kind == "docs" and card["role"] == "research"      # ahí el informe es el trabajo, no un comentario
    wants, project = coders.get(job.coder) if job.coder else coders.of(job.agent), kind
    own, wanted = model_for(job.agent), model_for(job.agent, task.get("body") or "")
    job.model = job.model or wanted
    why = model_down.problem(wanted) if job.model != wanted else ""
    model_log.started(job.agent, job.task, own, wanted, job.model,
                      (model_down.down(wanted) or {}).get("kind", "") if why else "busy" if job.moved else "", why or job.moved)
    if kind == "house" and not job.think:       # ubicar ambientes pensando es lo que agota la respuesta: probar y corregir con revisar_casa anda mejor
        job.think = effort.least(job.agent, job.model)
    job.think = job.think or effort.learned(job.agent, job.model, kind)
    prompt = build_prompt(task, card) + (AGAIN.format(why=task["again"]) if task.get("again") else "")
    if kind == "console" and (why_not := _ready_lang(job, task["slug"])):
        return {"ok": False, "summary": "", "report": [] if why_not == "detenida" else [why_not], "reason": why_not, "sig": "lang"}
    known = None                             # importado: qué fallaba ya, para no cargárselo a esta tarea
    if task.get("slug") and project_import.info(task["slug"]) and not read_only(card):
        known = known_failures(workspace)
    before = snapshot(workspace)
    job.container = container_name(job.agent, task["id"])
    from . import mcp_server
    key = mcp_server.new_key("agente", job.agent, task["id"], {"task": task["id"], "workspace": workspace,
                                                               "slug": task.get("slug") or ""})

    from . import skills
    skilled, skills_at = skills.for_task(task.get("slug") or "", Path(workspace), job.container)

    coder = wants

    def setup() -> tuple[dict, str]:
        nonlocal coder
        cannot = coders.why_not(wants, job.model, project)      # el elegido no puede con esto: lo hace el de siempre
        now = coders.get() if cannot else wants
        if cannot and job.coder != now.id:
            job.say(T("{0}. Programa con {1}.", cannot, now.label))
        coder, job.coder = now, now.id
        level, thinks, variant = effort.for_run(job.agent, job.model, job.think)            # cuánto piensa (Ajustes del agente)
        usage.set_effort(task["id"], level if "effort" in coder.can else "")
        return coder.setup(workspace, key, thinks=thinks, skilled=skilled), variant
    env, variant = setup()
    watcher = threading.Thread(target=_watch_loops, args=(job, workspace), daemon=True)
    watcher.start()
    compared, short, used, fixing = False, [], None, 0
    session, texts, report, ok, round_, tried, waits, quiet = "", [], [], False, 1, {job.model}, 0, 0
    alike, same = "", 0                      # el último problema, y cuántas vueltas seguidas lleva
    try:
        message, with_ = prompt, coder.id
        while True:
            if coder.id != with_:                       # cambió el que programa: no conoce lo que se venía hablando
                if message is not prompt:
                    message = prompt + MOVED_IN + ("" if message == CARRY_ON else "\n\n" + message)
                session, with_ = "", coder.id
            if not session and (big := model_down.too_big(job.model, message)):       # se sabe antes de empezar
                if _change_model(job, {"kind": "context", "why": big, "until": 0, "only_this": True}, tried):
                    env, variant = setup()
                    continue
                if job.stop.is_set():
                    return {"ok": False, "reason": "detenida", "summary": "", "report": report}
                report = [job.problem or big]
                return {"ok": False, "summary": "", "report": report, "reason": _no_model(job), "final": job.lost == "context",
                        "wait": job.lost != "context"}
            job.why_stopped = ""
            refused = model_down.Refused(job.model)
            job.step, job.silent, job.late, job.run_at = "work", False, False, time.time()
            res = coder.run(coders.Run(workspace, job.model, message, session=session, title=task["title"],
                                       timeout=MAX_RUN if sandbox.enabled() else RUN_TIMEOUT,       # antes corta _watch_loops, si no avanza
                                       read_only=read_only(card), name=job.container, env=env, variant=variant,
                                       give_up=refused, read=skills_at))
            job.late = bool(job.late or res.get("timed_out"))
            res["timed_out"] = job.late
            worked = bool(res.get("text") or res.get("tools"))
            kind, detail = ("", "") if job.why_stopped or job.stop.is_set() else _trouble(refused, res)
            job.step = "check"
            if job.silent and not kind and not job.stop.is_set():
                quiet += 1
                if quiet == 1:                              # la primera vez, el mismo: suele alcanzar
                    job.say(T("No daba señales hace {0} min: lo corté y lo retomo.", SILENT // 60))
                    session = res.get("session") or session
                    message = CARRY_ON if session else prompt
                    continue
                kind, detail = "down", T("no contestó nada en {0} min", SILENT // 60)
            cut, job.cut = job.cut, None
            if cut and not job.stop.is_set() and (res.get("code") or res.get("errors")):      # si justo terminó, vale
                kind = "limit"
            else:
                cut = None
            if kind:                                  # falló el modelo, no el trabajo: sigue otro y no gasta una vuelta
                if worked:
                    session = res.get("session") or session
                    message = CARRY_ON
                v = cut or refused.verdict or model_down.verdict(job.model, kind, detail)
                if v["kind"] == "brief":
                    if waits < SHORT_WAITS:                 # un límite por minuto, o ya contesta: sigue el mismo
                        waits += 1
                        rest = max(1, round(v["until"] - time.time()))
                        job.say(T("El servicio pidió esperar un poco: sigo en {0} s.", rest))
                        job.step = "rest"
                        job.stop.wait(rest)
                        continue
                    v = {"kind": "down", "why": T("el servicio corta a cada rato"), "until": time.time() + model_down.REST["down"]}
                if not _change_model(job, v, tried):
                    if job.stop.is_set():
                        return {"ok": False, "reason": "detenida", "summary": "", "report": report}
                    report = [job.problem or T("no hubo lugar en el servidor para seguir con otro modelo")]
                    return {"ok": False, "summary": (texts[-1] if texts else "")[:3000], "report": report, "reason": _no_model(job),
                            "wait": job.lost != "context", "final": job.lost == "context"}       # no entró en el contexto: esperar no lo arregla
                env, variant = setup()
                continue
            if worked and not res.get("errors"):
                model_down.clear(job.model)
            session = res.get("session") or session
            if res.get("text"):
                texts.append(res["text"][-1])
            if job.stop.is_set() and not job.why_stopped:
                return {"ok": False, "reason": "detenida", "summary": "", "report": report}
            changed = sorted({*changed_files(workspace, before), *(task.get("had") or [])})
            problems = []
            if res.get("timed_out"):
                problems.append(T("se quedó sin tiempo: {0} min", max(RUN_TIMEOUT, round(time.time() - job.run_at)) // 60))
            if job.why_stopped:
                problems.append(T("se cortó porque {0}", job.why_stopped))
            if res.get("errors"):
                problems.append(T("{0} dio error: ", coder.label) + " | ".join(res["errors"][:2]))
            if not problems and not worked and res.get("code") and res.get("stderr"):
                problems.append(T("{0} no llegó a trabajar: {1}", coder.label, _last_error(res["stderr"])))
            long = not problems and res.get("finish") == "length"      # llegó al largo máximo de una respuesta, casi siempre pensando
            if long:
                problems.append(T("la respuesta se cortó por larga") + ("" if changed else T(": se le fue en pensar y no escribió ningún archivo")))
            if not problems and not changed and not read_only(card):
                problems.append(T("no cambió ningún archivo"))
            vok, report = verify(workspace, changed, card, task.get("slug") or "", known) if not problems else (False, [])
            if not problems and vok:
                short = [] if read_only(card) else asked.unmet(task, changed, kind, job.model)       # anda; ¿es lo que pidieron?
                if not read_only(card) and not compared and (look := styles.unused(Path(workspace), changed)):
                    short = [*short, look]                 # una sola vez, y se puede contestar que no corresponde
                if short and not compared and session and round_ <= MAX_ROUNDS:
                    compared = True
                    log.info("trabajador: %s no cumple todo el pedido: %s", task["id"], "; ".join(short)[:300])
                    job.say(T("Comparé el trabajo con el pedido y falta algo: {0}. Se lo pido de nuevo.", "; ".join(short)[:500]))
                    message = ASKED_FOR + "".join(f"- {x}\n" for x in short)
                    continue
                again = _use(job, task, changed, card, kind, used)
                if job.stop.is_set():
                    return {"ok": False, "reason": "detenida", "summary": "", "report": report}
                used = again or used
                if again and again["failed"] and session and fixing < USE_ROUNDS:
                    fixing += 1
                    job.say(T("Lo usé como una persona y no dio lo que tenía que dar: {0}. Se lo pido de nuevo.", "; ".join(x["saw"][:160] for x in again["failed"])))
                    message = USED_IT + "".join(tryout.complaint(x) for x in again["failed"])
                    continue
                ok = True
                break
            problems += [r for r in report if FAILED.search(r)]
            log.info("trabajador: %s vuelta %d: %s", task["id"], round_, "; ".join(problems)[:300])
            now = _alike(problems)
            alike, same = now, same + 1 if now == alike else 1
            if round_ > MAX_ROUNDS or not session or same >= (2 if job.late else SAME_WAY):
                report = problems + report
                break
            round_ += 1
            message = ("La verificación automática encontró problemas. Corregilos (son errores reales, no sugerencias) y "
                       "volvé a contestar con el resumen corto:\n- " + "\n- ".join(problems)) + (OTHER_WAY if same > 1 else "")
            if job.late:
                message = OUT_OF_TIME
            pinned = TASK_MODEL in (task.get("body") or "")
            if same == 2 and not pinned and (other := sharing.another(job.model, free_places(), tried)):
                if not _take_place(job, nodes.place_of(other)["url"]):
                    report = problems + report
                    break
                stuck = T("dio dos veces el mismo problema")
                job.say(T("{0}: {1}. Sigo con {2}.", nodes.short_model(job.model), stuck, nodes.short_model(other)))
                model_log.switched(job.agent, job.task, own, other, "stuck", stuck)
                job.model = other
                tried.add(other)
                env, variant = setup()
            if long:                                  # repetirle lo mismo da lo mismo: piensa menos y va por partes
                message = CUT_SHORT
                if lower := effort.less(job.agent, job.model, job.think):
                    job.think = lower
                    effort.learn(job.model, kind, lower)
                    job.say(T("Pensó tanto que la respuesta se cortó: sigue pensando menos y por partes."))
                    env, variant = setup()
    finally:
        job.stop.set()
        mcp_server.revoke_token(key)
        if skills_at:
            shutil.rmtree(skills_at, ignore_errors=True)
    final = (texts[-1] if texts else "").strip()
    if ok and short:                         # que se sepa, aunque el resumen del agente diga que está todo
        note = T("Puede no haber quedado como lo pidieron: {0}", "; ".join(short)[:900])
        report = [*report, note]
        final = f"{final[:2000]}\n\n{note}".strip()
    if ok and used:
        note = _used(used)
        report = [*report, *note]
        # lo que no anduvo va primero: es lo que tiene que enterarse la persona
        final = "\n".join(note) + f"\n\n{final[:1900]}" if used["failed"] else f"{final[:1900]}\n\n" + "\n".join(note)
    return {"ok": ok, "summary": final[:3000], "report": report,
            "sig": "" if ok else alike,
            "reason": "" if ok else ("; ".join(report)[:600] or T("no se pudo verificar el trabajo"))}


# ---------------------------------------------------------------- tablero

async def _claim(task_id: str) -> str:
    from . import hermes_py
    from .team_actions import TeamError, run_hermes
    try:
        out = await run_hermes("kanban", "claim", task_id, "--ttl", str(CLAIM_TTL))
    except TeamError as e:
        if "same directory" not in str(e):
            raise
        out = await asyncio.to_thread(hermes_py.run, hermes_py.CLAIM, task_id, str(CLAIM_TTL))      # otra trabaja en el proyecto: esta va en su copia
    m = re.search(r"(/\S+)", out)
    return m[1] if m else ""


async def _finish(job: Job, task: dict, res: dict) -> None:
    from .team_actions import TeamError, run_hermes
    note = "".join(f"{text}\n" for _, text in job.said) + T("Verificación automática:") + "\n" + ("\n".join(f"- {r}" for r in res["report"]) if res["report"] else "- " + T("sin cambios para verificar"))
    try:
        await run_hermes("kanban", "comment", task["id"], note, "--author", job.agent)
        if res["ok"]:
            await run_hermes("kanban", "complete", task["id"], "--summary", res["summary"] or "Hecho.", "--result",
                             (res["summary"] or "Hecho.")[:500], "--force")
        elif res["reason"] == "detenida":
            pass                                     # la detuvo una persona: ya la bloqueó quien la detuvo
        else:
            n = (_tries().get(task["id"]) or {}).get("n", 0)
            await run_hermes("kanban", "block", task["id"], T("Lo intenté {0} veces y no salió: {1}", n + 1, res["reason"]) if n
                             else T("No pude terminarla: {0}", res["reason"]))
    except TeamError as e:
        log.warning("trabajador: no pude cerrar %s: %s", task["id"], e)
    # si la desbloquean, sigue desde lo que quedó hecho, con los intentos de nuevo en cero
    _set_try(task["id"], None if res["ok"] else {"n": 0, "waits": 0, "why": res["reason"][:1500], "branch": bool(res.get("branched")),
                                                 "fresh": bool(res.get("fresh")), "think": job.think})


def _model_ready(job: Job) -> bool:
    """Una última mirada al servidor antes de tomar la tarea: si se apagó o le sacaron el modelo, que siga en la cola (en la
    próxima vuelta `pick` espera o elige otro) en vez de gastar un intento."""
    from . import model_down, nodes
    if not job.node or not job.model:
        return True
    try:
        nodes.fresh(job.node)
        why = model_down.problem(job.model)
    except Exception:  # noqa: BLE001 — si no se puede mirar, que lo intente
        log.exception("trabajador: no pude mirar el servidor de %s", job.model)
        return True
    if why:
        log.info("trabajador: %s no arranca: %s", job.task, why)
    return not why


async def _work(t: dict) -> None:
    from . import team
    job = Job(task=t["id"], agent=t["assignee"], node=t["node"], model=t.get("model") or "", moved=t.get("moved") or "")
    jobs[t["id"]] = job
    held.pop(t["id"], None)
    if t.get("instead"):
        job.say(t["instead"][0].upper() + t["instead"][1:] + ".")
    from . import tryout
    tryout.loop = asyncio.get_running_loop()
    try:
        if not await asyncio.to_thread(_model_ready, job):
            return
        try:
            ws = await _claim(t["id"])
        except Exception as e:  # noqa: BLE001
            log.warning("trabajador: no pude tomar %s: %s", t["id"], e)
            return
        detail = await asyncio.to_thread(team.task_detail, t["id"]) or {}
        for p in detail.get("parents") or []:            # lo que dejaron las anteriores
            if p.get("status") == "done":
                p["summary"] = ((await asyncio.to_thread(team.task_detail, p["id"])) or {}).get("summary") or ""
        task = {**detail, "id": t["id"], "title": detail.get("title") or t["title"], "workspace": ws or detail.get("workspace")}
        if not task.get("workspace") or not Path(task["workspace"]).is_dir():
            from .team_actions import run_hermes
            await run_hermes("kanban", "block", t["id"], T("La tarea no tiene una carpeta de trabajo."))
            return
        from . import projects
        base = Path(task["workspace"]).resolve()
        job.workspace = str(base)
        job.folder = job.workspace
        branch, notes = None, ""
        old = _tries().get(t["id"]) or {}
        if old:
            task["again"] = old.get("why") or ""
            job.think = old.get("think") or ""
        if base.parent == projects.root().resolve():
            task["slug"] = base.name
            if not any(j is not job and j.folder == str(base) for j in list(jobs.values())):
                try:                                     # nació como web y es un programa: que ya lea sus reglas
                    await asyncio.to_thread(projects.update_kind, base.name)
                except (projects.ProjectError, OSError) as e:
                    log.warning("trabajador: no pude corregir el tipo de %s: %s", base.name, e)
            try:
                from . import sandbox
                await asyncio.to_thread(sandbox.provide, base.name)
            except (sandbox.SandboxError, OSError, subprocess.SubprocessError) as e:
                log.warning("trabajador: %s sin su base de datos: %s", base.name, e)
            left = await asyncio.to_thread(_left_in, base) if old and not old.get("branch") else []
            if left and not any(j is not job and j.folder == str(base) for j in list(jobs.values())):
                task["had"] = left                       # lo del intento anterior está sin guardar en el proyecto: sigue ahí
            elif not any(j is not job and j.folder == str(base) for j in list(jobs.values())):
                from . import hand                       # lo que alguien dejó a mano, aparte: que no quede a nombre de esta tarea
                await asyncio.to_thread(hand.set_aside, base.name)
            if left and not any(j is not job and j.folder == str(base) for j in list(jobs.values())):
                pass
            elif old.get("branch") or await asyncio.to_thread(shares_project, base, t["id"], job.agent):
                resume = bool(old.get("branch")) and not old.get("fresh")
                branch = await asyncio.to_thread(open_branch, base, t["id"], resume)
                if resume:
                    task["had"] = (await asyncio.to_thread(_git, base, "diff", "--name-only", f"HEAD...tarea/{t['id']}", check=False)).splitlines()
                task["workspace"] = job.folder = str(branch)
                notes = _read(branch / projects.guide_names(branch)[1])
        log.info("trabajador: %s empieza %s («%s») en %s%s", job.agent, t["id"], task["title"][:60], job.node,
                 " (en una rama aparte)" if branch else "")
        res = await asyncio.to_thread(run_task, job, task)
        if branch is not None:
            if res["ok"]:
                res = await asyncio.to_thread(_join, job, task, base, branch, res)
            problem = await asyncio.to_thread(close_branch, base, branch, task, job.agent, res["ok"], notes)
            if problem:
                res = {**res, "ok": False, "reason": problem}
        log.info("trabajador: %s %s: %s en %d s", job.agent, t["id"], "terminó" if res["ok"] else "no pudo",
                 int(time.time() - job.started))
        if not res["ok"] and await _again(job, task, res, branch is not None):
            return
        await _finish(job, task, {**res, "branched": branch is not None})
    except Exception:  # noqa: BLE001 — una tarea rota no frena al trabajador
        log.exception("trabajador: %s falló", t["id"])
        try:                                     # si no, quedaría "trabajando" para siempre, y frenado lo que la espera
            from .team_actions import run_hermes
            await run_hermes("kanban", "block", t["id"], T("No pude terminarla: {0}", T("hubo un error interno; reintentala")))
        except Exception:  # noqa: BLE001
            log.exception("trabajador: no pude bloquear %s", t["id"])
    finally:
        jobs.pop(t["id"], None)


def _left_in(base: Path) -> list[str]:
    """Archivos con cambios sin guardar en el proyecto."""
    out = _git(base, "status", "--porcelain", "-uall", check=False).splitlines()
    return [ln[3:].split(" -> ")[-1].strip('"') for ln in out if ln[3:].strip()]


def _join(job: Job, task: dict, base: Path, wt: Path, res: dict) -> dict:
    """Junta la rama con lo que otras tareas integraron mientras tanto. Si chocan, el mismo agente lo resuelve (una
    vez) y se vuelve a verificar: nadie tiene que rehacer la tarea."""
    files = bring_changes(base, wt, task, job.agent)
    if not files:
        return res
    log.info("trabajador: %s choca con otra tarea en %s: lo resuelve %s", task["id"], ", ".join(files), job.agent)
    job.stop = threading.Event()
    body = CLASH.format(files="\n".join(f"- {f}" for f in files), body=(task.get("body") or "")[:3000])
    again = run_task(job, {**task, "body": body, "parents": []})
    left = leftover_marks(wt, files)
    if not again["ok"] or left:
        if again["reason"] == "detenida":
            return again
        return {**again, "ok": False, "summary": res["summary"], "fresh": True,      # rehacerla sobre lo nuevo
                "reason": T("chocó con otra tarea en {0} y no se pudo juntar solo", ", ".join(left or files))
                + (f": {again['reason']}" if again["reason"] else "")}
    note = T("Chocaba con otra tarea en {0}: quedó junto lo de las dos.", ", ".join(files))
    return {**again, "summary": f"{res['summary']}\n\n{note}".strip()}


async def stop(task_id: str) -> bool:
    """La persona tocó Detener: corta la corrida de OpenCode de esa tarea."""
    from . import sandbox
    job = jobs.get(task_id)
    if not job:
        return False
    job.halted = True
    job.stop.set()
    if job.container:
        await asyncio.to_thread(sandbox.kill, job.container)
    return True


def container_name(agent: str, task_id: str) -> str:
    from . import sandbox
    return f"hmi-w-{sandbox.safe_name(agent)}-{task_id[-8:]}"


def _ask_for_help() -> None:
    """Tareas que esperan un modelo por algo que no se arregla esperando (servidor apagado, clave, saldo): se avisa una vez."""
    for tid, h in list(held.items()):
        if h["needs"] and not h["told"] and time.time() - h["since"] > NEEDS_YOU:
            h["told"] = True
            _tell_people(T("Una tarea espera un modelo"), h["text"], tid)


async def recover() -> None:
    """Al arrancar: las tareas que quedaron tomadas por este trabajador (se reinició la HMI) vuelven a la cola."""
    from . import crew, sandbox
    from .team_actions import run_hermes
    con = _kanban()
    if con is None:
        return
    try:
        rows = con.execute("SELECT id, assignee FROM tasks WHERE status IN ('running', 'claimed')").fetchall()
    finally:
        con.close()
    for r in rows:
        if r["assignee"] in crew.names() and r["id"] not in jobs:
            try:
                # el contenedor de antes sigue vivo sin nadie que lo escuche: si no se corta, el reintento choca con su nombre
                await asyncio.to_thread(sandbox.kill, container_name(r["assignee"], r["id"]))
                await run_hermes("kanban", "reclaim", r["id"])
                log.info("trabajador: %s vuelve a la cola (se cortó con el reinicio)", r["id"])
            except Exception as e:  # noqa: BLE001
                log.warning("trabajador: no pude devolver %s a la cola: %s", r["id"], e)


async def loop() -> None:
    from . import crew, model_log, tidy
    await recover()
    for a in sorted(crew.names()):
        try:
            await asyncio.to_thread(lambda: model_log.seed(a, model_for(a)))
        except Exception:  # noqa: BLE001 — es solo el historial
            log.exception("trabajador: no pude anotar el modelo de %s", a)
    while True:
        try:
            for t in [] if tidy.busy else await asyncio.to_thread(lambda: pick(ready_tasks(crew.names()))):
                asyncio.create_task(_work(t))
            await asyncio.to_thread(_ask_for_help)
        except Exception:  # noqa: BLE001
            log.exception("trabajador")
        await asyncio.sleep(TICK)
