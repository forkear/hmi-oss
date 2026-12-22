"""Voz entrante: mensajes de audio e interrupciones mientras el agente habla."""

from __future__ import annotations

import base64
import logging
import re
import unicodedata

from .i18n import T
from .config import settings
from .runtime import Client, hub, stt
from .turn import parse_image, shot_id, start_turn, stop_current_turn

log = logging.getLogger("hmi")

# Lo que Whisper "escucha" cuando en realidad solo hubo ruido o silencio.
_WHISPER_HALLUCINATIONS = {
    "gracias por ver", "gracias por ver el video", "gracias por mirar",
    "subtitulos realizados por la comunidad de amara.org", "subtítulos realizados por la comunidad de amara.org",
    "subtitulado por la comunidad de amara.org", "suscribete", "suscríbete", "musica", "música",
    "aplausos", "risas", "silencio",
    "thanks for watching", "thank you for watching", "please subscribe", "subtitles by the amara.org community", "music", "applause",
}


_SHORT_OK = {"si", "sí", "no", "ok", "dale", "hola", "bien", "ya", "eso", "obvio", "claro", "listo", "gracias",
             "yes", "yeah", "go", "hi", "hey", "sure", "sim", "oui", "ja", "da", "да", "نعم"}



def is_noise_transcript(text: str) -> bool:
    norm = re.sub(r"[^\w\s.áéíóúñü]", "", text.lower()).strip(" .…")
    norm = re.sub(r"\s+", " ", norm)
    if not norm:
        return True
    if norm in _SHORT_OK:
        return False
    first, _, rest = norm.partition(" ")
    if first == "gracias" and rest and all(_like_name(w) for w in _words(rest)):
        return False                                      # "gracias, <nombre del agente>"
    letters = re.findall(r"[^\W\d_]", norm)
    if len(letters) <= 2 and all(ord(c) < 0x250 for c in letters):     # "y", "a", "eh", "mm" (en chino o japonés 2 letras son una palabra)
        return True
    return norm in _WHISPER_HALLUCINATIONS or "amara.org" in norm



# Palabras para cortar al agente mientras habla (sin acentos). Su nombre también corta: lo cubre _like_name, que
# acepta cómo suele escribirlo Whisper cuando lo escucha mal (1 o 2 letras de diferencia, según el largo).
_STOP_WORDS = {
    "espera", "esperame", "espere", "aguarda", "aguanta", "para", "pare", "parala", "basta", "listo",
    "stop", "silencio", "momento", "alto", "callate", "shh", "chito", "suficiente", "corta",
    "wait", "enough", "quiet", "halt", "pause", "hush", "warte", "stopp", "attends", "arrete", "aspetta", "basta", "ferma", "chega", "pare", "стоп", "подожди",
}

_name_cache: tuple[float, str] = (0.0, "")


def _agent_name() -> str:
    """El nombre del agente principal (el display_name de Hermes), sin acentos y en minúsculas. Cacheado 60 s."""
    global _name_cache
    import time
    if time.time() - _name_cache[0] > 60:
        try:
            from .identity import main_name
            raw = main_name() or ""
        except Exception:  # noqa: BLE001 — sin nombre, no corta por nombre
            raw = ""
        words = _words(raw)
        _name_cache = (time.time(), words[0] if words else "")
    return _name_cache[1]


