"""La terminal de un proyecto: la persona ejecuta el programa, ve lo que imprime y le escribe.

Cada persona tiene la suya por proyecto: un `bash` en un contenedor de trabajo (sandbox.py), con la carpeta del proyecto y sin
nada más de la máquina. El historial (`.git`) se monta de solo lectura: un programa que borra archivos no se lleva las versiones.
Es una terminal de verdad (pty), así que andan igual un `scanf`, los colores o un juego que usa toda la pantalla.

El bash avisa cuándo empieza y termina cada comando con una secuencia que la pantalla no muestra (OSC 777).

Queda abierta si se corta la conexión (el teléfono se bloquea) y se retoma con lo último que mostró. Se cierra sola sin uso.
"""

from __future__ import annotations

import asyncio
import codecs
import contextlib
import fcntl
import logging
import os
import pty
import re
import signal
import struct
import termios
import time
from pathlib import Path

from .i18n import T
from . import projects, sandbox

log = logging.getLogger("hmi.terminal")

KEEP = 200_000                        # lo que se vuelve a mostrar al entrar de nuevo
CHUNK, PAUSE = 32_768, 0.03           # tope de lo que se manda: un programa que imprime sin parar no ahoga al teléfono
ALONE, QUIET, LONGEST = 600, 1800, 4 * 3600
MOST = 8
MARK = re.compile(r"\x1b\]777;hmi;(run|idle;(\d+))\x07")

RC = r"""unset HMI_RC; unset HISTFILE; HISTCONTROL=ignoreboth
PS1='\[\e[1;36m\]\W\[\e[0m\] $ '
PS0=$'\e]777;hmi;run\a'
PROMPT_COMMAND='printf "\e]777;hmi;idle;%s\a" "$?"'
bind 'set bell-style none'; bind 'set enable-bracketed-paste off'
alias ls='ls --color=auto' grep='grep --color=auto' ll='ls -la'
"""


class TerminalError(RuntimeError):
    pass


