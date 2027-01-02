"""Un turno de conversación: texto de Hermes en streaming → chat, gestos del avatar y voz."""

from __future__ import annotations

import asyncio
import base64
import logging
import re
import secrets
import time

import httpx

from .i18n import T
from . import agents, context_meter, sharing
from .config import settings
from .conversations import ensure_current_session, push_session_info
from .hermes import HermesError, HermesStreamError
from .media import strip_media
from .memory import recalled_ids
from .monitor import describe, find_call
from .mood import TagParser, feel
from .runtime import Client, Turn, context_info, hermes, hub, media, state
from .team_requests import news_context, take_news
from . import eyes, retract, unblock
from .vision import VisionError, image_mime, photo_message
from .voice import SentenceSplitter

log = logging.getLogger("hmi")

LOOP_REPEATS = 6           # el mismo paso, idéntico, tantas veces seguidas = está trabado

def speaker_tag(session_id: str = "") -> str:
    """El agente principal sabe quién le habla (y con qué rol) en cada mensaje: así atribuye decisiones y responde
    según lo que esa persona puede pedir (sin el dato, un modelo chico inventa que falta permiso). Además recibe lo que sabe de esa persona (al empezar
    la charla y cuando cambia: people.py)."""
    from . import people
    from .runtime import who
    w = who()
    if not w["username"]:
        return ""
    from .users import ROLES
    tag = f"[Habla {w['name']} ({w['username']}) · {ROLES.get(w['role'], w['role'])}]\n"
    return tag + people.context_for(session_id, w["username"], w["name"] or w["username"])



async def _known(session_id: str, text: str) -> str:
    from . import knowledge
    try:
        return await asyncio.to_thread(knowledge.context, session_id, text)
    except Exception:  # noqa: BLE001 — es un extra: nunca corta una charla
        log.exception("lo que sabemos")
        return ""


async def _learn_person(user: str, text: str) -> None:
    from . import app, knowledge, people
    if app.users_allowed(app.role_of(user), "know_set") and await knowledge.learn(text, user):
        await app.know_changed()
    saved = await people.learn(user, text)
    if saved:
        log.info("persona %s: %d notas nuevas", user, len(saved))
        # se lo muestra a esa persona en el momento: un audio mal escuchado no puede quedar como cierto sin que lo vea
        await asyncio.gather(*(c.send({"type": "person_note", "notes": saved}) for c in list(hub.clients) if c.user == user), return_exceptions=True)


class LoopGuard:
    """Detecta al agente repitiendo exactamente el mismo paso (misma herramienta y misma etiqueta) sin avanzar.
    Hermes lo nota ("byte-identical") pero en un canal interactivo no lo corta: lo corta la HMI."""

    def __init__(self, limit: int = LOOP_REPEATS):
        self.limit, self.last, self.count = limit, None, 0

    def completed(self, tool: str, label: str) -> bool:
        key = (tool or "", (label or "").strip())
        self.count = self.count + 1 if key == self.last else 1
        self.last = key
        return self.count >= self.limit


# «Ya la creé» sin haber usado ninguna herramienta: los modelos chicos a veces lo dicen. Se detecta y se les hace hacer.
_ASKED = re.compile(r"\b(cre[aá]|hac[eé]|hag(?:as|an|amos)|arm[aá]|quiero (?:hacer|crear|armar|una?)|empiez|dale|vamos|ponete|sum[aáe]|agreg|dar?(?:le|me)? de (?:alta|baja)|d[aá](?:le|me)? de (?:alta|baja)|asign|encarg|pedile|"
                    r"borr[aá]|elimin|sac[aá]|cambi|aprob|rechaz|desbloque|reasign|empez|arranc|import|"
                    r"create|add|remove|delete|assign|approve|change|start)", re.I)
