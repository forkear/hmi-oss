"""Lo que el agente principal necesita para repartir trabajo: con qué cuenta hoy (agentes, modelos, lugares libres) y
crear de una vez un plan de tareas con dependencias.

Nada acá depende de qué modelos o máquinas haya: se consulta en el momento. Decidir cómo dividir el trabajo es del
agente principal (skill `equipo`, «Planificar»); acá se controla que el plan se pueda cumplir y se le cuenta a cada
agente qué hacen los demás al mismo tiempo."""

from __future__ import annotations

import json
import logging
import re
import secrets
import time

from .team_actions import TeamError

log = logging.getLogger("hmi.planning")

MAX_TASKS = 20
METHOD = """
Para planificar con esto:
- Una tarea espera a otra solo si necesita lo que la otra deja; lo demás va en paralelo, en agentes distintos y con lugar para trabajar a la vez (dos en un servidor que atiende de a una hacen fila).
- Lo que describe, resume o prueba algo (un plano, un manual, un resumen, una revisión) espera a que eso exista.
- Lo que las partes comparten (rutas, nombres, formatos, medidas, estilo) se fija antes: en `acordado` si son pocas líneas, o en una primera tarea que las demás esperan.
- Los planos de una casa son de un `architect` en un proyecto de tipo `house`: UNA tarea los entrega todos, con la maqueta. Las piezas y modelos 3D, de un `designer`; si parten de un plano, esperan a que exista. Si nadie tiene ese rol, decilo y ofrecé sumarlo.
- Lo difícil, al modelo que mejor viene trabajando; lo simple, al resto. No inventes partes para ocupar a todos.
- Si hubo partes en paralelo, la última tarea espera a todas, las junta, prueba el resultado completo y corrige.
Armalo con `plan_proponer`: lo revisa y te devuelve qué mostrarle a la persona. Un cambio chico va directo con `tarea_asignar`."""
_KEY = re.compile(r"[^a-z0-9_-]+")


# ---------------------------------------------------------------- con qué contamos

def _record(models: list[dict], mid: str) -> str:
    """Cómo le fue a un modelo en este equipo, en una frase ("" si todavía no trabajó)."""
    mine = [m for m in models if m["model"] == mid]
    tasks, done = sum(m["tasks"] for m in mine), sum(m["done"] for m in mine)
    if not tasks:
        return "todavía sin tareas hechas acá"
    best = max(mine, key=lambda m: m["tasks"])
    return (f"{done} de {tasks} tareas bien" + (f", ~{best['minutes']:g} min cada una" if best.get("minutes") else "")
            + (" (pocas para sacar conclusiones)" if best.get("few") else ""))


def _load() -> dict[str, dict[str, int]]:
    """Por agente: cuántas tareas tiene trabajando y cuántas esperando."""
    from . import team
    out: dict[str, dict[str, int]] = {}
    for t in team.tasks():
        kind = "now" if t["status"] in ("running", "claimed") else "queued" if t["status"] in ("ready", "todo") else ""
        if kind and t.get("assignee"):
            out.setdefault(t["assignee"], {"now": 0, "queued": 0})[kind] += 1
    return out


def agents() -> list[dict]:
    """Cada agente con lo que importa para repartir: qué hace, con qué modelo y dónde, y qué tiene encima."""
    from . import nodes, usage, worker
    from .team_actions import existing_profiles
    load = _load()
    try:
        models = usage.report(days=0)["models"]
    except Exception:  # noqa: BLE001 — sin estadísticas se planifica igual
        log.exception("sin estadísticas de modelos")
        models = []
    out = []
    for name in sorted(existing_profiles()):
        card = worker.agent_card(name)
        where = nodes.place(name)                 # con el que puede trabajar ahora, que no siempre es el elegido
        mid = where["id"]
        node = nodes.find(where["url"]) if where["url"] else None
        problem = ""
        if where["url"]:
            problem = nodes.cannot_code(node, where["model"]) if node else "su servidor no está dado de alta"
        elif not mid:
            problem = "no tiene modelo elegido"
        elif where["why"] and mid == where["chosen"]:
            problem = where["why"]
        out.append({"name": name, "role": card["role"], "does": card["description"], "model": mid, "url": where["url"],
                    "outside": not where["url"] or nodes.outside(where["url"]), "server": node.name if node else ("" if where["url"] else "internet"), "problem": problem,
                    "instead": f"{nodes.short_model(where['chosen'])}, que ahora no puede: {where['why']}" if mid != where["chosen"] else "",
                    "reads": worker.read_only(card), "record": _record(models, mid),
                    **load.get(name, {"now": 0, "queued": 0})})
    return out


