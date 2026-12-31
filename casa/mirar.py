"""Mirar los datos de una aplicación: sus tablas y lo que tienen. Solo leer.

Lo usan Infra (lo publicado) y HMI (los proyectos en desarrollo). Las consultas corren con el usuario de la aplicación y nunca
con el administrador: una vista hecha por ella se ejecuta con los permisos de quien la mira. Además van en una transacción de solo
lectura y con tiempo límite. Lo que escribe la persona viaja en hexadecimal, así que nunca es parte del SQL.
"""

from __future__ import annotations

import json
import re

POR_PAGINA = 50
TOPE = 10_000                    # hasta acá se cuenta de a una; con más se dice «más de 10.000»
LARGO = 400                      # de un dato largo se muestra el principio
SECRETA = re.compile(r"pass(word|wd|phrase)?|contrase|clave|secret|token|api_?key|private_?key|\bsalt\b|(^|_)(hash|otp|pin)($|_)", re.I)
OPCIONES = "-c default_transaction_read_only=on -c statement_timeout=6000 -c lock_timeout=2000 -c idle_in_transaction_session_timeout=8000"


class NoSePuede(Exception):
    """codigo: tabla (ya no está) · consulta (falló o tardó)."""


def _id(x: str) -> str:
    return '"' + x.replace('"', '""') + '"'


def _texto(x: str) -> str:
    return f"convert_from(decode('{x.encode().hex()}', 'hex'), 'UTF8')"


def psql(contenedor: str, rol: str, base: str) -> list[str]:
    return ["exec", "-i", "-e", f"PGOPTIONS={OPCIONES}", contenedor, "psql", "-X", "-U", rol, "-d", base, "-v", "ON_ERROR_STOP=1", "-qAt"]


# las que hizo la aplicación: ni las del sistema ni las que trae una extensión (PostGIS suma las suyas)
TABLAS = """select coalesce(json_agg(t order by t.esquema <> 'public', t.esquema, t.nombre), '[]') from (
  select c.oid::int8 as id, n.nspname as esquema, c.relname as nombre, c.relkind in ('v', 'm') as vista, greatest(c.reltuples, 0)::int8 as filas,
    c.reltuples < 0 as sin_contar, case when c.relkind = 'v' then 0 else pg_total_relation_size(c.oid) end as bytes,
    (select coalesce(json_agg(json_build_object('nombre', a.attname, 'tipo', format_type(a.atttypid, a.atttypmod), 'obligatoria', a.attnotnull,
        'clave', exists(select 1 from pg_index i where i.indrelid = c.oid and i.indisprimary and a.attnum = any(i.indkey)),
        'apunta', (select k.confrelid::regclass::text from pg_constraint k where k.conrelid = c.oid and k.contype = 'f' and a.attnum = any(k.conkey) limit 1)) order by a.attnum), '[]')
      from pg_attribute a where a.attrelid = c.oid and a.attnum > 0 and not a.attisdropped) as columnas
  from pg_class c join pg_namespace n on n.oid = c.relnamespace
  where c.relkind in ('r', 'p', 'v', 'm', 'f') and not c.relispartition and n.nspname !~ '^pg_' and n.nspname <> 'information_schema'
    and not exists (select 1 from pg_depend d where d.classid = 'pg_class'::regclass and d.objid = c.oid and d.deptype = 'e')
  limit 500) t;"""
GEO = "select coalesce((select n.nspname from pg_extension e join pg_namespace n on n.oid = e.extnamespace where e.extname = 'postgis'), '');"


def _valor(c: dict, geo: str) -> str:
    x, tipo = _id(c["nombre"]), c["tipo"]
    if c["secreta"]:
        return f"case when {x} is null then null else '••••••' end"
    if tipo == "bytea":
        return f"'(' || octet_length({x}) || ' bytes)'"
    if geo and re.match(rf'({re.escape(geo)}\.|"{re.escape(geo)}"\.)?(geometry|geography)\b', tipo):
        return f"left({_id(geo)}.st_astext({x}), {LARGO})"
    return f"left({x}::text, {LARGO + 1})"


def filas_sql(tabla: dict, geo: str, buscar: str, orden: int | None, baja: bool, pagina: int) -> str:
    cols = tabla["columnas"]
    de = f"{_id(tabla['esquema'])}.{_id(tabla['nombre'])}"
    vale = [f"{_id(c['nombre'])}::text" for c in cols if not c["secreta"] and c["tipo"] != "bytea"]
    donde = ""
    if buscar and vale:
        patron = "%" + re.sub(r"([\\%_])", r"\\\1", buscar) + "%"
        donde = f" where array_to_string(array[{', '.join(vale)}], ' ') ilike {_texto(patron)}"
    claves = [i for i, c in enumerate(cols) if c["clave"]]
    if orden is not None and 0 <= orden < len(cols) and not cols[orden]["secreta"]:
        por = f" order by {_id(cols[orden]['nombre'])} {'desc' if baja else 'asc'} nulls last" + "".join(f", {_id(cols[i]['nombre'])}" for i in claves if i != orden)
    else:                                        # sin pedir nada: lo último cargado primero
        por = " order by " + ", ".join(f"{_id(cols[i]['nombre'])} desc" for i in claves) if claves else ""
    fila = f"array[{', '.join(_valor(c, geo) for c in cols)}]::text[]" if cols else "array[]::text[]"
    return (f"select json_build_object('filas', (select coalesce(json_agg(q.f), '[]') from (select {fila} as f from {de}{donde}{por} limit {POR_PAGINA} offset {pagina * POR_PAGINA}) q),"
            f" 'total', (select count(*) from (select 1 from {de}{donde} limit {TOPE + 1}) k));")


def _json(correr, sql: str):
    try:
        return json.loads(correr(sql))
    except ValueError:
        raise NoSePuede("consulta") from None


def tablas(correr) -> list[dict]:
    """correr(sql) → lo que contesta psql, con el usuario de la aplicación; si falla, NoSePuede."""
    out = _json(correr, TABLAS)
    for t in out:
        for c in t["columnas"]:
            c["secreta"] = bool(SECRETA.search(c["nombre"]))
    return out


def filas(correr, tabla: int, buscar: str = "", orden: int | None = None, baja: bool = False, pagina: int = 0) -> dict:
    una = next((t for t in tablas(correr) if t["id"] == tabla), None)
    if not una:
        raise NoSePuede("tabla")
    d = _json(correr, filas_sql(una, correr(GEO).strip(), buscar[:200], orden, baja, max(0, min(pagina, TOPE))))
    return {"tabla": una, "filas": d["filas"], "total": d["total"], "pagina": pagina, "por_pagina": POR_PAGINA, "tope": TOPE}