_CLAIMED = re.compile(r"\b(cre[eé]|cread[oa]|sum[eé]|sumad[oa]|asign[eé]|asignad[oa]|mand[eé]|envi[eé]|enviad[oa]|encargu[eé]|cambi[eé]|"
                      r"cambiad[oa]|en marcha|trabajando|arrancad[oa]|arm[eé]|empec[eé]|arranqu[eé]|elimin[eé]|eliminad[oa]|borr[eé]|aprob[eé]|aprobad[oa]|di de (?:alta|baja)|te (?:lleg[oó]|va a llegar|aparece)|"
                      r"created|added|assigned|sent|removed|deleted|approved|changed)(?!\w)", re.I)
# mirar su skill, anotar en su memoria o hacerse una lista no es hacer lo que le pidieron
_ASIDE = ("memory", "skill_view", "skills_list", "todo_list", "lancedb_recall", "lancedb_remember",
          "mcp__hmi__saber_buscar", "mcp__hmi__saber_anotar", "mcp__hmi__programadas")
# «Te armo el rumbo del proyecto», y no lo guardó: vale aunque nadie se lo haya pedido y aunque termine preguntando
_DIRECTION = re.compile(r"\b(arm[oé]|guard[oé]|anot[oé]|dej[oé]|escrib[oí]|actualic[eé]|actualizo|defin[oí])(?!\w)[^.?!\n]{0,30}\brumbo\b", re.I)
_MEMORY = re.compile(r"\b(memoria|record[aá]|acord[aá]te|anot[aá]|memory|remember)", re.I)
# «Voy a crear el proyecto», y termina ahí: nadie lo va a hacer después
_GOING = re.compile(r"\b(?:voy a|vamos a|d[eé]ja?me|dejame|ahora mismo lo|let me|i'?ll|i'?m going to)\s+(?:primero\s+)?"
                    r"(?:crear|armar|asignar|encargar|sumar|revisar|consultar|verificar|mirar|ver|hacer|empezar|arrancar|"
                    r"create|assign|check|look|start|set up)", re.I)
# «ya creé el proyecto», «asigné la primera tarea»: de esto se puede decir aunque nadie lo haya pedido en ese mensaje
_WORK = re.compile(r"(?<!que )\b(?:creé|asigné|encargué|armé|mandé|sumé|created|assigned)\s+(?:\w+\s+){0,3}"
                   r"(?:proyecto|tareas?|agentes?|plan|equipo|project|tasks?|agents?|team)\b", re.I)
# las acciones que fingió entre corchetes en vez de usar la herramienta: [consultar], [crear proyecto] (mood.py)
_FAKED = re.compile(r"\b(?:consult|revis|busc|cre[ae]|asign|verific|escrib|anot|guard|ejecut|llam|us[ae]r|check|search|look|writ)")
_REDO = ("[Control de la HMI: lo que pidió la persona todavía NO está hecho: no se usó ninguna herramienta. "
         "Mirá primero cómo están las cosas de verdad (mcp__hmi__equipo_estado, mcp__hmi__proyectos). Lo que ya esté hecho no lo repitas. Lo que "
         "la persona pidió y falta, hacelo ahora, en este mismo turno, con la herramienta que corresponda (mcp__hmi__…): si ya te dijo que sí, "
         "no vuelvas a preguntar. Después contá en una o dos frases cómo quedó de verdad.]")


def acts(tool: str, asked: str) -> bool:
    """¿Con esa herramienta pudo hacer lo que le pidieron?"""
    return tool not in _ASIDE or bool(_MEMORY.search(asked))


def empty_promise(asked: str, answer: str, used_tools: bool, faked: tuple | list = ()) -> bool:
    """La persona pidió una acción y el agente dijo que la hizo, pero no usó ninguna herramienta."""
    if used_tools:
        return False
    if _DIRECTION.search(answer) or _WORK.search(answer) or any(_FAKED.search(f) for f in faked):
        return True
    if answer.rstrip().endswith("?"):
        return False
    return bool(_ASKED.search(asked) and (_CLAIMED.search(answer) or _GOING.search(answer)))


_MARK = re.compile(r"\x00(\d+)\x00")



def image_prompt() -> str:
    """Lo que se pregunta cuando mandan una foto sola."""
    return T("¿Qué ves en esta imagen?")