def resources() -> str:
    """El texto que lee el agente principal antes de planificar."""
    from . import nodes, worker
    team = agents()
    if not team:
        return "No hay agentes en el equipo: para encargar trabajo hay que sumar al menos uno (`agente_crear`)."
    slots, busy = worker.node_slots(), worker.running_by_node()
    out = ["Agentes (cada uno hace una tarea a la vez):"]
    for a in team:
        state = "trabajando" if a["now"] else "libre"
        state += f", {a['queued']} en espera" if a["queued"] else ""
        where = ("internet" + (f" ({a['server']})" if a["url"] else "")) if a["outside"] else a["server"] or a["url"]
        out.append(f"- {a['name']} [{a['role'] or 'sin rol'}{', solo lee: entrega informes' if a['reads'] else ''}] "
                   f"{a['does'][:160]} · modelo {nodes.short_model(a['model']) or 'sin elegir'} en {where} · {a['record']} · {state}"
                   + (f" · en lugar de {a['instead']}" if a.get("instead") else "")
                   + (f" · NO PUEDE TRABAJAR: {a['problem']}" if a["problem"] else ""))
    out.append("\nServidores propios (el código no sale de la red):")
    for n in nodes.listing():
        if nodes.outside(n.url):
            continue
        total = slots.get(n.url, 0)
        if not n.ok:
            out.append(f"- {n.name}: no responde")
            continue
        used = busy.get(n.url, 0)
        able = [m for m in n.models if not nodes.cannot_code(n, m)]
        out.append(f"- {n.name}: {total} tarea{'s' if total != 1 else ''} a la vez, {max(0, total - used)} libre{'s' if total - used != 1 else ''} ahora · "
                   + ("modelos para trabajar: " + ", ".join(dict.fromkeys(nodes.short_model(m) for m in able[:6])) if able else "ningún modelo sirve para que trabaje un agente"))
    if any(a["outside"] and a["model"] for a in team):
        out.append("\nLos modelos de internet no ocupan lugar en los servidores propios, pero lo que lee el agente (código, "
                   "documentos) sale de la red y puede costar plata.")
    groups: dict[str, int] = {}
    for a in team:
        if not a["problem"]:
            groups[a["url"]] = groups.get(a["url"], 0) + 1
    best = sum(n if not url else min(n, slots.get(url, 1)) for url, n in groups.items())
    out.append(f"\nCon estos agentes y modelos pueden trabajar hasta {best} a la vez.")
    for url, n in groups.items():
        room = slots.get(url, 1)
        if url and n > room:
            node = nodes.find(url)
            out.append(f"{n} agentes comparten {node.name if node else url}, que atiende {room} a la vez: los demás esperan turno.")
    return "\n".join(out) + "\n" + METHOD


# ---------------------------------------------------------------- crear un plan

def order(tasks: list[dict]) -> list[list[str]]:
    """Las tandas: cada una puede arrancar cuando terminó lo que espera de las anteriores. Error si hay un círculo."""
    left = {t["key"]: {d for d in t["after"] if not d.startswith("t_")} for t in tasks}
    waves = []
    while left:
        now = [k for k, deps in left.items() if not deps]
        if not now:
            raise TeamError(f"hay un círculo de dependencias entre {', '.join(left)}: ninguna podría empezar")
        waves.append(now)
        for k in now:
            del left[k]
        for deps in left.values():
            deps.difference_update(now)
    return waves


