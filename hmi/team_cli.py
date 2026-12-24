"""`scripts/equipo`: el equipo desde la terminal (la usa el agente principal con la skill "equipo").

    equipo                    quiénes son y qué hace cada uno
    equipo parte [--horas N]  en qué anda cada uno: trabajando, terminado, trabado, a revisar
    equipo roles              roles disponibles para un alta
    equipo tarea-ver ID       todo sobre una tarea: pedido, resultado, comentarios y archivos que cambió
    equipo proyectos          los proyectos (carpeta con git compartida por sus tareas)
    equipo proyecto SLUG      notas (AGENTS.md) e historial de un proyecto
    equipo proyecto-nuevo NOMBRE --descripcion D --equipo a,b [--tipo static|django|flask|fastapi]
    equipo proyecto-equipo SLUG [--sumar a,b] [--quitar c]
                              quiénes trabajan en el proyecto (solo ellos reciben sus tareas y van a sus reuniones)
    equipo memoria [--subagentes 64K] [--opencode 64K] [--modelo M]
                              memoria de trabajo (contexto) y cómo anduvieron las tareas con cada valor
    equipo nodos [--declarar URL --contexto 64K --sesiones 2] [--asignar AGENTE --servidor URL [--modelo M]]
                              servidores de modelos: si responden, contexto por sesión, sesiones y quién trabaja dónde
    equipo poderes AGENTE [--prender a,b] [--apagar c]
                              skills y herramientas de un subagente
    equipo programar "INSTRUCCIONES" [--tarea ID] [--nueva]
                              (para los subagentes) programa con OpenCode en la tarea actual, verifica y dice el siguiente paso
    equipo revisar "QUÉ REVISAR" [--tarea ID] [--nueva]
                              (para los subagentes) revisión/auditoría con OpenCode de solo lectura: devuelve un informe
    equipo base-de-datos      (para los subagentes) PostgreSQL propio para el proyecto de la tarea (DATABASE_URL en .env)
    equipo detener ID [--motivo M]  frenar a un agente: bloquea la tarea y termina su proceso
    equipo flujo SLUG [--revisor AGENTE] [--corregir] [--reintentar] [--vueltas N] [--apagar]
                              flujo automático del proyecto (sin opciones: muestra el actual)
    equipo persona USUARIO [--anotar "…" | --olvidar N]
                              (agente principal) lo que sabés de una persona; anotar o borrar una nota
    equipo tarea AGENTE --titulo T --pedido P [--proyecto SLUG] [--modelo proveedor/modelo] [--origen t_…]
    equipo alta NOMBRE --rol ROL [--descripcion D] [--tarea-titulo T --tarea P]   (pide aprobación)
    equipo baja NOMBRE [--con-carpeta]                                           (pide aprobación)
    equipo solicitudes        estado de las altas y bajas pedidas

Asignar tareas no pide permiso; dar de alta y de baja sí: queda una solicitud que el usuario aprueba
en el HMI, y recién entonces se ejecuta (ver team_requests).
"""

from __future__ import annotations

import argparse
import os
import asyncio
import re
import sys
import time
from pathlib import Path

from . import identity, projects, team, team_requests
from .team_actions import ROLES, TeamError, assign_task


def _ago(ts) -> str:
    if not ts:
        return "?"
    s = max(0, int(time.time() - float(ts)))
    if s < 90:
        return f"hace {s} s"
    if s < 5400:
        return f"hace {s // 60} min"
    if s < 172800:
        return f"hace {s // 3600} h"
    return f"hace {s // 86400} días"


def _dur(s) -> str:
    if s is None:
        return ""
    s = int(s)
    return f"{s} s" if s < 90 else f"{s // 60} min"


STATUS = {"running": "trabajando", "claimed": "arrancando", "ready": "en cola", "todo": "en cola",
          "triage": "sin clasificar", "review": "esperando revisión", "blocked": "bloqueada",
          "scheduled": "programada", "done": "hecha", "archived": "archivada"}


def _one(text, n: int = 200) -> str:
    text = re.sub(r"\s+", " ", re.sub(r"[*_`#]+", "", str(text or ""))).strip()
    return text if len(text) <= n else text[: n - 1] + "…"


def _proj(t) -> str:
    return f", proyecto {t['project']}" if t.get("project") else ""


def cmd_lista(_a) -> str:
    data = team.team()
    lines = ["Equipo:"]
    for p in data["profiles"]:
        if p["main"]:
            lines.append(f"- {identity.main_label()} (vos): coordinás al equipo.")
            continue
        state = (f"trabajando en «{p['current']['title']}» ({p['current']['id']})" if p.get("current")
                 else "libre")
        last = f"; última tarea: «{p['last']['title']}» {_ago(p['last']['at'])}" if p.get("last") else ""
        lines.append(f"- {p['id']}: {p['description'] or '(sin descripción)'} Estado: {state}{last}. "
                     f"Modelo: {p['model']}.")
    if len(data["profiles"]) == 1:
        lines.append("(No hay subagentes todavía.)")
    return "\n".join(lines)


def cmd_parte(a) -> str:
    data = team.team()
    since = time.time() - a.horas * 3600
    out = [f"Parte del equipo (últimas {a.horas} h):"]
    for p in data["profiles"]:
        if p["main"]:
            continue
        mine = [t for t in data["tasks"] if t["assignee"] == p["id"]]
        rows = []
        for t in mine:
            st = t["status"]
            if st in ("running", "claimed"):
                rows.append(f"  · TRABAJANDO en «{t['title']}» ({t['id']}{_proj(t)}) desde {_ago(t['started'])}")
            elif st in ("blocked", "review", "ready", "todo", "triage", "scheduled"):
                why = f" — {_one(t['error'] or t['summary'])}" if st == "blocked" and (t["error"] or t["summary"]) else ""
                label = "pausada (no se ejecuta hasta reanudarla)" if t.get("paused") else STATUS[st]
                rows.append(f"  · {label.upper()}: «{t['title']}» ({t['id']}{_proj(t)}){why}")
            elif st == "done" and (t["completed"] or 0) >= since:
                took = f" en {_dur(t['took'])}" if t.get("took") else ""
                rows.append(f"  · HECHA {_ago(t['completed'])}{took}: «{t['title']}» ({t['id']}{_proj(t)})"
                            + (f" — {_one(t['summary'])}" if t["summary"] else ""))
        out.append(f"- {p['id']}:" + ("" if rows else " libre, sin novedades"))
        out.extend(rows)
    reqs = team_requests.pending()
    if reqs:
        out.append("Solicitudes esperando aprobación del usuario:")
        out += [f"  · {team_requests.describe(r)} ({r['id']}, {_ago(r['ts'])})" for r in reqs]
    return "\n".join(out)


