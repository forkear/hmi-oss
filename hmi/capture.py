"""`equipo captura`: capturas de la app de un proyecto, para que el revisor visual las mire.

Todo pasa en un contenedor de trabajo (sandbox.py), como la vista previa: se prepara el entorno si hace falta,
se arranca la app (o un servidor de archivos si es estática) y un navegador sin ventana (Chromium) saca una
captura en tamaño teléfono y otra en escritorio. Quedan en <proyecto>/.capturas/ (fuera de git) y el agente las
mira con `vision_analyze`, la herramienta de visión de Hermes.
"""

from __future__ import annotations

import re
import shlex
import time
from pathlib import Path

from . import preview, projects, sandbox

PORT = 8999
SIZES = {"telefono": (390, 844), "escritorio": (1366, 900)}
TALL = 2400                    # --completa: la página larga, no solo lo que entra en la pantalla
OUT = ".capturas"


class CaptureError(Exception):
    pass


def _script(base: Path, cfg: dict, route: str, shots: list[tuple[str, int, int, Path]]) -> str:
    q = shlex.quote
    lines = ["set -e", f"cd {q(str(base))}"]
    if cfg.get("command"):
        if cfg.get("setup"):
            lines.append(f"( {cfg['setup']} ) > {OUT}/preparacion.log 2>&1 || {{ echo 'falló la preparación:'; "
                         f"tail -20 {OUT}/preparacion.log; exit 3; }}")
        cmd = cfg["command"] if isinstance(cfg["command"], str) else " ".join(q(str(x)) for x in cfg["command"])
        cmd = cmd.replace("${PORT}", str(PORT)).replace("$PORT", str(PORT)).replace("{port}", str(PORT))
        lines.append(f"( {cmd} ) > {OUT}/app.log 2>&1 &")
    else:
        root = preview.static_root(base, cfg)
        lines.append(f"python3 -m http.server {PORT} --bind 127.0.0.1 --directory {q(str(root))} > {OUT}/app.log 2>&1 &")
    wait = int(cfg.get("ready_timeout") or 60)
    lines.append(f"for i in $(seq 1 {wait}); do curl -s -o /dev/null http://127.0.0.1:{PORT}/ && break; sleep 1; done")
    lines.append(f"curl -s -o /dev/null http://127.0.0.1:{PORT}/ || {{ echo 'la app no arrancó:'; tail -20 {OUT}/app.log; exit 4; }}")
    url = f"http://127.0.0.1:{PORT}{route}"
    for _, w, h, path in shots:
        lines.append("chromium --headless=new --no-sandbox --disable-gpu --disable-dev-shm-usage --hide-scrollbars "
                     f"--no-first-run --force-device-scale-factor=1 --window-size={w},{h} --virtual-time-budget=5000 "
                     f"--screenshot={q(str(path))} {q(url)} > /dev/null 2>&1 || true")
    return "\n".join(lines)


def capture(base: Path, route: str = "/", full: bool = False) -> list[Path]:
    """Saca las capturas y devuelve sus rutas."""
    base = base.resolve()
    if base.parent != projects.root().resolve():
        raise CaptureError("las capturas son de la app de un proyecto: esta tarea no trabaja en la carpeta de un proyecto")
    if not sandbox.enabled():
        raise CaptureError("las capturas necesitan el entorno aislado (contenedores), y está apagado")
    route = "/" + (route or "/").lstrip("/")
    if not re.fullmatch(r"/[\w\-./?=&%#~+]*", route) or len(route) > 300:
        raise CaptureError("ruta inválida (ej. /, /login, /productos?id=3)")
    cfg = preview.config(base.name)
    if not cfg.get("command") and not preview.static_root(base, cfg):
        raise CaptureError("este proyecto no tiene nada para mostrar todavía (ni index.html ni una app Flask/Django/FastAPI)")
    out = base / OUT
    out.mkdir(exist_ok=True)
    (out / ".gitignore").write_text("*\n")             # nunca van a git
    stamp = time.strftime("%Y%m%d-%H%M%S")
    shots = [(label, w, TALL if (full and label == "telefono") else h, out / f"{stamp}-{label}.png")
             for label, (w, h) in SIZES.items()]
    env = {"PORT": str(PORT), "HOST": "127.0.0.1", "FLASK_RUN_PORT": str(PORT), "FLASK_RUN_HOST": "127.0.0.1",
           "PYTHONUNBUFFERED": "1", **sandbox.env_file_vars(base)}
    timeout = float(cfg.get("setup_timeout") or 900) + 180
    r = sandbox.run(["sh", "-c", _script(base, cfg, route, shots)], base, timeout=timeout, env=env)
    if r.timed_out:
        raise CaptureError(f"tardó más de {int(timeout)} s")
    if r.returncode != 0:
        raise CaptureError((r.stdout + r.stderr).strip()[-1500:] or f"falló (código {r.returncode})")
    done = [p for *_, p in shots if p.is_file() and p.stat().st_size > 0]
    if not done:
        raise CaptureError("el navegador no pudo sacar las capturas (¿la imagen de trabajo tiene Chromium? "
                           "Reconstruila con ./instalar)")
    for old in sorted(out.glob("*.png"))[:-24]:      # se guardan las últimas 24
        old.unlink(missing_ok=True)
    return done


def report(paths: list[Path], route: str) -> str:
    sizes = {"telefono": "teléfono (390 px de ancho)", "escritorio": "escritorio (1366 px)"}
    lines = [f"Capturas de {route}:"]
    for p in paths:
        label = p.stem.rsplit("-", 1)[-1]
        lines.append(f"- {sizes.get(label, label)}: {p}")
    lines.append("SIGUIENTE PASO: mirá cada captura con vision_analyze (ruta de arriba + una pregunta concreta) y "
                 "anotá lo que veas. Para mostrarle una al usuario: una línea MEDIA:<ruta>.")
    return "\n".join(lines)