def before(key: str, tasks: dict[str, dict]) -> set[str]:
    """Todo lo que tiene que terminar antes que esa tarea."""
    out: set[str] = set()
    todo = list(tasks[key]["after"])
    while todo:
        d = todo.pop()
        if d not in out:
            out.add(d)
            todo += tasks[d]["after"] if d in tasks else []
    return out


def alongside(key: str, tasks: dict[str, dict]) -> list[dict]:
    """Las que pueden estar trabajando al mismo tiempo que esa: ni van antes ni la esperan."""
    mine = before(key, tasks)
    return [t for k, t in tasks.items() if k != key and k not in mine and key not in before(k, tasks)]


def _clean(raw: list) -> list[dict]:
    if not isinstance(raw, list) or not raw or not all(isinstance(t, dict) for t in raw):
        raise TeamError("el plan necesita al menos una tarea, cada una con clave, agente, titulo y pedido")
    if len(raw) > MAX_TASKS:
        raise TeamError(f"son {len(raw)} tareas: hasta {MAX_TASKS} por plan. Juntá las chicas o dejá el resto para otra etapa")
    out = []
    for i, t in enumerate(raw, 1):
        get = lambda k, n: str(t.get(k) or "").strip()[:n]  # noqa: E731, B023
        after = t.get("despues_de") or []
        after = re.split(r"[,\s]+", after) if isinstance(after, str) else after
        x = {"key": _KEY.sub("-", get("clave", 40).lower()).strip("-") or f"tarea-{i}", "agent": get("agente", 40).lower(),
             "title": get("titulo", 140), "body": get("pedido", 5000), "files": get("toca", 300), "model": get("modelo", 200),
             "after": [d if d.startswith("t_") else _KEY.sub("-", d.lower()).strip("-") for d in map(str, after) if d.strip()]}
        missing = [n for n, k in (("agente", "agent"), ("titulo", "title"), ("pedido", "body")) if not x[k]]
        if missing:
            raise TeamError(f"a la tarea «{x['key']}» le falta: {', '.join(missing)}")
        out.append(x)
    keys = [t["key"] for t in out]
    if len(set(keys)) != len(keys):
        raise TeamError("hay claves repetidas: cada tarea lleva una distinta")
    for t in out:
        for d in t["after"]:
            if d == t["key"] or (d not in keys and not d.startswith("t_")):
                raise TeamError(f"«{t['key']}» espera a «{d}», que no es otra tarea del plan (claves: {', '.join(keys)})")
    return out


def shape(tasks: list[dict], waves: list[list[str]], shared: str, separate: bool) -> list[str]:
    """Lo que impediría que las partes en paralelo encajen. `separate`: son trabajos sueltos que no se tocan."""
    by = {t["key"]: t for t in tasks}
    out = []
    for i, t in enumerate(tasks):
        for o in alongside(t["key"], by):
            both = _paths(t["files"]) & _paths(o["files"])
            if both and tasks.index(o) > i:
                out.append(f"«{t['key']}» y «{o['key']}» van a la vez y tocan lo mismo ({', '.join(sorted(both))}): unilas, separá los "
                           "archivos o hacé que una espere a la otra")
    if not separate and not shared and len({by[k]["agent"] for k in waves[0]}) > 1:
        out.append(f"{', '.join(waves[0])} van a la vez y nada dice en qué tienen que coincidir: completá `acordado` (rutas, nombres, "
                   "formatos, medidas: lo concreto que usan todas) o poné una primera tarea que lo defina y que las demás esperen")
    return out