def cmd_roles(_a) -> str:
    return "Roles para un alta:\n" + "\n".join(
        f"- {k}: {v['label']}. {v['description'] or '(describilo con --descripcion)'}" for k, v in ROLES.items())


def cmd_tarea(a) -> str:
    r = asyncio.run(assign_task(a.nombre, a.titulo, a.pedido, a.modelo or "", a.origen or "", created_by="principal",
                                project=a.proyecto or ""))
    where = f" en el proyecto {r['project']}" if r.get("project") else " (tarea suelta, en una carpeta propia)"
    start = ("Como es de análisis, primero OpenCode revisa el código (unos minutos, cuando nadie esté trabajando) y le "
             "deja el informe; después arranca" if r.get("prereview") else "El despachador la arranca en menos de un minuto")
    return (f"Tarea {r['id']} asignada a {r['agent']}{where}: «{r['title']}». {start}; cuando termine te llega como "
            "novedad del equipo (o consultá `equipo parte`).")


def cmd_tarea_ver(a) -> str:
    t = team.task_detail(a.id)
    if not t:
        raise TeamError(f"no existe la tarea {a.id}")
    out = [f"Tarea {t['id']}: «{t['title']}»",
           f"Estado: {STATUS.get(t['status'], t['status'])} · agente: {t['assignee']}"
           + (f" · proyecto: {t['project']}" if t.get("project") else "")
           + (f" · tardó {_dur(t['completed'] - t['started'])}" if t.get("completed") and t.get("started") else ""),
           f"\nPedido:\n{t['body'][:1500]}"]
    if t.get("summary"):
        out.append(f"\nResultado:\n{t['summary'][:3000]}")
    if t.get("error"):
        out.append(f"\nProblema:\n{t['error'][:800]}")
    if t.get("comments"):
        out.append("\nComentarios:\n" + "\n".join(f"- {c['author']} ({_ago(c['at'])}): {_one(c['body'], 300)}" for c in t["comments"][-10:]))
    proj = t.get("project") or next((p["slug"] for p in projects.listing()
                                     if any(c.get("task") == t["id"] for c in projects.history(p["slug"], 60))), None)
    if proj:
        out[1] += "" if t.get("project") else f" · proyecto: {proj}"
        try:
            hashes = [c["hash"] for c in projects.history(proj, 60) if c.get("task") == t["id"]]
            for h in hashes[:3]:
                d = projects.diff(proj, h)
                files = ", ".join(f"{f['path']} (+{f['add']} −{f['del']})" if f["add"] is not None else f["path"] for f in d["files"])
                out.append(f"\nCambios (commit {d['hash']}): {files or 'ninguno'}")
        except projects.ProjectError:
            pass
    elif t.get("workspace"):
        out.append(f"\nCarpeta: {t['workspace']}")
    return "\n".join(out)


def cmd_proyectos(_a) -> str:
    items = projects.listing()
    if not items:
        return "No hay proyectos. Creá uno con `equipo proyecto-nuevo NOMBRE --descripcion \"…\"`."
    return "Proyectos:\n" + "\n".join(
        f"- {p['slug']}: {p['name']}. {_one(p['description'], 160)} ({p['commits']} cambios, último {_ago(p['updated'])}; "
        f"equipo: {', '.join(p.get('members') or []) or 'nadie'})"
        for p in items)


def cmd_proyecto(a) -> str:
    if not projects.exists(a.slug):
        raise TeamError(f"no existe el proyecto «{a.slug}»")
    path = projects.path_of(a.slug)
    notes = ""
    for name in projects.guide_names(path):
        try:
            notes += f"--- {name} ---\n" + (path / name).read_text(errors="replace").strip()[:3000] + "\n\n"
        except OSError:
            pass
    hist = "\n".join(f"  · {_ago(c['ts'])}: {c['subject']}" for c in projects.history(a.slug, 10))
    from . import members
    crew = ", ".join(members.of(a.slug)) or "nadie"
    return f"Carpeta: {path}\nEquipo (solo ellos reciben sus tareas y van a sus reuniones): {crew}\n\n{notes or '(sin notas)'}Historial:\n{hist}"


def _names(text: str | None) -> list[str]:
    return [x.strip().lower() for x in re.split(r"[,\s]+", text or "") if x.strip()]


def cmd_proyecto_equipo(a) -> str:
    from . import members
    if not projects.exists(a.slug):
        raise TeamError(f"no existe el proyecto «{a.slug}»")
    add, remove = _names(a.sumar), _names(a.quitar)
    if add or remove:
        _main_only("el equipo de un proyecto")
        try:
            members.change(a.slug, add, remove)
        except members.MembersError as e:
            raise TeamError(str(e)) from None
    crew = members.of(a.slug)
    others = sorted(set(_subagent_ids()) - set(crew))
    return (f"Equipo de {a.slug}: {', '.join(crew) or 'nadie'}."
            + (f" Fuera del proyecto: {', '.join(others)}." if others else ""))


def _k(n) -> str:
    return f"{round(n / 1024)}K" if n else "—"


def cmd_memoria(a) -> str:
    """Memoria de trabajo (contexto) de subagentes y OpenCode, y cómo anduvieron las tareas con cada valor."""
    from . import context_limits as C
    from . import context_stats
    changes = [("agents", a.subagentes), ("opencode", a.opencode)]
    msgs = []
    for kind, val in changes:
        if val is None:
            continue
        _main_only("la memoria de trabajo")
        v = None if str(val).lower() in ("modelo", "0", "") else int(float(str(val).lower().rstrip("k")) * 1024) \
            if str(val).lower().endswith("k") else int(val)
        rows = C.agent_models() if kind == "agents" else C.opencode_models()
        if not rows:
            raise TeamError("no hay modelos para ajustar")
        target = rows[0]["key"]
        if a.modelo:                       # por nombre de modelo o por nodo::modelo
            hit = next((r for r in rows if a.modelo in (r["key"], r["model"]) or a.modelo in r["key"]), None)
            if not hit:
                raise TeamError(f"no encontré «{a.modelo}» entre: " + ", ".join(r["key"] for r in rows))
            target = hit["key"]
        try:
            msgs.append(C.set_limit(kind, target, v))
        except C.ContextError as e:
            raise TeamError(str(e)) from None
    if getattr(a, "servidor", None):
        _main_only("las notas del servidor")
        C.mark_server(a.servidor)
        msgs.append(f"Anotado: «{a.servidor}». Las tareas que vengan forman un grupo nuevo en las estadísticas.")
    info = C.info()
    lines = msgs + ["Memoria de trabajo (cuánta charla aguanta antes de resumirla):"]
    for r in info["agents"]:
        lines.append(f"- Subagentes con {r['model']} ({', '.join(r['agents'])}): {_k(r['value'] or r['server'])}"
                     f"{'' if r['value'] else ' (la del servidor)'}, resumen a los ~{_k(r['compact_at'])}.")
    for r in info["opencode"]:
        lines.append(f"- OpenCode {r['model']}: {_k(r['value'] or r['original'])}"
                     f"{'' if r['value'] else ' (la del modelo)'}, resume a los ~{_k(r['compact_at'])}.")
    stats = context_stats.summary()
    if stats:
        lines.append("Cómo anduvieron las tareas (últimos 30 días), del período actual para atrás:")
        for g in stats[:4]:
            lb = g["label"]
            pct = f"{round(100 * g['ok'] / g['runs'])} %" if g["runs"] else "–"
            lines.append(f"- {'AHORA: ' if g['current'] else ''}subagentes {lb['agents']}, OpenCode {lb['opencode']}, servidor "
                         f"{lb['server']}: {g['runs']} ejecuciones, {pct} bien, {g['loops']} en bucle, "
                         f"{g['minutes'] if g['minutes'] is not None else '–'} min de promedio.")
    return "\n".join(lines)


