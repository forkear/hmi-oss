#!/usr/bin/env python3
"""casa-datos: copia, guarda y repone los datos de una aplicación. Corre en un contenedor que solo ve esas dos carpetas y con
el usuario de la aplicación: un enlace puesto por ella no puede llevar a los datos de otra.

  casa-datos copiar DE A          casa-datos guardar DE ARCHIVO.tar.gz          casa-datos reponer ARCHIVO.tar.gz A
  casa-datos mirar DATOS < pedido.json          (una base SQLite: sus tablas o las filas de una; solo leer, ver casa/mirar.py)
"""
import json
import os
import re
import shutil
import sqlite3
import sys
import tarfile
import tempfile
import time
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


POR_PAGINA, TOPE, LARGO = 50, 10_000, 400                          # los de casa/mirar.py
SECRETA = re.compile(r"pass(word|wd|phrase)?|contrase|clave|secret|token|api_?key|private_?key|\bsalt\b|(^|_)(hash|otp|pin)($|_)", re.I)


def mirar(datos: Path, p: dict) -> dict:
    f = (datos / str(p.get("archivo") or "")).resolve()
    if datos.resolve() not in f.parents or not es_sqlite(f):
        return {"error": "tabla"}
    q = lambda x: '"' + x.replace('"', '""') + '"'  # noqa: E731
    con = sqlite3.connect(f"{f.as_uri()}?mode=ro", uri=True, timeout=3)
    con.execute("pragma query_only=on")
    con.execute("pragma trusted_schema=off")
    hasta = time.monotonic() + 6
    con.set_progress_handler(lambda: time.monotonic() > hasta, 20_000)
    con.text_factory = lambda b: b.decode("utf-8", "replace")
    out = []
    for n, (nombre, tipo) in enumerate(con.execute("select name, type from sqlite_master where type in ('table', 'view') and name not like 'sqlite_%' order by name limit 500").fetchall()):
        apunta = {r[3]: r[2] for r in con.execute(f"pragma foreign_key_list({q(nombre)})")}
        cols = [{"nombre": c[1], "tipo": c[2] or "", "obligatoria": bool(c[3]), "clave": bool(c[5]), "apunta": apunta.get(c[1]), "secreta": bool(SECRETA.search(c[1]))}
                for c in con.execute(f"pragma table_info({q(nombre)})")]
        out.append({"id": n, "esquema": "", "nombre": nombre, "vista": tipo == "view", "columnas": cols, "bytes": 0,
                    "filas": con.execute(f"select count(*) from (select 1 from {q(nombre)} limit {TOPE + 1})").fetchone()[0], "sin_contar": False})
    if p.get("tabla") is None:
        return {"tablas": out}
    if not 0 <= int(p["tabla"]) < len(out) or not out[int(p["tabla"])]["columnas"]:
        return {"error": "tabla"}
    una, pagina = out[int(p["tabla"])], max(0, min(int(p.get("pagina") or 0), TOPE))
    cols, donde, args, orden = una["columnas"], "", [], p.get("orden")
    if p.get("buscar"):
        patron = "%" + re.sub(r"([\\%_])", r"\\\1", str(p["buscar"])[:200]) + "%"
        vale = [c for c in cols if not c["secreta"]]
        donde, args = " where " + (" or ".join(f"cast({q(c['nombre'])} as text) like ? escape '\\'" for c in vale) or "0"), [patron] * len(vale)
    claves = [q(c["nombre"]) for c in cols if c["clave"]]
    if isinstance(orden, int) and 0 <= orden < len(cols) and not cols[orden]["secreta"]:
        por = f" order by {q(cols[orden]['nombre'])} {'desc' if p.get('baja') else 'asc'}"
    else:
        por = " order by " + ", ".join(f"{c} desc" for c in claves) if claves else ""

    def ver(c: dict, v):
        if v is None:
            return None
        return "••••••" if c["secreta"] else f"({len(v)} bytes)" if isinstance(v, bytes) else str(v)[:LARGO + 1]
    de = f"from {q(una['nombre'])}{donde}"
    filas = [[ver(c, v) for c, v in zip(cols, r)] for r in con.execute(f"select * {de}{por} limit {POR_PAGINA} offset {pagina * POR_PAGINA}", args)]
    return {"tabla": una, "filas": filas, "total": con.execute(f"select count(*) from (select 1 {de} limit {TOPE + 1})", args).fetchone()[0],
            "pagina": pagina, "por_pagina": POR_PAGINA, "tope": TOPE}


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
    if sys.argv[1:2] == ["mirar"]:
        try:
            print(json.dumps(mirar(Path(sys.argv[2]), json.loads(sys.stdin.read()))))
        except (sqlite3.Error, ValueError, OSError):
            print('{"error": "consulta"}')
        sys.exit()
    main(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]))
