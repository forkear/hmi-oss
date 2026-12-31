"""La terminal de un proyecto: la persona ejecuta el programa, ve lo que imprime y le escribe.

Cada persona tiene las suyas por proyecto: una sola y una por cada herramienta de programar. Cada una es un `bash` en un contenedor de trabajo (sandbox.py), con la carpeta del proyecto y sin
nada más de la máquina. El historial (`.git`) se monta de solo lectura: un programa que borra archivos no se lleva las versiones.
Es una terminal de verdad (pty), así que andan igual un `scanf`, los colores o un juego que usa toda la pantalla.

El bash avisa cuándo empieza y termina cada comando con una secuencia que la pantalla no muestra (OSC 777).

Como en tmux, queda abierta al salir de la pantalla o de la aplicación, y se retoma con lo último que mostró. Se cierra a mano, al
cerrar la herramienta, después de KEPT sin que nadie la toque, o al reiniciar la HMI.

El Dueño elige quién escribe comandos (`set_who`). Los demás igual ejecutan el programa y le contestan, pero sin un bash detrás:
cada ejecución es un contenedor que corre solo ese comando, y solo los que el proyecto declara (console.py).
"""

from __future__ import annotations

import asyncio
import codecs
import contextlib
import fcntl
import json
import logging
import os
import pty
import re
import shlex
import signal
import struct
import termios
import time
from pathlib import Path

from .i18n import T
from .auth import _write_private
from .config import settings
from .users import RANK
from . import disk_guard, hand, projects, sandbox

log = logging.getLogger("hmi.terminal")

KEEP = 200_000                        # lo que se vuelve a mostrar al entrar de nuevo
CHUNK, PAUSE, PACE = 32_768, 0.012, 400_000     # tope de lo que se manda (letras por segundo): un programa que imprime sin parar no ahoga al teléfono
ALONE, KEPT = 600, 12 * 3600          # sin nada que conservar / abierta, sin que nadie la toque
MOST = 8
MARK = re.compile(r"\x1b\]777;hmi;(run|idle;(\d+)(?:;(\d))?)\x07")

RC = r"""unset HMI_RC; unset HISTFILE; HISTCONTROL=ignoreboth
PS1='\[\e[1;36m\]\W\[\e[0m\] $ '
PS0=$'\e]777;hmi;run\a'
PROMPT_COMMAND='__hmi=$?; [[ $PWD == "$HMI_BASE" ]]; printf "\e]777;hmi;idle;%s;%s\a" "$__hmi" "$?"'
bind 'set bell-style none'; bind 'set enable-bracketed-paste off'
alias ls='ls --color=auto' grep='grep --color=auto' ll='ls -la'
syn-coder() { if [[ -n $SYN_CODER_BASE_URL ]]; then command syn-coder "$@"; else echo "$HMI_NO_SYN"; return 1; fi; }
"""


class TerminalError(RuntimeError):
    pass


# ---------------------------------------------------------------- quién escribe comandos

def _file() -> Path:
    return settings.data_dir / "terminal.json"


def who() -> str:
    """El rol mínimo para escribir comandos, o "off": nadie."""
    try:
        v = json.loads(_file().read_text()).get("who")
    except FileNotFoundError:
        return "dev"
    except (OSError, ValueError, AttributeError):
        return "dueno"                            # no se puede leer: lo más cerrado que no deja afuera al Dueño
    return v if v in ("dev", "lider", "dueno", "off") else "dueno"


def free(role: str) -> bool:
    w = who()
    return w != "off" and RANK.get(role, -1) >= RANK[w]


async def set_who(value: str, roles: dict[str, str]) -> None:
    """`roles`: el de cada cuenta. A quien ya no puede se le cierra la que tenga abierta."""
    if value not in ("dev", "lider", "dueno", "off"):
        raise TerminalError(T("opción desconocida"))
    await asyncio.to_thread(_write_private, _file(), {"who": value})
    await recheck(roles)


