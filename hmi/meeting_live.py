"""La reunión del equipo en vivo: una a la vez, la ven todos los dispositivos y suena en el que la escucha.

Nada se guarda en disco: si el servidor se reinicia, la reunión (y sus propuestas sin revisar) se pierden.
Aprobar una propuesta crea la tarea en el kanban; descartarla solo la marca.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import re
import secrets
import time

from . import agents, meeting, minutes, projects, team, team_actions, voices
from .meeting import Meeting, MeetingError
from .runtime import Client, hub, tts

log = logging.getLogger("hmi.meeting")

current: Meeting | None = None
listener: Client | None = None          # el dispositivo donde suenan las voces

_SENTENCE = re.compile(r"[^.!?…]+[.!?…]*")


def sentences(text: str) -> list[str]:
    """Frases de unas 4 a 30 palabras para Piper (las muy cortas se juntan con la siguiente)."""
    out, buf = [], ""
    for s in (m.group(0).strip() for m in _SENTENCE.finditer(text)):
        if not s:
            continue
        buf = f"{buf} {s}".strip()
        if len(buf) >= 24:
            out.append(buf)
            buf = ""
    if buf:
        out.append(buf)
    return out


async def _voice_audio(agent: str, text: str) -> tuple[list[str], list[str]]:
    """Audio de cada frase (WAV en base64) y el texto de esa frase, para los subtítulos."""
    if not tts.available:
        return [], []
    v = voices.current(agent)
    path = voices.installed().get(v["key"])
    chunks, parts = [], []
    for s in sentences(voices_text(text)):
        audio = await tts.synth(s, path, v.get("speaker"))
        if audio:
            chunks.append(base64.b64encode(audio).decode())
            parts.append(s)
    return chunks, parts


def voices_text(text: str) -> str:
    from .voice import speakable
    return speakable(text)


def people(selected: list[str] | None = None) -> list[dict]:
    """El principal primero y después los subagentes elegidos (todos si no se eligió ninguno)."""
    profs = team.profiles()
    main = next(p for p in profs if p["main"])
    subs = [p for p in profs if not p["main"]]
    if selected:
        subs = [p for p in subs if p["id"] in selected]
    out = [{**main, "name": agents.label("default")}]
    out += [{**p, "name": agents.label(p["id"])} for p in subs[:meeting.MAX_AGENTS]]
    return out


_starting = asyncio.Lock()           # una reunión a la vez, manual o automática


def running() -> bool:
    return bool(current and current.phase in ("opening", "reports", "ideas", "votes", "closing"))


async def prepare(project: str, selected: list[str] | None = None, auto: bool = False) -> tuple[Meeting, list[dict], dict | None]:
    """Arma la reunión: participantes, tareas a contar (solo lo nuevo si hubo reuniones antes), rumbo y lo
    que quedó sin decidir. Lanza MeetingError si no se puede."""
    if project and not projects.exists(project):
        raise MeetingError("ese proyecto no existe")
    if project:            # la reunión de un proyecto es con su equipo
        from . import members
        team_ids = await asyncio.to_thread(members.of, project)
        selected = [a for a in selected if a in team_ids] if selected else team_ids
        if not selected:
            raise MeetingError("el proyecto no tiene a nadie en su equipo: sumá subagentes desde su ficha")
    ppl = await asyncio.to_thread(people, selected)
    if len(ppl) < 2:
        raise MeetingError("hace falta al menos un subagente para reunirse")
    detail = await asyncio.to_thread(projects.detail, project) if project else None
    tasks = await asyncio.to_thread(team.tasks, None, 120)
    if project:
        tasks = [t for t in tasks if t.get("project") == project]
    # lo que ya se habló en reuniones anteriores: la minuta, las decisiones y lo que quedó sin decidir
    past = await asyncio.to_thread(minutes.load, project)
    status = {t["id"]: t.get("status") for t in tasks}
    history = minutes.history_text(past, status)
    if past:
        tasks = minutes.new_tasks(tasks, minutes.covered(past))
    mt = Meeting(id=secrets.token_hex(4), project=project,
                 project_name=(detail or {}).get("name") or project, people=ppl, history=history, auto=auto)
    for c in minutes.carried(past):
        mt.proposals.append({**c, "n": len(mt.proposals), "carried": True, "status": "pending"})
    mt.reported = len(tasks)
    # equilibrio de las propuestas (ver proposals.py): revisiones que caben, si hubo código nuevo, parecidas, prioridades
    from . import proposals
    last = (past[-1].get("date") or 0) if past else 0
    rumbo_now = (detail or {}).get("rumbo") or {}
    if project:
        mt.review_quota = proposals.review_quota(rumbo_now)
        mt.priorities = proposals.has_priorities(rumbo_now)
        mt.new_code = proposals.new_code_since((detail or {}).get("history") or [], last)
        all_tasks = await asyncio.to_thread(team.tasks, None, 200)
        recent_cut = time.time() - 30 * 86400
        mt.recent = [{"id": t["id"], "title": t["title"]} for t in all_tasks
                     if t.get("project") == project and (t.get("created") or 0) >= recent_cut][:40]
    else:
        mt.new_code = (not last) or any(t.get("status") == "done" and (t.get("completed") or 0) > last
                                        and not proposals.is_review(t.get("title") or "") for t in tasks)
    if past:      # lo que aprobó el usuario desde la reunión anterior (las automáticas no cuentan para el rumbo)
        since = past[-1].get("date") or 0
        mt.user_approved = [p["title"] for m in past for p in m.get("proposals", [])
                            if p.get("status") == "approved" and not p.get("auto") and (p.get("decided") or 0) > since][:12]
    return mt, tasks, detail


async def start(client: Client, project: str = "", selected: list[str] | None = None) -> None:
    global current, listener
    async with _starting:
        if running():
            await client.send({"type": "meeting_error", "message": "Ya hay una reunión en curso."})
            return
        try:
            mt, tasks, detail = await prepare(project, selected)
        except MeetingError as e:
            await client.send({"type": "meeting_error", "message": f"{str(e)[:1].upper()}{str(e)[1:]}."})
            return
        current, listener = mt, client
        mt.phase = "opening"
    log.info("reunión %s: %s, con %s", mt.id, project or "todo el equipo", ", ".join(p["id"] for p in mt.people[1:]))
    await hub.broadcast({"type": "meeting", **mt.snapshot(), "listening": False})
    await client.send({"type": "meeting_listen", "id": mt.id, "on": True})
    mt.task = asyncio.create_task(_run(mt, tasks, detail))


async def _run(mt: Meeting, tasks: list[dict], detail: dict | None) -> None:
    await meeting.run(mt, tasks, detail, hub.broadcast, _say)
    if mt.phase == "done":
        await _save(mt)


async def _save(mt: Meeting) -> None:
    await asyncio.to_thread(minutes.add, mt.project, minute_of(mt))
    mt.saved = True
    log.info("reunión %s: minuta guardada (%s)", mt.id, minutes.key_for(mt.project))
    done = await _maybe_finished(mt)
    await hub.broadcast({"type": "meeting_saved", "id": mt.id, "summary": mt.summary, "finished": done})
    if mt.project and not mt.priorities:
        # sin prioridades, las ideas salen a ciegas: que el principal se las pregunte al usuario (charlando, no con un form)
        from . import team_requests
        await asyncio.to_thread(team_requests.add_news,
                                f"El proyecto «{mt.project_name}» ({mt.project}) no tiene prioridades en su rumbo, y en la "
                                "reunión las ideas salieron sin rumbo claro. La próxima vez que hables con el usuario, "
                                "preguntale en UNA pregunta qué es lo más importante ahora para ese proyecto, y guardalo "
                                f"con `equipo rumbo-cambio {mt.project} --prioridades \"…\" --motivo \"…\"`.")


async def _maybe_finished(mt: Meeting) -> bool:
    """Sin propuestas nuevas, nada pendiente de antes y ninguna tarea abierta: el equipo no ve nada más para
    hacer y el proyecto queda terminado (no hay más reuniones automáticas) hasta que el usuario pida algo nuevo."""
    if not mt.project or any(p.get("status") == "pending" or not p.get("carried") for p in mt.proposals):
        return False
    from . import projects
    tasks = await asyncio.to_thread(team.tasks, None, 200)
    if any(t.get("project") == mt.project and t.get("status") in team.ACTIVE for t in tasks):
        return False
    when = time.strftime("%d/%m", time.localtime(mt.started or time.time()))
    await asyncio.to_thread(projects.set_finished, mt.project,
                            f"La reunión del {when} terminó sin propuestas nuevas y sin tareas abiertas.")
    from . import team_requests
    await asyncio.to_thread(team_requests.add_news,
                            f"El proyecto «{mt.project_name}» quedó terminado: en la reunión nadie propuso nada nuevo y no "
                            "quedan tareas abiertas. Si el usuario quiere seguir, que te cuente qué más hacer (tarea nueva o "
                            "cambio de rumbo) y se reabre solo.")
    await hub.broadcast({"type": "team", **await asyncio.to_thread(team.team)})
    return True


async def run_auto(slug: str, slot: str) -> None:
    """Reunión automática: sin voz ni pantalla (si alguien abre la reunión, la ve como texto). Aprueba sola las
    mejores propuestas dentro de los topes, guarda la minuta, anota el resultado y le avisa al agente principal."""
    global current, listener
    from datetime import datetime

    from . import meeting_schedule as sched, team_requests
    async with _starting:
        if running():
            return
        mt, tasks, detail = await prepare(slug, auto=True)
        current, listener = mt, None
        mt.phase = "opening"
    log.info("reunión automática %s de %s (%s)", mt.id, slug, slot)
    await hub.broadcast({"type": "meeting", **mt.snapshot(), "listening": False})
    mt.task = asyncio.create_task(meeting.run(mt, tasks, detail, hub.broadcast, _say))
    try:
        await mt.task
    except asyncio.CancelledError:          # "Cortar" desde la pantalla: corta la reunión, no el reloj
        pass
    finally:
        if mt.phase != "done":
            if current is mt:
                current = None
                await hub.broadcast({"type": "meeting", "id": "", "phase": "none"})
    if mt.phase != "done":
        sched.note(slug, f"{slot[-5:]} · se cortó: {mt.error or 'detenida'}", "error")
        return
    cfg = sched.get(slug)
    today = datetime.now().strftime("%Y-%m-%d")
    ranked = meeting.rank(list(mt.proposals))
    used = sched.auto_today(cfg, today)
    made = []
    for p in sched.pick_auto(ranked, cfg["top"], cfg["min_score"], cfg["cap"] - used):
        try:
            r = await team_actions.assign_task(p["agent"], p["title"], p["body"], created_by="reunion-auto", project=slug)
        except team_actions.TeamError as e:
            log.warning("reunión automática %s: no pude crear «%s»: %s", mt.id, p["title"], e)
            continue
        p.update(status="approved", auto=True, task=r["id"], agent=r["agent"])
        made.append(p)
    await _save(mt)
    empty = sched.is_empty(mt.reported, ranked, cfg["min_score"])
    streak = cfg.get("empty", 0) + 1 if empty else 0
    sched.update(slug, empty=streak, last_run=mt.started, auto={"day": today, "n": used + len(made)},
                 state="resting" if streak >= sched.EMPTY_TO_REST else "active")
    capped = [p for p in sched.pick_auto(ranked, cfg["top"], cfg["min_score"], cfg["top"]) if p.get("status") == "pending"]
    text = (f"{slot[-5:]} · {len(made)} {'tarea creada' if len(made) == 1 else 'tareas creadas'}" if made
            else f"{slot[-5:]} · sin propuestas que llegaran a {cfg['min_score']:g}")
    if capped:
        text += f" ({len(capped)} quedaron sin crear por el tope diario)"
    sched.note(slug, text, "run")
    if streak >= sched.EMPTY_TO_REST:
        sched.note(slug, "en reposo: dos reuniones seguidas sin nada nuevo; se despierta sola cuando algo cambie", "rest")
    names = "; ".join(f"«{p['title']}» ({p['agent']})" for p in made)
    team_requests.add_news(f"Reunión automática de {mt.project_name}: " +
                           (f"se crearon {len(made)} tareas: {names}." if made else "no se creó ninguna tarea.")
                           + (" El proyecto quedó en reposo." if streak >= sched.EMPTY_TO_REST else ""))
    if made:
        await hub.broadcast({"type": "team", **await asyncio.to_thread(team.team)})
    if current is mt:            # la automática no queda abierta en pantalla: queda su minuta
        current = None
        await hub.broadcast({"type": "meeting", "id": "", "phase": "none"})


def minute_of(mt: Meeting) -> dict:
    """Lo que queda de la reunión: minuta, tareas repasadas y propuestas nuevas con su decisión."""
    own = [p for p in meeting.rank(list(mt.proposals)) if not p.get("carried")]
    return {"id": mt.id, "date": mt.started, "auto": mt.auto, "project": mt.project, "project_name": mt.project_name,
            "participants": [p["name"] for p in mt.people], "summary": mt.summary, "covered": mt.covered,
            "proposals": [{k: p.get(k) for k in ("n", "title", "body", "by", "by_name", "agent", "score", "status", "task", "auto", "kind", "serves")}
                          | {"votes": [{"name": v["name"], "score": v["score"], "why": v.get("why", "")} for v in p.get("votes", [])],
                             "objections": [{"name": o["name"], "why": o["why"]} for o in p.get("objections", [])]}
                          for p in own]}


async def _say(line: dict) -> None:
    mt = current
    target = listener if listener in hub.clients and listener.tts else None
    audio, parts = await _voice_audio(line["agent"], line["text"]) if target else ([], [])
    msg = {"type": "meeting_line", "id": mt.id if mt else "", **line}
    await asyncio.gather(*(c.send({**msg, "audio": audio, "parts": parts} if c is target else {**msg, "audio": [], "parts": []})
                           for c in list(hub.clients)))


async def stop() -> None:
    if current and current.task and not current.task.done():
        current.task.cancel()


async def close() -> None:
    """Terminar y olvidar la reunión (lo que no se aprobó, se pierde)."""
    global current
    await stop()
    current = None
    await hub.broadcast({"type": "meeting", "id": "", "phase": "none"})


async def snapshot(client: Client) -> None:
    if current:
        await client.send({"type": "meeting", **current.snapshot(), "listening": client is listener})
    else:
        await client.send({"type": "meeting", "id": "", "phase": "none"})


async def listen(client: Client) -> None:
    """Que las voces suenen en este dispositivo (desde la próxima intervención)."""
    global listener
    old, listener = listener, client
    if old and old is not client:
        await old.send({"type": "meeting_listen", "id": current.id if current else "", "on": False})
    await client.send({"type": "meeting_listen", "id": current.id if current else "", "on": True})


async def proposal(client: Client, n: int, action: str, edit: dict | None = None) -> None:
    """Aprobar (crea la tarea) o descartar una propuesta."""
    mt = current
    if not mt or not (0 <= n < len(mt.proposals)):
        await client.send({"type": "meeting_error", "message": "Esa propuesta ya no está."})
        return
    p = mt.proposals[n]
    if p["status"] != "pending":
        return
    if action == "discard":
        p["status"] = "discarded"
    elif action == "approve":
        edit = edit or {}
        agent = str(edit.get("agent") or p["agent"])[:40]
        # se ve aprobada enseguida; crear la tarea en Hermes tarda unos segundos
        prev = p["agent"]
        p.update(status="approved", task=None, agent=agent)
        await hub.broadcast({"type": "meeting_proposals", "id": mt.id, "proposals": meeting.rank(list(mt.proposals)), "dropped": list(mt.dropped)})
        try:
            r = await team_actions.assign_task(agent, str(edit.get("title") or p["title"])[:200],
                                               str(edit.get("body") or p["body"])[:6000],
                                               created_by="reunion", project=mt.project)
        except team_actions.TeamError as e:
            p.update(status="pending", task=None, agent=prev)
            await client.send({"type": "meeting_error", "message": f"No se creó la tarea «{p['title'][:60]}»: {e}"})
            await hub.broadcast({"type": "meeting_proposals", "id": mt.id, "proposals": meeting.rank(list(mt.proposals)), "dropped": list(mt.dropped)})
            return
        p.update(status="approved", task=r["id"], agent=r["agent"])
        from . import merit                         # la aprobó el usuario: mérito para quien la propuso
        await asyncio.to_thread(merit.add, p["by"], "propuesta", r["id"] or "", p["title"],
                                f"propuesta:{p.get('from') or mt.id}:{p.get('orig_n', p['n'])}")
        await hub.broadcast({"type": "team", **await asyncio.to_thread(team.team)})
    else:
        return
    await asyncio.to_thread(_persist, mt, p)
    await hub.broadcast({"type": "meeting_proposals", "id": mt.id, "proposals": meeting.rank(list(mt.proposals)), "dropped": list(mt.dropped)})


def _persist(mt: Meeting, p: dict) -> None:
    """La decisión queda en la minuta: la de esta reunión (si ya se guardó) o la de la reunión de donde vino."""
    if p.get("carried"):
        minutes.decide(mt.project, p["from"], p["orig_n"], p["status"], p.get("task"), p.get("agent", ""))
    elif mt.saved:
        minutes.decide(mt.project, mt.id, p["n"], p["status"], p.get("task"), p.get("agent", ""))


async def send_minutes(client: Client, project: str) -> None:
    await client.send({"type": "meeting_minutes", "project": project,
                       "minutes": await asyncio.to_thread(minutes.listing, project)})


async def send_schedule(client: Client, slug: str) -> None:
    from . import meeting_schedule as sched
    if not projects.exists(slug):
        return
    busy = await asyncio.to_thread(sched.team_busy)
    await client.send({"type": "meeting_schedule", "slug": slug, "schedule": sched.status(slug), "busy": busy})


async def set_schedule(client: Client, slug: str, cfg: dict) -> None:
    """Prender, apagar o cambiar las reuniones automáticas de un proyecto (desde sus Ajustes)."""
    from datetime import datetime

    from . import meeting_schedule as sched
    if not projects.exists(slug):
        raise MeetingError("ese proyecto no existe")
    try:
        clean = sched.clean_config(cfg)
    except ValueError as e:
        await client.send({"type": "meeting_error", "message": f"{str(e)[:1].upper()}{str(e)[1:]}."})
        return
    old = sched.get(slug)
    if clean["enabled"] and not old["enabled"]:
        from . import rumbo
        r = await asyncio.to_thread(rumbo.read, slug)
        if not (r.get("fuera") or r.get("terminado")):
            await client.send({"type": "meeting_error", "message": "Antes de prender las reuniones automáticas, completá en el "
                               "rumbo «Fuera de alcance» o «Terminado cuando»: sin eso, el equipo propone cualquier cosa."})
            await send_schedule(client, slug)
            return
    extra = {}
    if clean["enabled"] and (not old["enabled"] or old.get("state") != "active"):
        # al prender: arranca desde ahora (no recupera horarios de antes) y sale del reposo
        extra = {"last_seen": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"), "state": "active", "empty": 0, "pending": None}
    if not clean["enabled"]:
        extra = {"pending": None, "waiting": None}
    await asyncio.to_thread(sched.update, slug, **clean, **extra)
    if clean["enabled"] != old["enabled"]:
        sched.note(slug, "reuniones automáticas prendidas" if clean["enabled"] else "reuniones automáticas apagadas", "config")
    await send_schedule(client, slug)


async def schedule_draft(client: Client, msg: dict) -> None:
    """«Reuniones de lunes a viernes a las 9»: texto o voz → horarios para revisar (no guarda nada)."""
    from . import meeting_schedule as sched
    slug = str(msg.get("slug") or "")[:60]
    text = str(msg.get("text") or "")[:1000]
    try:
        if msg.get("data"):
            from .app import transcribe_b64
            text = await transcribe_b64(str(msg.get("data") or ""), str(msg.get("mime") or "audio/webm"))
            await client.send({"type": "meeting_schedule_draft", "slug": slug, "heard": text})
        cfg = await sched.draft(text, slug)
    except ValueError as e:
        await client.send({"type": "meeting_schedule_draft", "slug": slug, "error": f"{str(e)[:1].upper()}{str(e)[1:]}."})
        return
    await client.send({"type": "meeting_schedule_draft", "slug": slug, "draft": cfg})


async def handle(client: Client, kind: str, msg: dict) -> None:
    try:
        if kind == "meeting_start":
            sel = [str(x)[:40] for x in (msg.get("agents") or []) if isinstance(x, str)][:meeting.MAX_AGENTS]
            await start(client, str(msg.get("project") or "")[:60], sel)
        elif kind == "meeting_stop":
            await stop()
        elif kind == "meeting_close":
            await close()
        elif kind == "meeting_get":
            await snapshot(client)
        elif kind == "meeting_minutes":
            await send_minutes(client, str(msg.get("project") or "")[:60])
        elif kind == "meeting_forget":
            project = str(msg.get("project") or "")[:60]
            await asyncio.to_thread(minutes.forget, project)
            await send_minutes(client, project)
        elif kind == "meeting_schedule":
            await send_schedule(client, str(msg.get("slug") or "")[:60])
        elif kind == "meeting_schedule_set":
            await set_schedule(client, str(msg.get("slug") or "")[:60], msg.get("config") if isinstance(msg.get("config"), dict) else {})
        elif kind == "meeting_schedule_draft":
            await schedule_draft(client, msg)
        elif kind == "meeting_listen":
            await listen(client)
        elif kind == "meeting_proposal":
            await proposal(client, int(msg.get("n", -1)), str(msg.get("action") or ""),
                           msg.get("edit") if isinstance(msg.get("edit"), dict) else None)
    except (MeetingError, OSError, ValueError, TypeError) as e:
        log.exception("reunión: %s falló", kind)
        await client.send({"type": "meeting_error", "message": f"La reunión falló: {e}"})
