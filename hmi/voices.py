"""Voces de Piper: las instaladas, el catálogo oficial para descargar más, muestras y cambio de voz.

Las voces viven en `settings.voices_dir` (archivo .onnx + .onnx.json). El catálogo es el
`voices.json` oficial de Piper (rhasspy/piper-voices en Hugging Face), filtrado por idioma
(HMI_VOICE_LANGS, por defecto "es"). La voz elegida se guarda en state.json y vale para todos
los dispositivos.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from pathlib import Path

import httpx

from .config import settings

log = logging.getLogger("hmi.voices")

REPO = "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/"
DEMO_TEXT = "Hola, así sueno con esta voz. Si te gusta, me quedo con ella."
QUALITY = {"x_low": "muy baja", "low": "baja", "medium": "media", "high": "alta"}
SPEAKER_NAMES = {"M": "hombre", "F": "mujer"}
COUNTRY = {"Mexico": "México", "Spain": "España", "Argentina": "Argentina", "United States": "Estados Unidos",
           "United Kingdom": "Reino Unido", "Brazil": "Brasil", "Portugal": "Portugal"}
_KEY = re.compile(r"[a-z]{2,3}_[A-Z]{2}-[\w]+-(?:x_low|low|medium|high)")

_catalog: dict = {}
_catalog_at = 0.0
_downloading: set[str] = set()


class VoiceError(Exception):
    pass


def valid_key(key: str) -> bool:
    return bool(isinstance(key, str) and _KEY.fullmatch(key))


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
    langs = _langs()
    _catalog = {k: v for k, v in data.items()
                if valid_key(k) and (v.get("language") or {}).get("family") in langs}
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
    data = _state().data
    agent = agent or data.get("agent") or "default"
    saved = (data.get("voice") if agent == "default" else (data.get("agent_voices") or {}).get(agent)) or {}
    if saved.get("key") in installed():
        return {"key": saved["key"], "speaker": saved.get("speaker")}
    if agent != "default":                     # un subagente sin voz elegida suena como el agente principal
        return current("default")
    return {"key": settings.piper_voice.stem, "speaker": None}


def save(agent: str, key: str, speaker) -> None:
    st = _state()
    if agent == "default":
        st.update(voice={"key": key, "speaker": speaker})
    else:
        av = dict(st.data.get("agent_voices") or {})
        av[agent] = {"key": key, "speaker": speaker}
        st.update(agent_voices=av)


def in_use() -> set[str]:
    data = _state().data
    keys = {current("default")["key"]}
    keys |= {v.get("key") for v in (data.get("agent_voices") or {}).values() if isinstance(v, dict)}
    return keys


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
    return {"key": key, "name": name.replace("_", " ").capitalize(),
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
        cat, error = _catalog, "No pude bajar el catálogo de voces (¿sin internet?)."
    have = installed()
    return {"current": current(),
            "installed": [_describe(k, cat.get(k)) for k in have],
            "available": [_describe(k, v) for k, v in sorted(cat.items()) if k not in have],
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


async def sample(key: str, speaker: int | None) -> bytes:
    """Muestra oficial (mp3) de una voz que todavía no está instalada."""
    cat = await catalog()
    entry = cat.get(key)
    if not entry:
        raise VoiceError("voz desconocida")
    onnx = next((f for f in entry.get("files") or {} if f.endswith(".onnx")), None)
    if not onnx:
        raise VoiceError("el catálogo no trae el modelo")
    url = REPO + onnx.rsplit("/", 1)[0] + f"/samples/speaker_{speaker or 0}.mp3"
    async with httpx.AsyncClient(timeout=httpx.Timeout(20, connect=5), follow_redirects=True) as c:
        r = await c.get(url)
    if r.status_code != 200 or len(r.content) > 3_000_000:
        raise VoiceError(f"sin muestra (HTTP {r.status_code})")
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
        raise VoiceError("voz desconocida")
    if key in _downloading:
        raise VoiceError("ya se está descargando")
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
                    raise VoiceError("archivo inesperado en el catálogo")
                dest = settings.voices_dir / name
                tmp = dest.with_name(name + ".part")
                md5 = hashlib.md5()
                async with c.stream("GET", REPO + path) as r:
                    if r.status_code != 200:
                        raise VoiceError(f"HTTP {r.status_code} al bajar {name}")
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
                    raise VoiceError(f"{name} llegó dañado (MD5 distinto)")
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


def remove(key: str) -> None:
    if key in in_use():
        raise VoiceError("es la voz de alguno de los agentes")
    path = installed().get(key)
    if not path or path.parent.resolve() != settings.voices_dir.resolve():
        raise VoiceError("esa voz no se puede borrar desde acá")
    path.unlink()
    path.with_suffix(".onnx.json").unlink(missing_ok=True)
    log.info("voz borrada: %s", key)