class Session:
    def __init__(self, slug: str, user: str):
        self.slug, self.user = slug, user
        self.name = f"hmi-term-{sandbox.safe_name(slug)}-{sandbox.safe_name(user)}"[:120]
        self.viewers: set = set()
        self.proc: asyncio.subprocess.Process | None = None
        self.fd = -1
        self.buffer = ""
        self.pending = ""
        self.ready = asyncio.Event()
        self.skipping = False                     # se cortó: lo que quedó en camino no se muestra
        self.running = False
        self.ran = False                          # hubo un comando desde el último aviso
        self.code: int | None = None
        self.secs = 0.0
        self.began = self.opened = self.last = time.time()
        self.size = (80, 24)
        self.task: asyncio.Task | None = None

    @property
    def alive(self) -> bool:
        return bool(self.proc and self.proc.returncode is None)

    def state(self) -> dict:
        return {"type": "term_state", "slug": self.slug, "open": self.alive, "running": self.running, "code": self.code, "secs": round(self.secs, 1)}

    async def tell(self, msg: dict) -> None:
        for v in list(self.viewers):
            await v.send(msg)                     # si alguien lee lento, el programa espera: no se junta en memoria

    async def start(self, cols: int, rows: int) -> None:
        if not sandbox.enabled():
            raise TerminalError(T("la terminal necesita el entorno aislado, y está apagado"))
        await asyncio.to_thread(sandbox.check)
        base = projects.path_of(self.slug)
        await asyncio.to_thread(sandbox.kill, self.name)
        safe = [p for p in (base / ".git", base / projects.META) if p.is_dir() and not p.is_symlink()]
        env = {"TERM": "xterm-256color", "COLORTERM": "truecolor", "HMI_RC": RC, "PYTHONUNBUFFERED": "1", **sandbox.env_file_vars(base)}
        args = sandbox.run_args(base, name=self.name, env=env, tty=True, keep=safe) + \
            ["bash", "-c", 'exec 3<<<"$HMI_RC"; exec bash --noprofile --rcfile /dev/fd/3 -i']
        self.fd, inner = pty.openpty()
        self.resize(cols, rows)
        try:
            self.proc = await asyncio.create_subprocess_exec(*args, stdin=inner, stdout=inner, stderr=inner, start_new_session=True)
        except OSError as e:
            os.close(self.fd)
            raise TerminalError(T("no pude abrir la terminal: {0}", e)) from None
        finally:
            os.close(inner)
        os.set_blocking(self.fd, False)
        self.task = asyncio.create_task(self._pump())
        try:
            await asyncio.wait_for(self.ready.wait(), 30)
        except asyncio.TimeoutError:
            await self.close()
            raise TerminalError(T("la terminal no arrancó a tiempo")) from None
        if not self.alive:
            raise TerminalError(T("no pude abrir la terminal: {0}", _plain(self.buffer)[-200:] or "?"))
        log.info("terminal: %s abrió la de %s", self.user, self.slug)

    async def _pump(self) -> None:
        loop = asyncio.get_running_loop()
        text = codecs.getincrementaldecoder("utf-8")("replace")
        while True:
            got = loop.create_future()
            loop.add_reader(self.fd, lambda: got.done() or got.set_result(None))
            try:
                await got
            finally:
                loop.remove_reader(self.fd)
            try:
                data = os.read(self.fd, CHUNK if not self.skipping else CHUNK * 8)
            except BlockingIOError:
                continue
            except OSError:                       # se cerró del otro lado
                data = b""
            if not data:
                break
            self.last = time.time()
            seen = self.pending + text.decode(data)
            if self.skipping:
                end = next((m for m in MARK.finditer(seen) if m[1] != "run"), None)
                if not end:
                    self.pending = seen[-40:]
                    continue
                self.skipping, seen = False, "\r\n" + seen[end.start():]
            await self._show(seen)
            await asyncio.sleep(PAUSE)
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(self.proc.wait(), 10)
        self.running = False
        self.ready.set()
        if sessions.get((self.slug, self.user)) is self:
            del sessions[(self.slug, self.user)]
        os.close(self.fd)
        self.fd = -1
        await self.tell(self.state())

    async def _show(self, text: str) -> None:
        # un aviso cortado al medio espera a la próxima lectura
        cut = text.rfind("\x1b")
        self.pending = text[cut:] if cut >= 0 and len(text) - cut < 24 and "\x1b]777;hmi;idle;".startswith(text[cut:][:15]) and "\x07" not in text[cut:] else ""
        if self.pending:
            text = text[:cut]
        at = 0
        for m in MARK.finditer(text):
            await self._out(text[at:m.start()])
            at = m.end()
            if m[1] == "run":
                self.running, self.ran, self.began, self.code = True, True, time.time(), None
            else:
                self.ready.set()
                self.running = False
                if not self.ran:
                    continue
                self.ran, self.code, self.secs = False, int(m[2]), time.time() - self.began
            await self.tell(self.state())
        await self._out(text[at:])

    async def _out(self, text: str) -> None:
        if text:
            self.buffer = (self.buffer + text)[-KEEP:]
            await self.tell({"type": "term_out", "slug": self.slug, "data": text})

    async def write(self, data: str) -> None:
        self.last = time.time()
        raw = data.encode()
        end = time.monotonic() + 5
        while raw and self.fd >= 0 and time.monotonic() < end:
            try:
                raw = raw[os.write(self.fd, raw[:1024]):]
            except BlockingIOError:                # el programa no está leyendo
                await asyncio.sleep(0.05)
            except OSError:
                return

    def resize(self, cols: int, rows: int) -> None:
        self.size = (max(20, min(300, cols)), max(5, min(120, rows)))
        if self.fd >= 0:
            with contextlib.suppress(OSError):
                fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", self.size[1], self.size[0], 0, 0))
            if self.alive:
                with contextlib.suppress(ProcessLookupError):
                    self.proc.send_signal(signal.SIGWINCH)        # Docker pregunta el tamaño de nuevo

    async def run(self, command: str) -> None:
        """Ejecuta un comando como si se escribiera. Si hay algo andando, primero lo corta."""
        command = re.sub(r"[\x00-\x1f\x7f]+", " ", command).strip()[:2000]
        if not command:
            return
        if self.running:
            await self.interrupt()
        if self.running:
            raise TerminalError(T("el programa anterior no se quiso cerrar: tocá Reiniciar"))
        await self.write("\x05\x15" + command + "\r")            # fin del renglón, borrar lo que haya, y el comando

    async def interrupt(self) -> None:
        """Ctrl+C; si no alcanza, lo cierra desde adentro."""
        try:
            for tries in range(3):
                await self.write("\x03" if tries < 2 else "\x1c")
                for i in range(12):
                    await asyncio.sleep(0.1)
                    if not self.running:
                        return
                    if i == 3:                      # imprime más rápido de lo que se puede mostrar
                        self.skipping = True
        finally:
            self.skipping = False

    async def close(self) -> None:
        await asyncio.to_thread(sandbox.kill, self.name)
        if self.alive:
            with contextlib.suppress(asyncio.TimeoutError, ProcessLookupError):
                self.proc.terminate()
                await asyncio.wait_for(self.proc.wait(), 5)


