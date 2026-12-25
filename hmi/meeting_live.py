"""La reunión del equipo en vivo: una a la vez, la ven todos los dispositivos y suena en el que la escucha.

Nada se guarda en disco: si el servidor se reinicia, la reunión (y sus propuestas sin revisar) se pierden.
Aprobar una propuesta crea la tarea en el kanban; descartarla solo la marca.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import secrets
import time

from .i18n import T
from . import agents, meeting, minutes, projects, team, team_actions, voices
from .meeting import Meeting, MeetingError
from .runtime import Client, hub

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
    if not voices.available():
        return [], []
    chunks, parts = [], []
    for s in sentences(voices_text(text)):
        audio = await voices.say(s, agent)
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
        raise MeetingError(T("ese proyecto no existe"))
    if project:            # la reunión de un proyecto es con su equipo
        from . import members
        team_ids = await asyncio.to_thread(members.of, project)
        selected = [a for a in selected if a in team_ids] if selected else team_ids
        if not selected:
            raise MeetingError(T("el proyecto no tiene a nadie en su equipo: sumá subagentes desde su ficha"))
    ppl = await asyncio.to_thread(people, selected)
    if len(ppl) < 2:
        raise MeetingError(T("hace falta al menos un subagente para reunirse"))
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
            await client.send({"type": "meeting_error", "message": T("Ya hay una reunión en curso.")})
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
                            T("La reunión del {0} terminó sin propuestas nuevas y sin tareas abiertas.", when))
    from . import team_requests
    await asyncio.to_thread(team_requests.add_news,
                            T("El proyecto «{0}» quedó terminado: en la reunión nadie propuso nada nuevo y no "
                              "quedan tareas abiertas. Si el usuario quiere seguir, que te cuente qué más hacer (tarea nueva o "
                              "cambio de rumbo) y se reabre solo.", mt.project_name))
    await hub.broadcast({"type": "team", **await asyncio.to_thread(team.team)})
    return True


def _finished(slug: str) -> bool:
    from . import projects
    return projects.finished(slug)


async def run_auto(slug: str, slot: str) -> None:
    """Reunión automática: sin voz ni pantalla (si alguien abre la reunión, la ve como texto). Aprueba sola las
    mejores propuestas dentro de los topes, guarda la minuta, anota el resultado y le avisa al agente principal."""
    global current, listener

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
        sched.note(slug, T("{0} · se cortó: {1}", slot[-5:], mt.error or T("detenida")), "error")
        return
    cfg = sched.get(slug)
    free = cfg["mode"] == "libre"
    ranked = meeting.rank(list(mt.proposals))
    made = []
    for p in sched.pick_auto(ranked, cfg["top"], cfg["min_score"]):
        if same := await _already(slug, p["title"]):
            log.info("reunión automática %s: no repito «%s»: ya está %s", mt.id, p["title"], same)
            p["status"] = "discarded"
            continue
        try:
            r = await team_actions.assign_task(p["agent"], p["title"], p["body"], created_by="reunion-auto", project=slug)
        except team_actions.TeamError as e:
            log.warning("reunión automática %s: no pude crear «%s»: %s", mt.id, p["title"], e)
            continue
        p.update(status="approved", auto=True, task=r["id"], agent=r["agent"])
        made.append(p)
    await _save(mt)                     # sin propuestas ni tareas abiertas: acá el proyecto queda terminado
    empty = sched.is_empty(mt.reported, ranked, cfg["min_score"])
    streak = cfg.get("empty", 0) + 1 if empty else 0
    # cuando no hay trabajo, una reunión que no deja tareas nuevas no se repite: si no, sería un bucle
    rest = streak >= sched.EMPTY_TO_REST or (free and not made)
    sched.update(slug, empty=streak, last_run=mt.started, state="resting" if rest else "active")
    text = (f"{slot[-5:]} · {len(made)} {'tarea creada' if len(made) == 1 else 'tareas creadas'}" if made
            else T("{0} · sin propuestas que llegaran a {1:g}", slot[-5:], cfg['min_score']))
    sched.note(slug, text, "run")
    finished = await asyncio.to_thread(_finished, slug)
    if finished:
        sched.note(slug, T("proyecto terminado: nadie propuso nada nuevo. Se reabre con una tarea o un cambio de rumbo"), "rest")
    elif rest:
        sched.note(slug, (T("en reposo: las propuestas esperan tu decisión; se despierta sola cuando algo cambie") if free
                          else T("en reposo: dos reuniones seguidas sin nada nuevo; se despierta sola cuando algo cambie")), "rest")
    names = "; ".join(f"«{p['title']}» ({p['agent']})" for p in made)
    team_requests.add_news(T("Reunión automática de {0}: ", mt.project_name) +
                           (T("se crearon {0} tareas: {1}.", len(made), names) if made else T("no se creó ninguna tarea."))
                           + (T(" El proyecto quedó terminado.") if finished else T(" El proyecto quedó en reposo.") if rest else ""))
    if made:
        await hub.broadcast({"type": "team", **await asyncio.to_thread(team.team)})
    # lista para escuchar cuando quieran (en el teléfono, yendo al trabajo): aviso con "Escuchar"
    await hub.broadcast_all({"type": "meeting_ready", "project": slug, "project_name": mt.project_name, "id": mt.id,
                             "made": len(made), "pending": sum(1 for p in ranked if p.get("status") == "pending")})
    from . import push
    await push.notify_all(T("La reunión de {0} está lista", mt.project_name),
                          T("{0} tareas creadas solas", len(made)) + (T(", {0} propuestas para decidir", sum(1 for p in ranked if p.get('status') == 'pending')) if ranked else ""),
                          {"kind": "meeting", "project": slug, "id": mt.id})
    if current is mt:            # la automática no queda abierta en pantalla: queda su minuta
        current = None
        await hub.broadcast({"type": "meeting", "id": "", "phase": "none"})


def minute_of(mt: Meeting) -> dict:
    """Lo que queda de la reunión: minuta, tareas repasadas y propuestas nuevas con su decisión."""
    own = [p for p in meeting.rank(list(mt.proposals)) if not p.get("carried")]
    return {"id": mt.id, "date": mt.started, "auto": mt.auto, "project": mt.project, "project_name": mt.project_name,
            "participants": [p["name"] for p in mt.people], "summary": mt.summary, "covered": mt.covered,
            # el episodio: quiénes y qué dijo cada uno, para volver a escucharla (replay)
            "people": [{"id": p["id"], "name": p["name"], "main": p.get("main", False)} for p in mt.people],
            "lines": [{k: ln.get(k) for k in ("agent", "name", "main", "phase", "text")} for ln in mt.lines],
            "proposals": [{k: p.get(k) for k in ("n", "title", "body", "by", "by_name", "agent", "score", "status", "task", "auto", "kind", "serves")}
                          | {"votes": [{"name": v["name"], "score": v["score"], "why": v.get("why", "")} for v in p.get("votes", [])],
                             "objections": [{"name": o["name"], "why": o["why"]} for o in p.get("objections", [])]}
                          for p in own]}


def _target() -> Client | None:
    """Dónde suena ahora: la conexión que escucha, si sigue abierta y tiene la voz prendida."""
    return listener if listener in hub.clients and listener.tts else None


def _resume(client: Client) -> None:
    """El dispositivo que escuchaba se reconectó: sigue sonando ahí aunque sea otra conexión (la vieja puede
    tardar en darse por cerrada)."""
    global listener
    if (listener and listener is not client and client.device
            and (client.user, client.device) == (listener.user, listener.device)):
        listener = client


async def _say(line: dict) -> None:
    mt = current
    wanted = _target() is not None
    audio, parts = await _voice_audio(line["agent"], line["text"]) if wanted else ([], [])
    target = _target()                  # generar la voz tarda: mientras tanto pudo reconectarse
    msg = {"type": "meeting_line", "id": mt.id if mt else "", **line}
    if wanted and not audio and voices_text(line["text"]).strip():
        log.warning("reunión: sin audio para %s (¿hay una voz instalada?)", line["agent"])
        msg["no_voice"] = True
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
    _resume(client)
    if current:
        await client.send({"type": "meeting", **current.snapshot(), "listening": client is listener})
    else:
        await client.send({"type": "meeting", "id": "", "phase": "none"})


def _scores(slug: str) -> list[float]:
    """Los puntajes de las propuestas de las últimas reuniones: para elegir desde cuál se aprueban solas."""
    return [p.get("score") or 0 for m in minutes.load(slug)[-10:] for p in m.get("proposals") or [] if not p.get("carried")]


async def listen(client: Client, if_free: bool = False) -> None:
    """Que las voces suenen en este dispositivo (desde la próxima intervención). if_free: solo si no suenan en otro
    (al entrar a una reunión que arrancó sola, sin nadie escuchando)."""
    global listener
    if if_free and _target() not in (None, client):
        return
    old, listener = listener, client
    if old and old is not client:
        await old.send({"type": "meeting_listen", "id": current.id if current else "", "on": False})
    await client.send({"type": "meeting_listen", "id": current.id if current else "", "on": True})


async def _already(project: str, title: str) -> str:
    """Si el proyecto ya tiene una tarea igual, cuál y cómo está ("" = no hay). Las reuniones repiten ideas, y lo que
    quedó sin decidir se acumula: aprobarlas juntas creaba la misma tarea varias veces."""
    from . import proposals
    if not project:
        return ""
    tasks = [t for t in await asyncio.to_thread(team.tasks, None, 200) if t.get("project") == project]
    t = proposals.same_task(title, tasks)
    if not t:
        return ""
    state = {"done": T("hecha"), "blocked": T("bloqueada"), "running": T("en curso"), "claimed": T("en curso")}.get(t["status"], T("en cola"))
    return f"«{t['title']}» ({state})"


async def proposal(client: Client, n: int, action: str, edit: dict | None = None) -> None:
    """Aprobar (crea la tarea) o descartar una propuesta."""
    mt = current
    if not mt or not (0 <= n < len(mt.proposals)):
        await client.send({"type": "meeting_error", "message": T("Esa propuesta ya no está.")})
        return
    p = mt.proposals[n]
    if p["status"] != "pending":
        return
    if action == "discard":
        p["status"] = "discarded"
    elif action == "approve":
        edit = edit or {}
        agent = str(edit.get("agent") or p["agent"])[:40]
        if same := await _already(mt.project, str(edit.get("title") or p["title"])):
            p["status"] = "discarded"
            await asyncio.to_thread(_persist, mt, p)
            await client.send({"type": "meeting_error", "message": T("No la creé de nuevo: ya está la tarea {0}.", same)})
            await hub.broadcast({"type": "meeting_proposals", "id": mt.id, "proposals": meeting.rank(list(mt.proposals)), "dropped": list(mt.dropped)})
            return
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
            await client.send({"type": "meeting_error", "message": T("No se creó la tarea «{0}»: {1}", p['title'][:60], e)})
            await hub.broadcast({"type": "meeting_proposals", "id": mt.id, "proposals": meeting.rank(list(mt.proposals)), "dropped": list(mt.dropped)})
            return
        p.update(status="approved", task=r["id"], agent=r["agent"])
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


# ---------------------------------------------------------------- episodios: volver a escuchar una reunión

async def replay(client: Client, project: str, minute_id: str) -> None:
    """Pone una reunión guardada en la sala y la hace sonar de nuevo, frase por frase, con la voz de cada uno. Lo que
    quedó sin decidir se decide ahí mismo (se guarda en su minuta)."""
    global current, listener
    if running():
        await client.send({"type": "meeting_error", "message": T("Hay una reunión en curso: esperá a que termine.")})
        return
    m = next((x for x in await asyncio.to_thread(minutes.load, project) if x.get("id") == minute_id), None)
    if not m or not m.get("lines"):
        await client.send({"type": "meeting_error", "message": T("Esa reunión no se guardó entera (es de antes): solo queda su minuta.")})
        return
    people = m.get("people") or [{"id": ln["agent"], "name": ln["name"], "main": ln.get("main", False)}
                                 for ln in {x["agent"]: x for x in m["lines"]}.values()]
    mt = Meeting(id=m["id"], project=project, project_name=m.get("project_name") or project, people=people,
                 started=m.get("date") or time.time())
    mt.summary, mt.saved, mt.auto = m.get("summary") or "", True, bool(m.get("auto"))
    mt.proposals = [{**p, "votes": p.get("votes") or [], "objections": p.get("objections") or []}
                    for p in m.get("proposals") or []]
    mt.phase = "opening"
    current, listener = mt, client
    await hub.broadcast({"type": "meeting", **mt.snapshot(), "listening": False, "replay": True})
    await client.send({"type": "meeting_listen", "id": mt.id, "on": True})

    async def run() -> None:
        try:
            for i, ln in enumerate(m["lines"]):
                if ln.get("phase") and ln["phase"] != mt.phase:
                    mt.phase = ln["phase"]
                    await hub.broadcast({"type": "meeting_phase", "id": mt.id, "phase": mt.phase})
                line = {"n": i, "agent": ln["agent"], "name": ln["name"], "main": ln.get("main", False),
                        "phase": ln.get("phase") or mt.phase, "text": ln["text"]}
                mt.lines.append(line)
                await _say(line)
            mt.phase = "done"
            await hub.broadcast({"type": "meeting_phase", "id": mt.id, "phase": "done"})
            await hub.broadcast({"type": "meeting_proposals", "id": mt.id, "proposals": meeting.rank(list(mt.proposals)), "dropped": []})
        except asyncio.CancelledError:
            mt.phase = "stopped"
            raise

    mt.task = asyncio.create_task(run())


# ---------------------------------------------------------------- decidir con la voz

_DECIDE = ("Una persona decide sobre las propuestas de una reunión, numeradas. Devolvé SOLO un JSON: una lista de "
           '{"n": número, "accion": "aprobar" o "descartar"} con lo que dijo. "todas" vale para todas; si no nombra '
           "una, no la incluyas. Si no decidió nada, devolvé [].")


async def voice_decide(client: Client, msg: dict) -> None:
    """«Aprobá la uno y la tres, descartá la dos»: se transcribe, el modelo lo pasa a decisiones y se aplican."""
    from . import llm
    mt = current
    if not mt:
        await client.send({"type": "meeting_error", "message": T("No hay una reunión abierta.")})
        return
    pending = [p for p in meeting.rank(list(mt.proposals)) if p.get("status") == "pending"]
    if not pending:
        await client.send({"type": "meeting_error", "message": T("No queda nada por decidir.")})
        return
    text = str(msg.get("text") or "")[:600]
    if not text and msg.get("data"):
        from .app import transcribe_b64
        try:
            text = await transcribe_b64(str(msg.get("data")), str(msg.get("mime") or "audio/webm"))
        except ValueError as e:
            await client.send({"type": "meeting_error", "message": str(e)})
            return
    listing = "\n".join(f"{i}. {p['title']}" for i, p in enumerate(pending, 1))
    raw = await llm.complete([{"role": "system", "content": _DECIDE},
                              {"role": "user", "content": f"Propuestas:\n{listing}\n\nLo que dijo: {text}"}], 200, 0.0)
    try:
        picks = json.loads(raw[raw.index("["): raw.rindex("]") + 1])
    except ValueError:
        picks = []
    done = []
    for d in picks if isinstance(picks, list) else []:
        try:
            k = int(d.get("n"))
        except (TypeError, ValueError, AttributeError):
            continue
        action = {"aprobar": "approve", "descartar": "discard"}.get(str(d.get("accion") or ""))
        if action and 1 <= k <= len(pending):
            p = pending[k - 1]
            await proposal(client, int(p["n"]), action, {"agent": p.get("agent")} if action == "approve" else None)
            done.append(f"{T("aprobada") if action == 'approve' else T("descartada")} la {k}")
    await client.send({"type": "meeting_voice", "heard": text,
                       "message": ("Listo: " + ", ".join(done) + ".") if done else T("Entendí «{0}», pero no qué decidir.", text[:80])})


async def send_minutes(client: Client, project: str) -> None:
    await client.send({"type": "meeting_minutes", "project": project,
                       "minutes": await asyncio.to_thread(minutes.listing, project)})


async def send_schedule(client: Client, slug: str) -> None:
    from . import meeting_schedule as sched
    if not projects.exists(slug):
        return
    busy = await asyncio.to_thread(sched.team_busy)
    await client.send({"type": "meeting_schedule", "slug": slug, "schedule": sched.status(slug), "busy": busy,
                       "scores": await asyncio.to_thread(_scores, slug)})


async def set_schedule(client: Client, slug: str, cfg: dict) -> None:
    """Prender, apagar o cambiar las reuniones automáticas de un proyecto (desde sus Ajustes)."""
    from datetime import datetime

    from . import meeting_schedule as sched
    if not projects.exists(slug):
        raise MeetingError(T("ese proyecto no existe"))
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
            await client.send({"type": "meeting_error", "message": T("Antes de prender las reuniones automáticas, completá en el rumbo «Fuera de alcance» o "
                                                                     "«Terminado cuando»: sin eso, el equipo propone cualquier cosa.")})
            await send_schedule(client, slug)
            return
    extra = {}
    if clean["enabled"] and (not old["enabled"] or old.get("state") != "active" or clean["mode"] != old["mode"]):
        # al prender o cambiar de modo: arranca desde ahora (no recupera horarios de antes) y sale del reposo
        extra = {"last_seen": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"), "state": "active", "empty": 0, "pending": None,
                 "idle_since": None, "waiting": None}
    if not clean["enabled"]:
        extra = {"pending": None, "waiting": None, "idle_since": None}
    await asyncio.to_thread(sched.update, slug, **clean, **extra)
    if clean["enabled"] != old["enabled"] or (clean["enabled"] and clean["mode"] != old["mode"]):
        sched.note(slug, (T("reuniones automáticas apagadas") if not clean["enabled"]
                          else T("prendidas: cuando el proyecto se quede sin trabajo") if clean["mode"] == "libre"
                          else T("prendidas: en horarios fijos")), "config")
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
            await listen(client, bool(msg.get("if_free")))
        elif kind == "meeting_replay":
            await replay(client, str(msg.get("project") or "")[:60], str(msg.get("id") or "")[:40])
        elif kind == "meeting_voice":
            await voice_decide(client, msg)
        elif kind == "meeting_proposal":
            await proposal(client, int(msg.get("n", -1)), str(msg.get("action") or ""),
                           msg.get("edit") if isinstance(msg.get("edit"), dict) else None)
    except (MeetingError, OSError, ValueError, TypeError) as e:
        log.exception("reunión: %s falló", kind)
        await client.send({"type": "meeting_error", "message": T("La reunión falló: {0}", e)})
