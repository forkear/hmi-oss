"""La copia de seguridad en otro disco: elegirlo, guardar cifrado, comprobar y volver a sacar.

Lo corre deploy/copias.sh en un contenedor sin red que solo ve ese disco y lo que hay que guardar. La app usa de acá lo
que no toca nada: qué discos sirven (`places`) y cómo es una clave (`new_key`, `clean_key`).

En el disco queda:
  HMI-copias/LEEME.txt
  HMI-copias/<máquina>/<fecha>/copia.gpg.000, .001…    un tar cifrado (AES-256), en partes de 1 GB: FAT32 no acepta más de 4
  HMI-copias/<máquina>/<fecha>/copia.json              cuándo, cuánto ocupa y la suma de cada parte
Sin HMI también se abre:  cat copia.gpg.* | gpg -d | tar -x
Nunca se formatea ni se borra algo que no sea una copia de esta máquina.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = "HMI-copias"
PART, CHUNK = 1024**3, 1 << 20
LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"                    # sin las que se confunden al leerlas en un papel
KEY = re.compile(rf"[{LETTERS}]{{4}}(-[{LETTERS}]{{4}}){{5}}")
MACHINE, COPY = re.compile(r"[a-z0-9][a-z0-9-]{0,40}"), re.compile(r"\d{8}-\d{6}")
PIECE = re.compile(r"copia\.gpg\.\d{3}")
UUID = re.compile(r"[0-9A-Za-z-]{4,40}")
FOLDER = re.compile(r"/[^\x00-\x1f,:\"\\]{1,200}")
DISKS = {"vfat": "vfat", "exfat": "exfat", "ntfs": "ntfs3", "ext4": "ext4", "ext3": "ext4", "btrfs": "btrfs", "xfs": "xfs"}
MOUNTS = {*DISKS, "ntfs3", "fuseblk", "nfs", "nfs4", "cifs", "smb3", "fuse.sshfs", "zfs"}
SPARE = 64 * 1024**2


class BoxError(Exception):
    """`code`: lo traduce la app (backups.py)."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(code)
        self.code, self.detail = code, detail[-300:]


# ---------------------------------------------------------------- la clave

def new_key() -> str:
    return "-".join("".join(secrets.choice(LETTERS) for _ in range(4)) for _ in range(6))


def clean_key(text: str) -> str:
    """Como la hayan escrito: en minúscula, con espacios o sin guiones. "" = no es una clave."""
    t = re.sub(r"[^A-Z0-9]", "", str(text).upper())
    k = "-".join(t[i:i + 4] for i in range(0, len(t), 4))
    return k if KEY.fullmatch(k) else ""


# ---------------------------------------------------------------- qué discos sirven

def _flat(items: list, disk: dict | None = None):
    for d in items or []:
        top = disk or d
        yield d, top
        yield from _flat(d.get("children"), top)


def _mounts(d: dict) -> list[str]:
    return [m for m in d.get("mountpoints") or [d.get("mountpoint")] if m]


def places(seen: dict) -> list[dict]:
    """Dónde se puede copiar, según lsblk y findmnt: los discos USB y lo que esté montado aparte. Nunca el disco del sistema."""
    disks, out = (seen.get("discos") or {}).get("blockdevices") or [], []
    system = {top.get("path") for d, top in _flat(disks) for m in _mounts(d) if m in ("/", "/boot", "/boot/efi", "/usr", "/var", "/home", "[SWAP]")}
    used = set()
    for d, top in _flat(disks):
        uuid, fs = d.get("uuid") or "", d.get("fstype") or ""
        if top.get("path") in system or fs not in DISKS or not UUID.fullmatch(uuid) or d.get("ro"):
            continue
        if top.get("tran") != "usb" and not top.get("rm") and not top.get("hotplug"):
            continue
        used.add(d.get("path"))
        out.append({"id": f"usb:{uuid}", "kind": "usb", "name": (d.get("label") or top.get("model") or "USB").strip()[:40], "model": (top.get("model") or "").strip()[:40],
                    "size": int(d.get("size") or 0), "free": int(d["fsavail"]) if str(d.get("fsavail") or "").isdigit() else None, "path": d.get("path"), "fs": fs})
    own = {d.get("path") for d, top in _flat(disks) if top.get("path") in system}
    for m, _ in _flat((seen.get("montajes") or {}).get("filesystems") or []):
        target, source = m.get("target") or "", str(m.get("source") or "").split("[")[0]
        if m.get("fstype") not in MOUNTS or source in used | own or not FOLDER.fullmatch(target) or "ro" in str(m.get("options") or "").split(","):
            continue
        if target == "/" or re.match(r"/(boot|etc|usr|var/lib/docker|proc|sys|run/(?!media/)|snap|dev)(/|$)", target):
            continue
        used.add(source)
        out.append({"id": f"carpeta:{target}", "kind": "carpeta", "name": target, "model": source[:60], "size": int(m.get("size") or 0),
                    "free": int(m.get("avail") or 0), "path": target, "fs": m.get("fstype")})
    return out


