"""Conversaciones de Hermes: listado, historial, cambio de sesión y retomar charlas de otros canales."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import time

import httpx

from .i18n import T
from .config import settings
from .hermes import HermesError, split_image_note
from .vision import split_photo
from .monitor import describe
from .mood import last_mood, strip_tags
from .media import strip_media
from .runtime import hermes, hub, media, state

log = logging.getLogger("hmi")

SOURCE_LABELS = {"api_server": "HMI", "telegram": "Telegram", "cli": "Terminal", "discord": "Discord",
                 "signal": "Signal", "whatsapp": "WhatsApp"}


HIDDEN_SOURCES = {"cron", "kanban"}     # kanban: sesiones de un subagente trabajando una tarea


_RESUME_BLOCK = re.compile(r"^\[Contexto para vos, no lo repitas:.*?\]\s*", re.DOTALL)

# Lo que la HMI le cuenta al agente antes de cada mensaje: quién habla, sus notas, cómo está el equipo y las novedades
_CONTEXT_BLOCKS = re.compile(r"^(?:\[(?:Habla [^\n]*\([\w.-]+\) ·|De [^\n]*todavía no tenés notas\.|Lo que sabés de [^\n]*\([\w.-]+\):|"
                             r"Estado del equipo ahora \(|Novedades del equipo desde el último mensaje|Control de la HMI:)[\s\S]*?\][ \t]*(?:\n+|$))+")

# Encabezado que el gateway de Telegram agrega a cada mensaje (metadatos, no lo que escribiste)
_GATEWAY_ORIGIN = re.compile(r"^Gateway message origin \(JSON data.*?\}\s*(?:Do not guess.*?insufficient\.)?\s*", re.DOTALL)



def clean_user_text(text: str) -> str:
    """Los audios de Telegram llegan como '{"text": "..."}' (a veces entre comillas): mostrar solo el texto."""
    raw = _GATEWAY_ORIGIN.sub("", _CONTEXT_BLOCKS.sub("", _RESUME_BLOCK.sub("", text))).strip()
    candidate = raw[1:] if raw.startswith('"{') else raw
    if candidate.endswith('}"'):
        candidate = candidate[:-1]
    if candidate.startswith('{"text"'):
        try:
            return str(json.loads(candidate).get("text", "")).strip() or raw
        except ValueError:
            return re.sub(r'^\{"text":\s*"\s*', "", candidate).rstrip('"}').strip()
    return raw


def session_summary(sess: dict) -> dict:
    source = sess.get("source") or ""
    preview = re.sub(r"\s+", " ", strip_tags(clean_user_text(sess.get("preview") or ""))).strip()
    return {"id": sess["id"], "title": (sess.get("title") or "").strip() or T("Conversación sin título"),
            "preview": preview[:120], "source": source, "label": SOURCE_LABELS.get(source, source or "?"),
            "own": source == "api_server", "count": sess.get("message_count") or 0,
            "ended": bool(sess.get("ended_at")), "active": False,
            "last_active": sess.get("last_active") or sess.get("started_at"),
            "current": sess["id"] == state.session_id}


async def session_list() -> list[dict]:
    rows = [session_summary(x) for x in await hermes.list_sessions()
            if (x.get("source") or "") not in HIDDEN_SOURCES and not x.get("hidden")]
    rows.sort(key=lambda x: x["last_active"] or 0, reverse=True)
    # La charla más reciente y abierta de cada canal externo es la que ese canal está usando.
    seen = set()
    for x in rows:
        if not x["own"] and not x["ended"] and x["source"] not in seen:
            seen.add(x["source"])
            x["active"] = True
    return rows


async def current_session() -> dict:
    sess = await hermes.get_session(state.session_id)
    if not sess:
        return {"id": state.session_id, "title": T("Conversación nueva"), "source": "api_server", "label": "HMI",
                "own": True, "count": 0, "preview": "", "last_active": None, "current": True}
    return session_summary(sess)


async def push_session_info(delay: float = 0) -> None:
    """Hermes titula sola la conversación después del primer intercambio: avisar a los dispositivos."""
    if delay:
        await asyncio.sleep(delay)
    resumed = state.data.get("resume_title")
    if resumed and await hermes.get_session(state.session_id):
        state.update(resume_title=None)
        await hermes.rename_session(state.session_id, f"{resumed} (retomada)"[:80])
    await hub.broadcast({"type": "session_info", "session": await current_session()})


async def switch_session(session_id: str, history: list[dict], **extra) -> None:
    try:
        await hermes.ensure_session(session_id)
    except (HermesError, httpx.HTTPError) as e:
        log.warning("no pude crear la sesión %s todavía: %s", session_id, e)
    state.update(session_id=session_id, context=0, context_tokens=0, pending_context=extra.pop("pending_context", None),
                 resume_title=extra.pop("resume_title", None))
    await hub.broadcast({"type": "switched", "session": await current_session(), "history": history,
                         "context": 0, **extra})
    if history:                 # charla que ya existía: medir cuánto ocupa (sin frenar el cambio)
        asyncio.create_task(push_context(session_id))


async def push_context(session_id: str) -> None:
    from . import context_meter
    try:
        info = await context_meter.measure(hermes, state, session_id)
    except Exception:  # noqa: BLE001
        log.exception("no pude medir el contexto")
        return
    if info and state.session_id == session_id:
        await hub.broadcast({"type": "context", **info})


async def clear_current_session(client) -> bool:
    """Borra en Hermes la conversación actual (si existe) y sigue en una nueva, vacía."""
    sid = state.session_id
    if await hermes.get_session(sid):
        if not await hermes.delete_session(sid):
            await client.send({"type": "error", "message": T("No pude borrar la conversación.")})
            return False
        log.info("conversación borrada: %s (actual)", sid)
        await client.send({"type": "deleted", "id": sid})
    await switch_session(new_session_id(), [])
    return True


async def delete_inactive(scope: str) -> tuple[int, int]:
    """Borra de una vez las conversaciones que no se están usando: en la HMI todas menos la actual;
    en Telegram y otros, todas menos la charla activa de cada canal. Devuelve (borradas, fallidas)."""
    own = scope == "own"
    targets = [x["id"] for x in await session_list()
               if x["own"] == own and not x["current"] and not x["active"]]
    ok = 0
    for sid in targets:
        if await hermes.delete_session(sid):
            ok += 1
    log.info("borradas %d conversaciones inactivas (%s), %d fallaron", ok, scope, len(targets) - ok)
    return ok, len(targets) - ok


def agent_info() -> dict:
    from . import agents
    name = state.data.get("agent") or agents.MAIN
    return {"id": name, "name": agents.label(name), "main": name == agents.MAIN}


async def apply_agent(name: str) -> None:
    """Apunta el cliente de Hermes y la voz al agente (al arrancar y al cambiar)."""
    from . import agents, voices
    from .runtime import tts
    if name != agents.MAIN:
        key = await asyncio.to_thread(agents.key_for, name)
        hermes.use_agent(name, agents.url_for(name), key)
    else:
        hermes.use_agent(name)
    v = voices.backup(name)                   # la de Piper queda lista (si habla con un servicio, es su respaldo)
    path = voices.installed().get(v["key"])
    if path:
        tts.use(path, v["speaker"])


async def switch_agent(name: str) -> None:
    """Pasar a hablar con otro agente: guarda la conversación del actual y retoma la última del nuevo."""
    from . import agents
    cur = state.data.get("agent") or agents.MAIN
    sessions = dict(state.data.get("agent_sessions") or {})
    sessions[cur] = state.session_id
    await apply_agent(name)
    sid = sessions.get(name) or new_session_id()
    state.update(agent=name, agent_sessions=sessions)
    history = await conversation_history(sid) if await hermes.get_session(sid) else []
    log.info("agente: %s → %s (conversación %s)", cur, name, sid)
    await switch_session(sid, history, agent=agent_info())


async def restore_agent() -> None:
    """Al arrancar: volver al agente con el que se estaba hablando (o al agente principal si ya no existe)."""
    from . import agents
    name = state.data.get("agent") or agents.MAIN
    if name != agents.MAIN and not await asyncio.to_thread(agents.exists, name):
        log.warning("agente %s ya no existe: vuelvo al agente principal", name)
        sessions = dict(state.data.get("agent_sessions") or {})
        sessions.pop(name, None)
        state.update(agent=agents.MAIN, agent_sessions=sessions,
                     session_id=sessions.get(agents.MAIN) or new_session_id())
        name = agents.MAIN
    await apply_agent(name)


def new_session_id() -> str:
    return time.strftime("hmi-%Y%m%d-%H%M%S-") + secrets.token_hex(2)


async def ensure_current_session() -> None:
    """La sesión de la HMI tiene que existir en Hermes. Si Hermes la borró (su id no se puede
    reusar), seguir en una nueva y avisar a los dispositivos."""
    if await hermes.ensure_session(state.session_id):
        return
    old = state.session_id
    sid = new_session_id()
    if not await hermes.ensure_session(sid):
        raise HermesError(409, T("no pude crear la sesión {0}", sid))
    log.warning("la sesión %s ya no existe en Hermes; sigo en %s", old, sid)
    keep = {k: state.data.get(k) for k in ("pending_context", "resume_title")}
    state.update(session_id=sid, context=0, context_tokens=0, **keep)
    await hub.broadcast({"type": "switched", "session": await current_session(), "history": [],
                         "context": 0, "notice": T("La conversación anterior ya no existe en Hermes: empecé una nueva.")})


def resume_context(sess: dict, items: list[dict]) -> str:
    label = SOURCE_LABELS.get(sess.get("source") or "", "otro canal")
    lines, total = [], 0
    for m in reversed(items):
        who = "Usuario" if m["role"] == "user" else "Vos"
        text = re.sub(r"\s+", " ", strip_tags(m["text"])).strip()[:400]
        total += len(text)
        if total > 6000:
            break
        lines.append(f"{who}: {text}")
    transcript = "\n".join(reversed(lines))
    return (f"[Contexto para vos, no lo repitas: quiere retomar acá la conversación "
            f"«{sess.get('title') or 'sin título'}» que tuvieron por {label}. Estos fueron sus últimos mensajes:\n"
            f"{transcript}\nSeguí desde ahí con naturalidad.]")


def _clip_detail(detail: dict, n: int = 1500) -> dict:
    for key in ("output", "text"):
        if isinstance(detail.get(key), str) and len(detail[key]) > n:
            detail[key] = detail[key][: n - 1] + "…"
    return detail


async def conversation_history(session_id: str, limit: int = 80) -> list[dict]:
    """Historial para mostrar: cada respuesta del agente principal junta su texto y las herramientas que usó
    (así el monitor de respuestas viejas se puede volver a abrir después de recargar)."""
    out: list[dict] = []
    cur: dict | None = None
    for m in await hermes.raw_messages(session_id):
        role, content = m.get("role"), m.get("content")
        if role == "user":
            if isinstance(content, str) and content.startswith("[Control de la HMI:"):
                continue                       # lo pidió la HMI, no la persona: sigue la misma respuesta
            if isinstance(content, str) and content.strip():
                text, image = split_image_note(content)
                text, photo = split_photo(text)
                item = {"role": "user", "text": clean_user_text(text), "ts": m.get("timestamp")}
                if image or photo:
                    item["image"] = True
                if photo:
                    item["photo"] = photo
                out.append(item)
            cur = None
        elif role == "assistant":
            if cur is None:
                cur = {"role": "assistant", "text": "", "ts": m.get("timestamp"), "tools": [], "_calls": {}}
                out.append(cur)
            if isinstance(content, str) and content.strip():
                cur["text"] += ("\n\n" if cur["text"] else "") + content.strip()
                cur["ts"] = m.get("timestamp")
            for call in m.get("tool_calls") or []:
                fn = call.get("function") or {}
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except ValueError:
                    args = {}
                cur["_calls"][call.get("id") or call.get("call_id")] = (fn.get("name") or "", args if isinstance(args, dict) else {})
        elif role == "tool" and cur is not None:
            call = cur["_calls"].get(m.get("tool_call_id"))
            if call and len(cur["tools"]) < 12:
                detail = describe(call[0], call[1], content, settings.screenshots_dir)
                cur["tools"].append(_clip_detail({"id": m.get("tool_call_id"), "status": "completed", **detail}))
    result = []
    for x in out:
        if x["role"] == "assistant":
            x.pop("_calls", None)
            x["mood"] = last_mood(x["text"])
            # Adjuntos ("MEDIA:/ruta"): se muestran como archivo debajo del mensaje, también al recargar.
            # "[[audio_as_voice]]" es una marca interna de Telegram.
            text = strip_tags(x["text"]).replace("[[audio_as_voice]]", "")
            files = media.attachments(text)
            if files:
                x["media"] = files
            x["text"] = strip_media(text)
            if not x["text"] and not x["tools"] and not files:
                continue
        result.append(x)
    return result[-limit:]


def history_payload(items: list[dict]) -> list[dict]:
    out = []
    for m in items:
        text = clean_user_text(m["text"]) if m["role"] == "user" else m["text"]
        mood, files = None, []
        if m["role"] == "assistant":
            mood = last_mood(text)
            files = media.attachments(text)          # archivos adjuntos (MEDIA:/ruta)
            text = strip_media(strip_tags(text)).strip()
        item = {"role": m["role"], "text": text, "ts": m.get("ts"), "mood": mood}
        if files:
            item["media"] = files
        out.append(item)
    return out

