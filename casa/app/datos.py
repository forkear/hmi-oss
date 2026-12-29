#!/usr/bin/env python3
"""casa-datos: copia, guarda y repone los datos de una aplicación. Corre en un contenedor que solo ve esas dos carpetas y con
el usuario de la aplicación: un enlace puesto por ella no puede llevar a los datos de otra.

  casa-datos copiar DE A          casa-datos guardar DE ARCHIVO.tar.gz          casa-datos reponer ARCHIVO.tar.gz A
"""
import os
import shutil
import sqlite3
import sys
import tarfile
import tempfile
from pathlib import Path


def es_sqlite(p: Path) -> bool:
    try:
        with p.open("rb") as f:
            return f.read(16) == b"SQLite format 3\0"
    except OSError:
        return False


def copiar(de: Path, a: Path) -> None:
    """Con la aplicación andando: una base SQLite se copia con su propio mecanismo, que da siempre una copia entera."""
    for base, dirs, files in os.walk(de):
        dest = a / Path(base).relative_to(de)
        dest.mkdir(parents=True, exist_ok=True)
        for d in [d for d in dirs if (Path(base) / d).is_symlink()]:
            os.symlink(os.readlink(Path(base) / d), dest / d)
        for f in files:
            src = Path(base) / f
            if src.is_symlink():
                os.symlink(os.readlink(src), dest / f)
            elif f.endswith(("-wal", "-shm", "-journal")) and es_sqlite(src.with_name(f.rsplit("-", 1)[0])):
                continue
            elif es_sqlite(src):
                x, y = sqlite3.connect(src, timeout=30), sqlite3.connect(dest / f)
                x.backup(y)
                x.close()
                y.close()
            elif src.is_file():
                shutil.copy2(src, dest / f)


def vaciar(d: Path) -> None:
    for x in d.iterdir():
        shutil.rmtree(x) if x.is_dir() and not x.is_symlink() else x.unlink()


def main(que: str, de: Path, a: Path) -> None:
    if que == "copiar":
        vaciar(a)
        copiar(de, a)
    elif que == "guardar":
        with tempfile.TemporaryDirectory(dir=a.parent) as tmp:
            copiar(de, Path(tmp) / "d")
            with tarfile.open(a, "w:gz", compresslevel=5) as t:
                t.add(Path(tmp) / "d", arcname=".")
    elif que == "reponer":
        vaciar(a)
        with tarfile.open(de) as t:
            t.extractall(a, filter="tar")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]))
