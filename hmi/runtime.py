"""Estado compartido del proceso: servicios, conversación actual y dispositivos conectados."""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import time
from dataclasses import dataclass, field

from fastapi import WebSocket

import contextvars

from .auth import LoginLimiter, PasswordStore, SessionStore
from . import i18n
from .users import UserStore
from .config import settings
from .hermes import Hermes
from .forget import Forgetter
from .media import MediaStore
from .memory import MemoryGraph
from .voice import STT, TTS

passwords = PasswordStore(settings.data_dir / "auth.json")
sessions = SessionStore(settings.data_dir / "sessions.json", settings.session_days)
limiter = LoginLimiter()
users = UserStore(settings.data_dir / "users.json")
sessions.cut = users.cut
codes = LoginLimiter()                   # los códigos del doble factor, por cuenta: cambiar de dirección no da más intentos

# Quién está usando la app en esta tarea (lo pone el WebSocket de cada persona; las tareas que se crean desde ahí lo
# heredan). Sin persona (tareas de fondo): los avisos van a todos.
current_user: contextvars.ContextVar[str | None] = contextvars.ContextVar("hmi_user", default=None)


def owner_name() -> str:
    """El usuario de las sesiones y la charla de antes de que hubiera cuentas: el primer Dueño."""
    for u in users.listing():
        if u["role"] == "dueno":
            return u["username"]
    return "dueno"


def who() -> dict:
    """{username, name, role} de quien está usando la app en esta tarea."""
    name = current_user.get()
    if not name:
        return {"username": "", "name": "", "role": "dueno"}
    return users.get(name) or {"username": name, "name": name, "role": "dueno" if name == owner_name() else "observador"}


def speech_lang() -> str:
    """En qué idioma habla quien está usando la app: el que eligió en Voz o, si no, el de su app."""
    me = who()
    return me.get("lang") or me.get("ui_lang") or settings.stt_language or i18n.default()


hermes = Hermes(settings.hermes_url, settings.hermes_key)
tts = TTS(settings.piper_voice)
stt = STT(settings.stt_url, settings.stt_language)
memory = MemoryGraph()
media = MediaStore()
forgetter = Forgetter(settings.hermes_home, settings.data_dir / "memory-trash")


class State:
    """La charla de cada persona con el agente principal: su sesión de Hermes y su contexto (persistido para
    sobrevivir reinicios). Cada uno tiene la suya; el agente es el mismo (una sola memoria).
    La voz de cada agente es de todos (`shared`): suena igual para cualquiera y en las reuniones."""

    SHARED = ("voice", "agent_voices", "voice_by_lang")

    path = settings.data_dir / "state.json"

    def __init__(self):
        try:
            raw = json.loads(self.path.read_text())
        except (OSError, ValueError):
            raw = {}
        if "people" not in raw:                  # formato de antes: una sola charla, la del Dueño
            raw = {"people": {"": {"session_id": raw.get("session_id", "hmi"), "context": raw.get("context", 0),
                                   **{k: v for k, v in raw.items() if k not in ("session_id", "context")}}}}
        self._all = raw
        if "shared" not in raw:                  # antes la voz quedaba por persona: vale la del Dueño y, si no eligió, la de otro
            people = [raw["people"].get("") or {}, *(v for k, v in sorted(raw["people"].items()) if k)]
            raw["shared"] = {"voice": next((p["voice"] for p in people if p.get("voice")), None),
                             "agent_voices": {a: v for p in reversed(people) for a, v in (p.get("agent_voices") or {}).items()}}
            for p in raw["people"].values():
                for k in self.SHARED:
                    p.pop(k, None)

    @property
    def shared(self) -> dict:
        return self._all["shared"]

    def _key(self) -> str:
        user = current_user.get() or ""
        return "" if user == owner_name() else user

    @property
    def data(self) -> dict:
        key = self._key()
        people = self._all["people"]
        if key not in people:
            people[key] = {"session_id": f"hmi-{key}" if key else "hmi", "context": 0}
        return people[key]

    @property
    def session_id(self) -> str:
        return self.data["session_id"]

    def update(self, **kw) -> None:
        for k, v in kw.items():
            (self.shared if k in self.SHARED else self.data)[k] = v
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._all))
        tmp.replace(self.path)



state = State()