async def run_turn(turn: Turn, user_text: str, image: bytes | None = None, prefix: str = "") -> None:
    """prefix: contexto oculto que va antes del mensaje (al retomar una charla de otro canal)."""
    said = user_text                         # lo que escribió la persona, para sus notas (people.learn)
    from . import mcp_server
    from . import voices
    from .runtime import who as _who
    parser = TagParser()
    splitter, reading = SentenceSplitter(), SentenceSplitter()
    made: dict[str, set] = {"voice": set(), "text": set()}
    speech: asyncio.Queue[str | None] = asyncio.Queue()
    cues: list[dict] = []
    faked: list[str] = []
    # El dispositivo que habló recibe los gestos dentro del audio de cada frase,
    # para que el agente principal salte justo cuando lo dice. Los demás, en el momento.
    voiced = turn.origin.tts and voices.available()
    usage = None
    error = None

    async def speaker():
        seq = 0
        while (sentence := await speech.get()) is not None:
            sentence_cues = [cues[int(i)] for i in _MARK.findall(sentence)]
            text = _MARK.sub("", sentence).strip()
            sentence_cues += felt(text, "voice")
            if turn.origin not in hub.clients:
                continue
            audio = await voices.say(text) if text and turn.origin.tts else None
            if audio or sentence_cues:
                await turn.origin.send({"type": "audio", "turn": turn.id, "seq": seq, "text": text,
                                        "cues": sentence_cues,
                                        "data": base64.b64encode(audio).decode() if audio else None})
                seq += 1

    speaker_task = asyncio.create_task(speaker())

    def felt(sentence: str, how: str) -> list[dict]:
        out = []
        for kind, value in feel(sentence):
            if kind == "mood":
                turn.mood = value
            elif value in made[how]:                  # un gesto una sola vez por respuesta
                continue
            else:
                made[how].add(value)
            out.append({"kind": kind, "value": value})
        return out

    async def show(sentences) -> None:
        """Los gestos, para quienes lo leen sin voz (con voz van con el audio de cada frase)."""
        others = [c for c in hub.clients if not (voiced and c is turn.origin)]
        for cue in ([] if voiced and not others else [c for s in sentences for c in felt(_MARK.sub("", s), "text")]):
            await asyncio.gather(*(c.send({"type": "cue", "turn": turn.id, **cue}) for c in others))

    async def emit(segments):
        for kind, value in segments:
            if kind == "text":
                if not turn.text:
                    value = value.lstrip()
                if not value:
                    continue
                turn.text += value
                await hub.broadcast({"type": "delta", "turn": turn.id, "text": value})
                await show(reading.feed(value))
                if voiced:
                    for sentence in splitter.feed(value):
                        speech.put_nowait(sentence)
                continue
            if kind == "stage":                  # una acción fingida: ni se muestra ni se lee
                faked.append(value)
                continue
            cue = {"kind": kind, "value": value}
            if kind == "mood":
                turn.mood = value
            others = [c for c in hub.clients if not (voiced and c is turn.origin)]
            await asyncio.gather(*(c.send({"type": "cue", "turn": turn.id, **cue}) for c in others))
            if voiced:
                cues.append(cue)
                for sentence in splitter.feed(f"\x00{len(cues) - 1}\x00"):
                    speech.put_nowait(sentence)

    last_thinking = 0.0
    t_start = t_first = None
    used_tools = acted = False
    try:
        mcp_server.turn_begin(turn.id, _who()["username"])  # las herramientas MCP del agente principal usan su rol
        if image:
            # La foto se describe acá y se descarta: a Hermes solo le llega el texto.
            await hub.broadcast({"type": "looking", "turn": turn.id})
            question = "" if user_text == image_prompt() else user_text
            summary = await eyes.describe(image, question)
            image = None
            log.info("foto descrita (%d caracteres)", len(summary))
            await hub.broadcast({"type": "photo", "turn": turn.id, "text": summary})
            user_text = photo_message(summary, user_text)
        if prefix:
            user_text = f"{prefix}\n\n{user_text}"
        from . import asked
        asked.hear(_who()["username"], state.session_id, said)
        user_text = speaker_tag(state.session_id) + await _known(state.session_id, said) + user_text
        t_start = time.monotonic()
        guard = LoopGuard()

        async def events():
            # si un corte la dejó frenada, se destraba sola al arrancar Hermes (unblock.py): mandarlo antes lo dejaría en la fila, repetido
            for _ in range(20 if settings.stack else 0):
                if state.session_id not in await asyncio.to_thread(unblock.stuck, settings.hermes_home / "state.db"):
                    break
                await asyncio.sleep(1)
            if settings.stack:                       # las de antes contagian: se sacan primero
                await asyncio.to_thread(retract.pretended, settings.hermes_home / "state.db", state.session_id, True)
            async for ev in hermes.stream_chat(state.session_id, user_text):
                yield ev
            for again in (True, True, False) if settings.stack else ():
                if not empty_promise(said, turn.text, acted, faked):
                    break
                await emit(parser.finish())
                n = await asyncio.to_thread(retract.pretended, settings.hermes_home / "state.db", state.session_id)
                log.warning("turno %s: dijo que lo hizo sin usar herramientas; saco esa respuesta (%d) y se lo pido de nuevo", turn.id, n)
                turn.text = ""
                faked.clear()
                splitter.flush()
                reading.flush()
                while not speech.empty():
                    speech.get_nowait()
                await hub.broadcast({"type": "retract", "turn": turn.id})
                if not again:                # insiste en decir que lo hizo: mejor la verdad que mostrarlo
                    raise HermesStreamError("pretended")
                async for ev in hermes.stream_chat(state.session_id, _REDO):
                    yield ev

        async for ev in events():
            if t_first is None and ev.kind in ("text", "reasoning", "tool"):
                t_first = time.monotonic()
            if ev.kind == "tool":
                used_tools = True
                acted = acted or acts(str(ev.data.get("tool") or ""), said)
            if ev.kind == "id":
                turn.run_id = ev.data
            elif ev.kind == "text":
                await emit(parser.feed(ev.data))
            elif ev.kind == "reasoning":
                now = time.monotonic()
                if now - last_thinking > 1.5:
                    last_thinking = now
                    await hub.broadcast({"type": "thinking", "turn": turn.id})
            elif ev.kind == "tool":
                d = ev.data
                await hub.broadcast({"type": "tool", "turn": turn.id, "id": d.get("toolCallId"),
                                     "tool": d.get("tool"), "label": d.get("label"),
                                     "emoji": d.get("emoji"), "status": d.get("status")})
                if d.get("status") == "completed" and d.get("toolCallId"):
                    asyncio.create_task(push_tool_detail(turn.id, d["toolCallId"], d.get("tool") or ""))
                if d.get("status") == "completed" and guard.completed(d.get("tool") or "", d.get("label") or ""):
                    what = (d.get("label") or d.get("tool") or T("el mismo paso")).strip()[:120]
                    log.warning("turno %s: %s repitió %d veces «%s»: lo corto", turn.id, agents.MAIN, guard.count, what)
                    if turn.run_id:
                        asyncio.create_task(hermes.stop(turn.run_id))
                    error = (T("{0} se trabó repitiendo lo mismo {1} veces seguidas («{2}») y la frené. Si había un "
                               "error, contale qué ves o pedile que pruebe de otra forma.", agents.label(agents.MAIN), guard.count, what))
                    break
            elif ev.kind == "approval":
                d = ev.data
                await hub.broadcast({"type": "approval", "turn": turn.id,
                                     "run_id": d.get("run_id") or turn.run_id,
                                     "command": d.get("command"),
                                     "description": d.get("description") or d.get("pattern_key"),
                                     "choices": d.get("choices") or ["once", "deny"]})
            elif ev.kind == "usage":
                usage = ev.data
        await emit(parser.finish())
        await show(reading.flush())
    except asyncio.CancelledError:
        turn.stopped = True
        if turn.run_id:
            asyncio.create_task(hermes.stop(turn.run_id))
    except VisionError as e:
        log.error("no pude describir la foto: %s", e)
        error = T("No pude ver la foto: {0}.", e)
    except HermesStreamError as e:
        log.error("turno fallido en Hermes: %s", e.message)
        error = (T("Esta conversación quedó a medias por un corte. Empezá una nueva y seguimos ahí.") if e.message == "unknown_execution"
                 else T("{0} dijo que lo hacía, pero no llegó a hacer nada. Pedíselo de nuevo.", agents.label(agents.MAIN)) if e.message == "pretended"
                 else T("{0} no pudo responder: {1}", agents.label(agents.MAIN), e.message))
    except HermesError as e:
        log.error("%s", e)
        error = (T("Hermes rechazó la clave de la HMI.") if e.status in (401, 403)
                 else T("Hermes está ocupado, probá en un momento.") if e.status in (429, 503)
                 else T("Hermes devolvió un error."))
    except httpx.HTTPError as e:
        log.error("Hermes inaccesible: %r", e)
        error = T("No puedo comunicarme con Hermes.")
    finally:
        mcp_server.turn_end(turn.id, cut=turn.stopped or bool(error))
        if not turn.stopped:
            for sentence in splitter.flush():
                speech.put_nowait(sentence)
        else:
            while not speech.empty():
                speech.get_nowait()
        speech.put_nowait(None)
        if not error and not turn.stopped and not turn.text.strip():
            error = T("{0} no respondió nada. Probá de nuevo.", agents.label(agents.MAIN))
        if not error and not turn.stopped:
            try:            # tamaño real de la conversación (el usage del turno suma todas sus llamadas)
                await context_meter.measure(hermes, state, state.session_id)
            except Exception:  # noqa: BLE001 — el medidor nunca corta un turno
                log.exception("no pude medir el contexto")
        hub.turn = None
        sharing.chatting()
        if not error and not turn.stopped:
            from .runtime import who
            asyncio.create_task(_learn_person(who()["username"], said))
        files = media.attachments(turn.text)
        await hub.broadcast({"type": "turn_end", "turn": turn.id, "text": strip_media(turn.text).strip(),
                             "media": files,
                             "mood": turn.mood, "stopped": turn.stopped, "error": error,
                             "context": state.data.get("context", 0),
                             "context_info": context_info(),
                             "stats": turn_stats(t_start, t_first, usage, used_tools) if not error else None})
        if not turn.stopped:
            await speaker_task
        else:
            speaker_task.cancel()


