"""Voz: Piper (TTS, en proceso) y Whisper (STT, local o servidor OpenAI-compatible)."""

from __future__ import annotations

import asyncio
import io
import logging
import re
import tempfile
import time
import wave
from collections import OrderedDict
from pathlib import Path

import httpx

log = logging.getLogger("hmi.voice")


def _piper():
    try:
        import piper_tts as mod               # piper-tts >= 1.4
    except ImportError:
        import piper as mod
    return mod


class TTS:
    IDLE = 15 * 60
    KEEP = 2   # voces cargadas en memoria (~100 MB cada una): la actual y la última probada

    def __init__(self, voice_path: Path, speaker: int | None = None):
        self.voice_path = voice_path
        self.speaker = speaker
        self._voices: OrderedDict[Path, object] = OrderedDict()
        self._used = 0.0
        self._lock = asyncio.Lock()  # Piper no es reentrante; una frase a la vez

    async def rest(self) -> bool:
        """Suelta las voces si hace rato que nadie habla: volver a cargar una tarda un segundo."""
        if not self._voices or time.time() - self._used < self.IDLE:
            return False
        async with self._lock:
            self._voices.clear()
        return True

    @property
    def available(self) -> bool:
        return self.voice_path.exists()

    def use(self, voice_path: Path, speaker: int | None = None) -> None:
        """Cambiar la voz del agente principal (vale desde la próxima frase)."""
        self.voice_path, self.speaker = voice_path, speaker

    def _load(self, path: Path | None = None):
        path = path or self.voice_path
        voice = self._voices.pop(path, None)
        if voice is None:
            voice = _piper().PiperVoice.load(str(path))
            log.info("voz Piper cargada: %s", path.name)
        self._voices[path] = voice
        self._used = time.time()
        while len(self._voices) > self.KEEP:
            self._voices.popitem(last=False)
        return voice

    def _synth(self, text: str, path: Path | None = None, speaker: int | None = None) -> bytes:
        voice = self._load(path)
        cfg = _piper().SynthesisConfig(speaker_id=speaker) if speaker is not None else None
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            voice.synthesize_wav(text, w, syn_config=cfg)
        return buf.getvalue()

    async def synth(self, text: str, path: Path | None = None, speaker: int | None = None) -> bytes | None:
        """Sin `path`: la voz actual. Con `path`: otra voz (para escuchar cómo suena)."""
        text = speakable(text)
        if path is None:
            path, speaker = self.voice_path, self.speaker
        if not text or not path.exists():
            return None
        async with self._lock:
            try:
                return await asyncio.to_thread(self._synth, text, path, speaker)
            except Exception as e:  # noqa: BLE001 — la voz nunca debe tirar el turno
                log.error("Piper: %s", e)
                return None

    async def warm_up(self) -> None:
        if self.available:
            async with self._lock:
                await asyncio.to_thread(self._load)


class STT:
    REST = 60       # después de una falla del servidor, no insistir durante este tiempo (cada frase esperaría)

    def __init__(self, url: str, language: str):
        self.url = url               # HMI_STT_URL: vale mientras no se elija otra cosa en Más → Voz (hearing.py)
        self.language = language
        # Si el servidor remoto se cuelga, pasar rápido al Whisper local.
        self.client = httpx.AsyncClient(timeout=httpx.Timeout(15, connect=3))
        self.rest: tuple[float, str, str] | None = None      # (hasta cuándo, qué servidor, por qué)
        self._local_model, self._local_used = None, 0.0
        self._local_lock = asyncio.Lock()

    @property
    def local_available(self) -> bool:
        import importlib.util
        import shutil
        if importlib.util.find_spec("faster_whisper") is not None:      # sin PyTorch: la imagen pesa ~1,5 GB menos
            return True
        return importlib.util.find_spec("whisper") is not None and shutil.which("ffmpeg") is not None

    def server(self) -> dict | None:
        from . import hearing
        return hearing.server(self.url)

    def problem(self) -> str:
        """Por qué se está escuchando con el Whisper local aunque haya un servidor elegido ("" si anda)."""
        srv = self.server()
        return self.rest[2] if srv and self.rest and self.rest[1] == srv["endpoint"] and self.rest[0] > time.time() else ""

    async def remote_ok(self) -> bool:
        """El servidor remoto contesta (cualquier respuesta HTTP sirve: solo vemos que esté vivo)."""
        srv = self.server()
        if not srv:
            return False
        try:
            await self.client.get(srv["endpoint"], timeout=3)
            return True
        except httpx.HTTPError:
            return False

    def _lang(self) -> str | None:
        """El idioma en que habla la persona de este pedido (lo elige en Voz). None: que lo detecte Whisper."""
        from .runtime import who
        lang = who().get("lang") or self.language
        return None if lang == "auto" else lang

    async def transcribe(self, audio: bytes, mime: str) -> str:
        # Intentar servidor remoto primero (si hay uno configurado); si falla, usar Whisper local.
        srv = self.server()
        if srv and not self.problem():
            try:
                text = await self._transcribe_remote(srv, audio, mime)
                self.rest = None
                return text
            except Exception as e:  # noqa: BLE001 — cualquier falla: escucha el local
                await self._failed(srv, str(e) or type(e).__name__)
        return await self._transcribe_local(audio, mime)

    async def _failed(self, srv: dict, why: str) -> None:
        log.warning("STT remoto falló (%s), usando Whisper local", why)
        repeated = self.rest is not None and self.rest[1] == srv["endpoint"]     # sigue caído: ya se avisó
        self.rest = (time.time() + self.REST, srv["endpoint"], why)
        if repeated:
            return
        from .i18n import T
        from .runtime import hub
        await hub.broadcast({"type": "error", "message": T("El servidor de transcripción {0}. Por ahora te escucha el Whisper de la HMI.", why)})

    async def _transcribe_remote(self, srv: dict, audio: bytes, mime: str) -> str:
        from . import hearing
        ext = {"audio/webm": "webm", "audio/ogg": "ogg", "audio/mp4": "m4a",
               "audio/mpeg": "mp3", "audio/wav": "wav"}.get(mime.split(";")[0], "webm")
        return await hearing.ask(self.client, srv, audio, f"voz.{ext}", mime.split(";")[0] or "application/octet-stream", self._lang())

    async def rest_local(self) -> bool:
        if self._local_model is None or time.time() - self._local_used < TTS.IDLE:
            return False
        async with self._local_lock:
            self._local_model = None
        return True

    def _load_local_model(self):
        self._local_used = time.time()
        if self._local_model is None:
            try:
                from faster_whisper import WhisperModel           # mismo modelo, en CTranslate2 (sin PyTorch)
                self._local_model = WhisperModel("base", device="cpu", compute_type="int8")
                log.info("Whisper local cargado (base, faster-whisper)")
            except ImportError:
                import whisper
                self._local_model = whisper.load_model("base")
                log.info("Whisper local cargado (base)")
        return self._local_model

    def _transcribe_local_sync(self, audio: bytes, mime: str, language: str | None = None) -> str:
        model = self._load_local_model()
        ext = {"audio/webm": "webm", "audio/ogg": "ogg", "audio/mp4": "m4a",
               "audio/mpeg": "mp3", "audio/wav": "wav"}.get(mime.split(";")[0], "webm")
        with tempfile.NamedTemporaryFile(suffix=f".{ext}", delete=False) as f:
            f.write(audio)
            path = f.name
        try:
            if type(model).__module__.startswith("faster_whisper"):
                # el audio lo decodifica ffmpeg (16 kHz, mono): así no depende de la versión de PyAV
                import subprocess
                import numpy as np
                raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-f", "f32le", "-ac", "1",
                                      "-ar", "16000", "-"], capture_output=True, timeout=120, check=True).stdout
                segments, _ = model.transcribe(np.frombuffer(raw, np.float32), language=language, vad_filter=True)
                return " ".join(seg.text.strip() for seg in segments).strip()
            result = model.transcribe(path, language=language, fp16=False)
            return (result.get("text") or "").strip()
        finally:
            import os
            os.unlink(path)

    async def _transcribe_local(self, audio: bytes, mime: str) -> str:
        async with self._local_lock:
            return await asyncio.to_thread(self._transcribe_local_sync, audio, mime, self._lang())

    async def close(self) -> None:
        await self.client.aclose()