def _tok(n: int) -> str:
    return f"{n / 1e6:.1f} M".replace(".", ",") if n >= 1e6 else f"{round(n / 1000)} mil" if n >= 1000 else str(n)


def cmd_consumo(a) -> str:
    """Tokens que gastó el equipo, un proyecto o un agente, y cómo le fue a cada modelo."""
    from . import usage
    if a.proyecto and not projects.exists(a.proyecto):
        raise TeamError(f"no existe el proyecto «{a.proyecto}»")
    days = max(0, int(a.dias)) if a.dias is not None else (0 if a.proyecto else 30)
    r = usage.report(a.proyecto or "", (a.agente or "").lower(), days)
    t = r["total"]
    if not t["calls"]:
        return "Sin consumo registrado" + (f" en los últimos {days} días." if days else ".")
    lines = [f"Consumo {'de los últimos ' + str(days) + ' días' if days else 'desde el principio'}: leyó {_tok(t['input'])} tokens nuevos, "
             f"escribió {_tok(t['output'])} y releyó {_tok(t['cached'])} (lo releído cuesta mucho menos)"
             + (f"; costo US$ {t['cost']:.2f}." if t["cost"] else "."),
             f"Tareas: {r['tasks']['done']} terminadas de {r['tasks']['tried']}."]
    for title, rows, name in (("Por agente", r["agents"], lambda g: g["key"]), ("Por proyecto", [] if a.proyecto else r["projects"], lambda g: g["name"])):
        if rows:
            lines.append(f"{title} (leído nuevo + escrito): " + ", ".join(f"{name(g)} {_tok(g['input'] + g['output'])}" for g in rows[:8]) + ".")
    for m in [m for m in r["models"] if m["tasks"]]:
        lines.append(f"- Modelo {m['model']}{' (piensa ' + m['effort'] + ')' if m['effort'] else ''}: {m['tasks']} tareas, "
                     f"{round(100 * m['first'] / m['tried']) if m['tried'] else 0} % bien a la primera, {m['minutes']} min y "
                     f"{_tok(m['per_task'] or 0)} tokens por tarea, {m['loops']} bucles, {m['blocked']} bloqueos."
                     + (" Son pocas tareas: no alcanza para sacar conclusiones." if m["few"] else ""))
    return "\n".join(lines)


def cmd_esfuerzo(a) -> str:
    """Cuánto piensa un agente: ver los niveles que acepta su modelo o elegir uno."""
    from . import effort
    from .worker import model_for
    name = a.agente.lower()
    if name not in _subagent_ids():
        raise TeamError(f"«{a.agente}» no es un agente del equipo")
    names = {o["label"].lower(): o["id"] for o in effort.options(model_for(name))}
    if a.nivel:
        _main_only("cuánto piensa un agente")
        want = " ".join(a.nivel).strip().lower()
        if want not in names:
            raise TeamError(f"el modelo de {name} acepta: " + ", ".join(names))
        try:
            effort.choose(name, names[want])
        except effort.EffortError as e:
            raise TeamError(str(e)) from None
    now = effort.LABELS.get(effort.chosen(name), "Normal")
    return f"{name} piensa: {now.lower()}. Su modelo acepta: {', '.join(names)}. Los cambios valen desde su próxima tarea."


def cmd_nodos(a) -> str:
    """Servidores de modelos: cuáles hay, si responden, contexto y sesiones; declarar lo que no informan."""
    from . import nodes as N
    try:
        if a.asignar:
            _main_only("los servidores de modelos")
            if not a.servidor:
                raise TeamError("falta --servidor URL")
            msg = N.assign(a.asignar, a.servidor, a.modelo or "")
            value, changed = N.apply_capacity()
            return msg + (f" Ahora trabajan {value} a la vez: se aplica cuando el usuario reinicie Hermes desde la app."
                          if changed else "")
        if a.ojos:
            _main_only("los servidores de modelos")
            return N.assign_eyes(a.ojos, "" if (a.servidor or "") in ("", "ninguno") else a.servidor, a.modelo or "")
        if a.declarar:
            _main_only("los servidores de modelos")
            ctx = int(float(a.contexto.lower().rstrip("k")) * 1024) if a.contexto and a.contexto.lower().endswith("k") \
                else (int(a.contexto) if a.contexto else None)
            N.declare(a.declarar, ctx, int(a.sesiones) if a.sesiones else None)
        items = N.listing(refresh=bool(a.declarar))
    except (N.NodeError, ValueError) as e:
        raise TeamError(str(e)) from None
    if not items:
        return "No hay servidores de modelos configurados."
    lines = ["Servidores de modelos:"]
    for n in items:
        if not n.ok:
            lines.append(f"- {n.name} ({n.url}): NO RESPONDE — {n.error}")
            continue
        ctx = f"{round(n.context / 1024)}K por sesión" if n.context else "contexto sin informar (declaralo)"
        ses = f"{n.sessions} sesiones" + (f", {n.busy} ocupadas" if n.busy is not None else "") if n.sessions \
            else "sesiones sin informar"
        models = ", ".join(N.short_model(m) + (" (ve imágenes)" if m in n.vision else "") for m in n.models[:4])
        lines.append(f"- {n.name} · {N.KINDS.get(n.kind, n.kind)} ({n.url}): {ctx}; {ses}; modelos: {models}.")
    cap = N.capacity()
    for g in cap["by_node"]:
        lines.append(f"  En {g['name']} trabajan: {', '.join(g['agents'])}.")
    if cap["by_node"]:
        lines.append(f"Subagentes trabajando a la vez: {cap['total']}.")
    lines += [f"Aviso: {t}" for t in cap["notes"]]
    return "\n".join(lines)


