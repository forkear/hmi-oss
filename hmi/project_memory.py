"""Lo que pasa en los proyectos del equipo, en la memoria de largo plazo del agente principal (LanceDB de Hermes).

El trabajo del equipo ocurre en las sesiones de los subagentes y en el kanban: el agente principal no lo ve, así que
su memoria no se enteraba. Acá se guardan hechos cortos (proyecto creado, tarea terminada, archivado,
eliminado) con el mismo formato que los recuerdos de ella: workspace "hermes", tipo "fact", categoría
"proyectos". Hermes los trae solos cuando la charla toca el tema (prefetch) y ella los puede buscar con
lancedb_recall.

Nunca rompe nada: si falta LanceDB, el servicio de embeddings o la tabla, no guarda y lo anota en el log.
"""

from __future__ import annotations

import hashlib
import logging
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .config import settings

log = logging.getLogger("hmi.memoria")

TABLE = "memories"
WORKSPACE = "hermes"


def _embedding_cfg() -> dict:
    try:
        import yaml
        cfg = yaml.safe_load((settings.hermes_home / "config.yaml").read_text()) or {}
    except Exception:  # noqa: BLE001
        return {}
    return ((cfg.get("plugins") or {}).get("lancedb") or {}).get("embedding") or {}


def _key(env_name: str) -> str:
    if not env_name:
        return ""
    if os.environ.get(env_name):
        return os.environ[env_name]
    try:
        for line in (settings.hermes_home / ".env").read_text().splitlines():
            k, _, v = line.partition("=")
            if k.strip() == env_name:
                return v.strip().strip('"').strip("'")
    except OSError:
        pass
    return ""


def embed(text: str) -> list[float]:
    """Vector del texto con el mismo modelo que usa la memoria de Hermes."""
    import httpx
    cfg = _embedding_cfg()
    base = (cfg.get("base_url") or "").rstrip("/")
    if not base or not cfg.get("model"):
        raise RuntimeError("la memoria de Hermes no tiene embeddings configurados")
    headers = {}
    key = _key(cfg.get("api_key_env") or "")
    if key:
        headers["Authorization"] = f"Bearer {key}"
    r = httpx.post(f"{base}/embeddings", json={"model": cfg["model"], "input": [text]}, headers=headers, timeout=20)
    r.raise_for_status()
    return [float(x) for x in r.json()["data"][0]["embedding"]]


def content_hash(content: str) -> str:
    """Igual que el plugin: así no se repite un recuerdo que ya está."""
    normalized = " ".join((content or "").strip().lower().split())
    return hashlib.sha256(f"fact\0{WORKSPACE}\0{normalized}".encode()).hexdigest()


def _table(home: Path):
    import lancedb
    path = home / "lancedb"
    if not path.is_dir():
        raise RuntimeError("no hay memoria LanceDB")
    return lancedb.connect(str(path)).open_table(TABLE)


def remember(content: str, tags: list[str] | None = None, category: str = "proyectos",
             home: Path | None = None, embedder=embed) -> bool:
    """Guarda un hecho en la memoria del agente principal. True si lo guardó, False si ya estaba o no se pudo."""
    content = " ".join((content or "").split())[:1200]
    if not content:
        return False
    try:
        table = _table(home or settings.hermes_home)
    except Exception:  # noqa: BLE001 — sin la memoria larga de Hermes (lo normal): queda en lo que sabemos, con su proyecto
        return _know(content, (tags or [""])[0])
    try:
        import pyarrow as pa
        h = content_hash(content)
        if table.search().where(f"content_hash = '{h}'").limit(1).to_list():
            return False
        row = {
            "id": f"fact_{uuid.uuid4().hex}", "kind": "fact", "content": content, "vector": embedder(content),
            "abstract": "", "category": category, "tags": [t[:40] for t in (tags or [])][:8],
            "provenance_turn_ids": [], "session_id": "hmi-equipo", "turn_index": 0, "role": "",
            "user_id": "", "agent_identity": "", "agent_workspace": WORKSPACE, "platform": "hmi",
            "source": "equipo", "created_at": datetime.now(timezone.utc), "schema_version": 1, "content_hash": h,
        }
        names = set(table.schema.names)
        data = pa.Table.from_pylist([{k: v for k, v in row.items() if k in names}])
        for name in table.schema.names:                  # columnas que el plugin agregue en el futuro: vacías
            if name not in data.column_names:
                data = data.append_column(name, pa.nulls(1, table.schema.field(name).type))
        table.add(data.select(table.schema.names).cast(table.schema))
        log.info("memoria: guardado «%s»", content[:90])
        return True
    except Exception as e:  # noqa: BLE001 — la memoria es un extra: nunca corta lo que se estaba haciendo
        log.warning("memoria: no pude guardar «%s»: %s", content[:60], e)
        return False