async def recheck(roles: dict[str, str]) -> None:
    await asyncio.gather(*(s.close() for s in list(sessions.values()) if s.free != free(roles.get(s.user, ""))), return_exceptions=True)


def declared(base: Path, command: str) -> str:
    """El comando, si es uno de los del proyecto. Las opciones que agregue la persona van como datos: no abren otro comando."""
    from . import console
    c = console.config(base) or {}
    join = lambda run: f"{c['build']} && {run}" if c.get("build") else run             # noqa: E731
    if c and command in [join(c["run"]), *(join(x["command"]) for x in c["examples"])]:
        return command
    if c and command.startswith(join(c["run"]) + " "):
        try:
            return join(c["run"]) + " " + shlex.join(shlex.split(command[len(join(c["run"])):]))
        except ValueError:
            raise TerminalError(T("hay una comilla sin cerrar en las opciones")) from None
    raise TerminalError(T("tu cuenta puede ejecutar el programa y sus ejemplos, pero no otros comandos"))


def chat_env(role: str) -> dict:
    """Para escribir `syn-coder` en la terminal: usa el modelo del equipo. Las claves de los servidores, solo para quien los maneja."""
    from . import coders
    from .coders import syndicoder
    if not coders.get("syndicoder").available():
        return {"HMI_NO_SYN": T("{0} no está instalado: actualizá la HMI", "Syndicoder")}
    return syndicoder.for_person(role == "dueno") or {
        "HMI_NO_SYN": T("Syndicoder necesita un modelo en uno de tus servidores, y ahora no hay ninguno que puedas usar desde acá.")}


