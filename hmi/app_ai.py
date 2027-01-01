"""La inteligencia artificial para las aplicaciones que se hacen con HMI: una sola puerta, con el formato de OpenAI.

  POST …/v1/chat/completions       texto y fotos (la foto, dentro del mensaje)
  POST …/v1/audio/transcriptions   voz → texto
  POST …/v1/audio/speech           texto → voz
  GET  …/v1/models                 qué hay ahora: texto, vision, escucha, voz

La aplicación no elige un modelo con nombre: pide «texto» o «vision» y contesta el que HMI use hoy. No conoce la dirección de los
modelos ni sus claves. Recibe AI_BASE_URL y AI_API_KEY:

  - en desarrollo (la vista previa, las pruebas, la terminal): el puerto interno de HMI, por el proxy de los contenedores;
  - publicada: la Puerta de Infra. Como Infra no sabe llegar a HMI, es HMI la que se conecta y pregunta si hay pedidos (`link`).
    Con HMI apagada la aplicación recibe un 503 y sigue andando sin esto.

Lo de internet (modelos y voces) queda afuera salvo que el Dueño lo habilite en ese proyecto: puede costar y saca los datos de la casa.
Se guarda en data/app-ai.json (600): el secreto de las claves, lo que puede cada proyecto y cuánto usó en el mes.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import re
import secrets
import threading
import time
from collections import Counter
from pathlib import Path

import httpx

from . import providers
from .config import settings
from .i18n import T

log = logging.getLogger("hmi.app_ai")

BASE, KEY = "AI_BASE_URL", "AI_API_KEY"
VARS = (BASE, KEY)
WHAT = ("texto", "vision", "escucha", "voz")
MAX_BODY = 16 * 1024 * 1024
MAX_OUT = 4096
MAX_SPEECH = 3000                    # letras por pedido
AT_ONCE = 2                          # pedidos de una misma aplicación a la vez
YIELD = 20                           # cuánto espera que un agente deje lugar antes de ponerse en la fila del servidor
_PASS = ("temperature", "top_p", "stop", "seed", "response_format", "tools", "tool_choice", "presence_penalty", "frequency_penalty")
_DATA = re.compile(r"data:image/(jpeg|png|webp);base64,[A-Za-z0-9+/=\s]+")
_lock = threading.Lock()


class AIError(Exception):
    """`code` lo lee la aplicación; el texto es para quien la programa y para quien la usa."""

    def __init__(self, status: int, code: str, text: str):
        super().__init__(text)
        self.status, self.code = status, code


# ---------------------------------------------------------------- lo que puede cada proyecto

def _path() -> Path:
    return settings.data_dir / "app-ai.json"


def _read() -> dict:
    try:
        d = json.loads(_path().read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(d: dict) -> None:
    from .auth import _write_private
    _write_private(_path(), d)


def _secret() -> str:
    with _lock:
        d = _read()
        if not d.get("secret"):
            d["secret"] = secrets.token_hex(32)
            _write(d)
        return d["secret"]


def key_for(slug: str) -> str:
    """Siempre la misma para un proyecto: no hay que guardarla ni volver a ponerla."""
    return f"{slug}.{hmac.new(_secret().encode(), slug.encode(), hashlib.sha256).hexdigest()[:40]}"


def who(token: str) -> str:
    """El proyecto de una clave, o ""."""
    slug = token.rpartition(".")[0]
    return slug if slug and hmac.compare_digest(token.encode(), key_for(slug).encode()) else ""


def options(slug: str) -> dict:
    a = (_read().get("apps") or {}).get(slug) or {}
    return {"on": not a.get("off"), "net": bool(a.get("net"))}


def set_options(slug: str, on: bool | None = None, net: bool | None = None) -> None:
    with _lock:
        d = _read()
        a = d.setdefault("apps", {}).setdefault(slug, {})
        if on is not None:
            a["off"] = not on
        if net is not None:
            a["net"] = net
        _write(d)


def _count(slug: str, what: str) -> None:
    month = time.strftime("%Y-%m")
    with _lock:
        d = _read()
        a = d.setdefault("apps", {}).setdefault(slug, {})
        if (a.get("used") or {}).get("month") != month:
            a["used"] = {"month": month}
        a["used"][what] = a["used"].get(what, 0) + 1
        _write(d)


def forget(slug: str) -> None:
    with _lock:
        d = _read()
        if (d.get("apps") or {}).pop(slug, None) is not None:
            _write(d)


def public(slug: str) -> dict:
    """Para la pantalla del proyecto. Consulta los servidores: en un hilo."""
    used = ((_read().get("apps") or {}).get(slug) or {}).get("used") or {}
    if used.get("month") != time.strftime("%Y-%m"):
        used = {}
    opts = options(slug)
    return {**opts, "has": available(opts["net"]), "used": {k: used[k] for k in WHAT if used.get(k)}}


# ---------------------------------------------------------------- con qué contesta

def _model(what: str, net: bool) -> dict | None:
    """{url, model, key} del que contesta ahora. Sin permiso para internet, uno de la casa."""
    from . import eyes, main_model, nodes, system
    if what == "vision":
        m = eyes.resolve()
        if m and (net or not nodes.outside(m["url"])):
            return m
        found = nodes.vision_models()
    else:
        m = system.models().get("main")
        if m and m.get("url") and m.get("model") and (net or not nodes.outside(m["url"])):
            n = nodes.find(m["url"])
            if n is None or n.ok:
                return m
        found = main_model.pick(nodes.listing())[0]
    n = next(((n, x) for n, x in found if net or not nodes.outside(n.url)), None)
    return {"url": n[0].url, "model": n[1], "key": n[0].key or ""} if n else None


def available(net: bool) -> dict[str, bool]:
    from . import hearing, nodes, voices
    from .runtime import stt
    srv = hearing.server(settings.stt_url)
    return {"texto": bool(_model("texto", net)), "vision": bool(_model("vision", net)),
            "escucha": stt.local_available or bool(srv and (net or not nodes.outside(srv["url"]))),
            "voz": bool(voices.installed()) or net and voices.available()}


_running: Counter = Counter()        # cuántos pedidos de aplicaciones tiene cada servidor
_mine: Counter = Counter()           # y cada aplicación


async def _turn(url: str) -> None:
    """Primero los agentes y la charla: si no queda lugar, espera un poco. Después entra de a una, en la fila del servidor."""
    from . import nodes, worker
    end = time.time() + YIELD
    while True:
        n = await asyncio.to_thread(nodes.find, url)
        room = (nodes._sessions(n) if n and n.ok else 1) - sum(j.node == url and not j.waiting for j in list(worker.jobs.values()))
        if _running[url] < room or (time.time() > end and not _running[url]):
            return
        if time.time() > end + 100:
            raise AIError(503, "ocupada", T("El modelo está ocupado: probá en un momento."))
        await asyncio.sleep(0.5)


def _messages(raw) -> tuple[list, bool]:
    """Los mensajes, y si traen fotos. Una foto va adentro del pedido: una dirección haría que el servidor de modelos la buscara."""
    if not isinstance(raw, list) or not raw or not all(isinstance(m, dict) for m in raw):
        raise AIError(400, "pedido", T("Falta `messages`: una lista de mensajes."))
    seen = False
    for m in raw:
        for part in m["content"] if isinstance(m.get("content"), list) else ():
            kind = part.get("type") if isinstance(part, dict) else None
            if kind == "image_url":
                url = part.get("image_url")
                url = url.get("url") if isinstance(url, dict) else url
                if not isinstance(url, str) or not _DATA.fullmatch(url):
                    raise AIError(400, "foto", T("La foto va adentro del mensaje, en JPEG, PNG o WebP: `data:image/jpeg;base64,…`"))
                part["image_url"] = {"url": url}
                seen = True
            elif kind != "text":
                raise AIError(400, "pedido", T("Cada parte de un mensaje es `text` o `image_url`."))
    return raw, seen


async def _chat(slug: str, net: bool, data: bytes):
    from . import usage
    try:
        p = json.loads(data)
        assert isinstance(p, dict)
        limit = min(max(int(p.get("max_completion_tokens") or p.get("max_tokens") or 1024), 1), MAX_OUT)
    except (ValueError, TypeError, AssertionError):
        raise AIError(400, "pedido", T("El pedido no es un JSON válido.")) from None
    messages, photo = _messages(p.get("messages"))
    what = "vision" if photo else "texto"
    m = await asyncio.to_thread(_model, what, net)
    if not m:
        raise AIError(503, "sin_modelo", T("Ningún modelo de tus servidores ve fotos en este momento.") if photo else T("Ningún modelo de tus servidores contesta en este momento."))
    stream = bool(p.get("stream"))
    body = {"model": m["model"], "messages": messages, "max_tokens": limit, "stream": stream, **{k: p[k] for k in _PASS if k in p},
            "chat_template_kwargs": {"enable_thinking": bool(p.get("think"))}}          # sin pedirlo, contesta directo
    if stream:
        body["stream_options"] = {"include_usage": True}
    headers = {"Authorization": f"Bearer {m['key']}"} if m.get("key") else {}
    await _turn(m["url"])
    _running[m["url"]] += 1
    c = httpx.AsyncClient(timeout=httpx.Timeout(connect=5, read=240, write=60, pool=5), trust_env=False)
    r, handed = None, False

    async def close():
        _running[m["url"]] -= 1
        if r is not None:
            await r.aclose()
        await c.aclose()

    async def ask():
        return await c.send(c.build_request("POST", f"{m['url']}/chat/completions", json=providers.ask(m["url"], body), headers=headers), stream=True)
    try:
        r = await ask()
        if r.status_code == 400:                                      # servidores que no aceptan chat_template_kwargs
            await r.aclose()
            body.pop("chat_template_kwargs")
            r = await ask()
        if r.status_code != 200:
            why = (await r.aread()).decode(errors="replace")[:300]
            log.warning("aplicación %s: el modelo contestó %s: %s", slug, r.status_code, why)
            raise AIError(400 if r.status_code == 400 else 502, "modelo", T("El modelo rechazó el pedido ({0}).", r.status_code))
        await asyncio.to_thread(_count, slug, what)
        if not stream:
            out = json.loads(await r.aread())
            usage.record(m["url"], m["model"], out.get("usage"), slug=slug)
            out["model"] = what
            return 200, "application/json", json.dumps(out, ensure_ascii=False).encode()
        handed = True

        async def flow():
            tail = b""
            try:
                async for x in r.aiter_bytes():
                    tail = (tail + x)[-4000:]
                    yield x
            finally:
                await close()
                if u := re.findall(rb'"usage":\s*(\{.*\})', tail):
                    try:
                        usage.record(m["url"], m["model"], json.JSONDecoder().raw_decode(u[-1].decode(errors="replace"))[0], slug=slug)
                    except ValueError:
                        pass
        return 200, "text/event-stream", flow()
    except (httpx.HTTPError, ValueError) as e:
        log.warning("aplicación %s: %r", slug, e)
        raise AIError(502, "modelo", T("El modelo no contestó.")) from None
    finally:
        if not handed:
            await close()


_AUDIO = {"webm": "audio/webm", "ogg": "audio/ogg", "oga": "audio/ogg", "m4a": "audio/mp4", "mp4": "audio/mp4", "aac": "audio/mp4", "mp3": "audio/mpeg", "wav": "audio/wav"}


def _file(data: bytes, mime: str) -> tuple[bytes, str, str]:
    """(contenido, nombre, tipo) del campo `file` de un formulario. Lo mínimo: un archivo, sin sumar una librería."""
    m = re.search(r'boundary="?([^";,]{1,100})"?', mime)
    if mime.lower().startswith("multipart/form-data") and m:
        mark = b"\r\n--" + m[1].strip().encode("latin-1", "replace")
        for part in (b"\r\n" + data).split(mark)[1:-1]:
            head, sep, content = part.partition(b"\r\n\r\n")
            text = head.decode(errors="replace")
            if sep and re.search(r'(?i)content-disposition:[^\r\n]*[; ]name="?file"?(?:[;\r\n]|$)', text):
                name, kind = re.search(r'filename="([^"]*)"', text), re.search(r"(?i)content-type:\s*([^;\s]+)", text)
                return content, name[1] if name else "", kind[1].lower() if kind else ""
    raise AIError(400, "pedido", T("Falta el audio: un formulario con el campo `file`."))


async def _hear(slug: str, net: bool, data: bytes, mime: str):
    from . import hearing, nodes
    from .runtime import stt
    audio, name, kind = _file(data, mime)
    kind = _AUDIO.get(name.rpartition(".")[2].lower()) or {"audio/x-wav": "audio/wav", "audio/wave": "audio/wav", "audio/mp3": "audio/mpeg", "audio/x-m4a": "audio/mp4", "video/webm": "audio/webm", "video/mp4": "audio/mp4"}.get(kind, kind)
    if not audio or kind not in _AUDIO.values():
        raise AIError(400, "audio", T("El audio tiene que ser WebM, OGG, MP4, MP3 o WAV."))
    srv = hearing.server(settings.stt_url)
    try:
        if srv and not net and nodes.outside(srv["url"]):
            if not stt.local_available:
                raise AIError(503, "sin_modelo", T("No hay con qué pasar la voz a texto en tus servidores."))
            text = await stt._transcribe_local(audio, kind)
        else:
            text = await stt.transcribe(audio, kind)
    except AIError:
        raise
    except Exception as e:  # noqa: BLE001 — ffmpeg, Whisper o el servidor
        log.warning("aplicación %s: no pude escuchar: %r", slug, e)
        raise AIError(502, "audio", T("No se pudo entender ese audio.")) from None
    await asyncio.to_thread(_count, slug, "escucha")
    return 200, "application/json", json.dumps({"text": text}, ensure_ascii=False).encode()


async def _speak(slug: str, net: bool, data: bytes):
    from . import nodes, voice_services, voices
    from .runtime import tts
    from .voice import speakable
    try:
        text = str(json.loads(data)["input"]).strip()
    except (ValueError, KeyError, TypeError):
        raise AIError(400, "pedido", T("Falta `input`: el texto para decir.")) from None
    if not text or len(text) > MAX_SPEECH:
        raise AIError(400, "largo", T("El texto para decir tiene que tener entre 1 y {0} letras.", MAX_SPEECH))
    v = voices.current()
    f = voice_services.find(v["key"])
    if f and not net and (f[1].get("kind") == "elevenlabs" or nodes.outside(f[1].get("url") or "")):
        v = voices.backup()
        path = voices.installed().get(v["key"]) or next(iter(voices.installed().values()), None)
        audio = await tts.synth(speakable(text), path, v.get("speaker")) if path else None
    else:
        audio = await voices.say(text)
    if not audio:
        raise AIError(503, "sin_modelo", T("No hay una voz para decirlo."))
    await asyncio.to_thread(_count, slug, "voz")
    return 200, "audio/wav" if audio[:4] == b"RIFF" else "audio/mpeg", audio


# ---------------------------------------------------------------- la puerta

def _error(e: AIError) -> tuple[int, str, bytes]:
    return e.status, "application/json", json.dumps({"error": {"message": str(e), "type": "hmi", "code": e.code}}, ensure_ascii=False).encode()


async def serve(slug: str, method: str, path: str, mime: str, data: bytes):
    """(estado, tipo, contenido o generador) de un pedido de esa aplicación. Nunca lanza."""
    opts = await asyncio.to_thread(options, slug)
    if not opts["on"]:
        return _error(AIError(403, "apagada", T("Este proyecto tiene la inteligencia artificial apagada.")))
    path = path.strip("/").removeprefix("v1/")
    if method == "GET" and path == "models":
        has = await asyncio.to_thread(available, opts["net"])
        return 200, "application/json", json.dumps({"object": "list", "data": [{"id": k, "object": "model", "owned_by": "hmi"} for k in WHAT if has[k]]}).encode()
    if method != "POST" or path not in ("chat/completions", "audio/transcriptions", "audio/speech"):
        return _error(AIError(404, "pedido", T("Eso no existe. Hay: chat/completions, audio/transcriptions, audio/speech y models.")))
    if len(data) > MAX_BODY:
        return _error(AIError(413, "grande", T("Es demasiado grande: achicá la foto o el audio.")))
    if _mine[slug] >= AT_ONCE:
        return _error(AIError(429, "ocupada", T("Ya hay otros pedidos de esta aplicación en curso: probá en un momento.")))
    _mine[slug] += 1
    try:
        if path == "chat/completions":
            return await _chat(slug, opts["net"], data)
        return await (_hear(slug, opts["net"], data, mime) if path == "audio/transcriptions" else _speak(slug, opts["net"], data))
    except AIError as e:
        return _error(e)
    except Exception:  # noqa: BLE001 — una aplicación nunca puede voltear a HMI
        log.exception("aplicación %s: %s", slug, path)
        return _error(AIError(500, "error", T("Algo falló de este lado: probá de nuevo.")))
    finally:
        _mine[slug] -= 1


async def http(request):
    """En desarrollo: el puerto interno, solo para los contenedores de los proyectos."""
    from starlette.responses import Response, StreamingResponse
    auth = request.headers.get("authorization", "")
    slug = await asyncio.to_thread(who, auth[7:].strip() if auth.lower().startswith("bearer ") else "")
    if not slug:
        status, mime, out = _error(AIError(401, "clave", T("Falta la clave: usá AI_API_KEY del entorno.")))
    else:
        data = b""
        async for x in request.stream():
            data += x
            if len(data) > MAX_BODY:
                break
        status, mime, out = await serve(slug, request.method, request.path_params["p"], request.headers.get("content-type", ""), data)
    return Response(out, status, media_type=mime) if isinstance(out, bytes) else StreamingResponse(out, status, media_type=mime)


# ---------------------------------------------------------------- las publicadas

async def _answer(c: httpx.AsyncClient, ask: dict) -> None:
    where = f"/api/ia/{ask['id']}"
    try:
        r = await c.get(where)
        if r.status_code != 200:
            return                                                    # la aplicación ya se fue
        status, mime, out = await serve(ask["slug"], ask["metodo"], ask["ruta"], ask["tipo"], r.content)
        await c.post(where, content=out, headers={"X-Estado": str(status), "Content-Type": mime})
    except (httpx.HTTPError, OSError, KeyError) as e:
        log.info("aplicación %s: se cortó la respuesta: %r", ask.get("slug"), e)


async def _attend(d: dict) -> None:
    """Una Infra: pregunta si hay pedidos y los contesta, sin esperar uno para atender otro."""
    from . import casa
    busy: set[asyncio.Task] = set()
    wait = 5
    while True:
        try:
            async with await asyncio.to_thread(casa.async_client, d) as c:
                while True:
                    r = await c.get("/api/ia")
                    if r.status_code == 404:                          # una Infra de antes
                        wait = 600
                        break
                    out = r.json()
                    if not out.get("ok"):
                        raise ValueError(out.get("error"))
                    wait = 5
                    for ask in out.get("pedidos") or []:
                        t = asyncio.create_task(_answer(c, ask))
                        busy.add(t)
                        t.add_done_callback(busy.discard)
        except (httpx.HTTPError, OSError, ValueError, casa.CasaError) as e:
            log.debug("ia para %s: %r", d["id"], e)
            wait = min(wait * 2, 60)
        await asyncio.sleep(wait)


async def link() -> None:
    """Una conexión por Infra, al día con las que haya."""
    from . import casa
    on: dict[tuple, asyncio.Task] = {}
    try:
        while True:
            now = {(d["id"], d["url"], d["key"]): d for d in await asyncio.to_thread(casa.houses)}
            for k in [k for k, t in on.items() if k not in now or t.done()]:
                on.pop(k).cancel()
            for k, d in now.items():
                if k not in on:
                    on[k] = asyncio.create_task(_attend(d))
            await asyncio.sleep(10)
    finally:
        for t in on.values():
            t.cancel()