@dataclass(eq=False)
class Client:
    ws: WebSocket
    tts: bool = False
    id: str = field(default_factory=lambda: secrets.token_hex(4))
    user: str = ""
    role: str = "dueno"
    device: str = ""                  # la misma pestaña al reconectar: otra conexión, mismo dispositivo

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


class Room:
    """Los dispositivos de UNA persona: ven su charla en vivo. El audio solo suena en el dispositivo que habló."""

    def __init__(self):
        self.clients: set[Client] = set()
        self.turn: Turn | None = None
        self.active: Client | None = None       # el último dispositivo que hizo algo (avisos con voz)


class Hub:
    """Una sala por persona. Desde la tarea de una persona, `hub.turn`, `hub.clients` y `hub.broadcast` son los de
    su sala; desde una tarea de fondo (sin persona), `broadcast` llega a todos y `turn` es cualquiera en curso."""

    def __init__(self):
        self.rooms: dict[str, Room] = {}

    def room(self, user: str | None = None) -> Room | None:
        user = current_user.get() if user is None else user
        if user is None:
            return None
        return self.rooms.setdefault(user, Room())

    @property
    def clients(self) -> set[Client]:
        r = self.room()
        return r.clients if r else {c for room in self.rooms.values() for c in room.clients}

    @clients.setter
    def clients(self, value: set[Client]) -> None:
        (self.room() or self.room(""))
        self.rooms[current_user.get() or ""].clients = value

    @property
    def turn(self) -> Turn | None:
        r = self.room()
        if r:
            return r.turn
        return next((room.turn for room in self.rooms.values() if room.turn), None)

    @turn.setter
    def turn(self, value: Turn | None) -> None:
        (self.room() or self.room("")).turn = value

    @property
    def active(self) -> Client | None:
        r = self.room()
        if r:
            return r.active
        return next((room.active for room in self.rooms.values() if room.active), None)

    @active.setter
    def active(self, value: Client | None) -> None:
        (self.room() or self.room("")).active = value

    async def broadcast(self, msg: dict) -> None:
        await asyncio.gather(*(c.send(msg) for c in list(self.clients)))

    async def broadcast_all(self, msg: dict) -> None:
        await asyncio.gather(*(c.send(msg) for room in self.rooms.values() for c in list(room.clients)))


hub = Hub()

RESULT_TTL = 300
_results: dict[tuple[str, str], dict[str, tuple[float, dict]]] = {}     # (usuario, dispositivo) → tipo → (cuándo, mensaje)


async def send_result(client: Client, msg: dict) -> None:
    """El resultado de algo que tarda (probar un modelo). Si el teléfono se bloqueó o se reconectó mientras tanto, va a su
    conexión nueva; y si se mandó a una que ya estaba muerta, se repite cuando vuelve."""
    if client.device:
        _results.setdefault((client.user, client.device), {})[msg["type"]] = (time.time(), msg)
    room = hub.rooms.get(client.user)
    same = [c for c in (room.clients if room else ()) if client.device and c.device == client.device]
    for c in same or [client]:
        await c.send(msg)


def pending_results(client: Client) -> list[dict]:
    """Lo que ese dispositivo quizá no recibió (al volver a conectarse)."""
    now = time.time()
    return [m for at, m in _results.pop((client.user, client.device), {}).values() if now - at < RESULT_TTL]


def heard_from(client: Client) -> None:
    """Mandó algo: su conexión anda, así que lo que se le mandó antes le llegó."""
    if client.device:
        _results.pop((client.user, client.device), None)


# ================================================================ salud

log = logging.getLogger("hmi")


def _voice_ok() -> bool:
    from . import voices
    return voices.available()


def context_info() -> dict:
    """Uso de la ventana de contexto de la conversación actual (tokens del último pedido)."""
    return {"pct": state.data.get("context", 0), "tokens": state.data.get("context_tokens", 0),
            "window": state.data.get("context_window") or settings.context_window}


async def health() -> dict:
    """Qué partes funcionan. Solo booleanos: se puede consultar sin sesión."""
    hermes_ok, stt_remote = await asyncio.gather(hermes.health(), stt.remote_ok())
    return {"ok": hermes_ok and (stt_remote or stt.local_available),
            "hermes": hermes_ok, "voice": _voice_ok(),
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