def turn_stats(t_start, t_first, usage, used_tools: bool) -> dict | None:
    """Tiempo hasta el primer token y tokens por segundo de una respuesta (para mostrar debajo).
    Con herramientas la velocidad no se calcula: el tiempo incluye lo que tardaron ellas."""
    if t_start is None or t_first is None:
        return None
    end = time.monotonic()
    tokens = (usage or {}).get("completion_tokens")
    gen = end - t_first
    return {"ttft": round(t_first - t_start, 2), "total": round(end - t_start, 1), "tokens": tokens,
            "tps": round(tokens / gen, 1) if tokens and tokens >= 20 and gen > 0.2 and not used_tools else None,
            "tools": used_tools}


async def push_tool_detail(turn_id: str, call_id: str, tool: str) -> None:
    """Comando + salida de una herramienta recién terminada, para el monitor."""
    for attempt in range(3):
        found = find_call(await hermes.raw_messages(state.session_id), call_id)
        if found and found[2] is not None:
            name, args, result = found
            detail = describe(name, args, result, settings.screenshots_dir)
            await hub.broadcast({"type": "tool_detail", "turn": turn_id, "id": call_id, **detail})
            await memory_event(name, args, result)
            return
        await asyncio.sleep(0.4 * (attempt + 1))
    log.info("sin detalle para la herramienta %s (%s)", tool, call_id)


