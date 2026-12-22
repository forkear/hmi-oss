"""Servicios de voz además de Piper: un servidor propio (formato de OpenAI) o ElevenLabs.

La HMI no instala ni configura nada: el usuario da la dirección (y la clave, si hace falta) y se conecta.

  openai      cualquier servidor con POST …/v1/audio/speech: Kokoro-FastAPI, LocalAI, openedai-speech, Speaches… y OpenAI.
              Las voces se leen de GET …/v1/audio/voices; si el servidor no las informa, se escriben a mano.
  elevenlabs  api.elevenlabs.io: las voces de la cuenta.

Una voz de un servicio se nombra `srv:<servicio>:<voz>`. Si el servicio falla, se queda sin crédito o llega al tope del
mes, la frase la dice Piper (ver voices.say): nadie se queda mudo.

Se guarda en data/voice-services.json (600: tiene las claves, que nunca salen hacia la pantalla) y lo usado en el mes en
data/voice-usage.json.
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import threading
import time
from pathlib import Path

import httpx

from .i18n import T
from .config import settings

log = logging.getLogger("hmi.voices")

KINDS = {"openai": "Servidor de voz", "elevenlabs": "ElevenLabs"}
ELEVEN = "https://api.elevenlabs.io"
ELEVEN_MODELS = {"eleven_flash_v2_5": "Rápido", "eleven_multilingual_v2": "Mejor calidad (más lento)"}
OPENAI_HOST = "api.openai.com"
# OpenAI no tiene una dirección para listar sus voces: estas son las de su documentación
OPENAI_VOICES = ["alloy", "ash", "ballad", "coral", "echo", "fable", "nova", "onyx", "sage", "shimmer", "verse"]
PAID_CAP = 30_000                    # tope inicial de caracteres por mes en un servicio pago (se cambia)
MAX_AUDIO = 12 * 1024 * 1024
MAX_VOICES = 500
REST = 60                            # después de una falla, no insistir durante este tiempo (cada frase esperaría)
TIMEOUT = httpx.Timeout(30, connect=4)
_URL = re.compile(r"^https?://[A-Za-z0-9.\-]+(:\d{1,5})?(/[A-Za-z0-9._~\-/]*)?$")
_KEY = re.compile(r"^srv:([a-z0-9]{6}):(.{1,120})$", re.S)
_lock = threading.Lock()
_resting: dict[str, tuple[float, str]] = {}


class ServiceError(Exception):
    pass


# ---------------------------------------------------------------- guardar

def _path() -> Path:
    return settings.data_dir / "voice-services.json"


def _usage_path() -> Path:
    return settings.data_dir / "voice-usage.json"


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def _all() -> dict[str, dict]:
    return _read(_path())


def _month() -> str:
    return time.strftime("%Y-%m")


def used(sid: str) -> int:
    return int((_read(_usage_path()).get(_month()) or {}).get(sid) or 0)


def _spend(sid: str, n: int, cap: int) -> bool:
    """Anota `n` caracteres antes de pedirlos (dos frases a la vez no se pasan del tope). False: no entran."""
    with _lock:
        data = _read(_usage_path())
        month = data.get(_month()) or {}
        total = int(month.get(sid) or 0) + n
        if cap and total > cap:
            return False
        month[sid] = total
        _write(_usage_path(), {_month(): month})             # los meses anteriores no hacen falta
        return True


def _refund(sid: str, n: int) -> None:
    with _lock:
        data = _read(_usage_path())
        month = data.get(_month()) or {}
        month[sid] = max(0, int(month.get(sid) or 0) - n)
        _write(_usage_path(), {_month(): month})


def external(s: dict) -> bool:
    """¿Lo que dicen los agentes sale de la red? (una dirección con nombre público o el servicio de afuera)"""
    if s.get("kind") == "elevenlabs":
        return True
    host = re.sub(r"^https?://|[:/].*$", "", s.get("url") or "").lower()
    if re.fullmatch(r"(10|127)\.[\d.]+|192\.168\.[\d.]+|172\.(1[6-9]|2\d|3[01])\.[\d.]+|100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.[\d.]+", host):
        return False
    return "." in host and not host.endswith((".lan", ".local", ".home", ".internal", ".home.arpa", ".ts.net"))


def public() -> list[dict]:
    """Para la pantalla: todo menos la clave."""
    now = time.time()
    return [{"id": sid, "kind": s["kind"], "kind_label": KINDS[s["kind"]], "name": s["name"], "url": s.get("url") or "",
             "model": s.get("model") or "", "has_key": bool(s.get("key")), "external": external(s), "cap": int(s.get("cap") or 0),
             "used": used(sid), "voices": [{"key": f"srv:{sid}:{v['id']}", "name": v["name"], "info": v.get("info") or ""} for v in s["voices"]],
             "problem": _resting[sid][1] if sid in _resting and _resting[sid][0] > now else ""}
            for sid, s in sorted(_all().items(), key=lambda x: x[1]["name"].lower()) if s.get("kind") in KINDS]


def find(key: str) -> tuple[str, dict, dict] | None:
    """(id del servicio, servicio, voz) de una `srv:…`, si existe."""
    m = _KEY.match(key or "")
    s = _all().get(m[1]) if m else None
    v = next((v for v in s["voices"] if v["id"] == m[2]), None) if s else None
    return (m[1], s, v) if v else None


def label(key: str) -> str:
    f = find(key)
    return f"{f[2]['name']} · {f[1]['name']}" if f else ""


# ---------------------------------------------------------------- hablar con el servicio

def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False)      # sin seguir desvíos: llevan la clave a otro lado


def norm_url(url: str) -> str:
    url = re.sub(r"/audio/speech/?$", "", (url or "").strip().rstrip("/"))
    if not _URL.match(url):
        raise ServiceError(T("la dirección tiene que ser como http://192.168.1.30:8880/v1"))
    if url.startswith("http://") and OPENAI_HOST in url:
        raise ServiceError(T("usá https para ese servicio"))
    return url if url.endswith("/v1") else f"{url}/v1"


def _headers(s: dict) -> dict:
    if s["kind"] == "elevenlabs":
        return {"xi-api-key": s["key"]}
    return {"Authorization": f"Bearer {s['key']}"} if s.get("key") else {}


def _why(r: httpx.Response) -> str:
    """El motivo de una respuesta mala, en criollo y sin repetir lo que mandó el servidor (podría traer cualquier cosa)."""
    low = r.text[:2000].lower() if r.headers.get("content-type", "").startswith(("application/json", "text/")) else ""
    if "quota" in low or "insufficient" in low or "credit" in low or r.status_code == 402:
        return T("se quedó sin crédito")
    if r.status_code in (401, 403):
        return T("no aceptó la clave (¿está bien y tiene permiso para esto?)")
    if r.status_code == 429:
        return T("recibió demasiados pedidos juntos")
    if r.status_code == 404:
        return T("no tiene esa voz, ese modelo o esa dirección")
    if 300 <= r.status_code < 400:
        return T("desvía a otra dirección: poné la definitiva")
    return T("respondió con un error ({0})", r.status_code)


def _net(e: Exception) -> str:
    return T("tardó demasiado en responder") if isinstance(e, httpx.TimeoutException) else T("no responde en esa dirección")


async def _openai_voices(c: httpx.AsyncClient, s: dict) -> list[dict]:
    if OPENAI_HOST in s["url"]:
        return [{"id": v, "name": v.capitalize()} for v in OPENAI_VOICES]
    r = await c.get(f"{s['url']}/audio/voices", headers=_headers(s))
    if r.status_code in (401, 403):
        raise ServiceError(_why(r))
    if r.status_code != 200:
        return []
    try:
        data = r.json()
    except ValueError:
        return []
    items = data.get("voices") or data.get("data") if isinstance(data, dict) else data
    out = []
    for v in items if isinstance(items, list) else []:
        vid = v if isinstance(v, str) else str((v.get("id") or v.get("voice_id") or v.get("name") or "")) if isinstance(v, dict) else ""
        if vid:
            out.append({"id": vid[:120], "name": str((v.get("name") if isinstance(v, dict) else "") or vid)[:60]})
    return out[:MAX_VOICES]


async def _eleven_voices(c: httpx.AsyncClient, s: dict) -> list[dict]:
    out, token = [], ""
    while len(out) < MAX_VOICES:
        r = await c.get(f"{ELEVEN}/v2/voices", headers=_headers(s), params={"page_size": 100, **({"next_page_token": token} if token else {})})
        if r.status_code != 200:
            raise ServiceError(_why(r))
        data = r.json()
        for v in data.get("voices") or []:
            lb = v.get("labels") or {}
            info = ", ".join(str(lb[k]).replace("_", " ") for k in ("language", "accent", "gender") if lb.get(k))
            if re.fullmatch(r"[A-Za-z0-9]{1,60}", str(v.get("voice_id") or "")):
                out.append({"id": v["voice_id"], "name": str(v.get("name") or v["voice_id"])[:60], "info": info[:80]})
        token = data.get("next_page_token") or ""
        if not data.get("has_more") or not token:
            break
    return out


async def _models(c: httpx.AsyncClient, s: dict) -> str:
    """El modelo de voz del servidor: el que parezca de voz, o el nombre clásico."""
    if OPENAI_HOST in s["url"]:
        return "gpt-4o-mini-tts"
    try:
        r = await c.get(f"{s['url']}/models", headers=_headers(s))
        ids = [str(m.get("id") or "") for m in (r.json().get("data") or [])] if r.status_code == 200 else []
    except (httpx.HTTPError, ValueError, AttributeError):
        ids = []
    return next((i for i in ids if re.search(r"tts|kokoro|speech|voice|orpheus|chatterbox|piper", i, re.I)), "tts-1")


async def _speak(c: httpx.AsyncClient, s: dict, voice: str, text: str) -> bytes:
    if s["kind"] == "elevenlabs":
        r = await c.post(f"{ELEVEN}/v1/text-to-speech/{voice}", headers=_headers(s), params={"output_format": "mp3_44100_128"},
                         json={"text": text, "model_id": s.get("model") or next(iter(ELEVEN_MODELS))})
    else:
        r = await c.post(f"{s['url']}/audio/speech", headers=_headers(s),
                         json={"model": s.get("model") or "tts-1", "voice": voice, "input": text, "response_format": "mp3"})
    if r.status_code != 200:
        raise ServiceError(_why(r))
    kind = r.headers.get("content-type", "")
    if not r.content or len(r.content) > MAX_AUDIO or kind.startswith(("text/", "application/json")):
        raise ServiceError(T("no devolvió audio"))
    return r.content


async def speak(key: str, text: str) -> bytes:
    """El audio de una frase (mp3). ServiceError con el motivo si no se puede: lo dice Piper."""
    f = find(key)
    if not f:
        raise ServiceError(T("esa voz ya no está"))
    sid, s, v = f
    rest = _resting.get(sid)
    if rest and rest[0] > time.time():
        raise ServiceError(rest[1])
    if not _spend(sid, len(text), int(s.get("cap") or 0)):
        raise ServiceError(T("llegó al tope de caracteres del mes"))
    try:
        async with _client() as c:
            audio = await _speak(c, s, v["id"], text)
    except (ServiceError, httpx.HTTPError) as e:
        why = str(e) if isinstance(e, ServiceError) else _net(e)
        _refund(sid, len(text))
        _resting[sid] = (time.time() + REST, why)
        log.warning("voz de %s: %s", s["name"], why)
        raise ServiceError(why) from None
    _resting.pop(sid, None)
    return audio


# ---------------------------------------------------------------- sumar, actualizar, quitar

async def _discover(s: dict, typed: list[str]) -> dict:
    try:
        async with _client() as c:
            if s["kind"] == "elevenlabs":
                s["voices"] = await _eleven_voices(c, s)
                s["model"] = s.get("model") if s.get("model") in ELEVEN_MODELS else next(iter(ELEVEN_MODELS))
                if not s["voices"]:
                    raise ServiceError(T("esa cuenta no tiene voces: agregá alguna a «My Voices» en ElevenLabs"))
                return s
            found = await _openai_voices(c, s)
            s["voices"] = [{"id": t, "name": t} for t in typed] or found
            if not s["voices"]:
                raise ServiceError(T("se conectó, pero el servidor no dice qué voces tiene: escribilas en «Voces»"))
            s["model"] = s.get("model") or await _models(c, s)
            await _speak(c, s, s["voices"][0]["id"], "Hola.")       # que de verdad hable, antes de guardarlo
            return s
    except httpx.HTTPError as e:
        raise ServiceError(_net(e)) from None
    except (ValueError, AttributeError, TypeError):
        raise ServiceError(T("respondió algo que no es de un servicio de voz")) from None


async def add(kind: str, url: str = "", key: str = "", name: str = "", model: str = "", voices: str = "", cap=None) -> dict:
    if kind not in KINDS:
        raise ServiceError(T("tipo de servicio desconocido"))
    key = (key or "").strip()
    if any(c.isspace() for c in key) or len(key) > 400 or not key.isascii():
        raise ServiceError(T("esa clave no parece válida: pegala completa, sin espacios"))
    if kind == "elevenlabs" and not key:
        raise ServiceError(T("pegá la clave de tu cuenta"))
    s = {"kind": kind, "key": key, "model": (model or "").strip()[:120], "url": norm_url(url) if kind == "openai" else ""}
    typed = [t for t in dict.fromkeys(x.strip()[:120] for x in re.split(r"[,\n]", voices or "")) if t][:MAX_VOICES]
    if any(not t.isprintable() for t in typed):
        raise ServiceError(T("los nombres de las voces tienen caracteres raros"))
    s = await _discover(s, typed)
    s["typed"] = bool(typed)
    host = re.sub(r"^https?://|/.*$", "", s["url"])
    s["name"] = re.sub(r"\s+", " ", name or "").strip()[:40] or ("OpenAI" if OPENAI_HOST in s["url"] else KINDS[kind] if kind == "elevenlabs" else host)
    s["cap"] = _cap(cap) if cap not in (None, "") else (PAID_CAP if external(s) else 0)
    sid = secrets.token_hex(3)
    with _lock:
        data = _all()
        data[sid] = s
        _write(_path(), data)
    log.info("servicio de voz sumado: %s (%s, %d voces)", s["name"], kind, len(s["voices"]))
    return {"id": sid, "name": s["name"], "voices": len(s["voices"])}


async def refresh(sid: str) -> int:
    """Vuelve a leer las voces (por si agregaste alguna)."""
    s = _all().get(sid)
    if not s:
        raise ServiceError(T("ese servicio ya no está"))
    fresh = await _discover(dict(s), [v["id"] for v in s["voices"]] if s.get("typed") else [])
    with _lock:
        data = _all()
        if sid in data:
            data[sid].update(voices=fresh["voices"], model=fresh["model"])
            _write(_path(), data)
    _resting.pop(sid, None)
    return len(fresh["voices"])


def _cap(value) -> int:
    try:
        n = int(value or 0)
    except (TypeError, ValueError):
        raise ServiceError(T("el tope tiene que ser un número")) from None
    if not 0 <= n <= 100_000_000:
        raise ServiceError(T("ese tope no es válido"))
    return n


def configure(sid: str, cap=None, model: str | None = None) -> None:
    with _lock:
        data = _all()
        if sid not in data:
            raise ServiceError(T("ese servicio ya no está"))
        if cap is not None:
            data[sid]["cap"] = _cap(cap)
        if model and data[sid]["kind"] == "elevenlabs":
            if model not in ELEVEN_MODELS:
                raise ServiceError(T("modelo desconocido"))
            data[sid]["model"] = model
        _write(_path(), data)


def remove(sid: str) -> str:
    with _lock:
        data = _all()
        s = data.pop(sid, None)
        if not s:
            raise ServiceError(T("ese servicio ya no está"))
        _write(_path(), data)
    _resting.pop(sid, None)
    log.info("servicio de voz quitado: %s", s["name"])
    return s["name"]
