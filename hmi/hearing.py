"""Con qué escucha la HMI (voz → texto): el Whisper que trae o un servidor propio. Se elige en Más → Voz.

El servidor es cualquiera con POST …/v1/audio/transcriptions (formato de OpenAI): faster-whisper-server, Speaches,
whisper.cpp, LocalAI, uno con OpenVINO… y OpenAI. La HMI se conecta, no lo instala. Si falla, escucha el Whisper local.

Se guarda en data/stt.json (600: puede tener una clave, que nunca sale hacia la pantalla). Mientras no se eligió nada en
la app vale HMI_STT_URL, si está puesta.
"""

from __future__ import annotations

import asyncio
import logging
import re
import subprocess
import time

import httpx

from . import voice_services as vs
from .config import settings
from .i18n import T
from .voice_services import ServiceError

log = logging.getLogger("hmi.voice")

MODEL = "whisper-1"                  # el nombre clásico: los servidores de un solo modelo lo aceptan
PATH = "/audio/transcriptions"
TEST_TIMEOUT = httpx.Timeout(60, connect=4)      # la primera vez algunos servidores cargan el modelo


def _path():
    return settings.data_dir / "stt.json"


def _saved() -> dict:
    s = vs._read(_path())
    return s if s.get("mode") == "local" or (s.get("mode") == "server" and s.get("url")) else {}


def server(env_url: str = "") -> dict | None:
    """El servidor que hay que usar ({endpoint, key, model}), o None si escucha el Whisper de la HMI."""
    s = _saved()
    if s.get("mode") == "server":
        return {"endpoint": s["url"] + PATH, "key": s.get("key") or "", "model": s.get("model") or MODEL}
    return {"endpoint": env_url, "key": "", "model": MODEL} if env_url and not s else None


def public() -> dict:
    """Para la pantalla: todo menos la clave."""
    from .runtime import stt
    s, srv = _saved(), server(settings.stt_url)
    url = s.get("url") or (settings.stt_url if srv else "")
    return {"mode": "server" if srv else "local", "url": url, "model": s.get("model") or "", "has_key": bool(s.get("key")),
            "external": bool(url) and vs.external({"url": url}), "from_env": bool(srv) and not s, "problem": stt.problem() if srv else ""}


def headers(srv: dict) -> dict:
    return {"Authorization": f"Bearer {srv['key']}"} if srv.get("key") else {}


async def ask(c: httpx.AsyncClient, srv: dict, audio: bytes, name: str, mime: str, lang: str | None) -> str:
    """Lo que entendió el servidor. ServiceError con el motivo si no se puede."""
    try:
        r = await c.post(srv["endpoint"], headers=headers(srv), files={"file": (name, audio, mime)},
                         data={"model": srv["model"], **({"language": lang} if lang else {})})
    except httpx.HTTPError as e:
        raise ServiceError(vs._net(e)) from None
    if r.status_code in (404, 405):
        raise ServiceError(T("no transcribe en esa dirección, o no tiene ese modelo"))
    if r.status_code != 200:
        raise ServiceError(vs._why(r))
    try:
        text = r.json()["text"]
    except (ValueError, KeyError, TypeError):
        text = None
    if not isinstance(text, str):
        raise ServiceError(T("respondió algo que no es una transcripción"))
    return text.strip()


# ---------------------------------------------------------------- probar y guardar

def _as_browser(wav: bytes) -> tuple[bytes, str, str]:
    """La muestra en el formato en que graba el navegador: hay servidores que aceptan wav y no webm."""
    try:
        out = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", "-", "-c:a", "libopus", "-f", "webm", "-"],
                             input=wav, capture_output=True, timeout=30, check=True).stdout
        if out:
            return out, "voz.webm", "audio/webm"
    except (OSError, subprocess.SubprocessError):
        pass
    return wav, "voz.wav", "audio/wav"


async def _sample() -> tuple[str, str, bytes]:
    """Una frase dicha por Piper: (la frase, su idioma, el audio)."""
    from . import voices
    from .runtime import speech_lang, tts
    have = voices.installed()
    keys = [k for k in (voices.current()["key"], *sorted(have, key=lambda k: not k.startswith(f"{speech_lang()}_")))
            if k in have and k.split("_")[0] in voices.DEMO]
    for k in keys[:1]:
        lang = k.split("_")[0]
        wav = await tts.synth(voices.DEMO[lang], have[k])
        if wav:
            return voices.DEMO[lang], lang, wav
    raise ServiceError(T("no hay una voz de Piper con la que hacer la prueba: descargá una en Más → Voz"))


def _draft(url: str, key: str, model: str) -> dict:
    key, model = (key or "").strip(), (model or "").strip()[:120]
    if any(c.isspace() for c in key) or len(key) > 400 or not key.isascii():
        raise ServiceError(T("esa clave no parece válida: pegala completa, sin espacios"))
    if not model.isprintable():
        raise ServiceError(T("el nombre del modelo tiene caracteres raros"))
    base = vs.norm_url(re.sub(rf"{PATH}/?$", "", (url or "").strip()))
    old = _saved()
    if not key and old.get("url") == base:           # la clave guardada solo vuelve a la misma dirección
        key = old.get("key") or ""
    return {"mode": "server", "url": base, "key": key, "model": model}


async def _try(s: dict) -> dict:
    said, lang, wav = await _sample()
    audio, name, mime = await asyncio.to_thread(_as_browser, wav)
    srv = {"endpoint": s["url"] + PATH, "key": s["key"], "model": s["model"] or MODEL}
    async with vs._client() as c:
        c.timeout = TEST_TIMEOUT
        t = time.monotonic()
        heard = await ask(c, srv, audio, name, mime, lang)
        took = time.monotonic() - t
    if not heard:
        raise ServiceError(T("respondió, pero no entendió nada de la frase de prueba"))
    return {"said": said, "heard": heard[:500], "seconds": round(took, 1)}


async def test(url: str, key: str = "", model: str = "") -> dict:
    """Le manda una frase y devuelve qué entendió y cuánto tardó. No guarda nada."""
    return await _try(_draft(url, key, model))


async def use_server(url: str, key: str = "", model: str = "") -> dict:
    """Pasa a escuchar con ese servidor, si la prueba sale bien. Vale desde la próxima frase."""
    s = _draft(url, key, model)
    result = await _try(s)
    await asyncio.to_thread(vs._write, _path(), s)
    _fresh()
    log.info("transcripción: servidor %s", s["url"])
    return result


async def use_local() -> None:
    """Vuelve al Whisper de la HMI. La dirección y la clave quedan, para volver sin escribirlas."""
    await asyncio.to_thread(vs._write, _path(), {**_saved(), "mode": "local"})
    _fresh()
    log.info("transcripción: Whisper local")


def _fresh() -> None:
    from .runtime import stt
    stt.rest = None