def _know(content: str, slug: str) -> bool:
    from . import knowledge
    try:
        knowledge.add(content, slug, source="equipo", by="equipo", replace=False)
        return True
    except Exception as e:  # noqa: BLE001 — la memoria es un extra: nunca corta lo que se estaba haciendo
        log.info("lo que sabemos: no guardé «%s»: %s", content[:60], e)
        return False


def _today() -> str:
    return datetime.now().strftime("%d/%m/%Y")


def project_created(name: str, slug: str, description: str) -> bool:
    desc = (description or "").strip()
    desc = "" if desc.startswith("(Describir") else desc
    return remember(f"Proyecto del equipo «{name}» (carpeta ~/equipo/proyectos/{slug}), creado el {_today()}."
                    + (f" Objetivo: {desc}" if desc else ""), tags=[slug, "proyecto"])


def task_finished(project_name: str, slug: str, task: dict) -> bool:
    if task.get("status") != "done":
        return False
    summary = " ".join((task.get("summary") or "").split())[:500]
    return remember(f"En el proyecto «{project_name}» ({slug}), {task.get('assignee') or 'el equipo'} terminó "
                    f"la tarea «{task.get('title', '')}» el {_today()}." + (f" Resultado: {summary}" if summary else ""),
                    tags=[slug, "proyecto", "tarea"])


def project_status(name: str, slug: str, what: str) -> bool:
    return remember(f"El proyecto del equipo «{name}» ({slug}) fue {what} el {_today()}.", tags=[slug, "proyecto"])


def project_renamed(old: str, name: str, slug: str) -> bool:
    return remember(f"El proyecto del equipo «{old}» ({slug}) ahora se llama «{name}», desde el {_today()}.", tags=[slug, "proyecto"])


def _sql(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def forget_project(slug: str, name: str, home: Path | None = None) -> int:
    """Borra de la memoria del agente principal los hechos de un proyecto eliminado. Devuelve cuántos borró.

    Borra: los que guardó el equipo (etiqueta = slug), los que nombran al proyecto entre «» o por su
    carpeta, y los que el agente principal extrajo de las charlas que nombran al proyecto junto con la palabra
    "proyecto". No toca las conversaciones (turnos): esas son historial, no memoria de hechos."""
    from . import knowledge
    try:
        known = knowledge.forget_project(slug)
    except Exception:  # noqa: BLE001
        log.exception("lo que sabemos: no pude olvidar el proyecto %s", slug)
        known = 0
    try:
        table = _table(home or settings.hermes_home)
    except Exception:  # noqa: BLE001 — sin la memoria larga de Hermes (lo normal)
        return known
    like = lambda t: f"lower(content) LIKE {_sql('%' + t.lower().replace('%', '').replace('_', '') + '%')}"  # noqa: E731
    conds = [f"array_has(tags, {_sql(slug)})", like(f"«{name}»"), like(f"equipo/proyectos/{slug}")]
    if len(name) >= 4:
        conds.append(f"({like(name)} AND {like('proyecto')})")
    if slug != name.lower() and len(slug) >= 4:
        conds.append(f"({like(slug)} AND {like('proyecto')})")
    where = f"kind = 'fact' AND agent_workspace = {_sql(WORKSPACE)} AND (" + " OR ".join(conds) + ")"
    try:
        n = len(table.search().where(where).limit(10000).select(["id"]).to_list())
        if n:
            table.delete(where)
        log.info("memoria: olvidados %d hechos del proyecto %s", n, slug)
        return n
    except Exception as e:  # noqa: BLE001
        log.warning("memoria: no pude olvidar el proyecto %s: %s", slug, e)
        return 0
