"""Voces: qué voz usa cada agente, las de Piper (instaladas y catálogo) y cómo se dice una frase.

Las de Piper viven en `settings.voices_dir` (archivo .onnx + .onnx.json). El catálogo es el `voices.json` oficial
(rhasspy/piper-voices en Hugging Face), en todos sus idiomas; HMI_VOICE_LANGS lo puede recortar ("es,en").
Las de un servicio (servidor propio, ElevenLabs) están en voice_services.py y se nombran `srv:…`.
La voz elegida se guarda en state.json y vale para todos los dispositivos.

`say()` es la única puerta para hablar: si la voz es de un servicio y falla, la frase la dice Piper.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
from pathlib import Path

import httpx

from .i18n import T
from . import hearing, i18n, voice_services
from .config import settings

log = logging.getLogger("hmi.voices")

REPO = "https://huggingface.co/rhasspy/piper-voices/resolve/main/"
DEMO = {"es": "Hola, así sueno con esta voz. Si te gusta, me quedo con ella.",
        "en": "Hi, this is how I sound with this voice. If you like it, I'll keep it.",
        "pt": "Olá, é assim que eu soo com esta voz. Se você gostar, fico com ela.",
        "fr": "Bonjour, voici ma voix. Si elle vous plaît, je la garde.",
        "it": "Ciao, questa è la mia voce. Se ti piace, la tengo.",
        "de": "Hallo, so klinge ich mit dieser Stimme. Wenn sie dir gefällt, behalte ich sie.",
        "ca": "Hola, així sono amb aquesta veu. Si t'agrada, me la quedo.",
        "nl": "Hallo, zo klink ik met deze stem. Als je hem mooi vindt, houd ik hem.",
        "pl": "Cześć, tak brzmię z tym głosem. Jeśli ci się podoba, zostanę przy nim.",
        "ru": "Привет, вот так я звучу с этим голосом.", "uk": "Привіт, ось так я звучу з цим голосом."}
LANGS = {"es": "Español", "en": "Inglés", "pt": "Portugués", "fr": "Francés", "it": "Italiano", "de": "Alemán", "ca": "Catalán",
         "eu": "Euskera", "nl": "Neerlandés", "pl": "Polaco", "ru": "Ruso", "uk": "Ucraniano", "zh": "Chino", "ja": "Japonés",
         "ko": "Coreano", "ar": "Árabe", "hi": "Hindi", "he": "Hebreo", "tr": "Turco", "el": "Griego", "sv": "Sueco", "no": "Noruego",
         "da": "Danés", "fi": "Finés", "cs": "Checo", "sk": "Eslovaco", "sl": "Esloveno", "ro": "Rumano", "hu": "Húngaro",
         "bg": "Búlgaro", "sr": "Serbio", "hr": "Croata", "vi": "Vietnamita", "th": "Tailandés", "id": "Indonesio", "fa": "Persa",
         "is": "Islandés", "ka": "Georgiano", "kk": "Kazajo", "lv": "Letón", "lt": "Lituano", "et": "Estonio", "cy": "Galés",
         "lb": "Luxemburgués", "sw": "Suajili", "ne": "Nepalí", "ur": "Urdu", "bn": "Bengalí", "ta": "Tamil", "te": "Telugu",
         "ml": "Malabar", "mr": "Maratí", "gu": "Guyaratí", "kn": "Canarés", "af": "Afrikáans", "sq": "Albanés", "hy": "Armenio"}
QUALITY = {"x_low": "muy baja", "low": "baja", "medium": "media", "high": "alta"}
SPEAKER_NAMES = {"M": "hombre", "F": "mujer"}
COUNTRY = {"Mexico": "México", "Spain": "España", "Argentina": "Argentina", "United States": "Estados Unidos",
           "United Kingdom": "Reino Unido", "Brazil": "Brasil", "Portugal": "Portugal", "Great Britain": "Reino Unido", "France": "Francia", "Germany": "Alemania",
           "Italy": "Italia", "Netherlands": "Países Bajos", "Russia": "Rusia", "Ukraine": "Ucrania", "Poland": "Polonia", "Belgium": "Bélgica"}
PLACE = {"es_AR": "Argentina", "es_MX": "México", "es_ES": "España", "en_US": "Estados Unidos", "en_GB": "Reino Unido",
         "pt_BR": "Brasil", "pt_PT": "Portugal"}                       # sin catálogo (sin internet)
_KEY = re.compile(r"[a-z]{2,3}_[A-Z]{2}-[\w]+-(?:x_low|low|medium|high)")

# Voces que piden una pieza de Python aparte para leer su idioma: sin ella se bajan y no hablan. No se ofrecen.
NEEDS = {"ja_": "pyopenjtalk", "th_": "tltk", "zh_CN-chaowen": "unicode_rbnf", "zh_CN-xiao_ya": "unicode_rbnf"}

_catalog: dict = {}
_catalog_at = 0.0
_downloading: set[str] = set()


class VoiceError(Exception):
    pass


def valid_key(key: str) -> bool:
    return bool(isinstance(key, str) and _KEY.fullmatch(key))


def usable(key: str) -> bool:
    import importlib.util
    need = next((mod for start, mod in NEEDS.items() if key.startswith(start)), None)
    return need is None or importlib.util.find_spec(need) is not None


def _langs() -> set[str]:
    return {x.strip() for x in settings.voice_langs.split(",") if x.strip()}


async def catalog() -> dict:
    """Voces oficiales del idioma configurado ({key: entrada de voices.json}). Se guarda 6 h."""
    global _catalog, _catalog_at
    if _catalog and time.monotonic() - _catalog_at < 6 * 3600:
        return _catalog
    async with httpx.AsyncClient(timeout=httpx.Timeout(20, connect=5), follow_redirects=True) as c:
        r = await c.get(REPO + "voices.json")
        r.raise_for_status()
        data = r.json()
    langs = _langs()                       # vacío: todos
    _catalog = {k: v for k, v in data.items()
                if valid_key(k) and usable(k) and (not langs or (v.get("language") or {}).get("family") in langs)}
    _catalog_at = time.monotonic()
    return _catalog


def installed() -> dict[str, Path]:
    """Voces instaladas: {key: ruta del .onnx}. Incluye la voz por defecto aunque esté en otra carpeta."""
    out: dict[str, Path] = {}
    if settings.voices_dir.is_dir():
        for p in sorted(settings.voices_dir.glob("*.onnx")):
            if valid_key(p.stem) and p.exists() and p.with_suffix(".onnx.json").exists():
                out[p.stem] = p
    default = settings.piper_voice
    if default.exists() and default.stem not in out:
        out[default.stem] = default
    return out


def current(agent: str | None = None) -> dict:
    """Voz elegida para un agente (por defecto, el actual): {"key", "speaker"}. El agente principal usa "voice";
    cada subagente, "agent_voices"[nombre]. Si la guardada ya no está, la voz por defecto."""
    data = _state().shared
    agent = agent or _state().data.get("agent") or "default"
    saved = (data.get("voice") if agent == "default" else (data.get("agent_voices") or {}).get(agent)) or {}
    if saved.get("key") in installed() or voice_services.find(saved.get("key") or ""):
        return {"key": saved["key"], "speaker": saved.get("speaker")}
    if (saved.get("backup") or {}).get("key") in installed():       # el servicio se quitó: su voz de Piper de antes
        return {"key": saved["backup"]["key"], "speaker": saved["backup"].get("speaker")}
    if agent != "default":                     # un subagente sin voz elegida suena como el agente principal
        return current("default")
    return {"key": _first(), "speaker": None}


def _first() -> str:
    """La voz de siempre (HMI_PIPER_VOICE); si no está instalada, una instalada en el idioma de la instalación."""
    have = installed()
    if settings.piper_voice.stem in have or not have:
        return settings.piper_voice.stem
    return next((k for k in have if k.startswith(i18n.default() + "_")), next(iter(have)))


def backup(agent: str | None = None) -> dict:
    """La voz de Piper de un agente que habla con un servicio: la última que tuvo, o la de siempre."""
    v = current(agent)
    if v["key"] in installed():
        return v
    data = _state().shared
    agent = agent or _state().data.get("agent") or "default"
    for a in dict.fromkeys((agent, "default")):
        saved = (data.get("voice") if a == "default" else (data.get("agent_voices") or {}).get(a)) or {}
        for x in (saved, saved.get("backup") or {}):
            if x.get("key") in installed():
                return {"key": x["key"], "speaker": x.get("speaker")}
    return {"key": _first(), "speaker": None}


def save(agent: str, key: str, speaker) -> None:
    st = _state()
    voice = {"key": key, "speaker": speaker}
    if key.startswith("srv:"):
        voice["backup"] = backup(agent)
    if agent == "default":
        st.update(voice=voice)
    else:
        av = dict(st.shared.get("agent_voices") or {})
        av[agent] = voice
        st.update(agent_voices=av)


def available() -> bool:
    """¿Hay con qué hablar?"""
    return settings.piper_voice.exists() or bool(installed()) or current()["key"].startswith("srv:")


_notified: dict[str, float] = {}


async def _fallback_notice(name: str, why: str) -> None:
    """Avisa que se pasó a Piper, sin repetirlo en cada frase."""
    if time.time() - _notified.get(name, 0) < 600:
        return
    _notified[name] = time.time()
    from .runtime import hub
    await hub.broadcast({"type": "error", "message": T("{0} {1}. Por ahora hablo con la voz de Piper.", name, why)})


async def say(text: str, agent: str | None = None) -> bytes | None:
    """Una frase con la voz de un agente (por defecto, el actual). Audio (wav de Piper o mp3 de un servicio) o None."""
    from .runtime import tts
    from .voice import speakable
    v = current(agent)
    f = voice_services.find(v["key"])
    if f:
        clean = speakable(text)
        if not clean:
            return None
        try:
            return await voice_services.speak(v["key"], clean)
        except voice_services.ServiceError as e:
            await _fallback_notice(f[1]["name"], str(e))
            v = backup(agent)
    path = installed().get(v["key"])
    return await tts.synth(text, path, v.get("speaker")) if path else None


def in_use() -> set[str]:
    data = _state().shared
    keys = {current("default")["key"]}
    saved = [data.get("voice") or {}, *(data.get("agent_voices") or {}).values()]
    keys |= {x.get("key") for v in saved if isinstance(v, dict) for x in (v, v.get("backup") or {})}
    return keys - {None}


def _state():
    from .runtime import state      # import tardío: runtime importa voice.py
    return state


def _speakers(entry: dict | None) -> list[dict]:
    m = (entry or {}).get("speaker_id_map") or {}
    if len(m) < 2:
        return []
    return [{"id": i, "name": SPEAKER_NAMES.get(n, n)} for n, i in sorted(m.items(), key=lambda x: x[1])]


def _describe(key: str, entry: dict | None) -> dict:
    lang = (entry or {}).get("language") or {}
    name = (entry or {}).get("name") or key.split("-")[1]
    quality = (entry or {}).get("quality") or key.rsplit("-", 1)[-1]
    onnx = next((f for f in ((entry or {}).get("files") or {}) if f.endswith(".onnx")), None)
    family = lang.get("family") or key.split("_")[0]
    return {"key": key, "name": name.replace("_", " ").capitalize(),
            "lang": family, "lang_name": LANGS.get(family) or lang.get("name_english") or family,
            "country": COUNTRY.get(lang.get("country_english"), lang.get("country_english")) or key.split("-")[0],
            "quality": QUALITY.get(quality, quality),
            "speakers": _speakers(entry),
            "size_mb": round(entry["files"][onnx]["size_bytes"] / 1e6) if onnx else None}


async def listing() -> dict:
    try:
        cat = await catalog()
        error = None
    except (httpx.HTTPError, ValueError) as e:
        log.warning("catálogo de voces no disponible: %s", e)
        cat, error = _catalog, T("No pude bajar el catálogo de voces (¿sin internet?).")
    have = installed()
    return {"current": current(),
            "installed": [_describe(k, cat.get(k)) for k in have],
            "available": [_describe(k, v) for k, v in sorted(cat.items()) if k not in have],
            "services": voice_services.public(), "stt": hearing.public(), "in_use": sorted(in_use()),
            "downloading": sorted(_downloading),
            "error": error}


def speaker_ok(key: str, speaker) -> int | None:
    """Speaker válido para esa voz (None si la voz tiene uno solo)."""
    if speaker is None:
        return None
    ids = [s["id"] for s in _speakers(_catalog.get(key))]
    try:
        speaker = int(speaker)
    except (TypeError, ValueError):
        return None
    return speaker if speaker in ids else None


def label(key: str, speaker=None) -> str:
    """"Daniela · Argentina" o "Rachel · ElevenLabs"."""
    if key.startswith("srv:"):
        return voice_services.label(key) or T("voz que ya no está")
    d = _describe(key, _catalog.get(key))
    who = next((s["name"] for s in d["speakers"] if s["id"] == speaker), "")
    country = d["country"] if "_" not in d["country"] else PLACE.get(d["country"], d["country"].split("_")[1])
    return f"{d['name']}{f' ({who})' if who else ''} · {country}"


async def sample(key: str, speaker: int | None) -> bytes:
    """Muestra oficial (mp3) de una voz que todavía no está instalada."""
    cat = await catalog()
    entry = cat.get(key)
    if not entry:
        raise VoiceError(T("voz desconocida"))
    onnx = next((f for f in entry.get("files") or {} if f.endswith(".onnx")), None)
    if not onnx:
        raise VoiceError(T("el catálogo no trae el modelo"))
    url = REPO + onnx.rsplit("/", 1)[0] + f"/samples/speaker_{speaker or 0}.mp3"
    async with httpx.AsyncClient(timeout=httpx.Timeout(20, connect=5), follow_redirects=True) as c:
        r = await c.get(url)
    if r.status_code != 200 or len(r.content) > 3_000_000:
        raise VoiceError(T("sin muestra (HTTP {0})", r.status_code))
    return r.content


def fix_config(path: Path) -> None:
    """Algunas voces oficiales (es_MX-ald-medium) traen "phoneme_type": "PhonemeType.ESPEAK",
    que piper-tts 1.9 rechaza al cargar. Se guarda el valor que espera ("espeak")."""
    data = json.loads(path.read_text(encoding="utf-8"))
    value = data.get("phoneme_type")
    if isinstance(value, str) and value.startswith("PhonemeType."):
        data["phoneme_type"] = value.split(".", 1)[1].lower()
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


async def download(key: str, progress) -> None:
    """Baja .onnx y .onnx.json, verifica el MD5 del catálogo y recién ahí los deja en voices_dir."""
    cat = await catalog()
    entry = cat.get(key)
    if not entry:
        raise VoiceError(T("voz desconocida"))
    if key in _downloading:
        raise VoiceError(T("ya se está descargando"))
    files = [(f, x) for f, x in entry["files"].items() if f.endswith((".onnx", ".onnx.json"))]
    total = sum(x["size_bytes"] for _, x in files) or 1
    settings.voices_dir.mkdir(parents=True, exist_ok=True)
    _downloading.add(key)
    parts: list[tuple[Path, Path]] = []
    try:
        done = 0
        last = -1
        async with httpx.AsyncClient(timeout=httpx.Timeout(60, connect=10), follow_redirects=True) as c:
            for path, meta in files:
                name = path.rsplit("/", 1)[-1]
                if name not in (f"{key}.onnx", f"{key}.onnx.json"):
                    raise VoiceError(T("archivo inesperado en el catálogo"))
                dest = settings.voices_dir / name
                tmp = dest.with_name(name + ".part")
                md5 = hashlib.md5()
                async with c.stream("GET", REPO + path) as r:
                    if r.status_code != 200:
                        raise VoiceError(T("HTTP {0} al bajar {1}", r.status_code, name))
                    with open(tmp, "wb") as f:
                        async for chunk in r.aiter_bytes(1 << 16):
                            f.write(chunk)
                            md5.update(chunk)
                            done += len(chunk)
                            pct = min(99, done * 100 // total)
                            if pct != last:
                                last = pct
                                await progress(pct)
                parts.append((tmp, dest))
                if meta.get("md5_digest") and md5.hexdigest() != meta["md5_digest"]:
                    raise VoiceError(T("{0} llegó dañado (MD5 distinto)", name))
        for tmp, dest in parts:
            if dest.name.endswith(".onnx.json"):
                fix_config(tmp)
            tmp.replace(dest)
        log.info("voz descargada: %s", key)
    finally:
        _downloading.discard(key)
        for tmp, _ in parts:
            tmp.unlink(missing_ok=True)
        for p in settings.voices_dir.glob(f"{key}.*.part"):
            p.unlink(missing_ok=True)


# Con qué voces arranca una instalación nueva, según su idioma (la primera es la que habla)
# Solo voces que se pueden usar para cualquier cosa, también en una empresa: Apache 2.0, Unlicense y dominio público.
# (Lessac, Ryan y las hechas a partir de Lessac, como Daniela, no lo permiten: quien quiera las baja del catálogo.)
STARTERS = {"es": ("es_MX-claude-high", "es_MX-ald-medium"), "en": ("en_US-ljspeech-high", "en_US-norman-medium")}


async def ensure_starters(ready, waits=(30, 120, 600, 1800, 3600)) -> list[str]:
    """Sin ninguna voz instalada, baja las del idioma de la instalación (así nadie arranca mudo). Si no hay internet,
    insiste un rato. `ready(key)` se llama con cada una lista."""
    if installed():
        return []
    got: list[str] = []

    async def quiet(_pct) -> None:
        return None
    for key in STARTERS.get(i18n.default(), STARTERS["en"]):
        for wait in (*waits, None):
            if key in installed():
                break
            try:
                await download(key, quiet)
                got.append(key)
                await ready(key)
                break
            except (VoiceError, httpx.HTTPError, OSError, ValueError) as e:
                log.warning("no pude bajar la voz %s: %s", key, e)
                if wait is None:
                    return got
                await asyncio.sleep(wait)
    return got


def follow(before: str, lang: str) -> str:
    """Cambió el idioma de la HMI: cada agente pasa a la voz que tenía en ese idioma; si nunca tuvo, a una instalada. Una elegida que
    ya es de ese idioma, o de un servicio (hablan varios), queda. Devuelve la voz que falta bajar para el principal ("" = ninguna)."""
    data, have = _state().shared, installed()
    if before == lang:
        return ""

    def fits(v: dict | None) -> bool:
        k = (v or {}).get("key") or ""
        return bool(voice_services.find(k)) or (k in have and k.startswith(lang + "_"))
    main, team = current("default"), dict(data.get("agent_voices") or {})
    kept = dict(data.get("voice_by_lang") or {})
    kept[before] = {"voice": main, "agent_voices": team}
    was = kept.get(lang) or {}
    voice, missing = main, ""
    if not fits(main):
        first = STARTERS.get(lang, STARTERS["en"])
        options = [was.get("voice"), *({"key": k, "speaker": None} for k in (*first, *have))]
        voice = next((v for v in options if fits(v)), None)
        if voice is None:
            voice, missing = main, first[0]
    now = {}
    for a, v in team.items():               # sin una de ese idioma, suena como el principal
        v = v if fits(v) else (was.get("agent_voices") or {}).get(a)
        if fits(v):
            now[a] = v
    for a, v in (was.get("agent_voices") or {}).items():
        if a not in team and fits(v):
            now[a] = v
    if voice.get("key", "").startswith("srv:"):
        voice = data.get("voice") or voice                # con su voz de respaldo
    _state().update(voice=voice, agent_voices=now, voice_by_lang=kept)
    return missing


def remove(key: str) -> None:
    if key in in_use():
        raise VoiceError(T("es la voz de alguno de los agentes"))
    path = installed().get(key)
    if not path or path.parent.resolve() != settings.voices_dir.resolve():
        raise VoiceError(T("esa voz no se puede borrar desde acá"))
    path.unlink()
    path.with_suffix(".onnx.json").unlink(missing_ok=True)
    log.info("voz borrada: %s", key)
