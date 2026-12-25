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
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from .i18n import T
from .config import settings

log = logging.getLogger("hmi.worker")

TICK = 5                    # segundos entre vueltas del despachador
MAX_ROUNDS = 3              # vueltas de corregir después de una verificación fallida
RUN_TIMEOUT = 25 * 60       # una corrida de OpenCode
CLAIM_TTL = 4 * 3600        # que el despachador de Hermes no la dé por abandonada mientras trabaja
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


def open_branch(base: Path, task_id: str) -> Path:
    from . import projects
    wt = projects.root() / BRANCHES / f"{base.name}--{task_id}"
    wt.parent.mkdir(exist_ok=True)
    if wt.exists():
        _git(base, "worktree", "remove", "--force", str(wt), check=False)
    _git(base, "worktree", "prune", check=False)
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


def _commit_branch(wt: Path, task: dict, agent: str) -> None:
    if _git(wt, "status", "--porcelain", check=False).strip():
        _git(wt, "add", "-A")
        title = re.sub(r"\s+", " ", task.get("title") or "")[:90]
        _git(wt, "commit", "-q", "-m", f"{task['id']}: {title} ({agent}, hecha)")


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


jobs: dict[str, Job] = {}            # tarea → trabajo en curso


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
        rows = con.execute("SELECT assignee, body FROM tasks WHERE status IN ('running', 'claimed')").fetchall()
    except sqlite3.Error:
        rows = []
    finally:
        con.close()
    out: dict[str, int] = {}
    for r in rows:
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


def pick(ready: list[dict]) -> list[dict]:
    """Las que pueden arrancar ya: una por agente, y en cada servidor hasta sus lugares libres."""
    from .nodes import agent_node, norm_url, NodeError
    slots, busy = node_slots(), running_by_node()
    busy_agents = {j.agent for j in jobs.values()}
    out = []
    for t in ready:
        a = t["assignee"]
        if a in busy_agents or t["id"] in jobs:
            continue
        try:
            url = agent_node(a, t.get("body") or "")["url"]
            url = norm_url(url) if url else ""
        except (NodeError, Exception):  # noqa: BLE001
            continue
        if url and busy.get(url, 0) >= slots.get(url, 1):        # url "": modelo de internet, sin cupo de servidor
            continue
        busy[url] = busy.get(url, 0) + 1
        busy_agents.add(a)
        out.append({**t, "node": url})
    return out


# ---------------------------------------------------------------- el pedido

def _yaml(path: Path) -> dict:
    import yaml
    try:
        return yaml.safe_load(path.read_text()) or {}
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
    from .projects import AGENTS, META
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


# ---------------------------------------------------------------- correr y verificar

