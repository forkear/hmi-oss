"""Servicio del equipo (hmi-equipo.service): atiende `equipo` desde los contenedores de los subagentes.

La terminal de cada subagente corre aislada (sandbox.py): ahí no hay HMI ni tablero. Su `equipo` es un cliente
chico (sandbox/equipo-shim.py) que manda {token, args, cwd} por un socket Unix montado en el contenedor.
Acá se valida y se corre el `scripts/equipo` real:

  - El token dice QUIÉN pide (uno por subagente, en data/equipo-tokens.json; va en el docker_env de su perfil).
  - Solo comandos de consulta, `programar`, `revisar`, `captura` y `base-de-datos` (nada de altas, bajas, rumbo, detener, flujo, tareas).
  - La carpeta tiene que estar dentro de ~/equipo; la tarea es la que ese agente tiene corriendo en el tablero.

Es un servicio aparte de la HMI para que reiniciar la HMI no corte un `equipo programar` de 20 minutos.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import secrets
import sqlite3
import sys
from pathlib import Path

from . import sandbox
from .config import ROOT, settings

log = logging.getLogger("hmi.equipo_gateway")

ALLOWED = {"lista", "parte", "roles", "tarea-ver", "proyectos", "proyecto", "rumbo", "programar", "revisar", "base-de-datos",
           "captura", "-h", "--help"}
TIMEOUT = 50 * 60
MAX_REQ = 256 * 1024
MAX_OUT = 200_000


# ---------------------------------------------------------------- tokens

def tokens_path() -> Path:
    return settings.data_dir / "equipo-tokens.json"


def _load_tokens() -> dict:
    try:
        return json.loads(tokens_path().read_text())
    except (OSError, ValueError):
        return {}


def token_for(profile: str) -> str:
    """El token del subagente (lo crea si no tiene). Va en el docker_env de su perfil de Hermes."""
    toks = _load_tokens()
    for tok, prof in toks.items():
        if prof == profile:
            return tok
    tok = secrets.token_urlsafe(32)
    toks[tok] = profile
    p = tokens_path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(toks))
    os.chmod(tmp, 0o600)
    tmp.replace(p)
    return tok


def forget_token(profile: str) -> None:
    toks = {t: p for t, p in _load_tokens().items() if p != profile}
    p = tokens_path()
    if p.exists():
        p.write_text(json.dumps(toks))


def who(token: str) -> str | None:
    for tok, prof in _load_tokens().items():
        if hmac.compare_digest(tok, token or ""):
            return prof
    return None


# ---------------------------------------------------------------- un pedido

def running_task(profile: str) -> str:
    """La tarea que ese agente tiene corriendo (el tablero corre una por agente)."""
    try:
        con = sqlite3.connect(f"file:{settings.hermes_home / 'kanban.db'}?mode=ro", uri=True, timeout=5)
        try:
            row = con.execute("SELECT id FROM tasks WHERE assignee = ? AND status IN ('running', 'claimed') "
                              "ORDER BY started_at DESC LIMIT 1", (profile,)).fetchone()
        finally:
            con.close()
    except sqlite3.Error:
        return ""
    return row[0] if row else ""


def check_request(req: dict) -> tuple[str, list[str], str]:
    """(perfil, args, carpeta) o ValueError con el motivo (lo lee el agente)."""
    prof = who(str(req.get("token") or ""))
    if not prof:
        raise ValueError("token inválido: este contenedor no es de un agente del equipo")
    args = req.get("args") or []
    if not isinstance(args, list) or not all(isinstance(a, str) for a in args) or len(args) > 40:
        raise ValueError("argumentos inválidos")
    if not args:
        args = ["lista"]
    if args[0] not in ALLOWED:
        raise ValueError(f"«equipo {args[0]}» no está disponible para los subagentes (lo usa el agente principal). "
                         f"Podés usar: {', '.join(sorted(a for a in ALLOWED if not a.startswith('-')))}")
    cwd = Path(str(req.get("cwd") or "")).resolve() if req.get("cwd") else None
    roots = sandbox.allowed_roots()
    if cwd is None or not any(cwd == r or r in cwd.parents for r in roots) or not cwd.is_dir():
        cwd = Path.home() / "equipo" / prof
    return prof, args, str(cwd)


async def run_request(req: dict) -> dict:
    try:
        prof, args, cwd = check_request(req)
    except ValueError as e:
        return {"code": 2, "out": "", "err": f"equipo: {e}\n"}
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "LANG", "LC_ALL", "HOME", "USER", "XDG_RUNTIME_DIR",
                                                          "DOCKER_HOST") or k.startswith("HMI_")}
    env["HMI_HERMES_HOME"] = str(settings.hermes_home)      # el comando `equipo` usa el mismo Hermes que la HMI
    env.update(EQUIPO_CWD=cwd, EQUIPO_CALLER=prof, HMI_EQUIPO_GATEWAY="1")
    task = running_task(prof)
    if task:
        env["HERMES_KANBAN_TASK"] = task
    elif args[0] in ("programar", "revisar", "base-de-datos"):
        return {"code": 2, "out": "", "err": "equipo: no tenés ninguna tarea corriendo en el tablero; "
                                              "esto solo se usa dentro de una tarea\n"}
    log.info("%s: equipo %s (tarea %s, %s)", prof, args[0], task or "-", cwd)
    proc = await asyncio.create_subprocess_exec(str(ROOT / "scripts" / "equipo"), *args, cwd=cwd, env=env,
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                                                stdin=asyncio.subprocess.DEVNULL, start_new_session=True)
    try:
        out, err = await asyncio.wait_for(proc.communicate(), TIMEOUT)
    except asyncio.TimeoutError:
        proc.kill()
        out, err = await proc.communicate()
        return {"code": 124, "out": out.decode(errors="replace")[-MAX_OUT:],
                "err": f"equipo: tardó más de {TIMEOUT // 60} min y se cortó\n"}
    return {"code": proc.returncode, "out": out.decode(errors="replace")[-MAX_OUT:],
            "err": err.decode(errors="replace")[-20_000:]}


async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        raw = await asyncio.wait_for(reader.read(MAX_REQ), 30)
        try:
            req = json.loads(raw.decode() or "{}")
        except ValueError:
            req = None
        res = await run_request(req) if isinstance(req, dict) else {"code": 2, "out": "", "err": "pedido inválido\n"}
        writer.write(json.dumps(res).encode())
        await writer.drain()
    except (OSError, asyncio.TimeoutError) as e:
        log.info("conexión cortada: %s", e)
    finally:
        writer.close()


def socket_path() -> Path:
    if settings.stack:
        return Path("/run/hmi/equipo.sock")             # el volumen hmi-run, montado igual en los talleres
    return settings.sandbox_state / "run" / "equipo.sock"


async def serve() -> None:
    path = socket_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    server = await asyncio.start_unix_server(handle, path=str(path))
    os.chmod(path, 0o660)
    log.info("escuchando en %s", path)
    async with server:
        await server.serve_forever()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s", stream=sys.stderr)
    asyncio.run(serve())
    return 0


if __name__ == "__main__":
    sys.exit(main())
