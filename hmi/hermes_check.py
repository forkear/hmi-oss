"""Prueba de una versión nueva de Hermes ANTES de usarla (`./hmictl actualizar hermes`).

    python -m hmi.hermes_check copiar DESTINO     copia los datos de Hermes (corre en la app, con todo andando)
    python -m hmi.hermes_check probar             prueba la versión de esta imagen con esa copia (sin red ni Docker)

La HMI no solo habla con Hermes por su API: también lee su tablero y sus charlas de la base de datos, y usa algunas
funciones internas. Una versión nueva puede andar bien sola y romper eso, así que se prueba todo con datos de verdad.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

from .i18n import T
from .config import settings

# lo que la HMI lee de las bases de Hermes (usage.py, live.py, team.py, worker.py, pulse.py)
READS = {
    "kanban.db": {
        "tasks": "id, title, body, assignee, status, priority, created_at, started_at, claim_lock, workspace_kind, workspace_path",
        "task_runs": "id, task_id, profile, status, outcome, started_at, ended_at, summary, error, metadata"},
    "state.db": {"messages": "id, session_id, role, content, tool_calls, tool_name, timestamp",
                 "sessions": "id, source, model, title, started_at, ended_at, message_count, input_tokens, output_tokens, cache_read_tokens"},
}
SKIP = {"installs", "logs", "cache", "audio_cache", "image_cache", "sandboxes"}


def copy(src: Path, dst: Path) -> None:
    """Copia coherente con Hermes andando: las bases, con la copia en línea de SQLite; el resto, archivo por archivo."""
    shutil.rmtree(dst, ignore_errors=True)
    dst.mkdir(parents=True)
    dst.chmod(0o700)
    for root, dirs, files in os.walk(src):
        rel = Path(root).relative_to(src)
        dirs[:] = [d for d in dirs if d not in SKIP and not (Path(root) / d).is_symlink()]
        (dst / rel).mkdir(exist_ok=True)
        for f in files:
            p = Path(root) / f
            if p.is_symlink() or not p.is_file() or f.endswith(("-wal", "-shm", ".lock", ".pid", ".sock")):
                continue
            if f.endswith(".db"):
                a, b = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=20), sqlite3.connect(dst / rel / f)
                try:
                    a.backup(b)
                finally:
                    a.close()
                    b.close()
                continue
            try:
                shutil.copy2(p, dst / rel / f)
            except FileNotFoundError:            # temporales que se fueron mientras se copiaba
                continue


def missing_columns(home: Path) -> list[str]:
    """Qué dejó de poder leer la HMI."""
    out = []
    for db, tables in READS.items():
        path = home / db
        if not path.exists():
            continue
        con = sqlite3.connect(path, timeout=20)
        try:
            for table, cols in tables.items():
                have = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
                out += [f"{db}: {table}.{c}" for c in cols.split(", ") if c not in have]
        finally:
            con.close()
    return out


def counts(home: Path) -> dict:
    out = {}
    for db, table in (("kanban.db", "tasks"), ("state.db", "messages")):
        if (home / db).exists():
            con = sqlite3.connect(home / db, timeout=20)
            try:
                out[table] = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            finally:
                con.close()
    return out


async def tour(home: Path) -> None:
    from . import worker
    from .team_actions import release_triage, run_hermes, task_status
    place = home / "proyecto-de-prueba"
    place.mkdir(exist_ok=True)

    async def new() -> str:
        out = await run_hermes("kanban", "create", "prueba", "--assignee", "prueba", "--workspace", f"dir:{place}", "--body", "prueba", "--json")
        return json.loads(out[out.index("{"):])["id"]

    def be(task: str, *states: str) -> None:
        if (now := task_status(task)) not in states:
            raise RuntimeError(T("una tarea quedó en «{0}» y tenía que quedar en «{1}»", now, states[0]))
    a, b = await new(), await new()
    for t in (a, b):
        await worker._claim(t)
        be(t, "running")
    for _ in range(6):                              # trabada por lo mismo hasta que Hermes la aparta
        await run_hermes("kanban", "block", b, "prueba", "--kind", "needs_input")
        if task_status(b) == "triage":
            break
        await run_hermes("kanban", "unblock", b)
        await worker._claim(b)
    be(b, "triage")
    await release_triage(b)
    be(b, "ready")
    await worker._claim(b)
    for t in (a, b):
        await run_hermes("kanban", "comment", t, "prueba", "--author", "prueba")
        await run_hermes("kanban", "complete", t, "--summary", "prueba", "--result", "prueba", "--force")
        be(t, "done")
    await run_hermes("kanban", "archive", a, b)


def check(home: Path) -> list[tuple[str, bool, str]]:
    import httpx

    from .config import _hermes_env
    out = []
    before = counts(home)

    def step(name: str, fn) -> bool:
        try:
            detail = fn()
            out.append((name, True, str(detail or "")))
        except Exception as e:          # cualquier falla es un "no sirve", con su motivo
            out.append((name, False, f"{type(e).__name__}: {e}"[:300]))
        return out[-1][1]

    def cli():
        for args in (["--version"], ["kanban", "list"]):
            r = subprocess.run(["hermes", *args], capture_output=True, text=True, timeout=180, stdin=subprocess.DEVNULL)
            if r.returncode:
                raise RuntimeError((r.stderr or r.stdout).strip()[-250:])
        return subprocess.run(["hermes", "--version"], capture_output=True, text=True, timeout=60).stdout.splitlines()[0]

    def internals():
        """Una vuelta de verdad por el tablero (es una copia), con lo mismo que usa la HMI: dos tareas a la vez en un
        proyecto, una que se traba hasta quedar apartada y vuelve a la cola, y terminarlas."""
        asyncio.run(tour(home))

    def gateway():
        key = _hermes_env().get("API_SERVER_KEY", "")
        with open(home / "prueba-gateway.log", "w") as logf:
            p = subprocess.Popen(["hermes", "gateway", "run"], stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
            try:
                for _ in range(90):
                    if p.poll() is not None:
                        raise RuntimeError(T("se cerró al arrancar: ") + (home / "prueba-gateway.log").read_text()[-250:].strip())
                    try:
                        r = httpx.get("http://127.0.0.1:8642/health/detailed", headers={"Authorization": f"Bearer {key}"}, timeout=5)
                        if r.status_code == 200 and r.json().get("version"):
                            if httpx.get("http://127.0.0.1:8642/api/jobs", headers={"Authorization": f"Bearer {key}"},
                                         timeout=10).status_code != 200:
                                raise RuntimeError(T("no responde las tareas programadas"))
                            return r.json()["version"]
                    except (httpx.HTTPError, ValueError):
                        pass
                    time.sleep(1)
                raise RuntimeError(T("no respondió en 90 segundos"))
            finally:
                p.terminate()
                try:
                    p.wait(20)
                except subprocess.TimeoutExpired:
                    p.kill()

    def data():
        if gone := missing_columns(home):
            raise RuntimeError(T("la HMI ya no podría leer ") + ", ".join(gone[:6]))
        after = counts(home)
        if any(after.get(k, 0) < n for k, n in before.items()):
            raise RuntimeError(T("se perdieron datos: {0} → {1}", before, after))
        return T("{0} tareas y {1} mensajes", after.get("tasks", 0), after.get("messages", 0))

    if step(T("Arranca y lee el tablero"), cli):
        step(T("Funciones internas que usa la HMI"), internals)
        step(T("Responde la API"), gateway)
        step(T("Conserva los datos"), data)
    return out


def main() -> int:
    if sys.argv[1:2] == ["copiar"] and len(sys.argv) == 3:
        copy(settings.hermes_home, Path(sys.argv[2]))
        return 0
    if sys.argv[1:] == ["probar"]:
        res = check(settings.hermes_home)
        for name, ok, detail in res:
            print(f"  {'✓' if ok else '✗'} {name}{f': {detail}' if detail else ''}")
        return 0 if all(ok for _, ok, _ in res) else 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