# ---------------------------------------------------------------- guardar

def _gpg(*args: str) -> list[str]:
    home = Path("/tmp/gpg")
    home.mkdir(mode=0o700, exist_ok=True)
    return ["gpg", "--homedir", str(home), "--batch", "--yes", "--quiet", "--no-tty", "--pinentry-mode", "loopback", "--passphrase-file", KEY_FILE, *args]


KEY_FILE = "/clave"


def _drop(f) -> None:
    """Al disco de verdad, y fuera de la memoria: lo que se lea después para comprobar sale del disco."""
    f.flush()
    os.fsync(f.fileno())
    if hasattr(os, "posix_fadvise"):
        os.posix_fadvise(f.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)


def _sum(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while b := f.read(CHUNK):
            h.update(b)
    return h.hexdigest()


def _size(path: Path) -> int:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file() and not f.is_symlink())


def copies(usb: Path, machine: str = "") -> list[dict]:
    """Las que hay, la más nueva primero. Las que quedaron a medias no cuentan."""
    out, root = [], usb / ROOT
    for info in root.glob("*/*/copia.json"):
        d = info.parent
        if not COPY.fullmatch(d.name) or not MACHINE.fullmatch(d.parent.name) or (machine and d.parent.name != machine) or d.is_symlink():
            continue
        try:
            x = json.loads(info.read_text()[:200_000])
            parts = [{"name": str(p["name"]), "size": int(p["size"]), "sha256": str(p["sha256"])} for p in x["parts"]]
            if not parts or not all(PIECE.fullmatch(p["name"]) for p in parts):
                continue
            out.append({"id": f"{d.parent.name}/{d.name}", "machine": d.parent.name, "when": int(x["when"]), "bytes": sum(p["size"] for p in parts),
                        "hmi": str(x.get("hmi") or "")[:20], "infra": bool(x.get("infra")), "folder": str(x.get("folder") or "")[:200], "parts": parts})
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return sorted(out, key=lambda c: (c["when"], c["id"]), reverse=True)


README = """Copias de seguridad de HMI / HMI backups

Están cifradas: sin la clave de recuperación no se pueden abrir.
Para recuperarlas: instalá HMI y abrí Más → Backups → Recuperar desde un backup.
Sin HMI: cat copia.gpg.* | gpg -d | tar -x

They are encrypted: without the recovery key they can't be opened.
To recover them: install HMI and open More → Backups → Recover from a backup.
Without HMI: cat copia.gpg.* | gpg -d | tar -x
"""


def _delete(usb: Path, copy: dict) -> None:
    d = usb / ROOT / copy["id"]
    (d / "copia.json").unlink(missing_ok=True)                 # primero deja de ser una copia: si se corta acá, no parece entera
    shutil.rmtree(d, ignore_errors=True)


def save(src: Path, usb: Path, machine: str, keep: int, extra: dict) -> dict:
    if not MACHINE.fullmatch(machine) or not 1 <= keep <= 60:
        raise BoxError("pedido")
    home = usb / ROOT / machine
    try:
        home.mkdir(parents=True, exist_ok=True)
        (usb / ROOT / "LEEME.txt").write_text(README, encoding="utf-8")
    except OSError as e:
        raise BoxError("escribir", str(e)) from None
    for d in home.glob(".parcial-*"):
        shutil.rmtree(d, ignore_errors=True)
    need = _size(src) + SPARE                                  # ya viene comprimido: cifrado ocupa casi lo mismo
    old = copies(usb, machine)
    while shutil.disk_usage(usb).free < need and len(old) > 1:   # la última nunca se borra para hacer lugar
        _delete(usb, old.pop())
    if shutil.disk_usage(usb).free < need:
        raise BoxError("lleno", f"{need // 1024**2} {shutil.disk_usage(usb).free // 1024**2}")
    name = time.strftime("%Y%m%d-%H%M%S")
    tmp, parts = home / f".parcial-{name}", []
    tar = gpg = None
    try:
        tmp.mkdir()
        tar = subprocess.Popen(["tar", "-cf", "-", "-C", str(src), "."], stdout=subprocess.PIPE)
        gpg = subprocess.Popen(_gpg("--symmetric", "--cipher-algo", "AES256", "--compress-algo", "none", "-o", "-"), stdin=tar.stdout, stdout=subprocess.PIPE)
        tar.stdout.close()
        more = True
        while more:
            piece, h, n = tmp / f"copia.gpg.{len(parts):03d}", hashlib.sha256(), 0
            with piece.open("wb") as f:
                while n < PART:
                    b = gpg.stdout.read(min(CHUNK, PART - n))
                    if not b:
                        more = False
                        break
                    f.write(b)
                    h.update(b)
                    n += len(b)
                _drop(f)
            if n:
                parts.append({"name": piece.name, "size": n, "sha256": h.hexdigest()})
            else:
                piece.unlink()
        if gpg.wait() or tar.wait() or not parts:
            raise BoxError("cifrar")
        for p in parts:                                        # un backup que no se puede leer no es un backup
            if _sum(tmp / p["name"]) != p["sha256"]:
                raise BoxError("danada")
        with (tmp / "copia.json").open("w") as f:
            json.dump({**extra, "when": int(time.time()), "parts": parts}, f)
            _drop(f)
        tmp.rename(home / name)
        os.sync()
    except OSError as e:
        raise BoxError("escribir", str(e)) from None
    finally:
        for p in (tar, gpg):
            if p and p.poll() is None:
                p.kill()
        shutil.rmtree(tmp, ignore_errors=True)
    for c in copies(usb, machine)[keep:]:
        _delete(usb, c)
    os.sync()
    return {"id": f"{machine}/{name}", "bytes": sum(p["size"] for p in parts), "free": shutil.disk_usage(usb).free, "copies": len(copies(usb, machine))}


