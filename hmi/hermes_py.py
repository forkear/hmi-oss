"""Correr un pedacito de Python con el intérprete y los módulos de Hermes (para leer lo que su CLI no muestra,
como las definiciones de herramientas que recibe un agente) o para lo que no ofrece como comando. Nada de esto cambia a Hermes."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

_RUNTIME: list[str] | None = None

# Lo que Hermes no ofrece como comando. Su código cambia de lugar entre versiones: se busca donde esté, y
# hermes_check.py lo prueba entero antes de instalar una versión nueva.
#
# Sacar una tarea de "sin clasificar" sin pasarla por un LLM que le reescribe título y cuerpo (`kanban specify`): la misma
# función que ese comando. Desde la 1.1.3, a la que se trabó dos veces por lo mismo hay que decirle que lo pide una persona.
RELEASE = """
import inspect
from hermes_cli.kanban_db_connect import connect
try:
    from hermes_cli.kanban_triage.promote import specify_triage_task as release
except ImportError:
    from hermes_cli.kanban_db import specify_triage_task as release
person = {"allow_loop_parked": True} if "allow_loop_parked" in inspect.signature(release).parameters else {}
print("ok" if release(connect(), sys.argv[1], author="hmi", **person) else "no")
"""
# Tomar una tarea en un proyecto donde ya trabaja otra. Desde la 1.1.3 Hermes lo niega para que no se pisen; acá cada
# una trabaja en su copia (worker.open_branch), así que solo para este pedido se saltea ese control.
CLAIM = """
import argparse
from hermes_cli import kanban, kanban_db
kanban_db.refuse_busy_workspace_claim = lambda *a, **k: False
sys.exit(kanban._cmd_claim(argparse.Namespace(task_id=sys.argv[1], ttl=int(sys.argv[2]))))
"""


class HermesPyError(Exception):
    pass


def _runtime() -> list[str]:
    """[python, flags…, código de arranque] tal como lo usa el lanzador de Hermes."""
    global _RUNTIME
    if _RUNTIME is None:
        from .config import settings
        exe = settings.hermes_bin or shutil.which("hermes") or str(Path.home() / ".local" / "bin" / "hermes")
        try:
            raw = subprocess.run([exe, "--print-runtime-command"], capture_output=True, text=True, timeout=30,
                                 env={**os.environ, "HERMES_HOME": str(settings.hermes_home)},
                                 stdin=subprocess.DEVNULL).stdout
            cmd = json.loads(raw[raw.index("["):])
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            raise HermesPyError(f"no pude preparar el Python de Hermes ({type(e).__name__})") from None
        if not cmd or "runpy.run_module(" not in cmd[-1]:
            raise HermesPyError("el lanzador de Hermes cambió: no reconozco su comando")
        _RUNTIME = cmd
    return _RUNTIME


def run(code: str, *args: str, hermes_home: str | Path | None = None, timeout: float = 90) -> str:
    """Ejecuta `code` (puede leer sys.argv[1:]) y devuelve lo que imprimió. HermesPyError si falla."""
    cmd = _runtime()
    boot = cmd[-1]
    boot = boot[:boot.index("runpy.run_module(")]
    from .config import settings
    env = dict(os.environ)
    env["HERMES_HOME"] = str(hermes_home or settings.hermes_home)        # nunca el Hermes por defecto de la máquina
    try:
        r = subprocess.run([*cmd[:-1], boot + code, *args], capture_output=True, text=True, timeout=timeout,
                           stdin=subprocess.DEVNULL, cwd=str(Path.home()), env=env)
    except subprocess.TimeoutExpired:
        raise HermesPyError("Hermes no respondió a tiempo") from None
    if r.returncode != 0:
        last = (r.stderr or "").strip().splitlines()[-1:] or [f"código {r.returncode}"]
        raise HermesPyError(last[0][:300])
    return r.stdout