def cmd_poderes(a) -> str:
    """Skills y herramientas de un subagente: listar, prender o apagar."""
    from . import powers as P
    try:
        for item, on in [(x, True) for x in _names(a.prender)] + [(x, False) for x in _names(a.apagar)]:
            _main_only("los poderes de un agente")
            kind = "tool" if item in P.TOOLSETS else "skill"
            print(P.set_power(a.agente, kind, item, on))
        v = P.view(a.agente, measure=False)
    except P.PowersError as e:
        raise TeamError(str(e)) from None
    on_t = [t["id"] for t in v["tools"] if t["on"]]
    off_t = [t["id"] for t in v["tools"] if not t["on"]]
    on_s = [s["name"] for s in v["skills"] if s["on"]]
    off_s = [s["name"] for s in v["skills"] if not s["on"]]
    return (f"Poderes de {v['agent']} ({v['role']}):\n- Herramientas prendidas: {', '.join(on_t) or 'ninguna'}"
            + (f"\n- Herramientas apagadas: {', '.join(off_t)}" if off_t else "")
            + f"\n- Skills prendidas ({len(on_s)}): {', '.join(on_s) or 'ninguna'}"
            + (f"\n- Skills apagadas ({len(off_s)}): {', '.join(off_s)}" if off_s else "")
            + "\nLas privadas (cuentas, proyectos propios, la red de la casa) se prenden solo si el usuario lo pide.")


def _subagent_ids() -> set[str]:
    from .team_actions import existing_profiles
    return existing_profiles()


def cmd_proyecto_nuevo(a) -> str:
    from . import members
    subs = sorted(_subagent_ids())
    asked = getattr(a, "equipo", None)
    crew = _names(asked) if asked else (subs if len(subs) <= 1 else None)     # con uno solo (o ninguno), no hay que elegir
    if crew is None:
        raise TeamError("decí quiénes trabajan en el proyecto con --equipo (" + ", ".join(subs) + "): preguntáselo al "
                        "usuario, contándole qué hace cada uno; no los sumes a todos por las dudas")
    bad = [x for x in crew if x not in subs]
    if bad:
        raise TeamError(f"no existe el subagente «{bad[0]}» (están: {', '.join(subs)})")
    try:
        r = projects.create(a.nombre, a.descripcion or "", a.tipo or "static")
    except projects.ProjectError as e:
        raise TeamError(str(e)) from None
    extra = {k: getattr(a, k) or "" for k in ("prioridades", "fuera", "terminado")}
    if any(extra.values()):          # el rumbo que se charló al crearlo
        from . import rumbo
        rumbo.write(r["slug"], {"objetivo": a.descripcion or "", **extra}, "rumbo inicial, charlado al crear el proyecto")
    members.set_members(r["slug"], crew)
    from . import project_memory
    project_memory.project_created(r["name"], r["slug"], a.descripcion or "")   # que el agente principal lo recuerde
    return (f"Proyecto «{r['name']}» creado: slug {r['slug']}, carpeta {r['path']} (git, AGENTS.md y NOTAS.md). "
            f"Equipo: {', '.join(crew) or 'nadie'}. Asignale tareas con --proyecto {r['slug']}.")


def _gateway_task(asked: str | None) -> str | None:
    """Pedido desde un contenedor (servicio del equipo): solo la tarea que ese agente tiene corriendo."""
    if not os.environ.get("EQUIPO_CALLER"):
        return asked
    mine = os.environ.get("HERMES_KANBAN_TASK") or ""
    if asked and asked != mine:
        raise TeamError(f"solo podés trabajar en tu tarea actual ({mine or 'ninguna'}), no en {asked}")
    return mine


def cmd_programar(a) -> str:
    from .opencode_bridge import BridgeError, program
    a.tarea = _gateway_task(a.tarea)
    try:
        return program(" ".join(a.instrucciones), task_id=a.tarea, new=a.nueva)
    except BridgeError as e:
        raise TeamError(str(e)) from None


def cmd_revisar(a) -> str:
    from .opencode_bridge import BridgeError, review
    a.tarea = _gateway_task(a.tarea)
    try:
        return review(" ".join(a.pedido), task_id=a.tarea, new=a.nueva)
    except BridgeError as e:
        raise TeamError(str(e)) from None


def cmd_base_de_datos(a) -> str:
    """Postgres para el proyecto de la tarea actual: base y usuario propios; DATABASE_URL queda en su .env."""
    from . import sandbox
    from .opencode_bridge import BridgeError, resolve_task
    try:
        task = resolve_task(_gateway_task(a.tarea), os.environ.get("EQUIPO_CWD") or os.getcwd())
    except BridgeError as e:
        raise TeamError(str(e)) from None
    work = Path(task["workspace"])
    if work.parent != projects.root():
        raise TeamError("la base de datos es por proyecto: esta tarea no trabaja en la carpeta de un proyecto")
    try:
        url = sandbox.ensure_database(work.name)
    except sandbox.SandboxError as e:
        raise TeamError(str(e)) from None
    sandbox.write_env_var(work, "DATABASE_URL", url)
    return ("Listo: el proyecto tiene su base PostgreSQL propia (nadie más puede entrar).\n"
            "- La dirección está en .env como DATABASE_URL (el .env no va a git). Leela de la variable de entorno "
            "DATABASE_URL, con un valor por defecto para SQLite si no está.\n"
            "- El servidor se llama «postgres» (puerto 5432) y solo existe dentro del entorno del equipo: la vista "
            "previa también la recibe.\n"
            "- Para Django: dj-database-url; para SQLAlchemy: la URL tal cual (cambiá postgres:// por postgresql+psycopg://).")


def cmd_captura(a) -> str:
    """Capturas de la app del proyecto de la tarea actual (teléfono y escritorio), para mirarlas con vision_analyze."""
    from . import capture
    from .opencode_bridge import BridgeError, resolve_task
    try:
        task = resolve_task(_gateway_task(a.tarea), os.environ.get("EQUIPO_CWD") or os.getcwd())
        paths = capture.capture(Path(task["workspace"]), a.ruta or "/", full=a.completa)
    except (BridgeError, capture.CaptureError) as e:
        raise TeamError(str(e)) from None
    return capture.report(paths, a.ruta or "/")


def cmd_detener(a) -> str:
    from .team_actions import stop_task
    return asyncio.run(stop_task(a.id, a.motivo or "Detenida por el agente principal a pedido del usuario."))


def cmd_desbloquear(a) -> str:
    _main_only("desbloquear tareas")
    from .team_actions import task_action
    return asyncio.run(task_action(a.id, "unblock", " ".join(a.nota or [])))


