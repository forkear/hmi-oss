"""El modelo de esta misma máquina: cuál le entra a la placa, bajarlo y contar cómo va. Ver deploy/modelo.sh.

    python -m hmi.model_fetch elegir MEMORIA_DE_LA_PLACA RAM     (en MB) deja plan.json y args en la carpeta, o dice por qué no
    python -m hmi.model_fetch bajar                              baja lo del plan, lo comprueba y después vigila que ande

Corre en su propio contenedor, con la carpeta HMI_HOME/modelo y nada más. Una descarga cortada sigue donde quedó: también si se
corta la luz. Cómo va queda en `estado`, que es lo que lee la app (local_model.py).
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

DIR = Path(os.environ.get("HMI_MODELO", "/modelo"))
HEALTH = os.environ.get("HMI_MODELO_SALUD", "http://modelo:8080/health")
CHUNK = 1 << 20
MARGIN = 10_000_000_000          # lo que queda libre en el disco después de bajar

# Qwen4-35B-A3B (Apache 2.0): ve imágenes, usa herramientas y solo una parte chica trabaja en cada palabra, así que anda bien
# aunque no entre entero en la placa. La segunda parte es una tabla que se lee del disco: no ocupa memoria.
REPO = "unsloth/Qwen4-35B-A3B-GGUF"
REV = "e1bd2361e113c6445bcacb4f1f9c8b99e46a2dda"
NAME = "Qwen4-35B-A3B"
_TABLE = (11520258240, "419b93856e79a6f2338160d98d3b6b75042c57786af92c3010405b7b808dc4b4")
EYES = ("mmproj-BF16.gguf", 902822144, "db3ccef727493272bd338ca87a3e186caaf5fe442118de1c561f7e07ac15a70e")
# versión, parte 1, parte 2 (tamaño, sha256)
QUANTS = {
    "UD-IQ2_S": ((14020075616, "b3564a9210e118b22a3062d741ab28a8e1038f6a94ae9b8e0ae3217cb368f8c4"), _TABLE),
    "UD-IQ3_XXS": ((17301864544, "0a55bfdb706aef740d138c4d1c4c0ac19ca4d715eaf5c37523bb0a028edc20e4"), _TABLE),
    "UD-IQ4_XS": ((20516282464, "9ac1d6d207656af457571f7acd06896f0af1a71c40cd14ea1c99d2c1d2bd1832"), _TABLE),
    "UD-Q4_K_XL": ((25096552544, "a890a0e126b81d9718d67d35f848c6e92d63d25e34984d4d2d663cedb40fd9ce"), _TABLE),
    "UD-Q6_K": ((29186981984, "803fa804febe849e9a649f688b158fd1aeaf2a47e4a2a73379987f08e8948745"),
                (21760487616, "537fac733dd303202d4d13e517fd27eb0726b4e6452a45ae6540fa5db067ba0e")),
}
# (GB de placa + RAM que se le puede prestar, versión, contexto por charla, charlas a la vez). 64K es lo mínimo que pide Hermes.
SIZES = [(46, "UD-Q6_K", 131072, 2), (33, "UD-Q4_K_XL", 65536, 2), (25, "UD-IQ4_XS", 65536, 1), (21.5, "UD-IQ3_XXS", 65536, 1),
         (18, "UD-IQ2_S", 65536, 1)]
MIN_GPU = 7.5                    # GB: con menos, la placa casi no ayuda
RAM_KEEP = 9                     # GB que se dejan para el sistema, HMI y las aplicaciones


def choose(gpu_mb: float, ram_mb: float) -> dict | None:
    """Qué versión le entra. Lo que no entra en la placa va a la RAM, dejando lugar para lo demás."""
    gpu, ram = gpu_mb * 1048576 / 1e9, ram_mb * 1048576 / 1e9
    if gpu < MIN_GPU:
        return None
    room = gpu + max(0.0, ram - RAM_KEEP)
    for need, quant, context, sessions in SIZES:
        # las versiones grandes solo si entran en la placa: prestadas de la RAM serían lentas para lo que mejoran
        if (gpu if need > 25 else room) >= need:
            return plan(quant, context, sessions)
    return None


def plan(quant: str, context: int, sessions: int) -> dict:
    base = f"https://huggingface.co/{REPO}/resolve/{REV}/"
    files = [{"name": f"{NAME}-{quant}-0000{i}-of-00002.gguf", "url": f"{base}{quant}/{NAME}-{quant}-0000{i}-of-00002.gguf", "size": size, "sha256": sha}
             for i, (size, sha) in enumerate(QUANTS[quant], 1)]
    files.append({"name": EYES[0], "url": base + EYES[0], "size": EYES[1], "sha256": EYES[2]})
    # sin -ot ni -ngl: apagarían el ajuste automático a la memoria que haya. Con mmap, la tabla se lee sola del disco
    args = ["-m", f"/modelo/{files[0]['name']}", "--mmproj", f"/modelo/{EYES[0]}", "--alias", NAME, "-c", str(context * sessions), "-np", str(sessions),
            "--load-mode", "mmap", "--lazy-mode", "on", "--temp", "1.0", "--top-p", "0.95", "--top-k", "20", "--min-p", "0.01" if "IQ2" in quant else "0.0"]
    return {"model": NAME, "version": quant, "files": files, "args": args}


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
    info = {"modelo": p["model"], "version": p["version"], "total": size}

    def step(checking: bool = False) -> None:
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
        time.sleep(wait)


def stop(info: dict, why: str, detail: str = "") -> int:
    """Algo que no se arregla esperando. Se queda quieto (Docker lo volvería a arrancar enseguida)."""
    note("fallo", f"{why} {detail}", **info)
    while not (DIR / "reintentar").exists():
        time.sleep(5)
    (DIR / "reintentar").unlink(missing_ok=True)
    return 1


def alive() -> bool:
    try:
        with urllib.request.urlopen(HEALTH, timeout=5) as r:
            return r.status == 200
    except OSError:
        return False


def watch(p: dict) -> None:
    info, since, said = {"modelo": p["model"], "version": p["version"], "total": total(p), "hecho": total(p)}, time.time(), ""
    while True:
        up = alive()
        now = "listo" if up else "cargando" if time.time() - since < 1200 else "fallo"
        if up:
            since = time.time()
        if now != said:
            note(now, "arranque" if now == "fallo" else "", **info)
            said = now
        time.sleep(30 if up else 5)


def main(argv: list[str]) -> int:
    if argv[:1] == ["elegir"] and len(argv) == 3:
        other = os.environ.get("HMI_MODELO_PLAN")                # otro modelo, con el mismo formato
        p = json.loads(Path(other).read_text()) if other else choose(float(argv[1]), float(argv[2]))
        if not p:
            return 3
        put("plan.json", json.dumps(p, indent=1))
        put("args", "\n".join([*p["args"], "--host", "0.0.0.0", "--port", "8080"]) + "\n")
        print(p["model"], p["version"], total(p))
        return 0
    if argv == ["bajar"]:
        p = json.loads((DIR / "plan.json").read_text())
        (DIR / "reintentar").unlink(missing_ok=True)
        download(p)
        (DIR / "completo").touch()                              # el servidor de modelos espera a que aparezca
        watch(p)
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