def close(tasks: list[dict], team: list[dict]) -> dict | None:
    """Si hubo partes en paralelo y ninguna tarea las junta, la que falta: unir, probar el conjunto y corregir. La hace
    quien pueda escribir en el proyecto, mejor si ya participó y su modelo está en la red."""
    ends = [t for t in tasks if not any(t["key"] in o["after"] for o in tasks)]
    if len(ends) < 2 or len({t["agent"] for t in ends}) < 2:          # de una sola persona: las hace de a una, ya se conocen
        return None
    inside = [t["agent"] for t in tasks]
    able = [a for a in team if not a["reads"] and not a["problem"]]
    if not able:
        return None
    who = min(able, key=lambda a: (a["name"] not in inside, a["outside"], -inside.count(a["name"]), a["name"]))
    key = "cierre" if all(t["key"] != "cierre" for t in tasks) else "cierre-final"
    return {"key": key, "agent": who["name"], "title": "Unir las partes y probar el resultado completo",
            "body": "Las partes de este trabajo se hicieron por separado y ya están en el proyecto:\n"
                    + "\n".join(f"- {t['title']}: {t['body'][:500]}" for t in ends)
                    + "\n\nComprobá que funcionen juntas, como las va a usar una persona, de punta a punta. Corregí lo que no encaje "
                      "(nombres, rutas, formatos, estilo, duplicados) y completá lo que haya quedado sin conectar. No rehagas lo que ya "
                      "anda. En tu respuesta: qué probaste, qué corregiste y qué falta.",
            "files": "", "model": "", "after": [t["key"] for t in ends]}


def _paths(files: str) -> set[str]:
    """Los archivos de una tarea. Las notas las tocan todas y se juntan solas (worker._notes_union)."""
    out = {p.strip().strip("`").rstrip("/").lower() for p in re.split(r"[,;\n]+", files) if p.strip()}
    return out - {"notas.md", "agents.md"}


def notes(tasks: list[dict], waves: list[list[str]]) -> tuple[list[str], list[str]]:
    """(para mejorar el plan, para contarle a la persona), según lo que hay disponible ahora."""
    from . import nodes, worker
    team = {a["name"]: a for a in agents()}
    slots = worker.node_slots()
    by = {t["key"]: t for t in tasks}
    fix, tell = [], []
    for w in waves:
        crew = {by[k]["agent"] for k in w}
        for name in sorted(crew):
            if sum(by[k]["agent"] == name for k in w) > 1:
                fix.append(f"{name} tiene más de una tarea que podría ir a la vez, y las hace de a una")
        for url in sorted({team[n]["url"] for n in crew if n in team and team[n]["url"]}):
            mine = sorted(n for n in crew if n in team and team[n]["url"] == url)
            room = slots.get(url, 1)
            if len(mine) > room:
                free = [a["name"] for a in team.values() if a["name"] not in crew and a["url"] != url and not a["problem"] and not a["reads"]]
                node = nodes.find(url)
                fix.append(f"{', '.join(mine)} comparten {node.name if node else url}, que atiende {room} a la vez: van a hacer fila"
                           + (f". Con lugar en otro lado y sin tareas en ese momento: {', '.join(free)}" if free else ". No hay otro agente con lugar: está bien así, pero no van a la vez"))
    away = sorted({t["agent"] for t in tasks if t["agent"] in team and team[t["agent"]]["outside"]})
    if away:
        tell.append(f"Lo que hace {', '.join(away)} usa un modelo de internet: el código que lee sale de la red.")
    return list(dict.fromkeys(fix)), tell


def check(project: str, tasks: list[dict]) -> list[str]:
    """Lo que haría fracasar el plan, antes de crear la primera tarea. Todo junto, para corregirlo de una vez."""
    from . import projects, team, worker
    if not projects.exists(project):
        raise TeamError(f"no existe el proyecto «{project}» (proyectos: "
                        + (", ".join(p["slug"] for p in projects.listing()) or "ninguno") + "): crealo primero con proyecto_crear")
    by_name = {a["name"]: a for a in agents()}
    bad = [f"no existe el agente «{x}» (están: {', '.join(by_name) or 'ninguno'})" for x in sorted({t["agent"] for t in tasks} - set(by_name))]
    for t in tasks:
        a = by_name.get(t["agent"])
        if a and a["problem"] and not t["model"]:
            bad.append(f"{t['agent']} no puede trabajar ahora ({a['model'] or 'sin modelo'}: {a['problem']}): dale «{t['key']}» a otro")
        if a and a["reads"] and t["files"] and worker.project_kind(project) != "docs":
            bad.append(f"{t['agent']} solo lee y entrega informes, no puede dejar archivos en el proyecto: dale «{t['key']}» a otro")
    bad += [f"no existe la tarea {d}" for d in sorted({d for t in tasks for d in t["after"] if d.startswith("t_")}) if not team.task_detail(d)]
    return list(dict.fromkeys(bad))