def cmd_reasignar(a) -> str:
    _main_only("reasignar tareas")
    from .team_actions import reassign_task
    return asyncio.run(reassign_task(a.id, a.agente, " ".join(a.nota or [])))


def cmd_flujo(a) -> str:
    from . import flows
    try:
        if a.apagar:
            f = flows.set_flow(a.slug, "", False, False, 2)
        elif a.revisor is not None or a.corregir or a.reintentar or a.vueltas:
            cur = flows.get_flow(a.slug)
            f = flows.set_flow(a.slug, a.revisor if a.revisor is not None else cur["review"],
                               a.corregir or cur["fix"], a.reintentar or cur["retry"], a.vueltas or cur["rounds"])
        else:
            f = flows.get_flow(a.slug)
    except projects.ProjectError as e:
        raise TeamError(str(e)) from None
    if not flows.active(f):
        return f"El proyecto {a.slug} no tiene flujo automático."
    parts = [f"revisa {f['review']} cada tarea terminada" if f["review"] else "sin revisión",
             "corrige solo lo que pida la revisión" if f["fix"] else None,
             "reintenta las tareas trabadas" if f["retry"] else None, f"hasta {f['rounds']} vueltas"]
    return f"Flujo de {a.slug}: " + ", ".join(x for x in parts if x) + "."


def cmd_alta(a) -> str:
    r = team_requests.submit("alta", a.nombre, role=a.rol, description=a.descripcion or "",
                             task_title=a.tarea_titulo or "", task_body=a.tarea or "")
    return (f"Solicitud {r['id']} enviada: {team_requests.describe(r)}. NO está hecha todavía: el usuario tiene "
            "que aprobarla en el HMI (le aparece una tarjeta). Decíselo; cuando la apruebe o rechace te llega "
            "como novedad del equipo, o consultá `equipo solicitudes`.")


def cmd_baja(a) -> str:
    r = team_requests.submit("baja", a.nombre, remove_workspace=bool(a.con_carpeta))
    return (f"Solicitud {r['id']} enviada: {team_requests.describe(r)}. NO está hecha todavía: el usuario tiene "
            "que aprobarla en el HMI. Antes de borrar se guarda una copia 30 días en la papelera del equipo.")


def cmd_pausar(a) -> str:
    if not a.ids and not a.todas:
        raise TeamError("decí qué tareas (ids) o --todas")
    from .team_actions import pause_tasks
    return asyncio.run(pause_tasks(None if a.todas else a.ids))


def cmd_reanudar(a) -> str:
    if not a.ids and not a.todas:
        raise TeamError("decí qué tareas (ids) o --todas")
    from .team_actions import resume_tasks
    return asyncio.run(resume_tasks(None if a.todas else a.ids))


def cmd_nombre(a) -> str:
    if os.environ.get("HERMES_KANBAN_TASK"):
        raise TeamError("el nombre lo cambia solo el agente principal, no un subagente con una tarea")
    if not a.nombre:
        return f"Tu nombre en la HMI: {identity.main_name() or '(todavía no tenés)'}."
    try:
        name = identity.set_main_name(" ".join(a.nombre))
    except ValueError as e:
        raise TeamError(str(e)) from None
    return f"Listo: en la HMI ahora te llamás {name}."


def cmd_persona(a) -> str:
    """Notas del agente principal sobre cada persona (people.py)."""
    from . import people
    _main_only("lo que sabés de las personas")
    try:
        if a.anotar:
            r = people.add(a.usuario, a.anotar)
            return f"Anotado sobre {a.usuario} ({r['n']} notas)."
        if a.olvidar:
            return f"Borrada la nota de {a.usuario}: «{people.forget(a.usuario, a.olvidar)}»."
        items = people.notes(a.usuario)
    except people.PeopleError as e:
        raise TeamError(str(e)) from None
    if not items:
        return f"De {a.usuario} no hay notas todavía."
    return f"Lo que sabés de {a.usuario}:\n" + "\n".join(f"{i}. {n['text']}" for i, n in enumerate(items, 1))


def cmd_motor(a) -> str:
    """Con qué trabaja un subagente (o todos): OpenCode directo o Hermes + OpenCode."""
    from . import crew
    from .team_actions import existing_profiles, set_engine, set_engine_all
    engine = "opencode" if a.opencode else "hermes" if a.hermes else ""
    if not engine:
        names = sorted(existing_profiles())
        return "Motores:\n" + "\n".join(f"- {n}: {'OpenCode directo' if crew.is_crew(n) else 'Hermes + OpenCode'}" for n in names)
    _main_only("el motor de los agentes")
    if a.agente == "todos":
        return asyncio.run(set_engine_all(engine))
    return asyncio.run(set_engine(a.agente, engine))


def _main_only(what: str) -> None:
    """Lo que define el usuario (rumbo, reuniones) lo guarda solo el agente principal cuando se lo pide:
    un subagente trabajando en una tarea no puede cambiarlo (por ejemplo, aflojar los límites que lo frenan)."""
    if os.environ.get("HERMES_KANBAN_TASK"):
        raise TeamError(f"{what} lo cambia solo el agente principal, cuando el usuario se lo pide; no un subagente con una tarea")


def cmd_rumbo(a) -> str:
    from . import rumbo
    try:
        r = rumbo.read(a.slug)
    except rumbo.RumboError as e:
        raise TeamError(str(e)) from None
    out = [f"Rumbo de {a.slug} (lo define el usuario; está en su AGENTS.md):", f"Objetivo: {r.get('objetivo') or '(sin definir)'}"]
    for k, label in rumbo.PARTS:
        out.append(f"{label}: {r.get(k) or '(sin definir)'}")
    hist = rumbo.history(a.slug, 5)
    if hist:
        out.append("Últimos cambios: " + "; ".join(f"{_ago(h['ts'])}{' — ' + h['motivo'] if h['motivo'] else ''}" for h in hist))
    return "\n".join(out)