async def memory_event(tool: str, args: dict, result) -> None:
    """El panel "Memoria" ilumina lo que el agente principal recuerda y se actualiza cuando aprende algo."""
    if tool == "lancedb_recall":
        ids = recalled_ids(result)
        if ids:
            await hub.broadcast({"type": "memory_recall", "query": str(args.get("query") or "")[:200], "ids": ids})
    elif tool in ("lancedb_remember", "lancedb_forget", "memory"):
        await hub.broadcast({"type": "memory_changed"})


async def stop_current_turn(timeout: float = 5) -> None:
    """Cortar la respuesta en curso (si hay) y esperar a que termine de cerrarse."""
    turn = hub.turn
    if not turn or not turn.task or turn.task.done():
        return
    turn.task.cancel()
    await asyncio.wait({turn.task}, timeout=timeout)


_DATA_URL = re.compile(r"data:image/(jpeg|png|webp);base64,([A-Za-z0-9+/=]+)")


def parse_image(value) -> bytes | None:
    """Una captura de la cámara: bytes (frame binario del WebSocket) o data URL (clientes viejos).
    JPEG/PNG/WebP verificado por su contenido, con tope de tamaño."""
    if isinstance(value, str) and value:
        m = _DATA_URL.fullmatch(value)
        if not m or len(m.group(2)) * 3 // 4 > settings.max_image_bytes:
            return None
        try:
            value = base64.b64decode(m.group(2), validate=True)
        except ValueError:
            return None
    if not isinstance(value, (bytes, bytearray)) or not value or len(value) > settings.max_image_bytes:
        return None
    return bytes(value) if image_mime(value) else None