class Session:
    def __init__(self, slug: str, user: str, free: bool = True, tool: str = ""):
        self.slug, self.user, self.free, self.tool = slug, user, free, tool        # tool: el comando de la herramienta de programar, o vacío
        self.kept = False                         # la persona abrió la terminal, o escribió en ella: no se cierra al salir
        self.closed = False
        self.away = self.moving = False           # no está en la carpeta del proyecto / volviendo a ella
        self.name = f"hmi-term-{sandbox.safe_name(slug)}-{sandbox.safe_name(user)}"[:100] + (f".{tool}" if tool else "")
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
        self.began = self.opened = self.used = time.time()        # used: la última vez que alguien la abrió o escribió
        self.size = (80, 24)
        self.mounts: list[str] = []
        self.task: asyncio.Task | None = None
        self.box: hand.Box | None = None

    @property
    def alive(self) -> bool:
        return not self.closed and (not self.free or bool(self.proc and self.proc.returncode is None))

    @property
    def key(self) -> tuple[str, str, str]:
        return self.slug, self.user, self.tool

    @property
    def worth(self) -> bool:
        """Hay algo para retomar: la herramienta sigue abierta, o la terminal es de la persona."""
        return self.alive and (self.running or (self.kept and self.free and not self.tool))

    def state(self) -> dict:
        return {"type": "term_state", "slug": self.slug, "tool": self.tool, "open": self.alive, "free": self.free, "running": self.running, "code": self.code, "secs": round(self.secs, 1)}

    async def tell(self, msg: dict) -> None:
        for v in list(self.viewers):
            await v.send(msg)                     # si alguien lee lento, el programa espera: no se junta en memoria

    async def start(self, cols: int, rows: int, role: str = "") -> None:
        if not sandbox.enabled():
            raise TerminalError(T("la terminal necesita el entorno aislado, y está apagado"))
        await asyncio.to_thread(sandbox.check)
        self.size = (max(20, min(300, cols)), max(5, min(120, rows)))
        if not self.free:
            return
        await self._launch(["bash", "-c", 'exec 3<<<"$HMI_RC"; exec bash --noprofile --rcfile /dev/fd/3 -i'], {"HMI_RC": RC, **await asyncio.to_thread(chat_env, role), **await asyncio.to_thread(self._opencode, role)}, self.mounts)
        try:
            await asyncio.wait_for(self.ready.wait(), 30)
        except asyncio.TimeoutError:
            await self.close()
            raise TerminalError(T("la terminal no arrancó a tiempo")) from None
        if not self.alive:
            raise TerminalError(T("no pude abrir la terminal: {0}", _plain(self.buffer)[-200:] or "?"))
        log.info("terminal: %s abrió la de %s", self.user, self.slug)

    def _opencode(self, role: str) -> dict:
        """Para escribir `opencode` en la terminal. Si no se puede preparar, la terminal se abre igual."""
        from .coders import opencode
        try:
            self.mounts, env = opencode.for_person(self.user, role == "dueno")
            return env
        except (OSError, ValueError, sandbox.SandboxError):
            log.exception("terminal: sin opencode")
            return {}

    async def _launch(self, cmd: list[str], extra: dict, mounts: list[str] | None = None) -> None:
        base = projects.path_of(self.slug)
        try:
            await asyncio.to_thread(sandbox.provide, self.slug)
        except sandbox.SandboxError as e:                # la terminal sirve igual
            log.warning("terminal: %s sin su base: %s", self.slug, e)
        await asyncio.to_thread(sandbox.kill, self.name)
        safe = [p for p in (base / ".git", base / projects.META) if p.is_dir() and not p.is_symlink()]
        env = {"TERM": "xterm-256color", "COLORTERM": "truecolor", "PYTHONUNBUFFERED": "1", "HMI_BASE": str(base.resolve()), **sandbox.env_file_vars(base, ("DATABASE_URL", "DATABASE_URL_TEST")), **extra}      # lo nuestro manda sobre el .env del proyecto
        mounts = list(mounts or [])
        if self.free:                             # `git commit` funciona: lo guarda la HMI, desde afuera
            self.box = hand.Box(self.slug, self.user, self.name)
            mounts += await asyncio.to_thread(self.box.open)
        args = sandbox.run_args(base, name=self.name, env=env, tty=True, keep=safe, mounts=mounts) + cmd
        self.fd, inner = pty.openpty()
        self.resize(*self.size)
        try:
            self.proc = await asyncio.create_subprocess_exec(*args, stdin=inner, stdout=inner, stderr=inner, start_new_session=True)
        except OSError as e:
            os.close(self.fd)
            self.fd = -1
            raise TerminalError(T("no pude abrir la terminal: {0}", e)) from None
        finally:
            os.close(inner)
        os.set_blocking(self.fd, False)
        self.task = asyncio.create_task(self._pump())
        if self.box:
            self.box.task = asyncio.create_task(self.box.watch())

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
            with contextlib.suppress(OSError):    # lo que ya esté esperando va junto: un cuadro entero, y no en pedazos
                while len(data) < CHUNK and (more := os.read(self.fd, CHUNK - len(data))):
                    data += more
            seen = self.pending + text.decode(data)
            if self.skipping:
                end = next((m for m in MARK.finditer(seen) if m[1] != "run"), None)
                if not end:
                    self.pending = seen[-40:]
                    continue
                self.skipping, seen = False, "\r\n" + seen[end.start():]
            await self._show(seen)
            await asyncio.sleep(max(PAUSE, len(data) / PACE))
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(self.proc.wait(), 10)
        os.close(self.fd)
        self.fd = -1
        if self.box:
            await self.box.close()
        if not self.free:
            self.code, self.secs = self.proc.returncode, time.time() - self.began
            if self.pending:
                await self._out(self.pending)
        self.pending, self.skipping, self.running = "", False, False
        self.ready.set()
        if (self.free or self.closed) and sessions.get(self.key) is self:
            del sessions[self.key]
        await self.tell(self.state())
        if why := disk_guard.stopped.pop(self.name, ""):
            await self.tell({"type": "term_error", "slug": self.slug, "tool": self.tool, "message": f"{why[0].upper()}{why[1:]}."})

    async def _show(self, text: str) -> None:
        # un aviso cortado al medio espera a la próxima lectura
        cut = text.rfind("\x1b")
        self.pending = text[cut:] if cut >= 0 and len(text) - cut < 26 and "\x1b]777;hmi;idle;".startswith(text[cut:][:15]) and "\x07" not in text[cut:] else ""
        if self.pending:
            text = text[:cut]
        at = 0
        for m in MARK.finditer(text):
            await self._out(text[at:m.start()])
            at = m.end()
            if m[1] != "run":
                self.away = m[3] == "1"
            if self.moving:                       # volver a la carpeta no cuenta como ejecutar algo
                continue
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
            await self.tell({"type": "term_out", "slug": self.slug, "tool": self.tool, "data": text})

    async def write(self, data: str) -> None:
        self.used = time.time()
        if not self.free:
            if not self.running:
                return
            data = data.replace("\x1a", "")       # sin un bash detrás, Ctrl+Z lo dejaría congelado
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
            if self.proc and self.proc.returncode is None:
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
        if not self.free:
            command = await asyncio.to_thread(declared, projects.path_of(self.slug), command)
            self.running, self.code, self.began = True, None, time.time()
            await self._out(("\r\n" if self.buffer and not self.buffer.endswith("\n") else "") + f"\x1b[1;36m$\x1b[0m {command}\r\n")
            await self.tell(self.state())
            try:
                await self._launch(["bash", "-c", command], {})
            except BaseException:
                self.running = False
                await self.tell(self.state())
                raise
            return
        if self.away:                             # quedó en otra carpeta: los comandos del proyecto son desde la suya
            self.moving = True
            try:
                await self.write('\x05\x15cd "$HMI_BASE"\r')
                for _ in range(30):
                    await asyncio.sleep(0.1)
                    if not self.away:
                        break
            finally:
                self.moving = False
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
                        self.skipping = self.free
            if not self.free:
                await asyncio.to_thread(sandbox.kill, self.name)
                for _ in range(50):
                    if not self.running:
                        return
                    await asyncio.sleep(0.1)
        finally:
            self.skipping = False

    async def close(self) -> None:
        self.closed = True
        if self.fd < 0:                           # nada andando
            if sessions.get(self.key) is self:
                del sessions[self.key]
            await self.tell(self.state())
            return
        await asyncio.to_thread(sandbox.kill, self.name)
        if self.proc and self.proc.returncode is None:
            with contextlib.suppress(asyncio.TimeoutError, ProcessLookupError):
                self.proc.terminate()
                await asyncio.wait_for(self.proc.wait(), 5)
        if self.task and self.task is not asyncio.current_task():
            await asyncio.wait({self.task}, timeout=5)