def cmd_rumbo_cambio(a) -> str:
    """Lo que el usuario pidió explícitamente: se aplica ya, queda en la historia y se puede deshacer."""
    from . import rumbo
    _main_only("el rumbo")
    if len((a.motivo or "").strip()) < 5:
        raise TeamError("falta el motivo (--motivo): qué pidió el usuario, en una frase")
    try:
        before = rumbo.read(a.slug)
        new = {**before, **{k: v for k, v in {"objetivo": a.objetivo, "prioridades": a.prioridades, "fuera": a.fuera,
                                              "terminado": a.terminado}.items() if v is not None}}
        if rumbo.clean(new) == rumbo.clean(before):
            return "Eso ya está así en el rumbo: no cambió nada."
        after = rumbo.write(a.slug, new, a.motivo)
    except rumbo.RumboError as e:
        raise TeamError(str(e)) from None
    labels = dict([("objetivo", "Objetivo"), *rumbo.PARTS])
    changes = [f"{labels[k]}: {after[k] or '(vacío)'}" for k in labels if after[k] != rumbo.clean(before)[k]]
    team_requests.add_news(f"Rumbo de {a.slug} actualizado a pedido del usuario ({a.motivo}).")
    return ("Rumbo actualizado (ya está aplicado y en la historia):\n" + "\n".join(changes)
            + "\nContale en una frase qué cambió; si no era eso, se deshace con `equipo rumbo-deshacer " + a.slug + "`.")


def cmd_rumbo_deshacer(a) -> str:
    from . import rumbo
    _main_only("el rumbo")
    try:
        r = rumbo.undo(a.slug)
    except rumbo.RumboError as e:
        raise TeamError(str(e)) from None
    return "Listo, el rumbo volvió a como estaba:\n" + rumbo.text_for_agents(r)


_DAYS = {"lun": 0, "mar": 1, "mie": 2, "jue": 3, "vie": 4, "sab": 5, "dom": 6}


def parse_days(text: str) -> list[int]:
    """'lun-vie', 'lun,mie,vie', 'todos', 'finde' → números de día (0 = lunes)."""
    import unicodedata
    t = unicodedata.normalize("NFKD", (text or "").lower()).encode("ascii", "ignore").decode().replace(" ", "")
    if t in ("todos", "todoslosdias", "diario"):
        return list(range(7))
    if t in ("finde", "findesemana"):
        return [5, 6]
    if t in ("habiles", "semana", "lun-vie"):
        return [0, 1, 2, 3, 4]
    out = set()
    for part in t.split(","):
        if "-" in part:
            a_, b_ = (p[:3] for p in part.split("-", 1))
            if a_ in _DAYS and b_ in _DAYS:
                i, j = _DAYS[a_], _DAYS[b_]
                out.update(range(i, j + 1) if i <= j else [*range(i, 7), *range(0, j + 1)])
                continue
        if part[:3] in _DAYS:
            out.add(_DAYS[part[:3]])
        elif part:
            raise TeamError(f"no entendí el día «{part}» (usá lun, mar, mie, jue, vie, sab, dom, rangos como lun-vie, o todos)")
    return sorted(out)


def cmd_reuniones(a) -> str:
    """Reuniones automáticas de un proyecto, ver o cambiar (lo que el usuario pidió)."""
    from datetime import datetime

    from . import meeting_schedule as sched, rumbo
    if not projects.exists(a.slug):
        raise TeamError(f"no existe el proyecto «{a.slug}»")
    cur = sched.get(a.slug)
    names = ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"]
    def show(c) -> str:
        if not c["enabled"]:
            return f"Reuniones automáticas de {a.slug}: apagadas."
        state = " (en reposo: se despierta sola cuando algo cambie)" if c.get("state") == "resting" else ""
        when = ("cada vez que el proyecto se queda sin trabajo, hasta terminarlo" if c["mode"] == "libre"
                else f"{', '.join(names[d] for d in c['days'])} a las {', '.join(c['times'])}")
        return (f"Reuniones automáticas de {a.slug}: {when}{state}. "
                f"Se aprueban solas las {c['top']} mejores con puntaje {c['min_score']:g} o más.")
    if not any([a.prender, a.apagar, a.horarios, a.dias, a.sin_trabajo, a.aprobar is not None, a.puntaje is not None]):
        return show(cur)
    _main_only("las reuniones automáticas")
    cfg = {k: cur[k] for k in ("enabled", "mode", "times", "days", "top", "min_score")}
    if a.horarios:
        cfg["times"] = [t.strip().zfill(5) for t in a.horarios.split(",") if t.strip()]
    if a.dias:
        cfg["days"] = parse_days(a.dias)
    if a.sin_trabajo:
        cfg["mode"] = "libre"
    elif a.horarios or a.dias:
        cfg["mode"] = "horario"
    for k, v in (("top", a.aprobar), ("min_score", a.puntaje)):
        if v is not None:
            cfg[k] = v
    if a.apagar:
        cfg["enabled"] = False
    elif a.prender or a.horarios or a.dias or a.sin_trabajo:
        cfg["enabled"] = True
    try:
        clean = sched.clean_config(cfg)
    except ValueError as e:
        raise TeamError(str(e)) from None
    extra = {}
    if clean["enabled"] and not cur["enabled"]:
        r = rumbo.read(a.slug)
        if not (r.get("fuera") or r.get("terminado")):
            raise TeamError("para prender las reuniones automáticas el rumbo necesita «fuera de alcance» o «terminado cuando». "
                            "Preguntale al usuario qué NO quiere que hagan o cuándo estaría listo, y guardalo con "
                            f"`equipo rumbo-cambio {a.slug} --fuera … --terminado … --motivo …`; después volvé a prenderlas.")
        extra = {"last_seen": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"), "state": "active", "empty": 0, "pending": None}
    if clean["enabled"] and clean["mode"] != cur["mode"]:
        extra = {"last_seen": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"), "state": "active", "empty": 0, "pending": None,
                 "idle_since": None, "waiting": None}
    if not clean["enabled"]:
        extra = {"pending": None, "waiting": None, "idle_since": None}
    new = sched.update(a.slug, **clean, **extra)
    if clean["enabled"] != cur["enabled"]:
        sched.note(a.slug, ("prendidas" if clean["enabled"] else "apagadas") + " desde la charla", "config")
    return "Listo. " + show(new)


def cmd_solicitudes(_a) -> str:
    items = team_requests.listing()
    if not items:
        return "No hay solicitudes."
    names = {"pending": "PENDIENTE", "done": "APROBADA", "rejected": "RECHAZADA", "failed": "FALLÓ",
             "expired": "VENCIDA"}
    return "Solicitudes:\n" + "\n".join(
        f"- {names.get(r['status'], r['status'])}: {team_requests.describe(r)} ({r['id']}, {_ago(r['ts'])})"
        + (f" — {r['message']}" if r.get("message") else "") for r in items[:20])


def run_text(argv: list[str]) -> tuple[bool, str]:
    """Un comando como texto, sin imprimir (lo usa el servidor MCP): (salió bien, respuesta)."""
    import contextlib
    import io
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err):
            a = parser().parse_args(argv)
    except SystemExit:
        return False, (err.getvalue().strip().splitlines() or ["argumentos inválidos"])[-1]
    try:
        return True, str(getattr(a, "fn", cmd_lista)(a))
    except TeamError as e:
        return False, f"No se pudo: {e}"


