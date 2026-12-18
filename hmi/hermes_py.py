"""Correr un pedacito de Python con el intérprete y los módulos de Hermes (para leer lo que su CLI no muestra,
como las definiciones de herramientas que recibe un agente). Solo lectura: nada de esto cambia a Hermes."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

_RUNTIME: list[str] | None = None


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