# ---------------------------------------------------------------- sacar

def take(usb: Path, which: str, dest: Path) -> None:
    """La copia entera en `dest`. Primero se comprueba: si está dañada, no se abre."""
    c = next((x for x in copies(usb) if x["id"] == which), None)
    if not c:
        raise BoxError("no_esta")
    d = usb / ROOT / which
    try:
        if shutil.disk_usage(dest).free < c["bytes"] * 2:
            raise BoxError("lleno_aca")
        for p in c["parts"]:
            if (d / p["name"]).stat().st_size != p["size"] or _sum(d / p["name"]) != p["sha256"]:
                raise BoxError("danada")
    except OSError as e:
        raise BoxError("danada", str(e)) from None
    gpg = subprocess.Popen(_gpg("--decrypt"), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    tar = subprocess.Popen(["tar", "-xf", "-", "--no-same-owner", "-C", str(dest)], stdin=gpg.stdout, stderr=subprocess.DEVNULL)
    gpg.stdout.close()
    try:
        for p in c["parts"]:
            with (d / p["name"]).open("rb") as f:
                shutil.copyfileobj(f, gpg.stdin, CHUNK)
        gpg.stdin.close()
    except BrokenPipeError:
        pass                                                   # con otra clave corta enseguida
    except OSError as e:
        gpg.kill()
        raise BoxError("danada", str(e)) from None
    err = gpg.stderr.read().decode(errors="replace")
    if gpg.wait():
        code = "clave" if "Bad session key" in err or "bad passphrase" in err.lower() else "danada"
        raise BoxError(code, err)
    if tar.wait():
        raise BoxError("danada", "tar")


# ---------------------------------------------------------------- lo que llama deploy/copias.sh

def _mount(place: str, dev: str, fs: str) -> Path:
    usb = Path("/usb")
    if place == "usb":                                         # el contenedor tiene ese disco y nada más
        opts = "nosuid,nodev,noexec" + (",umask=0077" if fs in ("vfat", "exfat", "ntfs") else "")
        r = subprocess.run(["mount", "-t", DISKS.get(fs, "auto"), "-o", opts, dev, str(usb)], capture_output=True, text=True)
        if r.returncode:
            raise BoxError("montar", r.stderr)
    return usb


def main(argv: list[str]) -> int:
    try:
        if argv[0] == "elegir":
            p = next((x for x in places(json.load(sys.stdin)) if x["id"] == argv[1]), None)
            if not p:
                raise BoxError("sin_disco")
            print(p["kind"], p["fs"], p["path"])
            return 0
        kind, dev, fs, rest = argv[1], argv[2], argv[3], argv[4:]
        usb = _mount(kind, dev, fs)
        try:
            if argv[0] == "probar":                            # antes de parar nada: ¿se puede escribir?
                t = usb / f".hmi-{secrets.token_hex(4)}"
                try:
                    t.write_bytes(b"hmi")
                    t.unlink()
                except OSError as e:
                    raise BoxError("escribir", str(e)) from None
                out = {"free": shutil.disk_usage(usb).free}
            elif argv[0] == "guardar":
                out = save(Path("/de"), usb, rest[0], int(rest[1]), {"hmi": rest[2], "infra": rest[3] == "1", "folder": rest[4]})
            elif argv[0] == "ver":
                out = {"copies": [{k: v for k, v in c.items() if k != "parts"} for c in copies(usb)][:100], "free": shutil.disk_usage(usb).free}
            elif argv[0] == "sacar":
                take(usb, rest[0], Path("/a"))
                out = {}
            else:
                raise BoxError("pedido")
        finally:
            if kind == "usb":
                subprocess.run(["umount", str(usb)], capture_output=True)
        print(json.dumps(out))
        return 0
    except BoxError as e:
        print(json.dumps({"error": e.code, "detail": e.detail}))
        return 3


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
