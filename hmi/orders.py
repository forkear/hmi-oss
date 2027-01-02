"""Lo que pide la pantalla por el WebSocket: cada pedido (msg["type"]) y quién lo atiende.

Hay tres tablas: IN_ORDER (se espera a que termine antes de leer el pedido siguiente), LATER (sigue por su lado y contesta cuando puede)
y BY_START (lo mismo, para una familia de pedidos que empiezan igual). Un pedido nuevo es un renglón en una de ellas, y su permiso en users.py.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re

from . import app
from .conversations import (HIDDEN_SOURCES, clear_current_session, current_session, push_context, push_session_info, resume_context,
                            session_list)
from .conversations import delete_inactive as delete_those_inactive
from .i18n import T
from .memory import start_context
from .runtime import context_info, pending_results
from .speech import handle_audio, handle_voice
from .turn import parse_image, shot_id

log = logging.getLogger("hmi")


async def _busy(client) -> bool:
    """Está contestando: no se puede cambiar de conversación. Se lo avisa."""
    if app.hub.turn:
        await client.send({"type": "error", "message": T("Esperá a que termine de responder.")})
    return bool(app.hub.turn)


def _text(msg: dict, key: str, most: int = 200) -> str:
    return str(msg.get(key) or "")[:most]


async def hello(client, _kind, msg) -> None:
    """Se conectó un dispositivo: todo lo que necesita para mostrar la portada."""
    client.tts = bool(msg.get("tts"))
    client.device = _text(msg, "device", 40)
    vp = msg.get("viewport")
    if isinstance(vp, dict):      # diagnóstico de pantalla (app instalada en el teléfono)
        log.info("pantalla del dispositivo: %s", json.dumps(vp, separators=(",", ":"))[:600])
    history = await app.conversation_history(app.state.session_id)
    await client.send({"type": "ready", "history": history, "build": app.BUILD,
                       "busy": app.hub.turn is not None,
                       "hermes": await app.hermes.health(),
                       "context": app.state.data.get("context", 0),
                       "context_info": context_info(),
                       "voice": app.voices.available(),
                       "session": await current_session(),
                       "agent": app.agent_info(),
                       "main_name": app.identity.main_name()})
    if app.hub.turn is None:          # medida fresca (la guardada puede venir de antes de un reinicio)
        asyncio.create_task(push_context(app.state.session_id))
    if app.users_allowed(client.role, "app_update"):
        await client.send({"type": "app_update", **await asyncio.to_thread(app.app_update.state),
                           "hermes": await asyncio.to_thread(app.app_update.hermes), "all": await asyncio.to_thread(app.update_all.running)})
    await client.send(await app.setup_state(client))
    reqs = await app.requests_payload()
    await client.send(reqs)
    await client.send(app.team_summary(await asyncio.to_thread(app.team.tasks),
                                   sum(r["status"] == "pending" for r in reqs["items"])))
    for late in pending_results(client):
        await client.send(late)


async def team_notify(_client, _kind, msg) -> None:
    mode = str(msg.get("mode") or "")
    if mode in app.NOTIFY_MODES:
        app.state.update(team_notify=mode)
        log.info("equipo: avisos → %s", mode)
        await app.hub.broadcast(await asyncio.to_thread(app.team.message))


def device_settings(client, _kind, msg) -> None:
    client.tts = bool(msg.get("tts"))


async def chat(client, _kind, msg) -> None:
    await app.start_turn(client, str(msg.get("text") or ""), "text", parse_image(msg.get("image")),
                     shot_id(msg.get("shot")))


def stop(_client, _kind, _msg) -> None:
    if app.hub.turn and app.hub.turn.task:
        app.hub.turn.task.cancel()


async def approve(_client, _kind, msg) -> None:
    choice = str(msg.get("choice"))
    if choice in ("once", "session", "always", "deny") and msg.get("run_id"):
        ok, reason = await app.hermes.approve(str(msg["run_id"])[:200], choice)
        await app.hub.broadcast({"type": "approval_done", "run_id": msg["run_id"],
                             "choice": choice, "ok": ok, "error": reason or None})


async def speak(client, _kind, msg) -> None:
    text = str(msg.get("text") or "")[: app.settings.max_text_chars]
    audio = await app.voices.say(text)
    await client.send({"type": "speech", "id": msg.get("id"),
                       "data": base64.b64encode(audio).decode() if audio else None})


async def new_session(client, _kind, _msg) -> None:
    if await _busy(client):
        return
    await app.switch_session(app.new_session_id(), [])


async def clear_session(client, _kind, _msg) -> None:
    """"Borrar esta conversación": la actual se borra en Hermes (transcripción, imágenes) y se sigue en una nueva. Decide el servidor: el contador del cliente puede estar atrasado."""
    if await _busy(client):
        return
    await clear_current_session(client)


async def delete_inactive(client, _kind, msg) -> None:
    if await _busy(client):
        return
    scope = "own" if msg.get("scope") == "own" else "other"
    done, failed = await delete_those_inactive(scope)
    await client.send({"type": "deleted_many", "count": done, "failed": failed})
    await client.send({"type": "sessions", "items": await session_list()})


async def sessions(client, _kind, _msg) -> None:
    await client.send({"type": "sessions", "items": await session_list()})


async def one_session(client, kind, msg) -> None:
    """Abrir, retomar, renombrar o borrar una conversación."""
    sid = _text(msg, "id")
    sess = await app.hermes.get_session(sid) if sid else None
    if not sess:
        await client.send({"type": "error", "message": T("No encontré esa conversación.")})
        return
    if app.hub.turn and kind != "rename_session":
        await client.send({"type": "error", "message": T("Esperá a que termine de responder.")})
        return
    if kind == "open_session":
        history = await app.conversation_history(sid)
        if sess.get("source") == "api_server":
            await app.switch_session(sid, history)
        else:   # otros canales: solo lectura, para no cortarles el hilo
            summary = next((x for x in await session_list() if x["id"] == sid), app.session_summary(sess))
            await client.send({"type": "preview", "session": summary, "history": history})
    elif kind == "resume_session":
        items = await app.hermes.history(sid, limit=40)
        await app.switch_session(app.new_session_id(), [],
                             pending_context=resume_context(sess, items),
                             resume_title=app.session_summary(sess)["title"],
                             resumed={"title": app.session_summary(sess)["title"],
                                      "label": app.session_summary(sess)["label"]},
                             previous=app.history_payload(items[-10:]))
    elif kind == "rename_session":
        title = re.sub(r"\s+", " ", str(msg.get("title") or "")).strip()[:80]
        if title and await app.hermes.rename_session(sid, title) and sid == app.state.session_id:
            await push_session_info()
    elif kind == "delete_session":
        if sess.get("source") in HIDDEN_SOURCES:
            return
        if not await app.hermes.delete_session(sid):
            await client.send({"type": "error", "message": T("No pude borrar la conversación.")})
            return
        log.info("conversación borrada: %s (%s)", sid, sess.get("source"))
        await client.send({"type": "deleted", "id": sid})
        if sid == app.state.session_id:
            await app.switch_session(app.new_session_id(), [])
    await client.send({"type": "sessions", "items": await session_list()})


async def ping(client, _kind, _msg) -> None:
    await client.send({"type": "pong"})


async def system_config(client, _kind, _msg) -> None:
    await client.send({"type": "system_config", "text": await asyncio.to_thread(app.system.config_text)})


def memory_forget(client, _kind, msg) -> None:
    traces = msg.get("traces") if isinstance(msg.get("traces"), list) else []
    asyncio.create_task(app.memory_forget(client, _text(msg, "id"),
                                      [str(t)[:100] for t in traces[:50]]))


async def memory_trash(client, _kind, _msg) -> None:
    await client.send({"type": "memory_trash", "items": await asyncio.to_thread(app.forgetter.listing)})


async def memory_start(client, kind, msg) -> None:
    """Conversación nueva a partir de un recuerdo: el texto lo busca el servidor (no se confía en lo que mande el cliente) y va como contexto oculto del primer mensaje."""
    if await _busy(client):
        return
    try:
        found = await app.memory.node(_text(msg, "id"))
    except (app.MemoryUnavailable, OSError, ValueError, RuntimeError) as e:
        log.warning("memoria: %s", e)
        found = None
    if not found:
        await client.send({"type": "error", "message": T("No encontré ese recuerdo.")})
        return
    node, related = found
    await app.switch_session(app.new_session_id(), [], pending_context=start_context(node, related),
                         memory={"label": node["label"], "text": node["text"][:600],
                                 "group": node["group"], "kind": node["kind"]})


def pulse_watch(client, _kind, msg) -> None:
    app.watch_pulse(client, bool(msg.get("on")))


def team_watch(client, _kind, msg) -> None:
    app.watch_task(client, _text(msg, "id", 60) if msg.get("on") else "")


async def task_detail(client, _kind, msg) -> None:
    tid = _text(msg, "id", 60)
    await client.send({"type": "team_task_detail", "id": tid,
                       "task": await asyncio.to_thread(app.team.task_detail, tid)})


async def project_detail(client, _kind, msg) -> None:
    slug = _text(msg, "slug", 60)
    await client.send({"type": "team_project_detail", "slug": slug,
                       "project": await asyncio.to_thread(app.projects.detail, slug)})


async def terminal_keys(client, kind, msg) -> None:
    """Van en orden: son teclas."""
    await app.terminal.handle(client, kind, msg)


async def agent_voice(client, _kind, msg) -> None:
    await app.set_agent_voice(client, _text(msg, "agent", 40), _text(msg, "key"), msg.get("speaker"))


async def help_docs(client, _kind, _msg) -> None:
    """Más → Ayuda: las guías del proyecto que puede leer su rol."""
    from . import help as help_docs
    lang = app.ui_lang(client.user)
    await client.send({"type": "help", "docs": await asyncio.to_thread(help_docs.docs, client.role, lang),
                       "manual": help_docs.manual(lang) is not None})


async def ui_lang(client, _kind, msg) -> None:
    await app.set_ui_lang(client, _text(msg, "lang", 6))


async def speech_lang(client, _kind, msg) -> None:
    await app.set_speech_lang(client, _text(msg, "lang", 6))


async def voice_delete(client, _kind, msg) -> None:
    try:
        app.voices.remove(str(msg.get("key") or ""))
    except app.voices.VoiceError as e:
        await client.send({"type": "error", "message": T("No pude borrar la voz: {0}.", e)})
    asyncio.create_task(app.send_voices(client))


async def restart_gateway(client, _kind, _msg) -> None:
    if app.hub.turn:
        await client.send({"type": "error", "message": T("Esperá a que {0} termine de responder.", app.agents.label(app.agents.MAIN))})
        return
    asyncio.create_task(app.restart_gateway(client))


IN_ORDER = {
    "hello": hello,
    "team_notify": team_notify,
    "settings": device_settings,
    "chat": chat,
    "stop": stop,
    "approve": approve,
    "speak": speak,
    "new_session": new_session,
    "clear_session": clear_session,
    "delete_inactive": delete_inactive,
    "sessions": sessions,
    "open_session": one_session, "resume_session": one_session, "rename_session": one_session, "delete_session": one_session,
    "ping": ping,
    "system_config": system_config,
    "memory_forget": memory_forget,
    "memory_trash": memory_trash,
    "memory_start": memory_start,
    "pulse_watch": pulse_watch,
    "team_watch": team_watch,
    "team_task_detail": task_detail,
    "team_project_detail": project_detail,
    "term_in": terminal_keys, "term_leave": terminal_keys, "term_size": terminal_keys,
    "agent_voice": agent_voice,
    "help": help_docs,
    "ui_lang": ui_lang,
    "speech_lang": speech_lang,
    "voice_delete": voice_delete,
    "restart_gateway": restart_gateway,
}

LATER = {
    **dict.fromkeys(("push_key", "push_subscribe", "push_unsubscribe"),
                    lambda client, kind, msg: app.push_action(client, kind, msg)),
    **dict.fromkeys(("users", "user_add", "user_role", "user_remove", "user_password", "me_password", "me_start", "me_note_forget", "tfa_begin", "tfa_on", "tfa_off", "mcp_key_new", "mcp_key_revoke"),
                    lambda client, kind, msg: app.users_action(client, kind, msg)),
    "audio": lambda client, kind, msg: handle_audio(client, msg),
    "voice": lambda client, kind, msg: handle_voice(client, msg),
    "task_draft": lambda client, kind, msg: app.draft_task(client, msg),
    "project_draft": lambda client, kind, msg: app.draft_project(client, msg),
    "system": lambda client, kind, msg: app.send_system(client),
    "versions": lambda client, kind, msg: app.send_versions(client, bool(msg.get("check"))),
    "app_update": lambda client, kind, msg: app.update_app(client),
    "update_all": lambda client, kind, msg: app.update_everything(client),
    **dict.fromkeys(("hermes_update", "hermes_revert"),
                    lambda client, kind, msg: app.update_app(client, "hermes" if kind == "hermes_update" else "hermes-volver")),
    **dict.fromkeys(("syndicoder_update", "syndicoder_revert"),
                    lambda client, kind, msg: app.update_app(client, "syndicoder" if kind == "syndicoder_update" else "syndicoder-volver")),
    **dict.fromkeys(("opencode_update", "opencode_revert"),
                    lambda client, kind, msg: app.change_opencode(client, kind)),
    "system_clean": lambda client, kind, msg: app.clean_disk(client, bool(msg.get("run"))),
    "model_test": lambda client, kind, msg: app.test_model(client, _text(msg, "url", 300), _text(msg, "model", 300)),
    "main_model": lambda client, kind, msg: app.set_main_model(client, _text(msg, "url", 300), _text(msg, "model", 300)),
    "main_name": lambda client, kind, msg: app.set_main_name(client, _text(msg, "name")),
    "team_spread": lambda client, kind, msg: app.spread_team(client),
    "memory_add": lambda client, kind, msg: app.memory_add(client, _text(msg, "text", 1200)),
    "memory_graph": lambda client, kind, msg: app.send_memory_graph(client),
    "memory_search": lambda client, kind, msg: app.memory_search(client, str(msg.get("q") or "")),
    "memory_traces": lambda client, kind, msg: app.memory_traces(client, _text(msg, "id")),
    "memory_restore": lambda client, kind, msg: app.memory_restore(client, _text(msg, "id", 100)),
    **dict.fromkeys(("guideline", "guideline_set", "guideline_draft"),
                    lambda client, kind, msg: app.guideline(client, kind, msg)),
    **dict.fromkeys(("project_rumbo_set", "rumbo_draft"),
                    lambda client, kind, msg: app.project_rumbo(client, kind, msg)),
    "summarize_session": lambda client, kind, msg: app.summarize_and_continue(client),
    "team": lambda client, kind, msg: app.send_team(client, _text(msg, "have", 40)),
    **dict.fromkeys(("team_create", "team_delete", "team_restore", "team_purge", "team_assign", "team_task", "team_queue", "team_request", "team_project", "team_project_action", "team_role"),
                    lambda client, kind, msg: app.team_do(client, kind, msg)),
    "team_start": lambda client, kind, msg: app.start_team(client, msg),
    **dict.fromkeys(("team_context", "team_context_set", "syndicoder_set"),
                    lambda client, kind, msg: app.team_tuning(client, kind, msg)),
    "usage": lambda client, kind, msg: app.send_usage(client, msg),
    "team_stats": lambda client, kind, msg: app.send_team_stats(client, msg),
    "model_log": lambda client, kind, msg: app.send_model_log(client, msg),
    **dict.fromkeys(("agent_effort", "agent_effort_set"),
                    lambda client, kind, msg: app.agent_effort(client, kind, msg)),
    **dict.fromkeys(("nodes", "node_check", "node_add", "node_declare", "node_remove", "node_eyes", "node_rename", "node_load", "node_sharing"),
                    lambda client, kind, msg: app.nodes_action(client, kind, msg)),
    **dict.fromkeys(("preview_open", "preview_start", "preview_stop", "preview_logs", "project_tree", "project_file", "project_diff", "project_photo"),
                    lambda client, kind, msg: app.project_view(client, kind, msg)),
    **dict.fromkeys(("casa", "casa_open", "casa_share", "casa_do", "casa_connect"),
                    lambda client, kind, msg: app.casa_view(client, kind, msg)),
    **dict.fromkeys(("know", "know_find", "know_set", "know_state"),
                    lambda client, kind, msg: app.know_view(client, kind, msg)),
    **dict.fromkeys(("timed", "timed_set"),
                    lambda client, kind, msg: app.timed_view(client, kind, msg)),
    **dict.fromkeys(("backups", "backups_set", "backups_now", "backups_look", "backups_recover"),
                    lambda client, kind, msg: app.backups_view(client, kind, msg)),
    **dict.fromkeys(("local_model", "local_find", "local_set", "local_remove"),
                    lambda client, kind, msg: app.local_view(client, kind, msg)),
    **dict.fromkeys(("project_ai", "project_ai_set"),
                    lambda client, kind, msg: app.ai_view(client, kind, msg)),
    **dict.fromkeys(("bases", "base_look"),
                    lambda client, kind, msg: app.bases_view(client, kind, msg)),
    **dict.fromkeys(("machine", "machine_do"),
                    lambda client, kind, msg: app.machine_view(client, kind, msg)),
    "term_who": lambda client, kind, msg: app.terminal_who(client, _text(msg, "who", 10)),
    "lang_install": lambda client, kind, msg: app.install_language(app.languages.clean(msg.get("lang"))),
    "skills": lambda client, kind, msg: app.skills_action(client, kind, msg),
    **dict.fromkeys(("styles", "styles_web", "style_install", "style_remove", "style_default"),
                    lambda client, kind, msg: app.styles_view(client, kind, msg)),
    **dict.fromkeys(("services", "service_limit"),
                    lambda client, kind, msg: app.services_info(client, kind, msg)),
    "opencode": lambda client, kind, msg: app.send_opencode(client, refresh=bool(msg.get("refresh"))),
    "opencode_model": lambda client, kind, msg: app.opencode_model(client, _text(msg, "model")),
    "opencode_test": lambda client, kind, msg: app.opencode_test(client, _text(msg, "model")),
    **dict.fromkeys(("opencode_probe", "opencode_server_add", "opencode_server_remove", "agent_opencode", "agent_coder", "opencode_account_add", "opencode_account_remove"),
                    lambda client, kind, msg: app.opencode_servers(client, kind, msg)),
    "voices": lambda client, kind, msg: app.send_voices(client),
    "voice_demo": lambda client, kind, msg: app.voice_demo(client, _text(msg, "key"), msg.get("speaker")),
    **dict.fromkeys(("vision_test", "vision_save"),
                    lambda client, kind, msg: app.vision_model(client, kind, msg)),
    **dict.fromkeys(("stt_test", "stt_save"),
                    lambda client, kind, msg: app.stt_server(client, kind, msg)),
    "voice_download": lambda client, kind, msg: app.download_voice(client, str(msg.get("key") or "")),
}

BY_START = {
    "meeting_": lambda client, kind, msg: app.meeting_live.handle(client, kind, msg),
    "term_": lambda client, kind, msg: app.terminal.handle(client, kind, msg),
    "skill_": lambda client, kind, msg: app.skills_action(client, kind, msg),
    "import_": lambda client, kind, msg: app.project_importing(client, kind, msg),
    "voice_service_": lambda client, kind, msg: app.voice_service(client, kind, msg),
}


async def handle(client, kind: str, msg: dict) -> None:
    """Atiende un pedido que su rol ya tiene permitido. Uno que no existe no hace nada."""
    if first := IN_ORDER.get(kind):
        got = first(client, kind, msg)
        if got is not None:
            await got
        return
    later = LATER.get(kind) or next((fn for start, fn in BY_START.items() if kind.startswith(start)), None)
    if later:
        asyncio.create_task(later(client, kind, msg))