def _distance(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _like_name(word: str, name: str | None = None) -> bool:
    """¿La palabra es el nombre del agente, o como lo escribe Whisper cuando lo escucha mal?"""
    name = _agent_name() if name is None else name
    if not name or len(word) < 3:
        return False
    if word == name:
        return True
    # misma inicial y pocas letras de diferencia: 1 en nombres cortos (si no, "ahora" pasaría por "aurora"), 2 en largos
    tolerance = 1 if len(name) < 7 else 2
    return (len(name) >= 5 and word[0] == name[0] and abs(len(word) - len(name)) <= tolerance
            and _distance(word, name) <= tolerance)


def _is_stop(word: str) -> bool:
    return word in _STOP_WORDS or _like_name(word)



def _words(text: str) -> list[str]:
    norm = unicodedata.normalize("NFKD", text.lower())
    norm = "".join(c for c in norm if not unicodedata.combining(c))
    return re.findall(r"[^\W\d_]+", norm)


def decide(text: str, spoken: str, during: bool) -> str:
    """Qué hacer con una frase del modo conversación.

      "ignore"  ruido, o el eco de la propia voz del agente
      "stop"    una orden de cortar ("espera", "pará", o su nombre)
      "reply"   algo para responder (si ella estaba hablando, se calla y responde esto)
    """
    if is_noise_transcript(text):
        return "ignore"
    words = _words(text)
    # Solo palabras de corte ("pará, pará"): cortar aunque ella las haya dicho; su eco nunca es solo eso.
    if during and words and len(words) <= 4 and all(_is_stop(w) for w in words):
        return "stop"
    echo = set(_words(spoken))
    heard = [w for w in words if w not in echo]          # sacar el eco de su propia voz
    if not heard:
        return "ignore"
    if not during:
        return "reply"
    meaningful = [w for w in heard if not _is_stop(w)]
    if len(meaningful) <= 1 and len(meaningful) < len(heard):
        return "stop"                                     # "espera", "pará, pará", "<nombre>, esperá"
    if len(heard) < 2:
        return "ignore"                                   # una palabra suelta: "ajá", un resto de eco
    if echo and len(heard) / len(words) < 0.4:
        return "ignore"                                   # casi todo era lo que ella estaba diciendo
    return "reply"


async def handle_voice(client: Client, msg: dict) -> None:
    """Una frase del modo conversación: turno nuevo, o interrupción si el agente estaba hablando."""
    try:
        audio = base64.b64decode(msg.get("data") or "", validate=True)
    except ValueError:
        audio = b""
    if not audio or len(audio) > settings.max_audio_bytes:
        await client.send({"type": "voice_result", "action": "ignore", "error": T("Audio inválido o demasiado largo.")})
        return
    during = bool(msg.get("during")) or hub.turn is not None
    try:
        text = await stt.transcribe(audio, str(msg.get("mime") or "audio/webm"))
    except Exception as e:  # noqa: BLE001 — remoto y local fallaron
        log.error("Whisper: %s: %s", type(e).__name__, str(e).strip().splitlines()[-1:] or "")
        await client.send({"type": "voice_result", "action": "ignore", "error": T("No pude transcribir el audio.")})
        return
    action = decide(text, str(msg.get("spoken") or ""), during)
    log.info("voz (%s): %r → %s", "mientras ella habla" if during else "turno", text, action)
    await client.send({"type": "voice_result", "action": action, "text": text.strip()})
    if action == "ignore":
        return
    await stop_current_turn()
    if action == "reply":
        await start_turn(client, text, "voice", parse_image(msg.get("image")), shot_id(msg.get("shot")))


async def handle_audio(client: Client, msg: dict) -> None:
    try:
        audio = base64.b64decode(msg.get("data") or "", validate=True)
    except ValueError:
        await client.send({"type": "error", "message": T("Audio inválido.")})
        return
    if not audio or len(audio) > settings.max_audio_bytes:
        await client.send({"type": "error", "message": T("El audio es demasiado largo.")})
        return
    await client.send({"type": "transcribing"})
    try:
        text = await stt.transcribe(audio, str(msg.get("mime") or "audio/webm"))
    except Exception as e:  # noqa: BLE001 — remoto y local fallaron
        log.error("Whisper: %s: %s", type(e).__name__, str(e).strip().splitlines()[-1:] or "")
        await client.send({"type": "transcript", "text": "", "error": T("No pude transcribir el audio.")})
        return
    if is_noise_transcript(text):
        log.info("audio descartado como ruido: %r", text)
        await client.send({"type": "transcript", "text": "", "noise": True})
        return
    await client.send({"type": "transcript", "text": text})
    await start_turn(client, text, "voice", parse_image(msg.get("image")), shot_id(msg.get("shot")))

