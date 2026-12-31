"""El modelo de esta misma máquina: cuál le entra a la placa, bajarlo y contar cómo va. Ver deploy/modelo.sh.

    python -m hmi.model_fetch elegir MEMORIA_DE_LA_PLACA RAM     (en MB) deja plan.json y args en la carpeta, o dice por qué no
    python -m hmi.model_fetch bajar                              baja lo del plan, lo comprueba y después vigila que ande

En la carpeta: `pedido.json` (el modelo que se eligió en la app, local_model.py), `plan.json` (el que se está poniendo), `activo.json` (el último que
anduvo) y `args` + `vuelta`, que mira el servidor (deploy/modelo.sh): al cambiar la vuelta, arranca con los parámetros nuevos. Mientras se baja uno
nuevo, el anterior sigue contestando; y si el nuevo no arranca, vuelve el anterior.

Corre en su propio contenedor, con la carpeta HMI_HOME/modelo y nada más. Una descarga cortada sigue donde quedó: también si se
corta la luz. Cómo va queda en `estado`, que es lo que lee la app (local_model.py).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import model_shop as shop

DIR = Path(os.environ.get("HMI_MODELO", "/modelo"))
HEALTH = os.environ.get("HMI_MODELO_SALUD", "http://modelo:8080/health")
CHUNK = 1 << 20
MARGIN = 10_000_000_000          # lo que queda libre en el disco después de bajar



class NewOrder(Exception):
    """Mientras bajaba uno, se pidió otro."""


def choose(gpu_mb: float, ram_mb: float) -> dict | None:
    """El recomendado para esta placa (model_shop.py). Lo que no entra en ella va a la memoria de la computadora, dejando lugar para lo demás."""
    gpu, ram = gpu_mb * 1048576, ram_mb * 1048576
    pick = shop.recommend(gpu, ram)
    if not pick:
        return None
    info, version = pick
    return shop.plan(info, version, shop.suggest(info, next(v for v in info["variants"] if v["version"] == version), gpu, ram))


def total(p: dict) -> int:
    return sum(f["size"] for f in p["files"])


def put(name: str, text: str) -> None:
    tmp = DIR / f".{name}.{os.getpid()}"
    tmp.write_text(text)
    tmp.chmod(0o644)
    tmp.replace(DIR / name)


def note(situation: str, message: str = "", **more) -> None:
    data = {"situacion": situation, "cuando": int(time.time()), "mensaje": " ".join(message.split())[:300], **more}
    put("estado", "".join(f"{k}={v}\n" for k, v in data.items()))


def _have(p: dict) -> int:
    n = 0
    for f in p["files"]:
        for path in (DIR / f["name"], DIR / f"{f['name']}.parcial"):
            if path.exists():
                n += path.stat().st_size
                break
    return n


def fetch(f: dict, step) -> None:
    """Un archivo, siguiendo donde había quedado. `step()` se llama a cada rato."""
    path, part = DIR / f["name"], DIR / f"{f['name']}.parcial"
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.stat().st_size == f["size"]:
        return
    have = part.stat().st_size if part.exists() else 0
    if have > f["size"]:
        part.unlink()
        have = 0
    if have < f["size"]:
        req = urllib.request.Request(f["url"], headers={"User-Agent": "hmi", **({"Range": f"bytes={have}-"} if have else {})})
        with urllib.request.urlopen(req, timeout=60) as r:
            with open(part, "ab" if have and r.status == 206 else "wb") as out:
                while block := r.read(CHUNK):
                    out.write(block)
                    step()
        if part.stat().st_size != f["size"]:
            raise OSError("cut")
    step(True)
    digest = hashlib.sha256()
    with open(part, "rb") as src:
        while block := src.read(CHUNK * 4):
            digest.update(block)
    if digest.hexdigest() != f["sha256"]:
        part.unlink()
        raise OSError("sha256")                                # llegó dañado: se baja de nuevo
    part.replace(path)


def download(p: dict) -> None:
    size, last = total(p), [0.0]
    info = {"modelo": p["model"], "version": p["version"], "total": size, "activo": _name(_plan("activo.json"))}

    def step(checking: bool = False) -> None:
        if ordered():
            raise NewOrder
        if checking or time.time() - last[0] > 2:
            last[0] = time.time()
            note("comprobando" if checking else "bajando", hecho=_have(p), **info)
    wait = 5
    while True:
        before = _have(p)
        try:
            step()
            st = os.statvfs(DIR)
            if size - before + MARGIN > st.f_bavail * st.f_frsize:
                raise SystemExit(stop(info, "disco", f"{(size - before + MARGIN) // 10**9 + 1} {st.f_bavail * st.f_frsize // 10**9}"))
            for f in p["files"]:
                fetch(f, step)
            return
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 404, 410):
                raise SystemExit(stop(info, "origen", str(e.code))) from None
        except OSError:                                         # se cortó internet: sigue solo
            pass
        note("esperando", "internet", hecho=_have(p), **info)
        wait = 5 if _have(p) > before else min(300, wait * 2)
        end = time.time() + wait
        while time.time() < end and not ordered():
            time.sleep(min(5, wait))


def stop(info: dict, why: str, detail: str = "") -> int:
    """Algo que no se arregla esperando. Se queda quieto (Docker lo volvería a arrancar enseguida)."""
    note("fallo", f"{why} {detail}", **info)
    while not (DIR / "reintentar").exists():
        if ordered():
            raise NewOrder
        time.sleep(5)
    (DIR / "reintentar").unlink(missing_ok=True)
    return 1


def alive() -> bool:
    try:
        with urllib.request.urlopen(HEALTH, timeout=5) as r:
            return r.status == 200
    except OSError:
        return False


def ordered() -> bool:
    return (DIR / "pedido.json").exists()


def _plan(name: str) -> dict | None:
    try:
        p = json.loads((DIR / name).read_text())
        return p if isinstance(p, dict) and p.get("files") and p.get("args") else None
    except (OSError, ValueError):
        return None


def _name(p: dict | None) -> str:
    return p["model"] if p else ""


def take() -> dict | None:
    """El pedido de la app pasa a ser el plan."""
    p = _plan("pedido.json")
    if p:
        put("plan.json", json.dumps(p, indent=1))
    (DIR / "pedido.json").unlink(missing_ok=True)
    return p


def start(p: dict) -> str:
    """Le deja al servidor los parámetros nuevos. Devuelve la vuelta, para saber de cuál son los avisos."""
    turn = str(time.time_ns())
    put("args", "\n".join([*p["args"], "--host", "0.0.0.0", "--port", "8080"]) + "\n")
    put("vuelta", turn + "\n")
    (DIR / "completo").touch()
    return turn


def why(turn: str) -> str | None:
    """Si el servidor se cayó en esta vuelta, por qué, en una palabra (y el dato)."""
    try:
        if (DIR / "registro" / "salio").read_text().strip() != turn:
            return None
        text = (DIR / "registro" / "arranque").read_text(errors="replace")[-200_000:]
    except OSError:
        return None
    for pattern, code in ((r"unknown model architecture: '([^']{1,60})'", "familia"), (r"error: invalid argument: (\S{1,60})", "parametro"),
                          (r"error while handling argument \"([^\"]{1,60})\"", "parametro")):
        if m := re.search(pattern, text):
            return f"{code} {m[1]}"
    if re.search(r"(?i)out of memory|failed to allocate|unable to allocate|cannot allocate|insufficient memory|ErrorOutOfDeviceMemory", text):
        return "memoria"
    return "arranque"


def watch(p: dict, turn: str, notice: str = "") -> str:
    """Cuenta cómo va hasta que haya un pedido nuevo ("pedido") o se sepa que no arranca (el motivo)."""
    info = {"modelo": p["model"], "version": p["version"], "total": total(p), "hecho": total(p), "aviso": notice}
    since, said, good = time.time(), "", False
    while True:
        if ordered():
            return "pedido"
        up = alive()
        if up and not good:
            good = True
            put("activo.json", json.dumps(p, indent=1))
        bad = None if up or good else why(turn) or ("arranque" if time.time() - since > 1200 else None)
        if bad:
            return bad
        now = "listo" if up else "cargando" if time.time() - since < 1200 else "fallo"
        if up:
            since = time.time()
        if now != said:
            note(now, "arranque" if now == "fallo" else "", activo=p["model"] if good else "", **info)
            said = now
        for _ in range(15 if up else 1):
            if ordered():
                break
            time.sleep(2)


def tidy(keep: list[dict | None]) -> None:
    """Las descargas a medias de un modelo que ya no se va a poner."""
    mine = {f["name"] for p in keep if p for f in p["files"]}
    for part in DIR.glob("**/*.parcial"):
        if str(part.relative_to(DIR))[:-8] not in mine:
            part.unlink(missing_ok=True)


def serve() -> None:
    p, notice, failed = take() or _plan("plan.json"), "", ""
    while p:
        tidy([p, _plan("activo.json")])
        try:
            download(p)
        except NewOrder:
            p, notice = take() or p, ""
            continue
        turn = start(p)
        time.sleep(3)                                            # que el de antes suelte el lugar: si no, contesta él
        end = watch(p, turn, notice)
        if end == "pedido":
            p, notice = take() or p, ""
            continue
        old = _plan("activo.json")
        if old and old["args"] != p["args"]:                    # vuelve el que andaba
            notice, p = f"{end}|{p['model']}", old
            put("plan.json", json.dumps(p, indent=1))
            continue
        failed = end.split()
        try:
            stop({"modelo": p["model"], "version": p["version"], "total": total(p), "hecho": total(p)}, failed[0], " ".join(failed[1:]))
        except NewOrder:
            p, notice = take() or p, ""


def main(argv: list[str]) -> int:
    if argv[:1] == ["elegir"] and len(argv) == 3:
        other = os.environ.get("HMI_MODELO_PLAN")                # otro modelo, con el mismo formato
        p = json.loads(Path(other).read_text()) if other else choose(float(argv[1]), float(argv[2]))
        if not p:
            return 3
        put("plan.json", json.dumps(p, indent=1))
        print(p["model"], p["version"], total(p))
        return 0
    if argv == ["bajar"]:
        (DIR / "reintentar").unlink(missing_ok=True)
        serve()
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
