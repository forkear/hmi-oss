"""Al arrancar, Hermes deja frenadas las charlas que un corte agarró a mitad de una respuesta: no contesta más ahí («unknown_execution»)
hasta que alguien descarte ese mensaje. Esto lo descarta, para que la próxima vez que se le hable conteste. El mensaje perdido no se repite:
queda escrito en la charla. Lo corre deploy/entry.sh al lado de Hermes (el comando solo se conecta desde el mismo contenedor).

`antes`, con Hermes todavía sin arrancar: borra la marca de «esta charla la está usando otro» que dejó el que se cortó. Si no, espera
cinco minutos a uno que ya no existe."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path


def stuck(db: Path) -> list[str]:
    try:
        c = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
        try:
            return [r[0] for r in c.execute("SELECT DISTINCT target_session_id FROM session_admissions WHERE status = 'unknown'")]
        finally:
            c.close()
    except sqlite3.Error:                 # otra versión de Hermes: sin esa tabla no hay nada frenado así
        return []


def drop_leases(db: Path) -> int:
    """Solo las de la API (las charlas de HMI): las pone nada más que este Hermes, y todavía no arrancó."""
    if not db.exists():
        return 0
    try:
        c = sqlite3.connect(db, timeout=5)
        try:
            with c:
                return c.execute("DELETE FROM session_turn_leases WHERE holder LIKE '%:platform=api_server'").rowcount
        finally:
            c.close()
    except sqlite3.Error:
        return 0


def ready(url: str, tries: int = 120) -> bool:
    for _ in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                if r.status == 200:
                    return True
        except OSError:
            pass
        time.sleep(1)
    return False


def main() -> int:
    if sys.argv[1:] == ["antes"]:
        drop_leases(Path(os.environ["HERMES_HOME"]) / "state.db")
        return 0
    if not ready(f"http://127.0.0.1:{os.environ.get('API_SERVER_PORT') or 8642}/health"):
        return 1
    for sid in stuck(Path(os.environ["HERMES_HOME"]) / "state.db"):
        r = subprocess.run(["hermes", "sessions", "discard", sid, "--yes"], capture_output=True, text=True, timeout=90, stdin=subprocess.DEVNULL)
        print(f"HMI: charla {sid} destrabada" if r.returncode == 0 else f"HMI: no pude destrabar {sid}: {(r.stderr or r.stdout).strip()[-200:]}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
