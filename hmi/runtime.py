"""Estado compartido del proceso: servicios, conversación actual y dispositivos conectados."""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
from dataclasses import dataclass, field

from fastapi import WebSocket

from .auth import LoginLimiter, PasswordStore, SessionStore
from .config import settings
from .hermes import Hermes
from .forget import Forgetter
from .media import MediaStore
from .memory import MemoryGraph
from .vision import Vision
from .voice import STT, TTS

passwords = PasswordStore(settings.data_dir / "auth.json")
sessions = SessionStore(settings.data_dir / "sessions.json", settings.session_days)
limiter = LoginLimiter()
hermes = Hermes(settings.hermes_url, settings.hermes_key)
tts = TTS(settings.piper_voice)
stt = STT(settings.stt_url, settings.stt_language)
vision = Vision(settings.vision["url"], settings.vision["model"], settings.vision["key"])
memory = MemoryGraph()
media = MediaStore()
forgetter = Forgetter(settings.hermes_home, settings.data_dir / "memory-trash")


class State:
    """Sesión de Hermes que usa la HMI (persistida para sobrevivir reinicios)."""

    path = settings.data_dir / "state.json"

    def __init__(self):
        try:
            self.data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            self.data = {"session_id": "hmi", "context": 0}

    @property
    def session_id(self) -> str:
        return self.data["session_id"]

    def update(self, **kw) -> None:
        self.data.update(kw)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data))
        tmp.replace(self.path)



state = State()


@dataclass(eq=False)
class Client:
    ws: WebSocket
    tts: bool = False
    id: str = field(default_factory=lambda: secrets.token_hex(4))

    async def send(self, msg: dict) -> None:
        try:
            await self.ws.send_text(json.dumps(msg, ensure_ascii=False))
        except Exception:  # noqa: BLE001 — cliente desconectado
            pass


@dataclass
class Turn:
    id: str
    origin: Client
    task: asyncio.Task | None = None
    run_id: str | None = None
    text: str = ""
    mood: str = "neutral"
    stopped: bool = False


class Hub:
    """Todos los dispositivos conectados ven la misma conversación en vivo.
    El audio solo suena en el dispositivo que habló."""

    def __init__(self):
        self.clients: set[Client] = set()
        self.turn: Turn | None = None
        self.active: Client | None = None       # el último dispositivo que hizo algo (avisos con voz)

    async def broadcast(self, msg: dict) -> None:
        await asyncio.gather(*(c.send(msg) for c in list(self.clients)))



hub = Hub()


# ================================================================ salud

log = logging.getLogger("hmi")


def context_info() -> dict:
    """Uso de la ventana de contexto de la conversación actual (tokens del último pedido)."""
    return {"pct": state.data.get("context", 0), "tokens": state.data.get("context_tokens", 0),
            "window": state.data.get("context_window") or settings.context_window}


async def health() -> dict:
    """Qué partes funcionan. Solo booleanos: se puede consultar sin sesión."""
    hermes_ok, stt_remote = await asyncio.gather(hermes.health(), stt.remote_ok())
    return {"ok": hermes_ok and (stt_remote or stt.local_available),
            "hermes": hermes_ok, "voice": tts.available,
            "stt_remote": stt_remote, "stt_local": stt.local_available}


async def watch_health(interval: float = 30) -> None:
    """Avisa en el log y a los dispositivos cuando Hermes se cae o vuelve."""
    last = None
    while True:
        ok = await hermes.health()
        if ok != last:
            if ok:
                log.info("Hermes disponible")
            else:
                log.error("Hermes NO responde en %s", hermes.base_url)
            if last is not None:
                await hub.broadcast({"type": "health", "hermes": ok})
            last = ok
        await asyncio.sleep(interval)