sessions: dict[tuple[str, str, str], Session] = {}
_locks: dict[tuple[str, str, str], asyncio.Lock] = {}
_reaper: asyncio.Task | None = None


def _plain(text: str) -> str:
    return re.sub(r"\x1b(\[[0-9;?]*[A-Za-z]|\][^\x07]*\x07)|\r", "", text).strip()


async def open_(client, slug: str, cols: int, rows: int, tool: str = "", keep: bool = False) -> None:
    global _reaper
    key = (slug, client.user, tool)
    async with _locks.setdefault(key, asyncio.Lock()):
        s = sessions.get(key)
        may = free(client.role)
        if s and s.alive and s.free != may:
            await s.close()
        if not s or not s.alive:
            if len(sessions) >= MOST:
                old = min((x for x in sessions.values() if not x.viewers and not x.running), key=lambda x: x.used, default=None)
                if not old:                       # con algo andando no se cierra ninguna sin que la persona lo pida
                    mine = ", ".join(sorted({projects.name_of(x.slug) for x in sessions.values() if x.user == client.user}))
                    raise TerminalError(T("hay demasiadas terminales abiertas: cerrá alguna") + (f" ({mine})" if mine else ""))
                await old.close()
            s = sessions[key] = Session(slug, client.user, may, tool)
            try:
                await s.start(cols, rows, client.role)
            except BaseException:
                sessions.pop(key, None)
                raise
        else:
            s.resize(cols, rows)
        if not _reaper or _reaper.done():
            _reaper = asyncio.create_task(_watch())
        s.used, s.kept = time.time(), s.kept or keep
        s.viewers = {v for v in s.viewers if v is not client}
        await client.send({"type": "term_open", "slug": slug, "tool": tool, "data": s.buffer})
        await client.send(s.state())
        s.viewers.add(client)


