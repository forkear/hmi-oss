"""Ver las bases de datos (casa/mirar.py, hmi/databases.py): solo leer, y sin que lo escrito por la persona llegue como orden."""

import json

import pytest

from casa import mirar
from hmi import databases, projects, sandbox, users


def _tables(cols=("id", "nombre", "password_hash")):
    return json.dumps([{"id": 7, "esquema": "public", "nombre": 'ra"ro; drop', "vista": False, "filas": 3, "bytes": 10,
                        "columnas": [{"nombre": c, "tipo": "text", "clave": c == "id", "obligatoria": False, "apunta": None} for c in cols]}])


def test_only_reads_and_never_as_the_owner_of_everything():
    args = " ".join(mirar.psql("caja", "a_x", "a_x"))
    assert "default_transaction_read_only=on" in args and "statement_timeout" in args and "-U a_x" in args
    assert "postgres" not in args.replace("caja", "")


def test_what_the_person_types_is_never_sql():
    seen = []

    def run(sql):
        seen.append(sql)
        return _tables() if "attname" in sql else "" if "pg_extension" in sql else "{}"
    try:
        mirar.filas(run, 7, "x'; drop table a; --", None, False, 0)
    except Exception:
        pass
    assert len(seen) > 1 and all("drop table a" not in s for s in seen)
    assert any('"ra""ro; drop"' in s for s in seen)


def test_a_table_that_is_not_the_applications(monkeypatch):
    with pytest.raises(mirar.NoSePuede):
        mirar.filas(lambda sql: _tables(), 1259, "", None, False, 0)


def test_only_the_owner_sees_the_data():
    assert users.allowed("dueno", "base_look") and users.allowed("dueno", "bases")
    for role in ("lider", "dev", "observador"):
        assert not users.allowed(role, "base_look") and not users.allowed(role, "bases")


def test_no_infra_and_no_postgres_is_an_empty_list(monkeypatch):
    monkeypatch.setattr(databases.casa, "houses", lambda: [])
    monkeypatch.setattr(sandbox, "enabled", lambda: False)
    assert databases.listing() == []


def test_a_project_that_is_gone(monkeypatch):
    monkeypatch.setattr(projects, "exists", lambda s: False)
    with pytest.raises(databases.DatabaseError):
        databases.look(databases.HERE, "nada")


def test_the_projects_ones_by_name(monkeypatch):
    class R:
        returncode, stdout = 0, "p_turnos|9000\np_borrado|5\n"
    monkeypatch.setattr(sandbox, "enabled", lambda: True)
    monkeypatch.setattr(sandbox, "_psql", lambda *a, **k: R)
    monkeypatch.setattr(projects, "listing", lambda: [{"slug": "turnos", "name": "Turnos"}])
    assert databases._own() == [{"slug": "turnos", "name": "Turnos", "engine": "postgres", "file": "", "bytes": 9000}]


def test_the_docker_guard_lets_it_through():
    from hmi import docker_guard
    docker_guard.check_exec({"Privileged": False, "AttachStdin": True, "AttachStdout": True, "AttachStderr": True, "Env": ["PGOPTIONS=x"], "Cmd": ["psql"]})