def joining(project: str, tasks: list[dict]) -> list[str]:
    """Los del plan que todavía no trabajan en el proyecto: se suman al arrancar, porque la persona lo aprobó."""
    from . import members
    return sorted({t["agent"] for t in tasks} - set(members.of(project)))


def body_of(t: dict, tasks: dict[str, dict], shared: str = "") -> str:
    """El pedido, con lo que el agente tiene que saber del resto del plan."""
    out = [t["body"]]
    if t["files"]:
        out.append(f"Tu parte: {t['files']}.")
    if shared:
        out.append(f"Acordado para todo el plan (respetalo tal cual: los demás cuentan con eso):\n{shared}")
    others = alongside(t["key"], tasks)
    if others:
        out.append("Al mismo tiempo que vos, otros agentes hacen estas partes del mismo proyecto:\n" + "\n".join(
            f"- {o['agent']}: {o['title']}" + (f" (toca: {o['files']})" if o["files"] else "") for o in others[:10])
            + "\nNo hagas ni cambies lo que les toca a ellos. Si necesitás algo suyo que todavía no está, respetá lo acordado en el "
              "proyecto y seguí: se junta al final.")
    waiting = [o for o in tasks.values() if t["key"] in o["after"]]
    if waiting:
        out.append("Después siguen de lo tuyo: " + "; ".join(f"{o['title']} ({o['agent']})" for o in waiting[:6])
                   + ". En tu respuesta final dejales lo que necesitan saber: qué quedó, dónde y cómo se usa.")
    return "\n\n".join(out)


def _drafts() -> dict[str, dict]:
    try:
        data = json.loads(_file().read_text())
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if time.time() - v.get("at", 0) < KEEP}


KEEP = 7 * 86400            # un plan sin arrancar se olvida a la semana


def _file():
    from .config import settings
    return settings.data_dir / "plans.json"


def _save(drafts: dict[str, dict]) -> None:
    f = _file()
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(drafts, ensure_ascii=False))
    tmp.replace(f)