def listing(user: str) -> list[dict]:
    """Las que esa persona tiene abiertas y puede retomar."""
    return [{"slug": s.slug, "tool": s.tool, "running": s.running, "at": int(s.opened)} for s in sorted(sessions.values(), key=lambda s: s.opened) if s.user == user and s.worth]


async def tell_list(client) -> None:
    await client.send({"type": "term_list", "items": listing(client.user)})


def leave(client, key: tuple | None = None) -> None:
    for s in sessions.values():
        if (not key or s.key == key) and client in s.viewers:
            s.viewers.discard(client)
            s.used = time.time()


async def leave_screen(client, slug: str, tool: str = "") -> None:
    """Salió de la pantalla: queda abierta si hay algo para retomar; si no, la próxima empieza limpia."""
    key = (slug, client.user, tool)
    leave(client, key)
    async with _locks.setdefault(key, asyncio.Lock()):
        s = sessions.get(key)
        if s and not s.viewers and not s.worth:
            await s.close()
    await tell_list(client)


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
        if now - s.used > KEPT or (not s.viewers and not s.worth and now - s.used > ALONE):
            log.info("terminal: la de %s en %s se cierra sin uso", s.user, s.slug)
            await s.close()


def _chat(line: str) -> str:
    """Si ese renglón abre una herramienta de programar, cuál (su comando)."""
    from . import coders
    first = (line.split() or [""])[0]
    return first if first in {c.command for c in coders.listing() if c.command} else ""


async def _someone_working(client, slug: str, line: str, tool: str = "") -> bool:
    """Un agente está trabajando en el proyecto: no se abre otro programador encima, salvo que la persona insista."""
    from . import worker
    if not (command := _chat(line)):
        return False
    who = await asyncio.to_thread(worker.working_in, projects.path_of(slug))
    if who:
        await client.send({"type": "term_busy", "slug": slug, "tool": tool, "who": who, "command": command})
    return bool(who)


async def handle(client, kind: str, msg: dict) -> None:
    slug, tool = str(msg.get("slug") or "")[:60], ""
    try:
        if kind == "term_list":
            return await tell_list(client)
        if msg.get("tool") and free(client.role):
            tool = _chat(str(msg["tool"])[:40])
        if not projects.exists(slug):
            raise TerminalError(T("ese proyecto no existe"))
        if kind in ("term_open", "term_size"):
            cols, rows = (int(msg[k]) if isinstance(msg.get(k), int) else d for k, d in (("cols", 80), ("rows", 24)))
        if kind == "term_open":
            await open_(client, slug, cols, rows, tool, msg.get("keep") is True)
            return await tell_list(client)
        s = sessions.get((slug, client.user, tool))
        if kind == "term_leave":
            asyncio.create_task(leave_screen(client, slug, tool))
        elif not s or not s.alive:
            await client.send({"type": "term_state", "slug": slug, "tool": tool, "open": False, "running": False, "code": None, "secs": 0})
        elif kind == "term_in":
            data = str(msg.get("data") or "")[:8000]
            s.kept = True
            if data == "\x03" and s.running:
                asyncio.create_task(s.interrupt())
            elif len(data) > 1 and data.endswith("\r") and s.free and not s.running and await _someone_working(client, slug, data, tool):
                pass
            else:
                await s.write(data)
        elif kind == "term_run":
            command = str(msg.get("command") or "")
            if not s.free or msg.get("anyway") is True or not await _someone_working(client, slug, command, tool):
                await s.run(command)
        elif kind == "term_stop":
            await s.interrupt()
        elif kind == "term_size":
            s.resize(cols, rows)
        elif kind == "term_reset":
            await s.close()
            await tell_list(client)
    except (TerminalError, sandbox.SandboxError, projects.ProjectError, OSError) as e:
        await client.send({"type": "term_error", "slug": slug, "tool": tool, "message": str(e)})