sessions: dict[tuple[str, str], Session] = {}
_locks: dict[tuple[str, str], asyncio.Lock] = {}
_reaper: asyncio.Task | None = None


def _plain(text: str) -> str:
    return re.sub(r"\x1b(\[[0-9;?]*[A-Za-z]|\][^\x07]*\x07)|\r", "", text).strip()


async def open_(client, slug: str, cols: int, rows: int) -> None:
    global _reaper
    key = (slug, client.user)
    async with _locks.setdefault(key, asyncio.Lock()):
        s = sessions.get(key)
        if not s or not s.alive:
            if len(sessions) >= MOST:
                old = min((x for x in sessions.values() if not x.viewers), key=lambda x: x.last, default=None)
                if not old:
                    raise TerminalError(T("hay demasiadas terminales abiertas: cerrá alguna"))
                await old.close()
            s = sessions[key] = Session(slug, client.user)
            try:
                await s.start(cols, rows)
            except BaseException:
                sessions.pop(key, None)
                raise
        else:
            s.resize(cols, rows)
        if not _reaper or _reaper.done():
            _reaper = asyncio.create_task(_watch())
        s.viewers = {v for v in s.viewers if v is not client}
        await client.send({"type": "term_open", "slug": slug, "data": s.buffer})
        await client.send(s.state())
        s.viewers.add(client)


def leave(client, slug: str = "") -> None:
    for s in sessions.values():
        if not slug or s.slug == slug:
            if client in s.viewers:
                s.viewers.discard(client)
                s.last = time.time()


async def close_project(slug: str) -> None:
    for s in [s for s in sessions.values() if s.slug == slug]:
        await s.close()


async def close_all() -> None:
    await asyncio.gather(*(s.close() for s in list(sessions.values())), return_exceptions=True)


def sweep() -> None:
    """Las que quedaron de antes de reiniciar la HMI: ya no las mira nadie."""
    if not sandbox.enabled():
        return
    import subprocess
    with contextlib.suppress(OSError, subprocess.SubprocessError, sandbox.SandboxError):
        r = subprocess.run([sandbox._docker(), "ps", "-q", "--filter", "name=^hmi-term-", "--filter", f"label={sandbox.LABEL}"],
                           capture_output=True, text=True, timeout=20)
        for cid in r.stdout.split():
            sandbox.kill(cid)


async def _watch() -> None:
    while sessions:
        await asyncio.sleep(60)
        with contextlib.suppress(Exception):
            await reap()


async def reap() -> None:
    now = time.time()
    for s in list(sessions.values()):
        if (not s.viewers and not s.running and now - s.last > ALONE) or now - s.last > QUIET or now - s.opened > LONGEST:
            log.info("terminal: la de %s en %s se cierra sin uso", s.user, s.slug)
            await s.close()


async def handle(client, kind: str, msg: dict) -> None:
    slug = str(msg.get("slug") or "")[:60]
    try:
        if not projects.exists(slug):
            raise TerminalError(T("ese proyecto no existe"))
        if kind in ("term_open", "term_size"):
            cols, rows = (int(msg[k]) if isinstance(msg.get(k), int) else d for k, d in (("cols", 80), ("rows", 24)))
        if kind == "term_open":
            await open_(client, slug, cols, rows)
            return
        s = sessions.get((slug, client.user))
        if kind == "term_leave":
            leave(client, slug)
        elif not s or not s.alive:
            await client.send({"type": "term_state", "slug": slug, "open": False, "running": False, "code": None, "secs": 0})
        elif kind == "term_in":
            data = str(msg.get("data") or "")[:8000]
            if data == "\x03" and s.running:
                asyncio.create_task(s.interrupt())
            else:
                await s.write(data)
        elif kind == "term_run":
            await s.run(str(msg.get("command") or ""))
        elif kind == "term_stop":
            await s.interrupt()
        elif kind == "term_size":
            s.resize(cols, rows)
        elif kind == "term_reset":
            await s.close()
    except (TerminalError, sandbox.SandboxError, projects.ProjectError, OSError) as e:
        await client.send({"type": "term_error", "slug": slug, "message": str(e)})