async def propose(project: str, raw: list, shared: str = "", separate: bool = False, pick_model=None, user: str = "") -> str:
    """Revisa el plan y lo deja guardado sin crear nada. Devuelve qué mostrarle a la persona."""
    import asyncio
    from . import nodes
    from .team import provider_urls
    tasks, shared = _clean(raw), (shared or "").strip()[:2000]
    if shared.lower().strip(" .-") in ("nada", "ninguno", "no", "n/a"):
        shared = ""
    order(tasks)
    bad = []
    team = await asyncio.to_thread(agents)
    own = {a["name"]: a["model"] for a in team}
    for t in tasks:
        if t["model"] and pick_model:
            try:
                t["model"] = await pick_model(t["model"])
            except Exception:  # noqa: BLE001 — nombró mal un modelo: trabaja con el suyo, no se frena el plan por eso
                t["model"] = ""
            url = provider_urls().get(t["model"].split("/")[0], "")
            if t["model"] == own.get(t["agent"]):                       # el que ya usa: no hay nada que cambiar
                t["model"] = ""
            elif t["model"] and (not url or nodes.outside(url)):
                bad.append(f"«{t['key']}» pide {t['model']}, que está en internet: sacale `modelo` y, si lo querés usar, asignala a un "
                           "agente que ya trabaje con él (mandar código afuera lo decide la persona)")
    extra = None if separate else close(tasks, team)
    if extra:
        tasks.append(extra)
    waves = order(tasks)
    bad = await asyncio.to_thread(check, project, tasks) + bad + shape(tasks, waves, shared, separate)
    if bad:
        return "El plan todavía no está listo. Corregí todo esto y volvé a llamar a plan_proponer:\n" + "\n".join(f"- {x}" for x in bad)
    from . import asked
    text = "\n".join([f"{t['title']} (lo hace {t['agent']}): {t['body']}" for t in tasks] + [shared])
    if user and project not in _reminded.get(user, ()):              # una sola vez por pedido: si insiste con el mismo plan, vale
        forgot = await asked.missing(user, text)
        if forgot:
            _reminded.setdefault(user, set()).add(project)
            return ("El plan todavía no está listo: la persona dijo esto y en los pedidos no figura:\n" + "\n".join(f"- {x}" for x in forgot)
                    + "\nSumalo, con sus palabras, al `pedido` de la tarea que corresponda y volvé a llamar a plan_proponer. Si algo no va, dejalo afuera y contáselo a la persona.")
    fix, tell = await asyncio.to_thread(notes, tasks, waves)
    new = await asyncio.to_thread(joining, project, tasks)
    if new:
        tell.insert(0, f"{', '.join(new)} todavía no {'trabaja' if len(new) == 1 else 'trabajan'} en este proyecto: al arrancar se {'suma' if len(new) == 1 else 'suman'} a su equipo.")
    pid = "p_" + secrets.token_hex(3)
    _save({**_drafts(), pid: {"at": time.time(), "project": project, "tasks": tasks, "shared": shared, "join": new,
                             "away": sorted({t["agent"] for t in tasks if any(a["name"] == t["agent"] and a["outside"] for a in team)})}})
    by = {t["key"]: t for t in tasks}
    out = [f"Plan {pid} revisado. TODAVÍA NO arrancó nada.", "", "Mostrale esto a la persona, corto y con tus palabras:"]
    for i, w in enumerate(waves, 1):
        out.append(f"{i}. " + ("A la vez: " if len({by[k]['agent'] for k in w}) > 1 else "")
                   + "; ".join(f"{by[k]['title']} ({by[k]['agent']})" for k in w))
    out += [f"Contale también: {x}" for x in tell]
    if extra:
        out.append(f"(La última la agregó la HMI: junta las partes y prueba todo. Si preferís a otro que {extra['agent']}, volvé a proponerlo con esa tarea.)")
    if fix:
        out += ["", "Se puede aprovechar mejor lo que hay:"] + [f"- {x}." for x in fix] \
            + ["Si tiene arreglo, cambiá el reparto y volvé a proponerlo antes de mostrarlo. Si no, decilo."]
    out += ["", f"Terminá preguntando si arranca. Con el visto bueno: plan_arrancar con id {pid}. Si pide cambios: plan_proponer de nuevo. "
            "Si ya le mostraste este mismo plan y te dijo que sí, no vuelvas a preguntar: arrancalo ahora."]
    return "\n".join(out)


_starting: set[str] = set()
_reminded: dict[str, set[str]] = {}         # persona → proyectos cuyo plan ya se comparó con lo que dijo


def unseen(pid: str, drafts: dict[str, dict], turn: float) -> bool:
    """¿La persona todavía no pudo ver ese plan? Se propuso en este mismo turno (`turn`: cuándo empezó) y no es el
    arreglo de uno que ya había visto, con la misma gente en internet."""
    plan = drafts[pid]
    if not turn or plan["at"] < turn or plan.get("ids"):
        return False
    return not any(d["project"] == plan["project"] and d["at"] < turn and set(plan.get("away") or []) <= set(d.get("away") or [])
                   and set(plan.get("join") or []) <= set(d.get("join") or []) for k, d in drafts.items() if k != pid)


_later: set = set()


