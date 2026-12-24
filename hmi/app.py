"""App FastAPI: login, WebSocket de conversación y archivos estáticos.

  runtime.py        servicios y estado compartido
  conversations.py  sesiones de Hermes (listar, abrir, retomar, borrar)
  turn.py           un turno: streaming de Hermes → chat, gestos y voz
  speech.py         audio entrante e interrupciones
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import mimetypes
import os
import re
import subprocess
import time
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .i18n import T
from .auth import COOKIE_NAME
from .config import settings
from .conversations import (HIDDEN_SOURCES, clear_current_session, conversation_history, current_session, delete_inactive, history_payload,
                            new_session_id, push_context, push_session_info, resume_context, session_list,
                            session_summary, switch_session, agent_info, restore_agent, switch_agent)
from urllib.parse import quote

from .forget import ForgetError
from .memory import MemoryUnavailable, start_context
from .media import serve_headers
from .runtime import (Client, context_info, current_user, forgetter, health, hermes, hub, limiter, media, memory, owner_name,
                      passwords, sessions, state, stt, tts, users, vision, watch_health, who)
from .users import ROLES, UserError, allowed as users_allowed, table as perm_table
from . import agents, app_update, flows, hearing, i18n, identity, live, members, meeting_live, meeting_schedule, rumbo, summarize, preview, prereview, pulse, project_import, project_memory, projects, sandbox, system, team, team_actions, team_requests, versions, voice_services, voices
from .speech import handle_audio, handle_voice, is_noise_transcript
from . import task_draft
from .turn import parse_image, shot_id, start_turn

log = logging.getLogger("hmi")

mimetypes.add_type("application/manifest+json", ".webmanifest")
mimetypes.add_type("font/woff2", ".woff2")


# ================================================================ HTTP

@asynccontextmanager
async def lifespan(_app: FastAPI):
    if not settings.hermes_key:
        log.warning("Sin HERMES_API_KEY: el agente no va a poder responder.")
    await restore_agent()                     # agente con el que se hablaba, su cliente y su voz
    if settings.stack:                        # al actualizar: las skills de la HMI y las instrucciones del principal
        try:
            from . import stack_init
            home = settings.hermes_home.parent
            await asyncio.to_thread(stack_init.skills, home)
            if await asyncio.to_thread(stack_init.soul, home, identity.main_name()):
                log.info("agente principal: instrucciones de coordinadora escritas en SOUL.md")
            accounts = [u["username"] for u in users.listing()] or [owner_name()]
            moved = await asyncio.to_thread(stack_init.people_upgrade, home, accounts)
            if moved:
                log.info("notas por persona: el USER.md compartido pasó a %s", moved)
        except Exception:  # noqa: BLE001
            log.exception("no pude actualizar skills e instrucciones del agente principal")
    try:                                      # «Programa con» único (una vez, desde el «Dónde piensa» viejo)
        await asyncio.to_thread(team_actions.migrate_crew_models)
    except Exception:  # noqa: BLE001
        log.exception("no pude pasar los modelos de los agentes a «Programa con»")
    if settings.stack:                        # en el stack, todo subagente trabaja aislado (también los importados)
        for name in sorted(team_actions.hermes_profiles()):
            try:
                await asyncio.to_thread(team_actions.isolate_profile, name)
            except Exception:  # noqa: BLE001 — un perfil roto no frena el arranque
                log.exception("no pude aislar a %s", name)
    old_merit = settings.data_dir / "merit.json"         # el mérito y los niveles ya no existen: queda archivado
    if old_merit.exists():
        try:
            old_merit.replace(settings.data_dir / "merit-archivado.json")
        except OSError:
            pass
    asyncio.create_task(tts.warm_up())
    starters = asyncio.create_task(voices.ensure_starters(starter_voice_ready)) if settings.stack else None
    status = await health()
    log.info("arranque: %s", status)
    if not status["voice"]:
        log.warning("Sin voz de Piper en %s", settings.piper_voice)
    if not vision.available:
        log.warning("Sin modelo de visión: las fotos de la cámara no se van a poder describir")
    if not status["stt_remote"] and not status["stt_local"]:
        log.error("Sin STT: ni el servidor remoto ni Whisper local están disponibles")
    watcher = asyncio.create_task(watch_health())
    name_watcher = asyncio.create_task(watch_identity())
    # HMI_TEAM_WATCH=0: sin vigía del equipo (instancias de prueba: no commitean ni avisan al agente real)
    team_watcher = asyncio.create_task(watch_team()) if os.environ.get("HMI_TEAM_WATCH", "1") != "0" else None
    # HMI_MEETING_SCHEDULE=0: sin reuniones automáticas (instancias de prueba)
    meeting_clock = asyncio.create_task(meeting_schedule.loop()) \
        if os.environ.get("HMI_MEETING_SCHEDULE", "1") != "0" else None
    preview.server.start()                    # https://p-<proyecto>.<dominio>, detrás de nginx
    # HMI_WORKER=0: sin trabajador propio (las tareas de los agentes con OpenCode directo quedan en cola)
    from . import worker
    work_loop = asyncio.create_task(worker.loop()) if os.environ.get("HMI_WORKER", "1") != "0" else None
    from . import usage
    versions_check = asyncio.create_task(versions.report())      # qué OpenCode trae la imagen y si hay versiones nuevas
    usage_loop = asyncio.create_task(usage.loop())            # el libro de tokens al día (usage.py)
    # MCP: el agente principal usa las herramientas de la HMI (puerto interno, sin TLS, solo redes de Docker)
    from . import mcp_server
    mcp_internal = asyncio.create_task(mcp_server.serve_internal()) if settings.stack else None
    if settings.stack and await asyncio.to_thread(mcp_server.connect_main_agent, "hmi"):
        log.info("agente principal conectado al servidor MCP de la HMI")
    yield
    if meeting_clock:
        meeting_clock.cancel()
    if work_loop:
        work_loop.cancel()
    if starters:
        starters.cancel()
    usage_loop.cancel()
    if mcp_internal:
        mcp_internal.cancel()
    watcher.cancel()
    name_watcher.cancel()
    if team_watcher:
        team_watcher.cancel()
    await preview.server.stop()
    await hermes.close()
    await stt.close()
    await vision.close()
    await memory.close()


app = FastAPI(title="HMI", lifespan=lifespan, docs_url=None, redoc_url=None,
              openapi_url=None)


def _same_origin(origin: str | None, host: str | None) -> bool:
    return bool(origin and host and origin == f"https://{host}")


import ipaddress as _ip


def _build_id() -> str:
    """Huella de los archivos de la app web: cambia con cada actualización. Las pantallas abiertas (sobre todo la
    app instalada en el teléfono, que no se recarga sola) la comparan al reconectarse y se recargan si cambió."""
    import hashlib
    h = hashlib.sha1()
    for f in sorted(settings.public_dir.rglob("*")):
        if f.is_file() and "vendor" not in f.parts:
            st = f.stat()
            h.update(f"{f.relative_to(settings.public_dir)}:{st.st_size}:{st.st_mtime_ns}".encode())
    return h.hexdigest()[:12]


BUILD = _build_id()

# la red de los contenedores de trabajo (deploy/compose.yaml)
_SANDBOX_NET = _ip.ip_network(os.environ.get("HMI_SANDBOX_SUBNET", "172.31.250.0/24"))


def _from_sandbox(host: str | None) -> bool:
    """La app está en la red de los talleres para ver las vistas previas: nada que venga de ahí entra."""
    try:
        return bool(host) and _ip.ip_address(host) in _SANDBOX_NET
    except ValueError:
        return False


@app.middleware("http")
async def security_headers(request: Request, call_next):
    if _from_sandbox(request.client.host if request.client else None):
        return JSONResponse({"error": "no"}, status_code=403)
    # /mcp: asistentes de afuera (sin navegador, sin Origin), con su clave: la revisa el propio servidor MCP
    mcp_call = request.url.path == "/mcp" and request.headers.get("authorization", "").lower().startswith("bearer ")
    if request.method not in ("GET", "HEAD") and not mcp_call and not _same_origin(
            request.headers.get("origin"), request.headers.get("host")):
        return JSONResponse({"error": "origen no permitido"}, status_code=403)
    resp: Response = await call_next(request)
    host = request.headers.get("host", "")
    # por puerto: la app prueba si el navegador acepta el certificado en el puerto de la vista previa
    # (con dominio: la misma prueba contra https://<prefijo><proyecto>.<dominio>)
    pv_connect = (f" https://*.{settings.preview_domain}" if settings.preview_domain
                  else f" https://{host.rsplit(':', 1)[0]}:*" if preview.port_mode() and host else "")
    resp.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob: https:; "
        f"media-src 'self' blob: data:; connect-src 'self' wss://{host}{pv_connect}; font-src 'self'; "
        "manifest-src 'self'; worker-src 'self'; object-src 'none'; base-uri 'none'; "
        + (f"frame-src https://*.{settings.preview_domain}; " if settings.preview_domain
           else f"frame-src https://{host.rsplit(':', 1)[0]}:*; " if preview.port_mode() and host else "frame-src 'none'; ")
        + "frame-ancestors 'none'; form-action 'self'")
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Permissions-Policy"] = "microphone=(self), camera=(self), geolocation=()"
    resp.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    resp.headers.setdefault("Cache-Control", "no-cache")
    return resp


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "?"


@app.api_route("/", methods=["GET", "HEAD"])
async def index(request: Request):
    """La página, en el idioma de la cuenta (o el de la instalación si todavía no entró): lo lee js/i18n.js."""
    lang = ui_lang(sessions.user_of(request.cookies.get(COOKIE_NAME)))
    html = await asyncio.to_thread((settings.public_dir / "index.html").read_text)
    return HTMLResponse(html.replace('<html lang="es">', f'<html lang="{lang}">', 1))


@app.api_route("/{page}.html", methods=["GET", "HEAD"])
async def loose_page(page: str, request: Request):
    """Certificado y licencias: traen los dos idiomas y css/page.css muestra el de <html lang>."""
    if page not in ("ca", "licencias"):
        return Response(status_code=404)
    lang = ui_lang(sessions.user_of(request.cookies.get(COOKIE_NAME)))
    html = await asyncio.to_thread((settings.public_dir / f"{page}.html").read_text)
    return HTMLResponse(html.replace('<html lang="es">', f'<html lang="{lang}">', 1))


def ui_lang(username: str) -> str:
    return i18n.norm((users.get(username) or {}).get("ui_lang") if username else "", settings.lang)


@app.get("/api/shot/{name}")
async def screenshot(name: str, request: Request):
    if not sessions.valid(request.cookies.get(COOKIE_NAME)):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    if not re.fullmatch(r"[\w.-]{1,120}\.(png|jpe?g|webp)", name):
        return JSONResponse({"error": "not_found"}, status_code=404)
    path = settings.screenshots_dir / name
    if not path.is_file():
        return JSONResponse({"error": "not_found"}, status_code=404)
    return FileResponse(path, headers={"Cache-Control": "private, max-age=3600"})


@app.get("/api/media/{token}/{name}")
async def media_file(token: str, name: str, request: Request):
    """Un archivo que el agente principal adjuntó (MEDIA:/ruta). Solo por token, solo con sesión iniciada."""
    if not sessions.valid(request.cookies.get(COOKIE_NAME)):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    path = media.get(token[:64])
    if path is None:
        return JSONResponse({"error": "not_found"}, status_code=404)
    ctype, disposition = serve_headers(path)
    return FileResponse(path, media_type=ctype, headers={
        "Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(path.name)}",
        "Cache-Control": "private, max-age=3600"})


@app.get("/api/project/{slug}/file")
async def project_download(slug: str, path: str, request: Request):
    """Descarga de un archivo de un proyecto (un informe, un STL). Siempre como adjunto: lo escribió un agente y no se
    puede abrir como página de la HMI."""
    token = request.cookies.get(COOKIE_NAME)
    if not sessions.valid(token):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    user = users.get(sessions.user_of(token) or owner_name())
    if users.any() and not (user and users_allowed(user["role"], "project_file")):
        return JSONResponse({"error": "forbidden"}, status_code=403)
    try:
        f = await asyncio.to_thread(projects.download, slug, path[:400])
    except (projects.ProjectError, OSError, ValueError):
        return JSONResponse({"error": "not_found"}, status_code=404)
    return FileResponse(f, media_type="application/octet-stream", headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(f.name)}", "Cache-Control": "private, no-store"})


@app.get("/api/manual.pdf")
async def manual_pdf(request: Request):
    """El manual ilustrado (Más → Ayuda), con sesión iniciada."""
    token = request.cookies.get(COOKIE_NAME)
    if not sessions.valid(token):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    from . import help as help_docs
    path = help_docs.manual(ui_lang(sessions.user_of(token)))
    if path is None:
        return JSONResponse({"error": "not_found"}, status_code=404)
    return FileResponse(path, media_type="application/pdf", filename="HMI-manual.pdf",
                        headers={"Cache-Control": "private, max-age=3600"})


@app.get("/ca.crt")
async def ca_certificate():
    """Certificado público de la CA de la casa, para instalarlo en cada dispositivo."""
    path = settings.cert_file.parent / "ca.crt"
    if not path.is_file():
        return JSONResponse({"error": "not_found"}, status_code=404)
    return FileResponse(path, media_type="application/x-x509-ca-cert", filename="casa-agent-lan-ca.crt")


@app.get("/api/health")
async def api_health():
    status = await health()
    return JSONResponse(status, status_code=200 if status["ok"] else 503)


@app.api_route("/mcp", methods=["GET", "POST", "DELETE"])
async def mcp_endpoint(request: Request):
    """Servidor MCP de la HMI para asistentes de afuera (clave de una cuenta, con los permisos de su rol)."""
    from . import mcp_server
    return await mcp_server.http(request)


@app.get("/api/me")
async def me(request: Request):
    token = request.cookies.get(COOKIE_NAME)
    ok = sessions.valid(token)
    out = {"authenticated": ok, "configured": passwords.is_set() or users.any(), "accounts": users.any()}
    if ok:
        u = users.get(sessions.user_of(token) or owner_name())
        if u:
            out["user"] = {**u, "role_label": ROLES.get(u["role"], "")}
        out["perms"] = perm_table()
    return out


@app.post("/api/login")
async def login(request: Request):
    ip = _client_ip(request)
    wait = limiter.retry_after(ip)
    if wait:
        return JSONResponse({"error": "locked", "retry_after": wait}, status_code=429)
    try:
        body = await request.json()
        password = str(body.get("password", ""))[:256]
        username = str(body.get("username", ""))[:40].strip().lower()
    except ValueError:
        return JSONResponse({"error": "bad_request"}, status_code=400)
    if users.any():
        user = await asyncio.to_thread(users.verify, username, password)
        ok = user is not None
        username = user["username"] if user else ""
    else:                       # instalación de antes de las cuentas: una sola contraseña, la del Dueño
        ok = passwords.is_set() and await asyncio.to_thread(passwords.verify, password)
        username = ""
    if not ok:
        limiter.failure(ip)
        log.warning("login fallido desde %s", ip)
        await asyncio.sleep(0.6)
        wait = limiter.retry_after(ip)
        if wait:
            return JSONResponse({"error": "locked", "retry_after": wait}, status_code=429)
        return JSONResponse({"error": "invalid"}, status_code=401)
    limiter.success(ip)
    token = sessions.create(request.headers.get("user-agent", ""), username)
    resp = JSONResponse({"ok": True, "lang": ui_lang(username)})
    resp.set_cookie(COOKIE_NAME, token, max_age=settings.session_days * 86400, httponly=True,
                    secure=True, samesite="strict", path="/")
    log.info("login correcto desde %s", ip)
    return resp


@app.post("/api/logout")
async def logout(request: Request):
    sessions.revoke(request.cookies.get(COOKIE_NAME))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE_NAME, path="/")
    return resp


# ================================================================ WebSocket

def parse_frame(frame: dict) -> dict | None:
    """Mensaje JSON en un frame de texto, o frame binario con foto:
    [4 bytes: largo del encabezado][encabezado JSON][bytes de la imagen] (sin base64)."""
    try:
        if frame.get("text") is not None:
            msg = json.loads(frame["text"])
        elif frame.get("bytes") is not None:
            data: bytes = frame["bytes"]
            n = int.from_bytes(data[:4], "big")
            if len(data) < 4 + n:
                return None
            msg = json.loads(data[4:4 + n])
            if isinstance(msg, dict):
                msg["image"] = data[4 + n:]
        else:
            return None
    except (ValueError, UnicodeDecodeError):
        return None
    return msg if isinstance(msg, dict) else None


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    if _from_sandbox(ws.client.host if ws.client else None):
        await ws.close(code=4403)
        return
    await ws.accept()
    if not _same_origin(ws.headers.get("origin"), ws.headers.get("host")):
        await ws.close(code=4403)
        return
    if not sessions.valid(ws.cookies.get(COOKIE_NAME)):
        await ws.close(code=4401)
        return

    me = sessions.user_of(ws.cookies.get(COOKIE_NAME)) or owner_name()
    info = users.get(me) or {"username": me, "name": me, "role": "dueno"}
    if users.any() and users.get(me) is None:          # la cuenta se borró: afuera
        await ws.close(code=4401)
        return
    current_user.set(me)
    client = Client(ws, user=me, role=info["role"])
    hub.clients.add(client)
    log.info("dispositivo conectado (%d en total)", len(hub.clients))
    try:
        while True:
            frame = await ws.receive()
            if frame["type"] == "websocket.disconnect":
                raise WebSocketDisconnect(frame.get("code", 1000))
            # La sesión puede revocarse (logout en otro dispositivo, cambio de clave).
            if not sessions.valid(ws.cookies.get(COOKIE_NAME)):
                await ws.close(code=4401)
                return
            msg = parse_frame(frame)
            if msg is None:
                continue
            kind = msg.get("type")
            if kind != "ping":
                hub.active = client
            i18n.use(ui_lang(client.user))          # los avisos de este pedido, en el idioma de su cuenta
            if not users_allowed(client.role, str(kind), str(msg.get("action") or "")):
                await client.send({"type": "error", "message": T("Tu rol ({0}) no permite eso. Pedíselo a un Dueño o a un Líder.", T(ROLES.get(client.role, client.role)))})
                continue
            if kind in ("push_key", "push_subscribe", "push_unsubscribe"):
                asyncio.create_task(push_action(client, kind, msg))
                continue
            if kind in ("users", "user_add", "user_role", "user_remove", "user_password", "me_password", "me_note_forget",
                        "mcp_key_new", "mcp_key_revoke"):
                asyncio.create_task(users_action(client, kind, msg))
                continue

            if kind == "hello":
                client.tts = bool(msg.get("tts"))
                client.device = str(msg.get("device") or "")[:40]
                vp = msg.get("viewport")
                if isinstance(vp, dict):      # diagnóstico de pantalla (app instalada en el teléfono)
                    log.info("pantalla del dispositivo: %s", json.dumps(vp, separators=(",", ":"))[:600])
                history = await conversation_history(state.session_id)
                await client.send({"type": "ready", "history": history, "build": BUILD,
                                   "busy": hub.turn is not None,
                                   "hermes": await hermes.health(),
                                   "context": state.data.get("context", 0),
                                   "context_info": context_info(),
                                   "voice": voices.available(),
                                   "session": await current_session(),
                                   "agent": agent_info(),
                                   "main_name": identity.main_name(),
                                   "agents": await asyncio.to_thread(agents.listing, hermes.agent)})
                if hub.turn is None:          # medida fresca (la guardada puede venir de antes de un reinicio)
                    asyncio.create_task(push_context(state.session_id))
                if users_allowed(client.role, "app_update"):
                    await client.send({"type": "app_update", **await asyncio.to_thread(app_update.state)})
                reqs = await requests_payload()
                await client.send(reqs)
                await client.send(team_summary(await asyncio.to_thread(team.tasks),
                                               sum(r["status"] == "pending" for r in reqs["items"])))
            elif kind == "team_notify":
                mode = str(msg.get("mode") or "")
                if mode in NOTIFY_MODES:
                    state.update(team_notify=mode)
                    log.info("equipo: avisos → %s", mode)
                    await hub.broadcast({"type": "team", **await asyncio.to_thread(team.team)})
            elif kind == "agents":
                await client.send({"type": "agents", "current": agent_info(),
                                   "agents": await asyncio.to_thread(agents.listing, hermes.agent)})
            elif kind == "agent":
                name = str(msg.get("id") or "")[:40]
                if hub.turn is not None:
                    await client.send({"type": "error", "message": T("Esperá a que termine la respuesta para cambiar de agente.")})
                elif name == hermes.agent:
                    pass
                elif not await asyncio.to_thread(agents.exists, name):
                    await client.send({"type": "error", "message": T("Ese agente ya no está en el equipo.")})
                else:
                    await switch_agent(name)
                    await hub.broadcast({"type": "voice_current", "current": voices.current()})
            elif kind == "settings":
                client.tts = bool(msg.get("tts"))
            elif kind == "chat":
                await start_turn(client, str(msg.get("text") or ""), "text", parse_image(msg.get("image")),
                                 shot_id(msg.get("shot")))
            elif kind == "audio":
                asyncio.create_task(handle_audio(client, msg))
            elif kind == "voice":
                asyncio.create_task(handle_voice(client, msg))
            elif kind == "task_draft":
                asyncio.create_task(draft_task(client, msg))
            elif kind == "stop":
                if hub.turn and hub.turn.task:
                    hub.turn.task.cancel()
            elif kind == "approve":
                choice = str(msg.get("choice"))
                if choice in ("once", "session", "always", "deny") and msg.get("run_id"):
                    ok, reason = await hermes.approve(str(msg["run_id"])[:200], choice)
                    await hub.broadcast({"type": "approval_done", "run_id": msg["run_id"],
                                         "choice": choice, "ok": ok, "error": reason or None})
            elif kind == "speak":
                text = str(msg.get("text") or "")[: settings.max_text_chars]
                audio = await voices.say(text)
                await client.send({"type": "speech", "id": msg.get("id"),
                                   "data": base64.b64encode(audio).decode() if audio else None})
            elif kind == "new_session":
                if hub.turn:
                    await client.send({"type": "error", "message": T("Esperá a que termine de responder.")})
                    continue
                await switch_session(new_session_id(), [])
            elif kind == "clear_session":
                # "Borrar esta conversación": la actual se borra en Hermes (transcripción, imágenes)
                # y se sigue en una nueva. Decide el servidor: el contador del cliente puede estar atrasado.
                if hub.turn:
                    await client.send({"type": "error", "message": T("Esperá a que termine de responder.")})
                    continue
                await clear_current_session(client)
            elif kind == "delete_inactive":
                if hub.turn:
                    await client.send({"type": "error", "message": T("Esperá a que termine de responder.")})
                    continue
                scope = "own" if msg.get("scope") == "own" else "other"
                done, failed = await delete_inactive(scope)
                await client.send({"type": "deleted_many", "count": done, "failed": failed})
                await client.send({"type": "sessions", "items": await session_list()})
            elif kind == "sessions":
                await client.send({"type": "sessions", "items": await session_list()})
            elif kind in ("open_session", "resume_session", "rename_session", "delete_session"):
                sid = str(msg.get("id") or "")[:200]
                sess = await hermes.get_session(sid) if sid else None
                if not sess:
                    await client.send({"type": "error", "message": T("No encontré esa conversación.")})
                    continue
                if hub.turn and kind != "rename_session":
                    await client.send({"type": "error", "message": T("Esperá a que termine de responder.")})
                    continue
                if kind == "open_session":
                    history = await conversation_history(sid)
                    if sess.get("source") == "api_server":
                        await switch_session(sid, history)
                    else:   # otros canales: solo lectura, para no cortarles el hilo
                        summary = next((x for x in await session_list() if x["id"] == sid), session_summary(sess))
                        await client.send({"type": "preview", "session": summary, "history": history})
                elif kind == "resume_session":
                    items = await hermes.history(sid, limit=40)
                    await switch_session(new_session_id(), [],
                                         pending_context=resume_context(sess, items),
                                         resume_title=session_summary(sess)["title"],
                                         resumed={"title": session_summary(sess)["title"],
                                                  "label": session_summary(sess)["label"]},
                                         previous=history_payload(items[-10:]))
                elif kind == "rename_session":
                    title = re.sub(r"\s+", " ", str(msg.get("title") or "")).strip()[:80]
                    if title and await hermes.rename_session(sid, title) and sid == state.session_id:
                        await push_session_info()
                elif kind == "delete_session":
                    if sess.get("source") in HIDDEN_SOURCES:
                        continue
                    if not await hermes.delete_session(sid):
                        await client.send({"type": "error", "message": T("No pude borrar la conversación.")})
                        continue
                    log.info("conversación borrada: %s (%s)", sid, sess.get("source"))
                    await client.send({"type": "deleted", "id": sid})
                    if sid == state.session_id:
                        await switch_session(new_session_id(), [])
                await client.send({"type": "sessions", "items": await session_list()})
            elif kind == "ping":
                await client.send({"type": "pong"})
            elif kind == "system":
                asyncio.create_task(send_system(client))
            elif kind == "versions":
                asyncio.create_task(send_versions(client, bool(msg.get("check"))))
            elif kind == "app_update":
                asyncio.create_task(update_app(client))
            elif kind in ("opencode_update", "opencode_revert"):
                asyncio.create_task(change_opencode(client, kind))
            elif kind == "system_config":
                await client.send({"type": "system_config", "text": await asyncio.to_thread(system.config_text)})
            elif kind == "speedtest":
                asyncio.create_task(run_speedtest(client, str(msg.get("target") or "")))
            elif kind == "job":
                ok = await system.job_action(str(msg.get("id") or ""), str(msg.get("action") or ""))
                await client.send({"type": "job_done", "id": msg.get("id"), "action": msg.get("action"), "ok": ok})
                asyncio.create_task(send_system(client, delay=1.5))
            elif kind == "memory_graph":
                asyncio.create_task(send_memory_graph(client))
            elif kind == "memory_search":
                asyncio.create_task(memory_search(client, str(msg.get("q") or "")))
            elif kind == "memory_traces":
                asyncio.create_task(memory_traces(client, str(msg.get("id") or "")[:200]))
            elif kind == "memory_forget":
                traces = msg.get("traces") if isinstance(msg.get("traces"), list) else []
                asyncio.create_task(memory_forget(client, str(msg.get("id") or "")[:200],
                                                  [str(t)[:100] for t in traces[:50]]))
            elif kind == "memory_trash":
                await client.send({"type": "memory_trash", "items": await asyncio.to_thread(forgetter.listing)})
            elif kind == "memory_restore":
                asyncio.create_task(memory_restore(client, str(msg.get("id") or "")[:100]))
            elif kind == "memory_start":
                # Conversación nueva a partir de un recuerdo: el texto lo busca el servidor (no se confía
                # en lo que mande el cliente) y va como contexto oculto del primer mensaje.
                if hub.turn:
                    await client.send({"type": "error", "message": T("Esperá a que termine de responder.")})
                    continue
                try:
                    found = await memory.node(str(msg.get("id") or "")[:200])
                except (MemoryUnavailable, OSError, ValueError, RuntimeError) as e:
                    log.warning("memoria: %s", e)
                    found = None
                if not found:
                    await client.send({"type": "error", "message": T("No encontré ese recuerdo.")})
                    continue
                node, related = found
                await switch_session(new_session_id(), [], pending_context=start_context(node, related),
                                     memory={"label": node["label"], "text": node["text"][:600],
                                             "group": node["group"], "kind": node["kind"]})
            elif kind in ("project_rumbo_set", "rumbo_draft"):
                asyncio.create_task(project_rumbo(client, kind, msg))
            elif kind == "summarize_session":
                asyncio.create_task(summarize_and_continue(client))
            elif kind == "team":
                asyncio.create_task(send_team(client))
            elif kind in ("team_create", "team_delete", "team_restore", "team_purge", "team_assign", "team_task", "team_queue", "team_request",
                          "team_project", "team_project_action", "team_engine", "team_role"):
                asyncio.create_task(team_do(client, kind, msg))
            elif kind.startswith("meeting_"):
                asyncio.create_task(meeting_live.handle(client, kind, msg))
            elif kind == "pulse_watch":
                watch_pulse(client, bool(msg.get("on")))
            elif kind == "team_watch":
                watch_task(client, str(msg.get("id") or "")[:60] if msg.get("on") else "")
            elif kind in ("team_powers", "team_power_set", "team_context", "team_context_set"):
                asyncio.create_task(team_tuning(client, kind, msg))
            elif kind == "usage":
                asyncio.create_task(send_usage(client, msg))
            elif kind in ("agent_effort", "agent_effort_set"):
                asyncio.create_task(agent_effort(client, kind, msg))
            elif kind in ("nodes", "node_add", "node_declare", "node_remove", "node_assign", "node_eyes"):
                asyncio.create_task(nodes_action(client, kind, msg))
            elif kind == "team_task_detail":
                tid = str(msg.get("id") or "")[:60]
                await client.send({"type": "team_task_detail", "id": tid,
                                   "task": await asyncio.to_thread(team.task_detail, tid)})
            elif kind == "team_project_detail":
                slug = str(msg.get("slug") or "")[:60]
                await client.send({"type": "team_project_detail", "slug": slug,
                                   "project": await asyncio.to_thread(projects.detail, slug)})
            elif kind in ("preview_open", "preview_start", "preview_stop", "preview_logs",
                          "project_tree", "project_file", "project_diff"):
                asyncio.create_task(project_view(client, kind, msg))
            elif kind == "agent_voice":
                await set_agent_voice(client, str(msg.get("agent") or "")[:40], str(msg.get("key") or "")[:200], msg.get("speaker"))
            elif kind == "opencode":
                asyncio.create_task(send_opencode(client, refresh=bool(msg.get("refresh"))))
            elif kind == "opencode_model":
                asyncio.create_task(opencode_model(client, str(msg.get("model") or "")[:200]))
            elif kind == "opencode_test":
                asyncio.create_task(opencode_test(client, str(msg.get("model") or "")[:200]))
            elif kind in ("opencode_probe", "opencode_server_add", "opencode_server_remove", "agent_opencode",
                          "opencode_account_add", "opencode_account_remove"):
                asyncio.create_task(opencode_servers(client, kind, msg))
            elif kind == "voices":
                asyncio.create_task(send_voices(client))
            elif kind.startswith("import_"):     # Proyectos → Importar (project_import.py)
                asyncio.create_task(project_importing(client, kind, msg))
            elif kind == "help":                 # Más → Ayuda: las guías del proyecto que puede leer su rol
                from . import help as help_docs
                lang = ui_lang(client.user)
                await client.send({"type": "help", "docs": await asyncio.to_thread(help_docs.docs, client.role, lang),
                                   "manual": help_docs.manual(lang) is not None})
            elif kind == "voice_demo":
                asyncio.create_task(voice_demo(client, str(msg.get("key") or "")[:200], msg.get("speaker")))
            elif kind.startswith("voice_service_"):
                asyncio.create_task(voice_service(client, kind, msg))
            elif kind in ("stt_test", "stt_save"):
                asyncio.create_task(stt_server(client, kind, msg))
            elif kind == "ui_lang":
                await set_ui_lang(client, str(msg.get("lang") or "")[:6])
            elif kind == "speech_lang":
                await speech_lang(client, str(msg.get("lang") or "")[:6])
            elif kind == "voice_download":
                asyncio.create_task(download_voice(client, str(msg.get("key") or "")))
            elif kind == "voice_delete":
                try:
                    voices.remove(str(msg.get("key") or ""))
                except voices.VoiceError as e:
                    await client.send({"type": "error", "message": T("No pude borrar la voz: {0}.", e)})
                asyncio.create_task(send_voices(client))
            elif kind == "restart_gateway":
                if hub.turn:
                    await client.send({"type": "error", "message": T("Esperá a que {0} termine de responder.", agents.label(hermes.agent))})
                    continue
                asyncio.create_task(restart_gateway(client))
    except WebSocketDisconnect:
        pass
    finally:
        hub.clients.discard(client)
        watch_task(client, "")
        watch_pulse(client, False)
        log.info("dispositivo desconectado (%d en total)", len(hub.clients))


async def send_system(client: Client, delay: float = 0) -> None:
    if delay:
        await asyncio.sleep(delay)
    data = await system.status()
    data["models"] = {k: {"label": v["label"], "model": v["model"]} for k, v in system.models().items()}
    await client.send({"type": "system", **data})


async def send_versions(client: Client, check: bool = False) -> None:
    mine = users_allowed(client.role, "app_update")
    if check and mine and (await asyncio.to_thread(app_update.state))["available"]:
        try:
            app_update.ask("mirar")
        except (app_update.UpdateError, OSError) as e:
            log.info("actualizador: %s", e)
    data = await versions.report(check)
    if mine:
        data["update"] = await asyncio.to_thread(app_update.state)
    await client.send({"type": "versions", **data})


async def update_app(client: Client) -> None:
    """Actualizar la HMI: lo hace un servicio de la máquina (app_update.py); acá solo se pide."""
    try:
        if await asyncio.to_thread(versions.running):
            raise app_update.UpdateError(T("hay agentes trabajando: esperá a que terminen o pausalos"))
        await asyncio.to_thread(app_update.ask, "actualizar")
    except (app_update.UpdateError, sandbox.SandboxError, OSError, subprocess.SubprocessError) as e:
        await client.send({"type": "versions_done", "ok": False, "message": str(e)})
    await send_versions(client)


async def change_opencode(client: Client, kind: str) -> None:
    async def progress(_text: str) -> None:
        await hub.broadcast({"type": "versions", **await versions.report()})
    try:
        text, ok = await (versions.update_opencode(progress) if kind == "opencode_update" else versions.revert_opencode()), True
    except (versions.VersionError, sandbox.SandboxError) as e:
        text, ok = str(e), False
    except Exception:
        log.exception("versiones de OpenCode")
        text, ok = T("falló de forma inesperada: mirá los mensajes con ./hmictl logs hmi"), False
    await client.send({"type": "versions_done", "ok": ok, "message": text})
    await hub.broadcast({"type": "versions", **await versions.report()})


async def run_speedtest(client: Client, target: str) -> None:
    await client.send({"type": "speedtest", **await system.speed_test(target)})


async def send_memory_graph(client: Client) -> None:
    try:
        graph = await memory.graph()
    except (MemoryUnavailable, OSError, ValueError, RuntimeError) as e:
        log.warning("memoria: %s", e)
        await client.send({"type": "memory_graph", "error": str(e)})
        return
    await client.send({"type": "memory_graph", **graph})


async def memory_search(client: Client, query: str) -> None:
    try:
        hits = await memory.search(query)
    except (MemoryUnavailable, OSError, ValueError, RuntimeError) as e:
        await client.send({"type": "memory_search", "q": query, "hits": [], "error": str(e)})
        return
    await client.send({"type": "memory_search", "q": query, "hits": hits})


async def memory_traces(client: Client, node_id: str) -> None:
    try:
        items = await memory.traces(node_id)
    except (MemoryUnavailable, OSError, ValueError, RuntimeError) as e:
        log.warning("memoria (rastros): %s", e)
        items = []
    await client.send({"type": "memory_traces", "id": node_id, "items": items})


_forget_lock = asyncio.Lock()


async def memory_forget(client: Client, node_id: str, traces: list[str]) -> None:
    """Olvidar un recuerdo (y, si se pidió, los fragmentos de charlas donde aparece). Todo queda en la
    papelera para deshacer. Los ids de fragmentos se cruzan con los que calcula el servidor."""
    async with _forget_lock:
        try:
            found = await memory.node(node_id)
            if not found:
                raise ForgetError(T("ese recuerdo ya no está: recargá la memoria"))
            node, _ = found
            allowed = {t["id"] for t in await memory.traces(node_id)}
            turns = [t for t in traces if t in allowed]
            parts, error = [], None
            if node["kind"] == "core":
                parts.append(await asyncio.to_thread(forgetter.forget_core, node["group"], node_id, node["label"]))
            try:
                fact = node_id if node["kind"] == "fact" else None
                if fact or turns:
                    parts.append(await asyncio.to_thread(forgetter.forget_rows, fact, turns, node["label"]))
            except ForgetError as e:
                if not parts:
                    raise
                error = T("el recuerdo se olvidó, pero no los fragmentos de charlas: {0}", e)
            item = await asyncio.to_thread(forgetter.combine, parts, node["label"])
        except ForgetError as e:
            await client.send({"type": "memory_forgotten", "error": str(e)})
            return
        except (OSError, ValueError, RuntimeError) as e:
            log.exception("memoria: no pude olvidar %s", node_id)
            await client.send({"type": "memory_forgotten", "error": T("no pude olvidarlo ({0})", type(e).__name__)})
            return
    log.info("memoria: olvidado %s (%s, %d fragmentos), papelera %s", node_id, node["kind"],
             item.get("turns", 0), item["id"])
    await client.send({"type": "memory_forgotten", "trash": item["id"], "label": node["label"],
                       "turns": item.get("turns", 0), "error": error})
    await hub.broadcast({"type": "memory_changed"})


async def memory_restore(client: Client, trash_id: str) -> None:
    async with _forget_lock:
        try:
            item = await asyncio.to_thread(forgetter.restore, trash_id)
        except (ForgetError, OSError, ValueError, RuntimeError) as e:
            await client.send({"type": "memory_restored", "error": str(e)})
            return
    log.info("memoria: restaurado %s", trash_id)
    await client.send({"type": "memory_restored", "label": item.get("label", "")})
    await client.send({"type": "memory_trash", "items": await asyncio.to_thread(forgetter.listing)})
    await hub.broadcast({"type": "memory_changed"})


async def send_team(client: Client) -> None:
    await client.send({"type": "team", **await asyncio.to_thread(team.team)})


_team_lock = asyncio.Lock()


async def project_action(slug: str, action: str, msg: dict) -> str:
    """Archivar, eliminar, repositorio remoto y subir (ficha del proyecto → Ajustes)."""
    try:
        if action == "reopen":
            await asyncio.to_thread(projects.set_finished, slug, None)
            return T("Proyecto reabierto: las reuniones automáticas vuelven a incluirlo.")
        if action in ("archive", "unarchive"):
            await asyncio.to_thread(projects.set_archived, slug, action == "archive")
            if action == "archive":
                asyncio.create_task(asyncio.to_thread(project_memory.project_status, projects.name_of(slug), slug, "archivado"))
            return T("Proyecto archivado.") if action == "archive" else T("Proyecto de vuelta en activos.")
        if action == "delete":
            mine = [t for t in await asyncio.to_thread(team.tasks) if t.get("project") == slug]
            busy = [t for t in mine if t["status"] in ("running", "claimed")]
            if busy:
                raise team_actions.TeamError(T("hay {0} tarea(s) trabajando en este proyecto: esperá a que terminen", len(busy)))
            await preview.runner.stop(slug)
            name = projects.name_of(slug)
            await asyncio.to_thread(projects.delete, slug)
            forgot = await asyncio.to_thread(project_memory.forget_project, slug, name)   # sin rastros en su memoria
            for t in mine:                      # sus tareas dejan de aparecer (el proyecto ya no existe)
                if t["status"] != "archived":
                    try:
                        await team_actions.run_hermes("kanban", "archive", t["id"])
                    except team_actions.TeamError:
                        log.warning("equipo: no pude archivar %s", t["id"])
            extra = [T("{0} tareas archivadas", len(mine)) if mine else "", T("{0} recuerdos borrados de la memoria de {1}", forgot, identity.main_label()) if forgot else ""]
            extra = ", ".join(x for x in extra if x)
            return T("Proyecto eliminado{0}.", f" ({extra})" if extra else "")
        if action == "members":            # sumar o sacar un subagente del equipo del proyecto
            who = str(msg.get("agent") or "")[:40]
            add = bool(msg.get("add"))
            try:
                team_ids = await asyncio.to_thread(members.change, slug, [who] if add else [], [] if add else [who])
            except members.MembersError as e:
                raise team_actions.TeamError(str(e)) from None
            name = agents.label(who)
            if add:
                return T("{0} se sumó al equipo de {1}.", name, projects.name_of(slug))
            busy = [t for t in await asyncio.to_thread(team.tasks) if t.get("project") == slug and t.get("assignee") == who
                    and t["status"] in ("running", "claimed", "ready", "todo", "blocked", "review")]
            left = T(" Termina lo que tenía empezado ({0} {1}).", len(busy), T("tarea") if len(busy) == 1 else T("tareas")) if busy else ""
            return T("{0} salió del equipo de {1}.{2}", name, projects.name_of(slug), left) + ("" if team_ids else T(" El proyecto quedó sin nadie."))
        if action == "remote":
            r = await asyncio.to_thread(projects.set_remote, slug, str(msg.get("url") or "")[:400], bool(msg.get("autopush")))
            return T("Repositorio guardado: {0}.", r['url']) if r["url"] else T("Sin repositorio remoto.")
        if action == "flow":
            f = await asyncio.to_thread(flows.set_flow, slug, str(msg.get("review") or "")[:40], bool(msg.get("fix")),
                                        bool(msg.get("retry")), int(msg.get("rounds") or 2))
            return T("Flujo automático guardado.") if flows.active(f) else T("Flujo automático apagado.")
        if action == "key":
            await asyncio.to_thread(projects.generate_key, slug)
            return T("Clave del proyecto lista: copiala y cargala en el repositorio.")
        if action == "key_delete":
            await asyncio.to_thread(projects.delete_key, slug)
            return T("Clave del proyecto borrada.")
        if action == "token":
            await asyncio.to_thread(projects.set_token, slug, str(msg.get("token") or "")[:400])
            return "Token guardado." if msg.get("token") else "Token quitado."
        if action in ("pull", "branch", "switch", "import_sync"):
            busy = [t for t in await asyncio.to_thread(team.tasks) if t.get("project") == slug and t["status"] in ("running", "claimed")]
            if busy:
                raise team_actions.TeamError(T("hay una tarea trabajando en este proyecto: esperá a que termine"))
            if action == "import_sync":
                return (await asyncio.to_thread(project_import.sync, slug)).capitalize() + "."
            if action == "pull":
                return (await asyncio.to_thread(projects.pull, slug)).capitalize() + "."
            if action == "branch":
                return T("Rama «{0}» creada: el proyecto trabaja ahí ahora.", await asyncio.to_thread(projects.create_branch, slug, str(msg.get('name') or '')[:60]))
            return T("Ahora el proyecto trabaja en «{0}».", await asyncio.to_thread(projects.switch_branch, slug, str(msg.get('name') or '')[:60]))
        if action == "import_env":
            await asyncio.to_thread(project_import.set_env, slug, str(msg.get("text") or "")[:project_import.MAX_ENV + 1])
            return T("Variables guardadas en la copia del equipo. No van a git.")
        if action == "fetch":
            st = await asyncio.to_thread(projects.git_state, slug, True)
            if st["fetch_error"]:
                raise team_actions.TeamError(st["fetch_error"])
            if not st["upstream"]:
                return T("El remoto todavía no tiene esta rama.")
            if not st["ahead"] and not st["behind"]:
                return T("Al día con el remoto.")
            return T("{0} cambio(s) para subir · {1} para traer.", st['ahead'], st['behind'])
        if action == "push":
            await asyncio.to_thread(projects.push, slug)
            return T("Proyecto subido al repositorio.")
        if action == "test":
            return await asyncio.to_thread(projects.test_remote, slug)
    except projects.ProjectError as e:
        raise team_actions.TeamError(str(e)) from None
    raise team_actions.TeamError(T("acción desconocida"))


async def draft_task(client: Client, msg: dict) -> None:
    """Tarea dictada (voz o texto) → borrador para revisar en el formulario. No crea nada."""
    text = str(msg.get("text") or "")[:3000]
    if msg.get("data"):
        try:
            audio = base64.b64decode(msg.get("data") or "", validate=True)
        except ValueError:
            audio = b""
        if not audio or len(audio) > settings.max_audio_bytes:
            await client.send({"type": "task_draft", "error": T("Audio inválido o demasiado largo.")})
            return
        try:
            text = await stt.transcribe(audio, str(msg.get("mime") or "audio/webm"))
        except Exception as e:  # noqa: BLE001 — remoto y local fallaron
            log.error("Whisper (tarea dictada): %s", type(e).__name__)
            await client.send({"type": "task_draft", "error": T("No pude transcribir el audio.")})
            return
        if is_noise_transcript(text):
            await client.send({"type": "task_draft", "error": T("No se escuchó nada: probá de nuevo más cerca del micrófono.")})
            return
        await client.send({"type": "task_draft", "heard": text.strip()})
    try:
        people = await asyncio.to_thread(team.profiles)
        agents = [{"id": p["id"], "description": p.get("description") or ""} for p in people if not p.get("main")]
        listing = await asyncio.to_thread(projects.listing)
        project = str(msg.get("project") or "")[:60]
        if project and not any(p["slug"] == project for p in listing):
            project = ""
        draft = await task_draft.draft(text, agents, listing, project)
    except task_draft.DraftError as e:
        await client.send({"type": "task_draft", "text": text, "error": str(e)})
        return
    await client.send({"type": "task_draft", "text": text, "draft": draft})


async def apply_role(username: str) -> None:
    """Rol nuevo en vivo: sus conexiones abiertas lo toman ya y la app se reacomoda, sin cerrarle la sesión."""
    u = users.get(username)
    if not u:
        return
    room = hub.rooms.get(username)          # su sala: desde acá (la tarea de quien cambia el rol) hub.clients es otra
    for c in list(room.clients if room else ()):
        if c.user == username:
            c.role = u["role"]
            await c.send({"type": "role", "user": {**u, "role_label": ROLES.get(u["role"], "")}, "perms": perm_table()})


async def push_action(client: Client, kind: str, msg: dict) -> None:
    """Avisos en el teléfono: la clave pública, y suscribir o dar de baja este dispositivo."""
    from . import push
    try:
        if kind == "push_subscribe":
            n = await asyncio.to_thread(push.subscribe, client.user, msg.get("sub") or {})
            await client.send({"type": "push", "on": True, "devices": n,
                               "message": T("Avisos activados en este dispositivo.")})
            await push.notify(client.user, T("Avisos activados"), T("Así te van a llegar las novedades del equipo."))
            return
        if kind == "push_unsubscribe":
            await asyncio.to_thread(push.unsubscribe, client.user, str(msg.get("endpoint") or ""))
        await client.send({"type": "push", "key": await asyncio.to_thread(push.public_key),
                           "devices": await asyncio.to_thread(push.devices, client.user),
                           "message": T("Avisos apagados en este dispositivo.") if kind == "push_unsubscribe" else ""})
    except (ValueError, OSError) as e:
        await client.send({"type": "push", "error": str(e)})


def mcp_keys_of(user: str) -> list[dict]:
    from . import mcp_server
    return mcp_server.keys_of(user)


async def users_action(client: Client, kind: str, msg: dict) -> None:
    """Cuentas: el Dueño da de alta, cambia roles, resetea claves y da de baja; cada uno cambia su contraseña."""
    s = lambda k, n=60: str(msg.get(k) or "")[:n]           # noqa: E731
    note = ""
    try:
        new_key = ""
        if kind == "mcp_key_new":
            from . import mcp_server
            new_key = await asyncio.to_thread(mcp_server.new_key, "cuenta", client.user, s("label", 60) or "asistente")
            note = T("Clave nueva: copiala ahora, no se vuelve a mostrar.")
        elif kind == "mcp_key_revoke":
            from . import mcp_server
            if not await asyncio.to_thread(mcp_server.revoke, client.user, s("id", 20)):
                raise UserError(T("esa clave ya no existe"))
            note = T("Clave revocada: ese asistente ya no puede entrar.")
        elif kind == "me_note_forget":
            from . import people
            try:
                gone = await asyncio.to_thread(people.forget, client.user, int(msg.get("n") or 0))
            except (people.PeopleError, ValueError) as e:
                raise UserError(str(e)) from None
            note = T("Olvidado: «{0}».", gone[:60])
        elif kind == "me_password":
            if not users.any():
                raise UserError(T("primero creá tu cuenta de Dueño"))
            if not await asyncio.to_thread(users.verify, client.user, s("current", 256)):
                raise UserError(T("la contraseña actual no es esa"))
            await asyncio.to_thread(users.set_password, client.user, s("password", 256))
            note = T("Contraseña cambiada.")
        elif kind == "user_add":
            u = await asyncio.to_thread(users.add, s("username"), s("password", 256), s("role", 12), s("name"))
            note = T("Listo: {0} ({1}). Pasale su usuario y la contraseña para que entre.", u['name'], T(ROLES[u['role']]))
        elif kind == "user_role":
            await asyncio.to_thread(users.set_role, s("username"), s("role", 12))
            note = T("Rol cambiado: ya vale en sus pantallas abiertas.")
            await apply_role(s("username"))
        elif kind == "user_password":
            await asyncio.to_thread(users.set_password, s("username"), s("password", 256))
            sessions.revoke_user(s("username"))
            note = T("Contraseña nueva: se cerraron sus sesiones abiertas.")
        elif kind == "user_remove":
            if s("username") == client.user:
                raise UserError(T("no te podés dar de baja a vos mismo"))
            await asyncio.to_thread(users.remove, s("username"))
            sessions.revoke_user(s("username"))
            note = T("Dado de baja: se cerraron sus sesiones.")
        me = users.get(client.user) or {"username": client.user, "name": client.user, "role": client.role}
        from . import people
        await client.send({"type": "users", "me": {**me, "role_label": ROLES.get(me["role"], "")},
                           "my_notes": await asyncio.to_thread(people.notes, client.user),
                           "mcp_keys": await asyncio.to_thread(mcp_keys_of, client.user),
                           "new_key": new_key,
                           "mcp_url": f"https://{client.ws.headers.get('host', '')}/mcp",
                           "users": users.listing() if client.role == "dueno" else [],
                           "default_lang": settings.lang, "roles": ROLES, "message": note})
    except UserError as e:
        await client.send({"type": "users", "error": str(e)})


async def nodes_action(client: Client, kind: str, msg: dict) -> None:
    """Servidores de modelos (nodes.py): listar, sumar, declarar lo que no informan y quitar."""
    from . import nodes
    url = str(msg.get("url") or "")[:300]
    note = ""
    try:
        if kind == "node_add":
            n = await asyncio.to_thread(nodes.add, url, str(msg.get("name") or "")[:60], str(msg.get("key") or "")[:300],
                                        msg.get("declared") if isinstance(msg.get("declared"), dict) else None)
            note = f"Listo: {n.name} ({nodes.KINDS.get(n.kind, n.kind)}) con {len(n.models)} modelo(s)."
        elif kind == "node_declare":
            def num(k):
                v = msg.get(k)
                return None if v is None else int(v or 0)
            await asyncio.to_thread(nodes.declare, url, num("context"), num("sessions"))
            note = "Guardado."
        elif kind == "node_remove":
            await asyncio.to_thread(team.remove_servers_at, url)       # también de OpenCode (salvo el predeterminado)
            await asyncio.to_thread(nodes.remove, url)
            note = T("Quitado. Si lo usa {0}, sigue apareciendo.", identity.main_name())
        elif kind == "node_assign":
            note = await asyncio.to_thread(nodes.assign, str(msg.get("agent") or "")[:40], url, str(msg.get("model") or "")[:300])
        elif kind == "node_eyes":
            note = await asyncio.to_thread(nodes.assign_eyes, str(msg.get("agent") or "")[:40], url, str(msg.get("model") or "")[:300])
        items = await asyncio.to_thread(nodes.listing, bool(msg.get("refresh")) or kind != "nodes")
        synced = await asyncio.to_thread(team.sync_servers, items)      # una sola lista: también para programar
        restart = False
        if kind != "nodes":
            _, restart = await asyncio.to_thread(nodes.apply_capacity)
        cap = await asyncio.to_thread(nodes.capacity)
        await client.send({"type": "nodes", "nodes": [n.public() for n in items], "capacity": cap, "message": note,
                           "restart": restart})
        if kind in ("node_assign", "node_eyes"):
            await send_team(client)
        if synced or kind == "node_remove":
            await send_opencode(client, refresh=True)
    except (nodes.NodeError, team.OpenCodeError, ValueError, TypeError) as e:
        await client.send({"type": "nodes", "error": str(e)})


async def send_usage(client: Client, msg: dict) -> None:
    """Tokens del equipo, de un proyecto o de un agente (usage.py)."""
    from . import usage
    try:
        days, tz = min(3650, max(0, int(msg.get("days") or 0))), min(900, max(-900, int(msg.get("tz") or 0)))
    except (TypeError, ValueError):
        days, tz = 30, 0
    data = await asyncio.to_thread(usage.report, str(msg.get("slug") or "")[:60], str(msg.get("agent") or "")[:40], days, tz)
    await client.send({"type": "usage", "key": str(msg.get("key") or "")[:120], **data})


async def agent_effort(client: Client, kind: str, msg: dict) -> None:
    """Cuánto piensa un agente: los niveles que acepta su modelo y el elegido (effort.py)."""
    from . import effort, worker
    agent = str(msg.get("agent") or "")[:40]
    note = ""
    try:
        agent = team_actions.check_name(agent)
        if kind == "agent_effort_set":
            label = await asyncio.to_thread(effort.choose, agent, str(msg.get("level") or "")[:12])
            note = T("{0} piensa: {1}. Vale desde su próxima tarea.", agents.label(agent), T(label).lower())
        model = await asyncio.to_thread(worker.model_for, agent)
        await client.send({"type": "agent_effort", "agent": agent, "model": model, "message": note,
                           "level": await asyncio.to_thread(effort.chosen, agent), "options": await asyncio.to_thread(effort.options, model)})
    except (effort.EffortError, team_actions.TeamError, OSError) as e:
        await client.send({"type": "agent_effort", "agent": agent, "error": str(e)})


async def team_tuning(client: Client, kind: str, msg: dict) -> None:
    """Poderes de cada agente (skills y herramientas) y memoria de trabajo (contexto) por modelo, con sus estadísticas."""
    from . import context_limits, context_stats, powers
    agent = str(msg.get("agent") or "")[:40]
    try:
        if kind in ("team_powers", "team_power_set"):
            note = ""
            if kind == "team_power_set":
                async with _team_lock:
                    note = await asyncio.to_thread(powers.set_power, agent, str(msg.get("kind") or "")[:10],
                                                   str(msg.get("item") or "")[:80], bool(msg.get("on")))
            else:              # primero sin medir (al instante), después con lo que ocupa cada herramienta
                await client.send({"type": "team_powers", "agent": agent,
                                   "powers": await asyncio.to_thread(powers.view, agent, False)})
            await client.send({"type": "team_powers", "agent": agent, "message": note,
                               "powers": await asyncio.to_thread(powers.view, agent)})
        else:
            note = ""
            if kind == "team_context_set":
                async with _team_lock:
                    note = await asyncio.to_thread(context_limits.set_limit, str(msg.get("kind") or "")[:10],
                                                   str(msg.get("model") or "")[:200], msg.get("value"))
            info = await asyncio.to_thread(context_limits.info)
            stats = await asyncio.to_thread(context_stats.summary)
            per_node = await asyncio.to_thread(context_stats.by_node)
            await client.send({"type": "team_context", "message": note, **info, "stats": stats, "by_node": per_node})
    except (powers.PowersError, context_limits.ContextError, team_actions.TeamError) as e:
        await client.send({"type": "team_powers" if "power" in kind else "team_context", "agent": agent, "error": str(e)})
    except (OSError, ValueError) as e:
        log.exception("equipo: %s falló", kind)
        await client.send({"type": "team_powers" if "power" in kind else "team_context", "agent": agent,
                           "error": T("falló ({0})", type(e).__name__)})


async def project_importing(client: Client, kind: str, msg: dict) -> None:
    """Importar un proyecto que ya existe. Clonar puede tardar: va aparte de las acciones del equipo."""
    s = lambda k, n=200: str(msg.get(k) or "")[:n]           # noqa: E731
    try:
        if kind == "import_options":
            await client.send({"type": "import_options", "root": await asyncio.to_thread(project_import.import_root),
                               "cloud": await asyncio.to_thread(project_import.cloud_agents)})
        elif kind == "import_browse":
            await client.send({"type": "import_browse", **await asyncio.to_thread(project_import.browse, s("path", 1000))})
        elif kind == "import_inspect":
            await client.send({"type": "import_inspect", **await asyncio.to_thread(project_import.inspect, s("path", 1000))})
        elif kind == "import_key":
            await client.send({"type": "import_key", **await asyncio.to_thread(project_import.clone_key, s("url", 400), s("name", 80))})
        elif kind in ("import_folder", "import_clone"):
            who = [str(x)[:40] for x in (msg.get("members") or []) if isinstance(x, str)][:20]
            if kind == "import_folder":
                r = await asyncio.to_thread(project_import.import_folder, s("path", 1000), s("name", 80), s("objective", 1000),
                                            msg.get("env") is not False)
            else:
                r = await asyncio.to_thread(project_import.import_clone, s("url", 400), s("name", 80), s("objective", 1000),
                                            s("token", 400), s("env", project_import.MAX_ENV + 1))
            message = await project_imported(r, who, msg.get("learn") is not False)
            await client.send({"type": "import_done", "ok": True, "slug": r["slug"], "message": message, "report": r["report"]})
            await hub.broadcast({"type": "team", **await asyncio.to_thread(team.team)})
    except (projects.ProjectError, team_actions.TeamError, members.MembersError) as e:
        await client.send({"type": "import_done", "ok": False, "step": kind, "message": str(e)})
    except Exception as e:  # noqa: BLE001 — que la pantalla no quede esperando
        log.exception("importar: %s falló", kind)
        await client.send({"type": "import_done", "ok": False, "step": kind, "message": T("falló ({0})", type(e).__name__)})


async def project_imported(r: dict, who: list[str], learn: bool) -> str:
    """Ya está importado: su equipo, la primera tarea (conocerlo), la memoria y el aviso al agente principal."""
    message = T("«{0}» importado: el equipo trabaja en la rama {1} y {2} queda como está.", r['name'], r['work'], r['base'])
    try:
        first = await project_import.start_team(r["slug"], who, learn)
    except (team_actions.TeamError, members.MembersError, projects.ProjectError) as e:
        first = ""
        message += T(" No pude ponerlo en marcha: {0}.", e)
    if first:
        message += T(" {0} lo está conociendo.", agents.label(first))
    elif learn and who:
        message += T(" Nadie de los elegidos puede hacer el reconocimiento (hace falta alguien que programe).")
    asyncio.create_task(asyncio.to_thread(project_memory.project_created, r["name"], r["slug"],
                                          rumbo.read(r["slug"]).get("objetivo") or ""))
    _notices.append((time.time(), f"Se importó el proyecto «{r['name']}» (slug {r['slug']}), que ya existía"
                     + (f"; {agents.label(first)} está haciendo el reconocimiento" if first else "")
                     + ". Preguntale en UNA frase qué quiere avanzar y qué no hay que tocar, para guardarlo en su rumbo."))
    asyncio.create_task(deliver_notices())
    return message


async def team_do(client: Client, kind: str, msg: dict) -> None:
    """Acciones del panel Equipo (una a la vez). Responde team_done y manda el equipo actualizado."""
    s = lambda k, n=200: str(msg.get(k) or "")[:n]           # noqa: E731
    done_id = s("id", 60) if kind == "team_task" else ""       # la UI ya lo mostró hecho: le confirma o lo revierte
    async with _team_lock:
        try:
            if kind == "team_create":
                r = await team_actions.create_agent(s("name", 40), s("role", 20), s("description", 400), s("soul", 6000),
                                                    s("engine", 12))
                message = T("Listo: {0} se sumó al equipo.", r['name'])
            elif kind == "team_delete":
                name = s("name", 40)
                busy = any(p["id"] == name and p.get("current")
                           for p in (await asyncio.to_thread(team.team))["profiles"])
                permanent = bool(msg.get("permanent"))
                r = await team_actions.delete_agent(name, bool(msg.get("workspace")), busy, permanent)
                message = (f"{r['name']} fue eliminado definitivamente." if permanent
                           else T("{0} fue dado de baja. Queda 30 días en la papelera del equipo.", r['name']))
            elif kind == "team_purge":
                r = await asyncio.to_thread(team_actions.purge_trash, s("id", 80))
                message = T("{0} se eliminó definitivamente.", r['name'])
            elif kind == "team_restore":
                r = await team_actions.restore_agent(s("id", 80))
                message = T("{0} volvió al equipo.", r['name'])
            elif kind == "team_role":
                message = await team_actions.set_role(s("agent", 40), s("role", 20))
            elif kind == "team_engine":
                message = await (team_actions.set_engine_all(s("engine", 12)) if s("agent", 40) == "*"
                                 else team_actions.set_engine(s("agent", 40), s("engine", 12)))
            elif kind == "team_request":
                req = team_requests.get(s("id", 40)) or {}
                busy = req.get("kind") == "baja" and any(
                    p["id"] == req.get("name") and p.get("current")
                    for p in (await asyncio.to_thread(team.team))["profiles"])
                r = await team_requests.resolve(s("id", 40), bool(msg.get("approve")), busy)
                message = r["message"]
            elif kind == "team_assign":
                r = await team_actions.assign_task(s("agent", 40), s("title", 200), s("body", 6000),
                                                   s("model", 200), s("parent", 60), project=s("project", 60))
                message = (T("Tarea asignada a {0}. Primero OpenCode revisa el código (unos minutos, cuando nadie "
                             "esté trabajando) y después arranca.", r['agent']) if r.get("prereview")
                           else T("Tarea asignada a {0}. Empieza en menos de un minuto.", r['agent']))
                # pasos que siguen cuando termina ("y después que lo revise…"): cada uno espera al anterior
                then = [x for x in (msg.get("then") or []) if isinstance(x, dict)][:3]
                prev, chain = r["id"], []
                for step in then:
                    if not prev:
                        break
                    n = await team_actions.assign_task(str(step.get("agent") or "")[:40], str(step.get("title") or "")[:200],
                                                       str(step.get("body") or "")[:6000], parent=prev, project=s("project", 60))
                    prev = n["id"]
                    chain.append(n["agent"])
                if chain:
                    message = T("Tarea asignada a {0}; cuando termine sigue {1}.", r['agent'], T(" y después ").join(chain))
            elif kind == "team_queue":            # pausar / reanudar toda la cola, o eliminar las pausadas
                act = s("action", 10)
                if act not in ("pause", "resume", "delete"):
                    raise team_actions.TeamError(T("acción desconocida"))
                message = await (team_actions.pause_tasks() if act == "pause" else team_actions.resume_tasks() if act == "resume"
                                 else team_actions.delete_tasks())
            elif kind == "team_project_action":
                message = await project_action(s("slug", 60), s("action", 20), msg)
            elif kind == "team_project":
                try:
                    r = await asyncio.to_thread(projects.create, s("name", 80), s("description", 1000), s("kind", 20))
                except projects.ProjectError as e:
                    raise team_actions.TeamError(str(e)) from None
                # quiénes trabajan en él: los que eligió el usuario al crearlo
                picked = [str(x)[:40] for x in (msg.get("members") or []) if isinstance(x, str)][:20]
                try:
                    await asyncio.to_thread(members.set_members, r["slug"], picked)
                except members.MembersError as e:
                    raise team_actions.TeamError(str(e)) from None
                extra = {k: s(k, 1200) for k in ("prioridades", "fuera", "terminado")}
                if any(extra.values()):        # el rumbo que se escribió al crearlo
                    try:
                        await asyncio.to_thread(rumbo.write, r["slug"], {"objetivo": s("description", 1000), **extra})
                    except rumbo.RumboError as e:
                        log.warning("rumbo del proyecto nuevo: %s", e)
                asyncio.create_task(asyncio.to_thread(project_memory.project_created, r["name"], r["slug"], s("description", 1000)))
                message = T("Proyecto «{0}» creado.", r['name'])
            else:
                message = await team_actions.task_action(s("id", 60), s("action", 20), s("text", 2000))
        except team_actions.TeamError as e:
            await client.send({"type": "team_done", "action": kind, "id": done_id, "ok": False, "message": str(e)})
            return
        except (OSError, ValueError) as e:
            log.exception("equipo: %s falló", kind)
            await client.send({"type": "team_done", "action": kind, "id": done_id, "ok": False, "message": T("falló ({0})", type(e).__name__)})
            return
    await client.send({"type": "team_done", "action": kind, "id": done_id, "ok": True, "message": message})
    await hub.broadcast({"type": "team", **await asyncio.to_thread(team.team)})
    # Si se dio de baja al agente con el que se estaba hablando, volver al agente principal.
    if hermes.agent != agents.MAIN and not await asyncio.to_thread(agents.exists, hermes.agent) and hub.turn is None:
        await switch_agent(agents.MAIN)
        await hub.broadcast({"type": "voice_current", "current": voices.current()})
    if kind == "team_request":
        await hub.broadcast(await requests_payload())


async def watch_identity(every: float = 3) -> None:
    """Si cambia el nombre del agente principal (lo guarda él con `equipo nombre` o alguien con
    `hermes profile rename default`), avisa a todos los dispositivos."""
    last = identity.main_name()
    while True:
        await asyncio.sleep(every)
        try:
            now = identity.main_name()
            if now != last:
                last = now
                await hub.broadcast({"type": "identity", "main_name": now, "agent": agent_info(),
                                     "agents": await asyncio.to_thread(agents.listing, hermes.agent)})
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("identidad")


NOTIFY_MODES = ("principal", "toast", "off")
NOTICE_MAX_AGE = 2 * 3600
_notices: list[tuple[float, str]] = []


def notify_mode() -> str:
    mode = state.data.get("team_notify") or "principal"
    return mode if mode in NOTIFY_MODES else "principal"


async def deliver_notices() -> None:
    """El agente principal cuenta lo que pasó en el equipo apenas puede: libre, hablando con ella y con alguien conectado.
    Si estás hablando con un subagente o ella está respondiendo, espera; lo muy viejo se descarta."""
    global _notices
    _notices = [(ts, t) for ts, t in _notices if time.time() - ts < NOTICE_MAX_AGE]
    if not _notices or hub.turn is not None or hermes.agent != "default" or not hub.clients:
        return
    origin = hub.active if hub.active in hub.clients else next(iter(hub.clients))
    lines = "\n".join(t for _, t in _notices)
    _notices = []
    text = (f"[Aviso del equipo]\n{lines}\n\n[Para vos: esto no lo escribió el usuario, es un aviso automático del "
            "equipo. Contáselo en una o dos frases, natural y breve, y si corresponde ofrecé el paso siguiente (revisar "
            "el resultado, abrir la vista previa, encargar otra cosa). No crees tareas por tu cuenta.]")
    await start_turn(origin, text, "notice")


def team_summary(tasks: list[dict], pending: int, alerts: int = 0) -> dict:
    """Lo que muestra la barra sin abrir nada: si alguien trabaja, cuántas cosas te esperan y cuántas
    tareas parecen trabadas o en bucle (punto de alerta en Estado)."""
    working = sum(t["status"] in ("running", "claimed") for t in tasks)
    attention = pending + sum(t["status"] in ("review", "blocked") for t in tasks)
    return {"type": "team_summary", "working": working, "attention": attention, "alerts": alerts}


async def board_alerts(tasks: list[dict]) -> int:
    if not any(t["status"] in ("running", "claimed") for t in tasks):
        return 0
    return pulse.alerts(await asyncio.to_thread(pulse.board))


async def requests_payload() -> dict:
    items = await asyncio.to_thread(team_requests.listing)
    return {"type": "team_requests", "items": [{**r, "label": team_requests.describe(r)} for r in items[:12]]}


async def watch_team(every: float = 5) -> None:
    """Solicitudes nuevas (tarjetas para aprobar) y tareas que terminaron, se bloquearon o piden revisión
    (aviso en pantalla y novedad para el agente principal)."""
    last = None
    last_summary = None
    while True:
        try:
            payload = await requests_payload()
            sig = [(r["id"], r["status"]) for r in payload["items"]]
            if sig != last:
                if last is not None:
                    await hub.broadcast(payload)
                last = sig
            tasks = await asyncio.to_thread(team.tasks)
            summary = team_summary(tasks, sum(r["status"] == "pending" for r in payload["items"]), await board_alerts(tasks))
            if summary != last_summary:
                last_summary = summary
                await hub.broadcast(summary)
            await check_loops(tasks, notify_mode())
            await prereview.tick(tasks, prereview_done)
            changes = await asyncio.to_thread(team_requests.task_changes, tasks)
            mode = notify_mode()
            for t in changes:
                no_oc = False
                try:
                    commit = await asyncio.to_thread(projects.commit_task, t)
                except Exception:  # noqa: BLE001 — sin commit no se pierde nada: queda para la próxima
                    log.exception("equipo: no pude commitear %s", t["id"])
                    commit = None
                if t.get("project") and t.get("status") == "done" and not str(t.get("title", "")).startswith("Revisar:"):
                    await asyncio.to_thread(project_memory.task_finished, projects.name_of(t["project"]), t["project"], t)
                if commit:
                    # Regla: el código se escribe con OpenCode. Si cambió código y no hubo sesión de OpenCode, avisar.
                    try:
                        files = await asyncio.to_thread(projects.commit_files, t["project"], commit)
                        code = [f for f in files if f.split("/")[-1] not in projects.CODE_FREE]
                        if code and await asyncio.to_thread(live.opencode_used, t["id"]) is False:
                            no_oc = True
                    except Exception:  # noqa: BLE001
                        log.exception("equipo: no pude verificar OpenCode en %s", t["id"])
                    pushed = await asyncio.to_thread(projects.autopush, t["project"])
                    if pushed:
                        commit += " (subido)"
                text = team_requests.change_text(t) + (f" [commit {commit} en {t['project']}]" if commit else "") \
                    + (T(" — ojo: cambió código sin usar OpenCode") if no_oc else "")
                await asyncio.to_thread(team_requests.add_news, text)
                await hub.broadcast({"type": "team_event", "text": text, "task": t["id"], "status": t["status"],
                                     "project": t.get("project"), "commit": commit, "notify": mode})
                if mode != "off" and t["status"] in ("done", "blocked", "triage", "review"):
                    from . import push
                    title = {"done": T("Terminó una tarea"), "review": T("Una tarea espera tu revisión")}.get(t["status"], T("Una tarea se trabó"))
                    asyncio.create_task(push.notify_all(title, text[:280], {"kind": "task", "task": t["id"]}))
                if mode == "principal":
                    _notices.append((time.time(), text))
            for t in changes:
                if t.get("project"):
                    await run_flow(t, mode)
            await deliver_notices()
            if changes:
                await hub.broadcast({"type": "team", **await asyncio.to_thread(team.team)})
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — el vigía no puede morir por un error puntual
            log.exception("equipo: vigía")
        await asyncio.sleep(every)


# ---------------------------------------------------------------- ver en vivo a un subagente (live.py)
_watchers: dict = {}          # cliente → asyncio.Task que le manda los pasos nuevos


def watch_task(client: Client, task_id: str) -> None:
    """Empieza (o corta, con task_id vacío) el envío en vivo de lo que hace el agente con esa tarea."""
    old = _watchers.pop(client, None)
    if old:
        old.cancel()
    if task_id and team_actions.TASK_ID.match(task_id):
        _watchers[client] = asyncio.create_task(_watch_loop(client, task_id))


# ---------------------------------------------------------------- panel Estado (pulse.py)
_pulse_watchers: dict = {}


def watch_pulse(client: Client, on: bool) -> None:
    """Empieza (o corta) el envío del estado del sistema a ese dispositivo, cada 2,5 s."""
    old = _pulse_watchers.pop(client, None)
    if old:
        old.cancel()
    if on:
        _pulse_watchers[client] = asyncio.create_task(_pulse_loop(client))


async def pulse_payload(force_services: bool = False) -> dict:
    data, svc = await asyncio.gather(asyncio.to_thread(pulse.board), pulse.services(force_services))
    return {"type": "pulse", **data, "services": svc,
            "main": {"busy": hub.turn is not None and hermes.agent == agents.MAIN, "talking_to": hermes.agent},
            "limits": {"quiet": pulse.QUIET, "stall": pulse.STALL, "loop_warn": live.LOOP, "loop_stop": LOOP_STOP,
                       "cycle_warn": live.CYCLE_WARN, "cycle_stop": CYCLE_STOP}}


async def _pulse_loop(client: Client) -> None:
    first = True
    try:
        while client in hub.clients:
            await client.send(await pulse_payload(force_services=first))
            first = False
            await asyncio.sleep(2.5)
    except asyncio.CancelledError:
        pass
    except Exception:  # noqa: BLE001
        log.exception("estado")
    finally:
        if _pulse_watchers.get(client) is asyncio.current_task():
            _pulse_watchers.pop(client, None)


async def _watch_loop(client: Client, task_id: str) -> None:
    cursor: dict = {}
    first, quiet_after_end = True, 0
    try:
        while client in hub.clients:
            data = await asyncio.to_thread(live.poll, task_id, cursor)
            if first or data["items"] or data["oc"] or data["finished"]:
                await client.send({"type": "team_live", "task": task_id, "reset": first, **data})
            first = False
            if data["finished"]:
                quiet_after_end += 1
                if quiet_after_end >= 2:          # una vuelta más por si quedaba algo por escribir
                    break
            await asyncio.sleep(1.5)
    except asyncio.CancelledError:
        pass
    except Exception:  # noqa: BLE001
        log.exception("equipo: en vivo %s", task_id)
    finally:
        if _watchers.get(client) is asyncio.current_task():
            _watchers.pop(client, None)


LOOP_STOP = 8          # repeticiones casi iguales seguidas: a las 5 se avisa, a las 8 se detiene sola
CYCLE_STOP = 5         # vueltas de la misma secuencia corta: a las 3 se avisa, a las 5 se detiene sola
DONE_NOTE = ("El trabajo de esta tarea YA ESTÁ HECHO: OpenCode lo terminó y lo verificó en el intento anterior, pero el agente "
             "se quedó repitiendo verificaciones. No vuelvas a programar ni a verificar: mirá `git status` una sola vez y "
             "completá la tarea con kanban_complete, resumiendo qué cambió y cómo se prueba.")


async def prereview_done(task_id: str, title: str, ok: bool, release: str) -> None:
    """Aviso cuando termina la revisión previa de una tarea de análisis."""
    text = (T("OpenCode terminó la revisión previa de «{0}» ({1}): el informe quedó en sus comentarios "
              "y la tarea volvió a la cola.", title, task_id) if ok else
            T("La revisión previa de «{0}» ({1}) no salió; la tarea volvió a la cola igual, con su regla.", title, task_id))
    await asyncio.to_thread(team_requests.add_news, text)
    await hub.broadcast({"type": "team_event", "text": text, "task": task_id, "status": "ready", "notify": notify_mode()})
    await hub.broadcast({"type": "team", **await asyncio.to_thread(team.team)})


def rescue_note(loop: dict) -> str:
    """Nota para el reintento de una tarea que se trabó (arranca con una sesión nueva y la lee en los comentarios)."""
    eq = team_actions.equipo_cmd()
    files = ", ".join(loop.get("files") or [])
    return ("NOTA DE RESCATE (de la HMI): en el intento anterior te trabaste repitiendo "
            f"«{loop.get('tool')}: {str(loop.get('args') or '')[:160]}» sin avanzar, y te detuve. Este intento arranca de cero:\n"
            "- No repitas ese comando ni vuelvas a leer el proyecto archivo por archivo"
            + (f" (ya leíste: {files[:400]})" if files else "") + ".\n"
            f"- Si tenés que revisar o entender código: `{eq} revisar \"<qué revisar>\"` (OpenCode lo lee y te da un informe).\n"
            f"- Si tenés que cambiar código: `{eq} programar \"<qué cambiar>\"`.\n"
            "- Lo que vayas sabiendo anotalo en un comentario de la tarea (kanban_comment) antes de seguir: si te detienen, "
            "el próximo intento lo ve.\n"
            "- Si no podés avanzar, bloqueá con kanban_block haciendo UNA pregunta concreta (qué te falta), no sigas probando.")


def _loops_path():
    return settings.data_dir / "loops.json"


async def check_loops(tasks: list[dict], mode: str) -> None:
    """Agente trabado repitiendo lo mismo: avisa y, si sigue, detiene la tarea (no gasta GPU ni reintentos).
    Se recuerda por sesión del agente, así no se repite el aviso después de reiniciar la HMI."""
    try:
        seen = json.loads(_loops_path().read_text())
    except (OSError, ValueError):
        seen = {}
    changed = False
    for t in tasks:
        if t["status"] not in ("running", "claimed"):
            continue
        loop = await asyncio.to_thread(live.loop_info, t["id"])
        if not loop:
            continue
        key = f"{t['id']}:{loop['session']}"
        cycle = loop.get("period", 1) > 1
        if loop.get("reread"):           # vuelve a leer lo mismo a mano (el bucle largo de las tareas de análisis)
            what = (T("volvió a leer {0} veces los mismos {1} archivos o fragmentos, a mano, en vez de usar "
                      "«equipo revisar»", loop['times'], loop['period']))
            stop_at = live.REREAD_STOP
        else:
            what = (T("repitió {0} vueltas la misma secuencia ({1})", loop['times'], loop['args'][:90]) if cycle
                    else T("repitió {0} veces lo mismo ({1}: {2})", loop['times'], loop['tool'], loop['args'][:80]))
            stop_at = CYCLE_STOP if cycle else LOOP_STOP
        if loop["times"] >= stop_at and seen.get(key) != "stopped":
            seen[key] = "stopped"
            changed = True
            # Primer corte: se vuelve a encolar UNA vez, con sesión nueva y una nota (si OpenCode ya había terminado,
            # la nota dice que solo falta cerrar; si no, qué no repetir y cómo seguir). Segundo corte: queda para el
            # usuario (Hermes la pasa a "sin clasificar" y ya no se divide sola en subtareas).
            retry = seen.get(f"requeued:{t['id']}") is None
            try:
                await team_actions.stop_task(t["id"], T("Detenida automáticamente: el agente {0} sin avanzar. "
                                                        "Lo hecho hasta acá quedó guardado; desbloqueala para que siga.", what))
                text = (T("Detuve a {0} en «{1}» ({2}): {3}. Ya la había reintentado una vez, así que quedó "
                          "bloqueada: necesita que la mires (o que le aclares qué hacer).", t['assignee'], t['title'], t['id'], what))
                # Si Hermes ya la había visto bloquearse por lo mismo, la pasa a "sin clasificar" y no se
                # reencola: se le avisa al usuario en vez de decir que se reintenta.
                parked = await asyncio.to_thread(team_actions.task_status, t["id"]) == "triage"
                if parked:
                    text = (T("Detuve a {0} en «{1}» ({2}): {3}. Ya se había trabado antes, así que quedó «por "
                              "definir»: mirala y tocá «Volver a la cola» (o aclarale qué hacer).", t['assignee'], t['title'], t['id'], what))
                elif retry:
                    seen[f"requeued:{t['id']}"] = "1"
                    if loop.get("done"):
                        await team_actions.requeue_done(t["id"], DONE_NOTE)
                        text = (T("Detuve a {0} en «{1}» ({2}): {3}. OpenCode ya había terminado, así que la volví a poner "
                                  "en cola con la indicación de cerrarla.", t['assignee'], t['title'], t['id'], what))
                    elif await asyncio.to_thread(prereview.needed, t["id"]):
                        # tarea de análisis: antes del reintento, el análisis lo hace OpenCode (y después se libera sola)
                        await team_actions.run_hermes("kanban", "comment", t["id"], rescue_note(loop), "--author", "hmi")
                        await team_actions.try_ensure_rules(t["id"])
                        prereview.enqueue(t["id"], "unblock")
                        text = (T("Detuve a {0} en «{1}» ({2}): {3}. Antes de reintentarla, OpenCode hace el análisis y le "
                                  "deja el informe; después vuelve sola a la cola.", t['assignee'], t['title'], t['id'], what))
                    else:
                        await team_actions.requeue_done(t["id"], rescue_note(loop),
                                                        T("Reencolada por la HMI tras un bucle: reintento de cero con una nota."))
                        text = (T("Detuve a {0} en «{1}» ({2}): {3}. La reintento una vez desde cero, con una nota de qué "
                                  "no repetir.", t['assignee'], t['title'], t['id'], what))
            except team_actions.TeamError as e:
                text = T("{0} sigue trabado en «{1}» ({2}) y no pude detenerlo: {3}", t['assignee'], t['title'], t['id'], e)
        elif key not in seen:
            seen[key] = "warned"
            changed = True
            text = T("{0} parece trabado en «{1}» ({2}): {3}. Si sigue así, lo detengo.", t['assignee'], t['title'], t['id'], what)
        else:
            continue
        log.info("equipo: %s", text)
        await asyncio.to_thread(team_requests.add_news, text)
        await hub.broadcast({"type": "team_event", "text": text, "task": t["id"], "status": t["status"],
                             "project": t.get("project"), "notify": mode})
        if mode == "principal":
            _notices.append((time.time(), text))
    if changed:
        if len(seen) > 300:
            seen = dict(list(seen.items())[-200:])
        _loops_path().write_text(json.dumps(seen))


async def run_flow(t: dict, mode: str) -> None:
    """Flujo automático del proyecto (flows.py): revisar, corregir o reintentar. Nunca corta al vigía."""
    slug = t["project"]
    try:
        flow = await asyncio.to_thread(flows.get_flow, slug)
        if not flows.active(flow):
            return
        detail = await asyncio.to_thread(team.task_detail, t["id"]) or {}
        task = {**t, "summary": detail.get("summary") or t.get("summary", ""), "error": detail.get("error") or t.get("error", "")}
        chain = flows.chains().get(t["id"])
        step = flows.plan(task, flow, chain)
        if not step:
            return
        root = step["root"]
        root_detail = detail if root == t["id"] else (await asyncio.to_thread(team.task_detail, root) or {})
        request = flows.original_request(root_detail.get("body", ""))
        title = step["title"]
        kind = step["do"]
        if kind in ("review", "fix", "retry"):
            make = {"review": lambda: flows.review_task(step, task, request), "fix": lambda: flows.fix_task(step, request),
                    "retry": lambda: flows.retry_task(step, request)}[kind]
            name, body = make()
            r = await team_actions.assign_task(step["agent"], name, body, parent=t["id"], created_by="flujo", project=slug)
            if r.get("id"):
                await asyncio.to_thread(flows.record, r["id"], {"kind": kind, "root": root, "round": step["round"],
                                                               "worker": step["worker"], "title": title, "project": slug})
            text = {"review": T("{0} revisa «{1}» (vuelta {2})", step['agent'], title, step['round']),
                    "fix": T("la revisión de «{0}» pidió cambios: {1} los corrige (vuelta {2})", title, step['agent'], step['round']),
                    "retry": T("«{0}» se trabó: {1} lo reintenta (vuelta {2})", title, step['agent'], step['round'])}[kind]
        elif kind == "approved":
            text = T("«{0}» quedó revisada y aprobada", title)
        elif kind == "no_verdict":
            text = T("la revisión de «{0}» terminó sin veredicto claro: conviene mirarla", title)
        else:
            text = T("«{0}»: {1}. Te toca decidir", title, step.get('reason') or T("el flujo se detuvo"))
        text = T("Flujo de {0}: {1}.", projects.name_of(slug), text)
        await asyncio.to_thread(team_requests.add_news, text)
        await hub.broadcast({"type": "team_event", "text": text, "task": t["id"], "status": t["status"],
                             "project": slug, "notify": mode})
        if mode == "principal" and kind in ("approved", "stop", "no_verdict"):
            _notices.append((time.time(), text))      # El agente principal avisa cuando hay algo para vos
        log.info("equipo: %s", text)
    except (team_actions.TeamError, projects.ProjectError) as e:
        log.warning("equipo: el flujo de %s no pudo seguir con %s: %s", slug, t["id"], e)
        await asyncio.to_thread(team_requests.add_news, T("El flujo de {0} no pudo seguir con {1}: {2}.", slug, t["id"], e))
    except Exception:  # noqa: BLE001
        log.exception("equipo: flujo de %s", slug)


async def send_opencode(client: Client, refresh: bool = False) -> None:
    from . import nodes
    try:                                       # los servidores de la lista, también para programar
        await asyncio.to_thread(lambda: team.sync_servers(nodes.listing()))
    except Exception:  # noqa: BLE001
        log.exception("no pude sincronizar los servidores con OpenCode")
    cfg = await asyncio.to_thread(team.opencode_config)
    cfg["models"] = await team.opencode_models(refresh) if cfg.get("available") else []
    await client.send({"type": "opencode", **cfg})


async def opencode_model(client: Client, model: str) -> None:
    try:
        before = await team.set_opencode_model(model)
    except (team.OpenCodeError, OSError, ValueError) as e:
        await client.send({"type": "error", "message": T("No pude cambiar el modelo de OpenCode: {0}.", e)})
        return
    await client.send({"type": "opencode_saved", "model": model, "before": before})
    await send_opencode(client)


async def opencode_servers(client: Client, kind: str, msg: dict) -> None:
    """Servidores de modelos de la red (para OpenCode) y el modelo con el que programa cada agente."""
    s = lambda k, n=300: str(msg.get(k) or "")[:n]         # noqa: E731
    try:
        if kind == "opencode_probe":
            await client.send({"type": "opencode_probe", **await team.probe_server(s("url"), s("key"))})
            return
        if kind == "opencode_server_add":
            models = [str(m)[:120] for m in (msg.get("models") or []) if isinstance(m, str)][:40]
            r = await team.add_server(s("name", 60), s("url"), s("key"), models or None)
            message = T("Servidor agregado con {0} {1}.", len(r['models']), T("modelo") if len(r['models']) == 1 else T("modelos"))
        elif kind == "opencode_server_remove":
            await asyncio.to_thread(team.remove_server, s("id", 60))
            message = "Servidor quitado."
        elif kind == "opencode_account_add":
            n = await team.add_account(s("provider", 40), s("key", 400))
            message = (f"Cuenta guardada: {n} {'modelo' if n == 1 else 'modelos'} disponibles." if n
                       else T("Cuenta guardada, pero OpenCode todavía no ve sus modelos: revisá la clave o tocá "
                              "«Actualizar»."))
        elif kind == "opencode_account_remove":
            await team.remove_account(s("provider", 40))
            message = "Cuenta quitada."
        else:
            r = await team_actions.set_agent_opencode(s("agent", 40), s("model", 200))
            message = T("{0} programa con {1}.", agents.label(r['name']), r['model'] or T("el modelo predeterminado"))
    except (team.OpenCodeError, team_actions.TeamError, OSError, ValueError) as e:
        await client.send({"type": "team_done", "action": kind, "ok": False, "message": str(e)})
        return
    await client.send({"type": "team_done", "action": kind, "ok": True, "message": message})
    await send_opencode(client, refresh=kind not in ("agent_opencode", "opencode_account_add"))
    await hub.broadcast({"type": "team", **await asyncio.to_thread(team.team)})


_opencode_testing: set[str] = set()


async def opencode_test(client: Client, model: str) -> None:
    if model in _opencode_testing:
        return
    _opencode_testing.add(model)
    try:
        result = await team.test_opencode_model(model)
    finally:
        _opencode_testing.discard(model)
    await client.send({"type": "opencode_test", "model": model, **result})


async def send_voices(client: Client) -> None:
    me = who()
    await client.send({"type": "voices", **await voices.listing(), "lang": me.get("lang") or "", "default_lang": settings.stt_language,
                       "langs": voices.LANGS, "agents": {a: {**voices.current(a), "label": voices.label(**voices.current(a))}
                                                         for a in await asyncio.to_thread(agents.names)}})


async def _speaker(key: str, speaker) -> int | None:
    try:
        await voices.catalog()                # el catálogo dice qué voces tienen varios hablantes
    except (httpx.HTTPError, ValueError):
        pass
    return voices.speaker_ok(key, speaker)


async def voice_demo(client: Client, key: str, speaker=None) -> None:
    """Cómo suena una voz: la instalada o de un servicio, diciendo una frase; la del catálogo, su muestra oficial."""
    remote = voice_services.find(key)
    if not remote and not voices.valid_key(key):
        return
    spk = None if remote else await _speaker(key, speaker)
    path = None if remote else voices.installed().get(key)
    try:
        if remote:                             # gasta del servicio: solo quien puede elegir voces
            if not users_allowed(client.role, "agent_voice", ""):
                raise voices.VoiceError(T("tu rol no puede probar voces de un servicio"))
            lang = next((x for x in (remote[2].get("info") or "").replace(",", " ").split() if x in voices.DEMO), "") \
                or (who().get("lang") or settings.stt_language)
            audio, mime = await voice_services.speak(key, voices.DEMO.get(lang, voices.DEMO["es"])), "audio/mpeg"
        elif path and key.split("_")[0] in voices.DEMO:
            audio = await tts.synth(voices.DEMO[key.split("_")[0]], path, spk)
            if not audio:
                raise voices.VoiceError(T("Piper no pudo generar la muestra"))
            mime = "audio/wav"
        else:
            audio, mime = await voices.sample(key, spk), "audio/mpeg"
    except (voices.VoiceError, voice_services.ServiceError, httpx.HTTPError) as e:
        await client.send({"type": "voice_demo", "key": key, "speaker": spk, "error": str(e)})
        return
    await client.send({"type": "voice_demo", "key": key, "speaker": spk, "mime": mime,
                       "data": base64.b64encode(audio).decode()})


async def voice_service(client: Client, kind: str, msg: dict) -> None:
    """Servicios de voz (Más → Voz): sumar, releer sus voces, tope del mes y quitar. Solo el Dueño."""
    s = lambda k, n=200: str(msg.get(k) or "")[:n]           # noqa: E731
    try:
        if kind == "voice_service_add":
            r = await voice_services.add(s("kind", 20), s("url", 300), s("key", 500), s("name", 60), s("model", 120), s("voices", 6000), msg.get("cap"))
            note = T("{0} listo: {1} {2}. Elegí cuál usa cada agente.", r['name'], r['voices'], T("voz") if r['voices'] == 1 else T("voces"))
        elif kind == "voice_service_refresh":
            n = await voice_services.refresh(s("id", 10))
            note = f"Responde bien: {n} {'voz' if n == 1 else 'voces'}."
        elif kind == "voice_service_set":
            await asyncio.to_thread(voice_services.configure, s("id", 10), msg.get("cap"), s("model", 60) or None)
            note = "Guardado."
        else:
            note = T("{0} quitado. Quienes lo usaban vuelven a su voz de Piper.", await asyncio.to_thread(voice_services.remove, s('id', 10)))
    except voice_services.ServiceError as e:
        await client.send({"type": "voice_service", "ok": False, "message": str(e)})
        return
    except OSError as e:
        log.exception("servicio de voz")
        await client.send({"type": "voice_service", "ok": False, "message": T("no pude guardarlo ({0})", type(e).__name__)})
        return
    await client.send({"type": "voice_service", "ok": True, "message": note})
    await send_voices(client)
    await hub.broadcast({"type": "team", **await asyncio.to_thread(team.team)})


async def stt_server(client: Client, kind: str, msg: dict) -> None:
    """Con qué escucha la HMI (Más → Voz): probar un servidor, elegirlo o volver al Whisper propio. Solo el Dueño."""
    s = lambda k, n: str(msg.get(k) or "")[:n]           # noqa: E731
    saved, result = kind == "stt_save", {}
    try:
        if saved and msg.get("mode") == "local":
            await hearing.use_local()
        else:
            result = await (hearing.use_server if saved else hearing.test)(s("url", 300), s("key", 500), s("model", 120))
    except voice_services.ServiceError as e:
        await client.send({"type": "stt", "ok": False, "message": str(e)})
        return
    except OSError as e:
        log.exception("servidor de transcripción")
        await client.send({"type": "stt", "ok": False, "message": T("no pude guardarlo ({0})", type(e).__name__)})
        return
    await client.send({"type": "stt", "ok": True, "saved": saved, **result})
    if saved:
        await send_voices(client)


async def set_ui_lang(client: Client, lang: str) -> None:
    """En qué idioma ve la app esta persona ("" = el de la instalación). La app se recarga sola."""
    if lang and lang not in i18n.LANGS:
        return
    try:
        await asyncio.to_thread(users.set_lang, client.user, lang, "ui_lang")
    except UserError as e:
        await client.send({"type": "error", "message": T("No pude guardarlo: {0}.", e)})
        return
    await client.send({"type": "ui_lang", "lang": ui_lang(client.user)})


async def speech_lang(client: Client, lang: str) -> None:
    """En qué idioma habla esta persona: así la escucha Whisper."""
    if lang not in ("", "auto") and lang not in voices.LANGS:
        return
    try:
        await asyncio.to_thread(users.set_lang, client.user, lang)
    except UserError as e:
        await client.send({"type": "error", "message": T("No pude guardarlo: {0}.", e)})
        return
    await send_voices(client)


async def project_view(client: Client, kind: str, msg: dict) -> None:
    """Vista previa (abrir, prender, apagar, logs) y visor de código de un proyecto."""
    slug = str(msg.get("slug") or "")[:60]
    out = {"type": kind, "slug": slug}
    try:
        if not projects.exists(slug):
            raise projects.ProjectError(T("ese proyecto no existe"))
        if kind == "preview_open":
            out["url"] = preview.open_url(slug, str(msg.get("version") or "")[:40], client.ws.headers.get("host", ""))
        elif kind == "preview_start":
            out["status"] = await preview.runner.start(slug)
            out["url"] = preview.open_url(slug, host=client.ws.headers.get("host", ""))
        elif kind == "preview_stop":
            await preview.runner.stop(slug)
        elif kind == "preview_logs":
            out["log"] = await asyncio.to_thread(preview.runner.tail, slug)
        elif kind == "project_tree":
            out["path"] = str(msg.get("path") or "")[:400]
            out["items"] = await asyncio.to_thread(projects.tree, slug, out["path"])
        elif kind == "project_file":
            out["file"] = await asyncio.to_thread(projects.read_file, slug, str(msg.get("path") or "")[:400],
                                                  str(msg.get("version") or "")[:40])
        elif kind == "project_diff":
            out["diff"] = await asyncio.to_thread(projects.diff, slug, str(msg.get("hash") or "")[:40])
        if kind in ("preview_start", "preview_stop"):
            out["preview"] = await asyncio.to_thread(preview.describe, slug)
            out["log"] = await asyncio.to_thread(preview.runner.tail, slug, 40)
    except (projects.ProjectError, RuntimeError, OSError) as e:
        out["error"] = str(e)
        if kind == "preview_start":
            out["log"] = await asyncio.to_thread(preview.runner.tail, slug, 60)
            out["preview"] = await asyncio.to_thread(preview.describe, slug)
    await client.send(out)


async def set_agent_voice(client: Client, agent: str, key: str, speaker=None) -> None:
    """Voz de un agente, de Piper o de un servicio (sin tener que estar hablando con él)."""
    remote = voice_services.find(key)
    path = voices.installed().get(key) if voices.valid_key(key) else None
    if not (path or remote) or not await asyncio.to_thread(agents.exists, agent):
        await client.send({"type": "error", "message": T("No pude cambiar esa voz.")})
        return
    spk = None if remote else await _speaker(key, speaker)
    voices.save(agent, key, spk)
    if agent == hermes.agent:
        if path:
            tts.use(path, spk)
        await hub.broadcast({"type": "voice_current", "current": voices.current()})
    log.info("voz de %s: %s%s", agent, voices.label(key, spk), f" (hablante {spk})" if spk is not None else "")
    await send_voices(client)
    await hub.broadcast({"type": "team", **await asyncio.to_thread(team.team)})
    asyncio.create_task(voice_demo(client, key, spk))


async def download_voice(client: Client, key: str) -> None:
    async def progress(pct: int) -> None:
        await client.send({"type": "voice_progress", "key": key, "pct": pct})
    try:
        await voices.download(key, progress)
        if not await tts.synth(voices.DEMO.get(key.split("_")[0]) or "1 2 3", voices.installed()[key]):
            voices.remove(key)                 # algunos idiomas piden piezas que esta versión de Piper no trae
            raise voices.VoiceError(T("se bajó, pero a la versión de Piper de la app le faltan piezas para ese idioma"))
    except (voices.VoiceError, httpx.HTTPError, OSError) as e:
        log.warning("descarga de la voz %s: %s", key, e)
        await client.send({"type": "voice_progress", "key": key, "error": str(e)})
    else:
        await client.send({"type": "voice_progress", "key": key, "done": True})
    await send_voices(client)


async def starter_voice_ready(key: str) -> None:
    """Llegó una de las voces con que arranca una instalación nueva: la primera ya habla."""
    path = voices.installed().get(key)
    if path and not tts.available:
        tts.use(path, None)
        await tts.warm_up()
        await hub.broadcast_all({"type": "voice_current", "current": voices.current("default")})


async def restart_gateway(client: Client) -> None:
    await hub.broadcast({"type": "gateway", "state": "restarting"})
    ok, msg = await system.restart_gateway()
    if not ok:
        await client.send({"type": "gateway", "state": "failed", "message": msg or T("systemctl falló")})
        return
    for _ in range(40):                       # esperar a que vuelva (hasta ~40 s)
        await asyncio.sleep(1)
        if await hermes.health():
            break
    up = await hermes.health()
    await hub.broadcast({"type": "gateway", "state": "up" if up else "down"})
    await send_system(client)


app.mount("/", StaticFiles(directory=settings.public_dir), name="static")


_summarizing = False


async def summarize_and_continue(client: Client) -> None:
    """Resumir y seguir: resume la conversación actual y abre una nueva con el resumen como contexto oculto."""
    global _summarizing
    if hub.turn or _summarizing:
        await client.send({"type": "error", "message": T("Esperá a que termine de responder.")})
        return
    _summarizing = True
    try:
        sid = state.session_id
        sess = await hermes.get_session(sid) or {}
        title = session_summary(sess)["title"] if sess else T("Conversación")
        items = await conversation_history(sid, limit=160)
        await hub.broadcast({"type": "summarizing", "on": True})
        try:
            text = await summarize.summarize(items, agents.label(hermes.agent))
        except summarize.LLMError as e:
            await client.send({"type": "error", "message": T("No pude resumir: {0}.", e)})
            return
        log.info("resumir y seguir: %s (%d mensajes) → resumen de %d caracteres", sid, len(items), len(text))
        await switch_session(new_session_id(), [], pending_context=summarize.context_block(title, text),
                             resume_title=title, resumed={"title": title, "label": T("un resumen")},
                             previous=history_payload(items[-4:]), summary=text)
    finally:
        _summarizing = False
        await hub.broadcast({"type": "summarizing", "on": False})


async def transcribe_b64(data: str, mime: str) -> str:
    """Audio dictado (base64) → texto. ValueError con un mensaje para la persona si no se puede."""
    try:
        audio = base64.b64decode(data or "", validate=True)
    except ValueError:
        audio = b""
    if not audio or len(audio) > settings.max_audio_bytes:
        raise ValueError(T("audio inválido o demasiado largo"))
    try:
        text = await stt.transcribe(audio, mime or "audio/webm")
    except Exception as e:  # noqa: BLE001 — remoto y local fallaron
        log.error("Whisper (dictado): %s", type(e).__name__)
        raise ValueError(T("no pude transcribir el audio")) from None
    if is_noise_transcript(text):
        raise ValueError(T("no se escuchó nada: probá de nuevo más cerca del micrófono"))
    return text.strip()


async def project_rumbo(client: Client, kind: str, msg: dict) -> None:
    """Rumbo del proyecto: guardarlo (en su AGENTS.md) o armar un borrador con lo que el usuario cuenta."""
    slug = str(msg.get("slug") or "")[:60]
    try:
        if kind == "project_rumbo_set":
            r = msg.get("rumbo") if isinstance(msg.get("rumbo"), dict) else {}
            saved = await asyncio.to_thread(rumbo.write, slug, r, str(msg.get("motivo") or "")[:400])
            await client.send({"type": "project_rumbo", "slug": slug, "rumbo": saved, "saved": True})
            await client.send({"type": "team_project_detail", "slug": slug,
                               "project": await asyncio.to_thread(projects.detail, slug)})
            return
        text = str(msg.get("text") or "")[:3000]
        if msg.get("data"):
            try:
                audio = base64.b64decode(msg.get("data") or "", validate=True)
            except ValueError:
                audio = b""
            if not audio or len(audio) > settings.max_audio_bytes:
                raise rumbo.RumboError(T("audio inválido o demasiado largo"))
            try:
                text = await stt.transcribe(audio, str(msg.get("mime") or "audio/webm"))
            except Exception as e:  # noqa: BLE001
                log.error("Whisper (rumbo): %s", type(e).__name__)
                raise rumbo.RumboError(T("no pude transcribir el audio")) from None
            if is_noise_transcript(text):
                raise rumbo.RumboError(T("no se escuchó nada: probá de nuevo más cerca del micrófono"))
            await client.send({"type": "project_rumbo", "slug": slug, "heard": text.strip()})
        draft = await rumbo.draft(slug, text)
        await client.send({"type": "project_rumbo", "slug": slug, "draft": draft, "text": text})
    except rumbo.RumboError as e:
        await client.send({"type": "project_rumbo", "slug": slug, "error": f"{str(e)[:1].upper()}{str(e)[1:]}."})
