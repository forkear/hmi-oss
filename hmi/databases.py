"""Ver las bases de datos: las de lo publicado en Infra y las de los proyectos en desarrollo. Solo leer (casa/mirar.py)."""

from __future__ import annotations

import subprocess

from casa import mirar

from . import casa, projects, sandbox
from .i18n import T

HERE = "taller"                  # las de los proyectos en desarrollo


class DatabaseError(RuntimeError):
    pass


def _why(e: Exception) -> str:
    return T("Esa tabla ya no está.") if str(e) == "tabla" else T("No se pudo leer: tardó demasiado o la base no contesta.")


def _run(name: str):
    def run(sql: str) -> str:
        try:
            r = subprocess.run([sandbox._docker(), *mirar.psql(sandbox.PG, name, name)], input=sql, capture_output=True, text=True, errors="replace", timeout=15)
        except (OSError, subprocess.SubprocessError):
            raise mirar.NoSePuede("consulta") from None
        if r.returncode:
            raise mirar.NoSePuede("consulta")
        return r.stdout
    return run


def _own() -> list[dict]:
    """Las de los proyectos, mientras se hacen. Si Postgres no contesta no es un error: puede no usarlo nadie."""
    if not sandbox.enabled():
        return []
    try:
        r = sandbox._psql("SELECT datname, pg_database_size(datname) FROM pg_database WHERE datname LIKE 'p\\_%'", tries=1)
    except (sandbox.SandboxError, OSError, subprocess.SubprocessError):
        return []
    sizes = dict(x.partition("|")[::2] for x in r.stdout.splitlines()) if r.returncode == 0 else {}
    return [{"slug": p["slug"], "name": p["name"], "engine": "postgres", "file": "", "bytes": int(sizes[n])}
            for p in projects.listing() if (n := sandbox.db_name(p["slug"])) in sizes]


def listing() -> list[dict]:
    """[{id, name, local, error?, items: [{slug, name, engine, file, bytes}]}]: una por Infra, y al final las de los proyectos."""
    def one(d: dict) -> dict:
        info = {"id": d["id"], "name": d.get("name", ""), "local": casa._local(d)}
        try:
            got = casa._ask("GET", "/api/bases", d, timeout=20)["bases"]
        except casa.CasaError as e:
            return {**info, "error": str(e), "items": []}
        return {**info, "items": [{"slug": b["slug"], "name": b["nombre"], "engine": b["motor"], "file": b["archivo"], "bytes": b["bytes"]} for b in got]}
    out = casa._each(one, casa.houses())
    own = _own()
    return out + ([{"id": HERE, "name": "", "local": True, "items": own}] if own else [])


def look(where: str, slug: str, file: str = "", table: int | None = None, find: str = "", sort: int | None = None, down: bool = False, page: int = 0) -> dict:
    """Sin `table`, las tablas; con ella, sus filas. Tal cual lo devuelve casa/mirar.py."""
    if where == HERE:
        if not projects.exists(slug):
            raise DatabaseError(T("ese proyecto ya no existe"))
        run = _run(sandbox.db_name(slug))
        try:
            return {"tablas": mirar.tablas(run)} if table is None else mirar.filas(run, table, find, sort, down, page)
        except mirar.NoSePuede as e:
            raise DatabaseError(_why(e)) from None
    try:
        return casa._ask("POST", "/api/bases", casa.house(where), timeout=40,
                         json={"slug": slug, "archivo": file, "tabla": table, "buscar": find, "orden": sort, "baja": down, "pagina": page})
    except casa.CasaError as e:
        raise DatabaseError(str(e)) from None