def _watch_loops(job: Job, workspace: str) -> None:
    """Mira los pasos de OpenCode mientras trabaja; si repite la misma acción, corta la corrida."""
    from . import live, sandbox
    after = 0
    calls: list[tuple] = []
    while not job.stop.wait(10):
        items, after = live.opencode_steps(workspace, job.started, after)
        for it in items:
            if it.get("kind") == "call" and it.get("status") in ("completed", "error"):
                calls.append((it.get("tool"), it.get("args")))
        tail = calls[-LOOP_TIMES:]
        if len(tail) == LOOP_TIMES and len(set(tail)) == 1:
            job.why_stopped = T("repetía lo mismo ({0}: {1})", tail[0][0], str(tail[0][1])[:80])
            log.warning("trabajador: %s %s: %s", job.task, job.agent, job.why_stopped)
            if job.container:
                sandbox.kill(job.container)
            calls.clear()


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
    if changed and kind in ("cad", "docs"):
        from . import deliverables
        dok, more = deliverables.check(base, kind, changed)
        ok, lines = ok and dok, lines + more
    web = changed and slug and any(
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


def run_config(workspace: str, key: str, extra: dict | None = None) -> tuple[dict, Path | None]:
    """Para esta corrida, OpenCode suma el servidor MCP de la HMI con la clave de la tarea (captura, mirar imágenes,
    base de datos). Va en la variable OPENCODE_CONFIG_CONTENT (se combina con la configuración del equipo): no queda
    ningún archivo. La conexión pasa por el proxy de los contenedores, que deja pasar solo ese puerto de la HMI."""
    from . import mcp_server
    # oauth: False — si no, OpenCode intenta un registro OAuth que en el contenedor falla y da el servidor por caído
    mcp = {"hmi": {"type": "remote", "url": f"http://{MCP_HOST}:{mcp_server.INTERNAL_PORT}/mcp", "enabled": True,
                   "oauth": False, "headers": {"Authorization": f"Bearer {key}"}}}
    return {"OPENCODE_CONFIG_CONTENT": json.dumps({"mcp": mcp, "permission": PERMISSIONS, **(extra or {})})}, None


def run_task(job: Job, task: dict) -> dict:
    """Corre la tarea entera (bloqueante: va en un hilo). {"ok", "summary", "report", "reason"}."""
    from . import effort, project_import, sandbox, usage
    from .opencode_bridge import changed_files, known_failures, run_opencode, snapshot
    workspace = task["workspace"]
    card = agent_card(job.agent)
    kind = project_kind(task.get("slug") or "")
    card["writes"] = kind == "docs" and card["role"] == "research"      # ahí el informe es el trabajo, no un comentario
    model = model_for(job.agent, task.get("body") or "")
    prompt = build_prompt(task, card)
    known = None                             # importado: qué fallaba ya, para no cargárselo a esta tarea
    if task.get("slug") and project_import.info(task["slug"]) and not read_only(card):
        known = known_failures(workspace)
    before = snapshot(workspace)
    job.container = container_name(job.agent, task["id"])
    from . import mcp_server
    key = mcp_server.new_key("agente", job.agent, task["id"], {"task": task["id"], "workspace": workspace,
                                                               "slug": task.get("slug") or ""})
    level, thinks, variant = effort.for_run(job.agent, model)            # cuánto piensa (Ajustes del agente)
    usage.set_effort(task["id"], level)
    if sandbox.enabled():
        env, cfg_path = run_config(workspace, key, thinks)
    else:
        env, cfg_path = ({"OPENCODE_CONFIG_CONTENT": json.dumps(thinks)} if thinks else {}), None
    watcher = threading.Thread(target=_watch_loops, args=(job, workspace), daemon=True)
    watcher.start()
    session, texts, report, ok = "", [], [], False
    try:
        message = prompt
        for round_ in range(1, MAX_ROUNDS + 2):
            job.why_stopped = ""
            res = run_opencode(workspace, model, message, session=session, title=task["title"], timeout=RUN_TIMEOUT,
                               agent="plan" if read_only(card) else "", name=job.container, extra_env=env,
                               variant=variant)
            session = res.get("session") or session
            if res.get("text"):
                texts.append(res["text"][-1])
            if job.stop.is_set() and not job.why_stopped:
                return {"ok": False, "reason": "detenida", "summary": "", "report": report}
            changed = changed_files(workspace, before)
            problems = []
            if res.get("timed_out"):
                problems.append(T("OpenCode tardó más de {0} min", RUN_TIMEOUT // 60))
            if job.why_stopped:
                problems.append(T("se cortó porque {0}", job.why_stopped))
            if res.get("errors"):
                problems.append(T("OpenCode dio error: ") + " | ".join(res["errors"][:2]))
            if not problems and not changed and not read_only(card):
                problems.append(T("no cambió ningún archivo"))
            vok, report = verify(workspace, changed, card, task.get("slug") or "", known) if not problems else (False, [])
            if not problems and vok:
                ok = True
                break
            problems += [r for r in report if FAILED.search(r)]
            log.info("trabajador: %s vuelta %d: %s", task["id"], round_, "; ".join(problems)[:300])
            if round_ > MAX_ROUNDS or not session:
                report = problems + report
                break
            message = ("La verificación automática encontró problemas. Corregilos (son errores reales, no sugerencias) y "
                       "volvé a contestar con el resumen corto:\n- " + "\n- ".join(problems))
    finally:
        job.stop.set()
        mcp_server.revoke_token(key)
        if cfg_path:
            cfg_path.unlink(missing_ok=True)
    final = (texts[-1] if texts else "").strip()
    return {"ok": ok, "summary": final[:3000], "report": report,
            "reason": "" if ok else ("; ".join(report)[:600] or T("no se pudo verificar el trabajo"))}


# ---------------------------------------------------------------- tablero

async def _claim(task_id: str) -> str:
    from .team_actions import run_hermes
    out = await run_hermes("kanban", "claim", task_id, "--ttl", str(CLAIM_TTL))
    m = re.search(r"(/\S+)", out)
    return m[1] if m else ""


async def _finish(job: Job, task: dict, res: dict) -> None:
    from .team_actions import TeamError, run_hermes
    note = T("Verificación automática:") + "\n" + ("\n".join(f"- {r}" for r in res["report"]) if res["report"] else "- " + T("sin cambios para verificar"))
    try:
        await run_hermes("kanban", "comment", task["id"], note, "--author", job.agent)
        if res["ok"]:
            await run_hermes("kanban", "complete", task["id"], "--summary", res["summary"] or "Hecho.", "--result",
                             (res["summary"] or "Hecho.")[:500], "--force")
        elif res["reason"] == "detenida":
            pass                                     # la detuvo una persona: ya la bloqueó quien la detuvo
        else:
            await run_hermes("kanban", "block", task["id"], T("No pude terminarla: {0}", res['reason']))
    except TeamError as e:
        log.warning("trabajador: no pude cerrar %s: %s", task["id"], e)


async def _work(t: dict) -> None:
    from . import team
    job = Job(task=t["id"], agent=t["assignee"], node=t["node"])
    jobs[t["id"]] = job
    try:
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
        branch, notes = None, ""
        if base.parent == projects.root().resolve():
            task["slug"] = base.name
            if await asyncio.to_thread(shares_project, base, t["id"], job.agent):
                branch = await asyncio.to_thread(open_branch, base, t["id"])
                task["workspace"] = str(branch)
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
        await _finish(job, task, res)
    except Exception:  # noqa: BLE001 — una tarea rota no frena al trabajador
        log.exception("trabajador: %s falló", t["id"])
        try:                                     # si no, quedaría "trabajando" para siempre, y frenado lo que la espera
            from .team_actions import run_hermes
            await run_hermes("kanban", "block", t["id"], T("No pude terminarla: {0}", T("hubo un error interno; reintentala")))
        except Exception:  # noqa: BLE001
            log.exception("trabajador: no pude bloquear %s", t["id"])
    finally:
        jobs.pop(t["id"], None)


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
        return {**again, "ok": False, "summary": res["summary"],
                "reason": T("chocó con otra tarea en {0} y no se pudo juntar solo", ", ".join(left or files))}
    note = T("Chocaba con otra tarea en {0}: quedó junto lo de las dos.", ", ".join(files))
    return {**again, "summary": f"{res['summary']}\n\n{note}".strip()}


async def stop(task_id: str) -> bool:
    """La persona tocó Detener: corta la corrida de OpenCode de esa tarea."""
    from . import sandbox
    job = jobs.get(task_id)
    if not job:
        return False
    job.stop.set()
    if job.container:
        await asyncio.to_thread(sandbox.kill, job.container)
    return True


def container_name(agent: str, task_id: str) -> str:
    from . import sandbox
    return f"hmi-w-{sandbox.safe_name(agent)}-{task_id[-8:]}"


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
    from . import crew
    await recover()
    while True:
        try:
            for t in pick(await asyncio.to_thread(ready_tasks, crew.names())):
                asyncio.create_task(_work(t))
        except Exception:  # noqa: BLE001
            log.exception("trabajador")
        await asyncio.sleep(TICK)