def shot_id(value) -> str | None:
    return value if isinstance(value, str) and re.fullmatch(r"[\w-]{1,40}", value) else None


async def start_turn(client: Client, text: str, source: str, image: bytes | None = None,
                     shot: str | None = None) -> None:
    """shot: id que el teléfono le puso a su foto; con eso la muestra él mismo (no vuelve por la red)."""
    text = text.strip()[: settings.max_text_chars]
    if not text and image:
        text = image_prompt()
    if not text:
        return
    from . import main_model
    if settings.stack and await asyncio.to_thread(main_model.missing):      # sin modelo no hay quién conteste: que diga qué falta
        if source != "notice":
            await client.send({"type": "need_model", "text": text})
        return
    if hub.turn:
        if source != "notice":
            await client.send({"type": "error", "message": T("{0} todavía está respondiendo.", agents.label(agents.MAIN))})
        return
    turn = Turn(id=secrets.token_hex(6), origin=client)
    hub.turn = turn
    sharing.chatting()
    try:
        await ensure_current_session()
    except (HermesError, httpx.HTTPError) as e:
        log.error("no pude preparar la sesión: %s", e)
        hub.turn = None
        await client.send({"type": "error", "message": T("No puedo comunicarme con Hermes.")})
        return
    await hub.broadcast({"type": "user_message", "turn": turn.id, "text": text,
                         "source": source, "ts": time.time(), "image": bool(image),
                         "shot": shot if image else None})
    await hub.broadcast({"type": "turn_start", "turn": turn.id})
    # Al retomar una charla de otro canal, el primer mensaje lleva su contexto (no se muestra).
    context = state.data.get("pending_context") or ""
    if context:
        state.update(pending_context=None)
    # Lo que pasó en el equipo desde el último mensaje (tareas terminadas, solicitudes resueltas…):
    # solo al agente principal, que es la que coordina.
    news = news_context(await asyncio.to_thread(take_news))
    if source == "notice":
        news = ""                    # el aviso ya trae las novedades: no repetirlas
    if news:
        context = f"{context}\n\n{news}" if context else news
    # el estado del equipo armado por código (al empezar y cuando cambia)
    from . import brief
    state_now = await asyncio.to_thread(brief.context_for, state.session_id)
    if state_now:
        context = f"{state_now}\n{context}" if context else state_now
    turn.task = asyncio.create_task(run_turn(turn, text, image, context))
    turn.task.add_done_callback(lambda _: asyncio.create_task(push_session_info(delay=4)))