# ------------------------------------------------------------------ texto → voz

_CODE_BLOCK = re.compile(r"```.*?(```|$)", re.DOTALL)
_INLINE_CODE = re.compile(r"`([^`]*)`")
_URL = re.compile(r"https?://\S+")
_MD_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_MD_MARKS = re.compile(r"[*_#>|~]+")
_EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿️‍]")


_MEDIA_LINE = re.compile(r"^[ \t]*[`*_]*MEDIA:\S*.*$", re.MULTILINE | re.IGNORECASE)


def speakable(text: str) -> str:
    text = _MEDIA_LINE.sub(" ", text)      # adjuntos ("MEDIA:/ruta"): se muestran, no se leen
    text = _CODE_BLOCK.sub(" ", text)
    text = _MD_LINK.sub(r"\1", text)
    text = _URL.sub("el enlace", text)
    text = _INLINE_CODE.sub(r"\1", text)
    text = _MD_MARKS.sub(" ", text)
    text = _EMOJI.sub("", text)
    text = re.sub(r"^\s*[-•]\s+", "", text, flags=re.MULTILINE)
    return re.sub(r"\s+", " ", text).strip()


class SentenceSplitter:
    """Junta el texto que llega en streaming y entrega frases completas para Piper."""

    _END = re.compile(r"(.+?[.!?…:;](?=\s)|.+?\n)", re.DOTALL)

    def __init__(self, min_chars: int = 24, first_min_chars: int = 4):
        self.buf = ""
        self.min_chars = min_chars
        # La primera frase sale apenas termina ("¡Hola!"): el agente principal empieza a hablar antes.
        self.first_min_chars = first_min_chars
        self.emitted = False
        self.in_code = False

    def feed(self, chunk: str) -> list[str]:
        self.buf += chunk
        out = []
        while True:
            # No leer bloques de código en voz alta: esperar a que cierren.
            fence = self.buf.find("```")
            if fence != -1 and not self.in_code:
                before, self.buf = self.buf[:fence], self.buf[fence + 3:]
                out += self._flush_text(before, final=True)
                self.in_code = True
                continue
            if self.in_code:
                end = self.buf.find("```")
                if end == -1:
                    return out
                self.buf = self.buf[end + 3:]
                self.in_code = False
                continue
            break
        out += self._flush_text(self.buf, final=False)
        return out

    def _flush_text(self, text: str, final: bool) -> list[str]:
        out = []
        pos = 0
        pending = ""
        for m in self._END.finditer(text):
            pending += m.group(0)
            pos = m.end()
            if len(pending.strip()) >= (self.min_chars if self.emitted else self.first_min_chars):
                out.append(pending.strip())
                self.emitted = True
                pending = ""
        rest = pending + text[pos:]
        if final:
            if rest.strip():
                out.append(rest.strip())
                self.emitted = True
            rest = ""
        if not final:
            self.buf = rest
        return out

    def flush(self) -> list[str]:
        if self.in_code:
            self.buf, self.in_code = "", False
        rest, self.buf = self.buf.strip(), ""
        return [rest] if rest else []