async def _set_goal(project: str, user: str, role: str, plan: str) -> None:
    """Un proyecto que arranca sin objetivo escrito: queda lo que la persona contó y aprobó, así lo leen todos los agentes."""
    import asyncio
    from . import asked, rumbo
    from .users import allowed
    try:
        now = await asyncio.to_thread(rumbo.read, project)
        if allowed(role, "project_rumbo_set") and now["objetivo"] in ("", rumbo.EMPTY):
            text = await asked.goal(user, plan)
            again = await asyncio.to_thread(rumbo.read, project)
            if len(text) > 20 and again["objetivo"] in ("", rumbo.EMPTY):
                await asyncio.to_thread(rumbo.write, project, {**again, "objetivo": text}, "lo que se charló antes de arrancar el plan")
    except (rumbo.RumboError, OSError) as e:
        log.warning("no pude guardar el objetivo de %s: %s", project, e)
    finally:
        asked.settled(user)
        _reminded.pop(user, None)


async def start(pid: str, turn: float = 0.0, user: str = "", role: str = "") -> str:
    """Crea las tareas de un plan propuesto, tal como se mostró. Una sola vez, y nunca antes de que la persona lo vea."""
    import asyncio
    from . import members, team_actions
    drafts = _drafts()
    plan = drafts.get(pid)
    if not plan or pid in _starting:
        last = max(drafts, key=lambda k: drafts[k]["at"], default="")
        raise TeamError(f"no hay un plan {pid or '(sin id)'} esperando" + (f"; el último propuesto es {last}" if last and last != pid else "")
                        + ". Si ya arrancó, mirá cómo va con equipo_estado; si no, proponelo con plan_proponer")
    if unseen(pid, drafts, turn):
        return ("Todavía NO arrancó: la persona no vio este plan. Mostráselo ahora (qué va primero, qué va a la vez, quién hace cada parte y "
                f"qué sale a internet), preguntá si arranca y terminá tu respuesta. Cuando diga que sí, plan_arrancar con id {pid}.")
    _starting.add(pid)
    try:
        project, tasks, shared = plan["project"], plan["tasks"], plan["shared"]
        waves, by = order(tasks), {t["key"]: t for t in tasks}
        bad = await asyncio.to_thread(check, project, tasks)
        if bad:
            raise TeamError(f"cambió algo desde que se propuso: {'; '.join(bad)}. Armalo de nuevo con plan_proponer")
        new = [a for a in plan.get("join") or [] if a in await asyncio.to_thread(joining, project, tasks)]
        if new:
            await asyncio.to_thread(members.change, project, new)
        ids: dict[str, str] = plan.setdefault("ids", {})             # si se cortó a la mitad, sigue desde ahí
        for key in [k for w in waves for k in w]:
            if key in ids:
                continue
            t = by[key]
            try:
                r = await team_actions.assign_task(t["agent"], t["title"], body_of(t, by, shared), t["model"],
                                                   [ids.get(d, d) for d in t["after"]], created_by="principal", project=project)
                if not r.get("id"):
                    raise TeamError("el tablero no devolvió la tarea")
            except TeamError as e:
                raise TeamError(f"se cortó en «{by[key]['title']}»: {e}. Quedaron creadas {len(ids)} de {len(tasks)}. Llamá de nuevo a "
                                f"plan_arrancar con {pid}: sigue desde ahí, sin repetir") from None
            ids[key] = r["id"]
            _save({**_drafts(), pid: plan})
        _save({k: v for k, v in _drafts().items() if v["project"] != project})      # y los intentos anteriores
    finally:
        _starting.discard(pid)
    if role:
        _later.add(t := asyncio.create_task(_set_goal(project, user, role, "\n".join([f"{x['title']}: {x['body']}" for x in tasks] + [shared]))))
        t.add_done_callback(_later.discard)
    log.info("plan %s en %s: %d tareas en %d tandas", pid, project, len(tasks), len(waves))
    return "\n".join([f"Arrancó el plan en {project}: {len(tasks)} tareas, cada una empieza cuando termina lo que espera."]
                     + [f"{i}. " + "; ".join(f"{ids[k]} «{by[k]['title']}» ({by[k]['agent']})" for k in w) for i, w in enumerate(waves, 1)]
                     + ["Te llega una novedad cuando termina o se traba cada una."])