def main(argv: list[str] | None = None) -> int:
    a = parser().parse_args(argv)
    fn = getattr(a, "fn", cmd_lista)
    try:
        print(fn(a))
    except TeamError as e:
        print(f"No se pudo: {e}", file=sys.stderr)
        return 1
    return 0


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="equipo", description="El equipo del agente principal (subagentes de Hermes).")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("lista", help="quiénes son y qué hace cada uno").set_defaults(fn=cmd_lista)
    p = sub.add_parser("parte", help="en qué anda cada uno")
    p.add_argument("--horas", type=int, default=24)
    p.set_defaults(fn=cmd_parte)
    sub.add_parser("roles", help="roles para un alta").set_defaults(fn=cmd_roles)
    p = sub.add_parser("tarea", help="asignar una tarea a un agente")
    p.add_argument("nombre", metavar="AGENTE", help="a quién se la asignás (uno de `equipo lista`, ej. nova); no es el nombre de la tarea")
    p.add_argument("--titulo", required=True)
    p.add_argument("--pedido", required=True)
    p.add_argument("--proyecto", help="slug del proyecto (trabaja en su carpeta compartida)")
    p.add_argument("--modelo")
    p.add_argument("--origen", help="tarea anterior de la que sigue (t_…)")
    p.set_defaults(fn=cmd_tarea)
    p = sub.add_parser("tarea-ver", help="todo sobre una tarea (sin preguntarle al agente)")
    p.add_argument("id")
    p.set_defaults(fn=cmd_tarea_ver)
    sub.add_parser("proyectos", help="proyectos del equipo").set_defaults(fn=cmd_proyectos)
    p = sub.add_parser("proyecto", help="notas e historial de un proyecto")
    p.add_argument("slug")
    p.set_defaults(fn=cmd_proyecto)
    p = sub.add_parser("proyecto-nuevo", help="crear un proyecto (carpeta con git y AGENTS.md)")
    p.add_argument("nombre")
    p.add_argument("--descripcion")
    p.add_argument("--tipo", choices=["static", "django", "flask", "fastapi", "docs", "cad"],
                   help="static (web sin servidor), django, flask o fastapi (con servidor y base SQLite), docs (investigación e informes) o cad (piezas 3D y planos)")
    p.add_argument("--prioridades", help="rumbo: en qué conviene avanzar")
    p.add_argument("--fuera", help="rumbo: qué NO hacer")
    p.add_argument("--terminado", help="rumbo: cuándo está listo")
    p.add_argument("--equipo", help="subagentes que trabajan en él, separados por coma (los elige el usuario)")
    p.set_defaults(fn=cmd_proyecto_nuevo)
    p = sub.add_parser("proyecto-equipo", help="quiénes trabajan en un proyecto; --sumar/--quitar solo si el usuario lo pide")
    p.add_argument("slug")
    p.add_argument("--sumar", help="subagentes a sumar, separados por coma")
    p.add_argument("--quitar", help="subagentes a sacar, separados por coma (lo que tenían empezado lo terminan)")
    p.set_defaults(fn=cmd_proyecto_equipo)
    p = sub.add_parser("memoria", help="memoria de trabajo (contexto) de subagentes y OpenCode, con estadísticas")
    p.add_argument("--subagentes", help="nuevo valor para los subagentes (p. ej. 64K, o 'modelo' para volver al del servidor)")
    p.add_argument("--opencode", help="nuevo valor para OpenCode (p. ej. 64K, o 'modelo')")
    p.add_argument("--modelo", help="a qué modelo se aplica (si hay más de uno)")
    p.add_argument("--servidor", help="anotar un cambio en el servidor de modelos (las estadísticas empiezan un grupo nuevo)")
    p.set_defaults(fn=cmd_memoria)
    p = sub.add_parser("consumo", help="tokens gastados (del equipo, un proyecto o un agente) y cómo le fue a cada modelo")
    p.add_argument("--proyecto", help="slug del proyecto (entero, de principio a fin)")
    p.add_argument("--agente")
    p.add_argument("--dias", help="cuántos días para atrás (0: todo)")
    p.set_defaults(fn=cmd_consumo)
    p = sub.add_parser("esfuerzo", help="cuánto piensa un agente antes de contestar")
    p.add_argument("agente")
    p.add_argument("nivel", nargs="*", help="uno de los que acepta su modelo (solo si el usuario lo pide)")
    p.set_defaults(fn=cmd_esfuerzo)
    p = sub.add_parser("nodos", help="servidores de modelos: si responden, contexto y sesiones")
    p.add_argument("--declarar", help="dirección del servidor al que declararle datos que no informa (solo si el usuario lo pide)")
    p.add_argument("--contexto", help="contexto por sesión, p. ej. 64K")
    p.add_argument("--sesiones", help="cuántas sesiones atiende a la vez")
    p.add_argument("--asignar", help="subagente a pasar a otro servidor (solo si el usuario lo pide)")
    p.add_argument("--servidor", help="dirección del servidor para --asignar")
    p.add_argument("--modelo", help="modelo del servidor (si no, el primero que tenga)")
    p.add_argument("--ojos", help="subagente al que cambiarle el modelo con que mira imágenes (--servidor ninguno: los saca)")
    p.set_defaults(fn=cmd_nodos)
    p = sub.add_parser("poderes", help="skills y herramientas de un subagente; --prender/--apagar solo si el usuario lo pide")
    p.add_argument("agente")
    p.add_argument("--prender", help="skills o herramientas a prender, separadas por coma")
    p.add_argument("--apagar", help="skills o herramientas a apagar, separadas por coma")
    p.set_defaults(fn=cmd_poderes)
    p = sub.add_parser("programar", help="(subagentes) programar con OpenCode en la tarea actual y verificar")
    p.add_argument("instrucciones", nargs="+", help="qué tiene que hacer OpenCode: archivos, comportamiento, cómo se prueba")
    p.add_argument("--tarea", help="id de la tarea (si no, la del trabajador actual)")
    p.add_argument("--nueva", action="store_true", help="empezar una sesión nueva de OpenCode (sin el contexto anterior)")
    p.set_defaults(fn=cmd_programar)
    p = sub.add_parser("revisar", help="(subagentes) revisar o auditar código con OpenCode, sin cambiar nada")
    p.add_argument("pedido", nargs="+", help="qué revisar (archivos o partes) y qué buscar")
    p.add_argument("--tarea", help="id de la tarea (si no, la del trabajador actual)")
    p.add_argument("--nueva", action="store_true", help="empezar una revisión nueva (sin el contexto anterior)")
    p.set_defaults(fn=cmd_revisar)
    p = sub.add_parser("base-de-datos", help="(subagentes) base PostgreSQL propia para el proyecto de la tarea actual")
    p.add_argument("--tarea", help="id de la tarea (si no, la del trabajador actual)")
    p.set_defaults(fn=cmd_base_de_datos)
    p = sub.add_parser("captura", help="(subagentes) capturas de la app del proyecto en teléfono y escritorio, para mirarlas")
    p.add_argument("--ruta", help="página a capturar (por defecto /)")
    p.add_argument("--completa", action="store_true", help="en teléfono, la página larga y no solo lo que entra en pantalla")
    p.add_argument("--tarea", help="id de la tarea (si no, la del trabajador actual)")
    p.set_defaults(fn=cmd_captura)
    p = sub.add_parser("persona", help="(agente principal) lo que sabés de una persona: ver, --anotar o --olvidar N")
    p.add_argument("usuario", help="su usuario de la HMI (el que aparece entre paréntesis en «Habla …»)")
    p.add_argument("--anotar", help="algo nuevo de esa persona: gustos, cómo quiere que le hables, su rol")
    p.add_argument("--olvidar", type=int, metavar="N", help="borrar la nota N")
    p.set_defaults(fn=cmd_persona)
    p = sub.add_parser("motor", help="con qué trabaja un subagente: OpenCode directo (recomendado) o Hermes + OpenCode")
    p.add_argument("agente", nargs="?", default="", help="nombre, o «todos»; sin nada muestra el de cada uno")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--opencode", action="store_true", help="pasar a OpenCode directo")
    g.add_argument("--hermes", action="store_true", help="volver a Hermes + OpenCode")
    p.set_defaults(fn=cmd_motor)
    p = sub.add_parser("detener", help="frenar a un agente: bloquea la tarea y termina su proceso")
    p.add_argument("id")
    p.add_argument("--motivo", help="por qué se detiene (queda en la tarea)")
    p.set_defaults(fn=cmd_detener)
    p = sub.add_parser("desbloquear", help="(agente principal) volver a la cola una tarea bloqueada, como el botón «Desbloquear»")
    p.add_argument("id")
    p.add_argument("--nota", nargs="*", help="qué cambiar o tener en cuenta al reintentar (queda como comentario)")
    p.set_defaults(fn=cmd_desbloquear)
    p = sub.add_parser("reasignar", help="(agente principal) pasarle una tarea a otro agente (no si está trabajando)")
    p.add_argument("id")
    p.add_argument("agente")
    p.add_argument("--nota", nargs="*", help="por qué se reasigna (queda como comentario)")
    p.set_defaults(fn=cmd_reasignar)
    p = sub.add_parser("flujo", help="flujo automático de un proyecto: revisar, corregir y reintentar solo")
    p.add_argument("slug")
    p.add_argument("--revisor", help="agente que revisa cada tarea terminada")
    p.add_argument("--corregir", action="store_true", help="si la revisión pide cambios, que quien la hizo corrija")
    p.add_argument("--reintentar", action="store_true", help="si una tarea se traba, reintentarla arreglando el error")
    p.add_argument("--vueltas", type=int, help="máximo de vueltas (1 a 5)")
    p.add_argument("--apagar", action="store_true", help="apagar el flujo")
    p.set_defaults(fn=cmd_flujo)
    p = sub.add_parser("alta", help="pedir el alta de un subagente (la aprueba el usuario)")
    p.add_argument("nombre")
    p.add_argument("--rol", required=True, choices=list(ROLES))
    p.add_argument("--descripcion")
    p.add_argument("--tarea-titulo")
    p.add_argument("--tarea")
    p.set_defaults(fn=cmd_alta)
    p = sub.add_parser("baja", help="pedir la baja de un subagente (la aprueba el usuario)")
    p.add_argument("nombre")
    p.add_argument("--con-carpeta", action="store_true", help="mandar también su carpeta a la papelera")
    p.set_defaults(fn=cmd_baja)
    sub.add_parser("solicitudes", help="altas, bajas y cambios de rumbo pedidos").set_defaults(fn=cmd_solicitudes)
    p = sub.add_parser("rumbo", help="el rumbo de un proyecto (objetivo, prioridades, qué no hacer, cuándo está listo)")
    p.add_argument("slug")
    p.set_defaults(fn=cmd_rumbo)
    p = sub.add_parser("rumbo-deshacer", help="volver el rumbo a como estaba antes del último cambio")
    p.add_argument("slug")
    p.set_defaults(fn=cmd_rumbo_deshacer)
    p = sub.add_parser("reuniones", help="reuniones automáticas de un proyecto (sin opciones: muestra las actuales)")
    p.add_argument("slug")
    p.add_argument("--horarios", help="08:00,12:00 (pasa a horarios fijos)")
    p.add_argument("--dias", help="lun-vie | lun,mie,vie | todos | finde")
    p.add_argument("--aprobar", type=int, help="cuántas propuestas se aprueban solas (0 a 5)")
    p.add_argument("--puntaje", type=float, help="puntaje mínimo para aprobarse sola (3 a 4.5)")
    p.add_argument("--sin-trabajo", action="store_true",
                   help="reunirse cada vez que el proyecto se queda sin tareas, hasta terminarlo (en vez de horarios)")
    p.add_argument("--prender", action="store_true")
    p.add_argument("--apagar", action="store_true")
    p.set_defaults(fn=cmd_reuniones)
    p = sub.add_parser("rumbo-cambio", help="aplicar un cambio de rumbo que el usuario pidió explícitamente")
    p.add_argument("slug")
    p.add_argument("--motivo", required=True, help="qué dijo el usuario que cambió")
    p.add_argument("--objetivo")
    p.add_argument("--prioridades")
    p.add_argument("--fuera", help="fuera de alcance")
    p.add_argument("--terminado", help="terminado cuando")
    p.set_defaults(fn=cmd_rumbo_cambio)
    p = sub.add_parser("pausar", help="pausar tareas en cola: no se ejecutan hasta reanudarlas")
    p.add_argument("ids", nargs="*")
    p.add_argument("--todas", action="store_true", help="toda la cola")
    p.set_defaults(fn=cmd_pausar)
    p = sub.add_parser("reanudar", help="reanudar tareas pausadas (vuelven a la cola)")
    p.add_argument("ids", nargs="*")
    p.add_argument("--todas", action="store_true", help="todas las pausadas")
    p.set_defaults(fn=cmd_reanudar)
    p = sub.add_parser("nombre", help="(agente principal) ver o cambiar tu nombre en la HMI")
    p.add_argument("nombre", nargs="*", help="el nombre nuevo; sin nombre, muestra el actual")
    p.set_defaults(fn=cmd_nombre)
    return ap


if __name__ == "__main__":
    sys.exit(main())
