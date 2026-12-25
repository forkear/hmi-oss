"""Archivos que el agente principal adjunta en sus respuestas ("MEDIA:/ruta", la convención de Hermes) para verlos
desde la HMI: imagen, audio, video, PDF, texto o descarga.

Seguridad
  - Solo se sirve lo que apareció como MEDIA: en una respuesta del agente principal (el servidor lo registra al
    procesar el texto); el cliente recibe un token, nunca puede pedir una ruta.
  - En la instalación con Docker, solo lo que generan sus herramientas (hermes/cache y afines): en el resto de su
    carpeta están las charlas de todos. Sin Docker, debajo de la carpeta personal o /tmp. Archivos regulares, hasta MAX_BYTES.
  - Lista negra: claves, credenciales, .env, wallets, tokens, certificados privados, datos de la HMI.
    Aunque el agente principal los adjunte (por error o porque una página la engañó) no se sirven.
  - Los tokens vencen (TTL) y se guardan solo en memoria.
"""

from __future__ import annotations

import mimetypes
import os
import re
import secrets
import time
from dataclasses import dataclass
from pathlib import Path

from .i18n import T
from .config import settings

MAX_BYTES = 50 * 1024 * 1024
TTL = 7 * 86400
_MEDIA_LINE = re.compile(r"^[ \t]*[`*_]*MEDIA:[ \t]*(?:file://)?(~?/[^\s`*]+)[`*_]*[ \t]*$", re.MULTILINE | re.IGNORECASE)

KINDS = {
    "image": {".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".heic"},
    "audio": {".mp3", ".ogg", ".oga", ".opus", ".wav", ".m4a", ".aac", ".flac"},
    "video": {".mp4", ".webm", ".mov", ".m4v"},
    "pdf": {".pdf"},
    "text": {".txt", ".md", ".log", ".csv", ".json", ".yaml", ".yml", ".py", ".js", ".ts", ".sh", ".toml", ".ini",
             ".xml", ".sql", ".c", ".h", ".cpp", ".rs", ".go", ".java", ".kt", ".css"},
}

# Partes de ruta (carpetas) que nunca se sirven.
_DENY_DIRS = {".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker", ".password-store", "moltbook", "keyrings",
              ".pki", ".mozilla", ".thunderbird", "Cookies"}
# Nombres de archivo que nunca se sirven (en minúsculas).
_DENY_NAME = re.compile(
    r"(^\.env($|\.)|^\.netrc$|^\.pgpass$|^\.git-credentials$|^id_(rsa|dsa|ecdsa|ed25519)|\.(pem|key|p12|pfx|kdbx|keystore|jks|gpg|asc)$"
    r"|credential|secret|password|passwd|token|wallet|seed|mnemonic|private|^auth\.json$|^sessions\.json$|^cookies"
    r"|^shadow$|^known_hosts$|^authorized_keys$)", re.IGNORECASE)


class MediaError(Exception):
    pass


@dataclass
class Item:
    path: Path
    expires: float


def media_paths(text: str) -> list[str]:
    """Rutas de las líneas "MEDIA:/ruta" de un texto (en orden, sin repetir)."""
    return list(dict.fromkeys(m.group(1) for m in _MEDIA_LINE.finditer(text or "")))


def strip_media(text: str) -> str:
    """El texto sin las líneas MEDIA: (para mostrar y para la voz)."""
    return re.sub(r"\n{3,}", "\n\n", _MEDIA_LINE.sub("", text or "")).strip()


def kind_of(path: Path) -> str:
    ext = path.suffix.lower()
    return next((k for k, exts in KINDS.items() if ext in exts), "file")


def _roots() -> tuple[Path, ...]:
    if settings.stack:
        h = settings.hermes_home.resolve()
        return tuple(h / d for d in ("cache/images", "cache/screenshots", "cache/audio", "cache/videos", "cache/documents",
                                     "image_cache", "audio_cache"))
    return Path.home().resolve(), Path("/tmp").resolve()


def check(raw: str, roots: tuple[Path, ...] | None = None) -> Path:
    """Ruta real y permitida, o MediaError con el motivo (para mostrarlo)."""
    roots = roots or _roots()
    try:
        if raw == "~" or raw.startswith("~/"):
            raw = str(Path.home() / raw[2:])
        path = Path(raw).resolve(strict=True)
    except (OSError, RuntimeError):
        raise MediaError(T("el archivo no existe")) from None
    if not any(path == r or r in path.parents for r in roots):
        raise MediaError(T("está fuera de las carpetas permitidas"))
    hmi_private = [settings.data_dir.resolve(), settings.cert_file.resolve().parent]
    if any(path == d or d in path.parents for d in hmi_private):
        raise MediaError(T("es un archivo privado de la HMI"))
    if any(part in _DENY_DIRS for part in path.parts) or _DENY_NAME.search(path.name):
        raise MediaError(T("parece un archivo con claves o credenciales: no se muestra"))
    if path.parent == settings.hermes_home.resolve() and path.name in (".env", "auth.json", "config.yaml"):
        raise MediaError(T("es configuración privada de Hermes"))
    if not path.is_file():
        raise MediaError(T("no es un archivo"))
    if path.stat().st_size > MAX_BYTES:
        raise MediaError(T("pesa más de {0} MB", MAX_BYTES // (1024 * 1024)))
    return path


class MediaStore:
    def __init__(self) -> None:
        self._items: dict[str, Item] = {}
        self._by_path: dict[Path, str] = {}

    def _prune(self) -> None:
        now = time.time()
        for tok in [t for t, it in self._items.items() if it.expires < now]:
            self._by_path.pop(self._items.pop(tok).path, None)

    def register(self, raw: str) -> dict:
        """Ficha de un adjunto para el cliente: {token, name, kind, size, mime} o {name, error}."""
        name = os.path.basename(raw.rstrip("/")) or raw
        try:
            path = check(raw)
        except MediaError as e:
            return {"name": name, "error": str(e)}
        self._prune()
        tok = self._by_path.get(path)
        if not tok or tok not in self._items:
            tok = secrets.token_urlsafe(18)
            self._by_path[path] = tok
        self._items[tok] = Item(path, time.time() + TTL)
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        return {"token": tok, "name": path.name, "kind": kind_of(path), "size": path.stat().st_size, "mime": mime}

    def attachments(self, text: str) -> list[dict]:
        return [self.register(p) for p in media_paths(text)]

    def get(self, token: str) -> Path | None:
        it = self._items.get(token)
        if not it or it.expires < time.time():
            return None
        try:                                   # se vuelve a validar: el archivo pudo cambiar o moverse
            return check(str(it.path))
        except MediaError:
            return None


def serve_headers(path: Path) -> tuple[str, str]:
    """(content-type, disposition) seguros: lo que podría ejecutar código se descarga, no se abre."""
    kind = kind_of(path)
    if kind == "text":
        return "text/plain; charset=utf-8", "inline"
    if kind in ("image", "audio", "video", "pdf"):
        return mimetypes.guess_type(path.name)[0] or "application/octet-stream", "inline"
    return "application/octet-stream", "attachment"
