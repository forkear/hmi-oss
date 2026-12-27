"""Solicitudes del equipo y novedades para el agente principal.

Solicitudes
  El agente principal no da de alta ni de baja subagentes por su cuenta: con `scripts/equipo alta|baja` deja una
  solicitud en data/team-requests/<id>.json y el usuario la aprueba o rechaza desde el HMI. Recién al
  aprobarla el HMI ejecuta el alta o la baja (team_actions: memoria limpia, copia en la papelera…).
  Una solicitud sin respuesta vence a las 24 h.

Novedades
  Lo que pasó en el equipo desde el último mensaje (una tarea terminó, se bloqueó, una solicitud se
  aprobó…) se guarda en data/team-news.json. El HMI se lo pasa al agente principal, oculto, junto con el próximo
  mensaje del usuario, y así ella se entera sin que nadie se lo cuente.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import tempfile
import time
from pathlib import Path

from .i18n import T
from .config import settings

log = logging.getLogger("hmi.team")

EXPIRE = 24 * 3600
KEEP_DONE = 7 * 86400
MAX_NEWS = 30
# Estados del kanban que vale la pena contarle al agente principal (y al usuario).
NOTABLE = {"done": "terminó", "blocked": "se bloqueó en", "review": "pide revisión de"}
FRESH = 15 * 60          # una tarea que aparece por primera vez solo es novedad si cambió hace menos de esto


def requests_dir() -> Path:
    return settings.data_dir / "team-requests"


def _write(path: Path, data) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=path.parent)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def _read(path: Path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


# ---------------------------------------------------------------- solicitudes

def listing() -> list[dict]:
    """Todas las solicitudes recientes, las pendientes primero. Vence las viejas y borra las muy viejas."""
    out = []
    now = time.time()
    for f in requests_dir().glob("r_*.json"):
        r = _read(f, None)
        if not isinstance(r, dict):
            continue
        if r.get("status") == "pending" and now - r.get("ts", 0) > EXPIRE:
            r.update(status="expired", resolved=now, message=T("Venció sin respuesta."))
            _write(f, r)
        if r.get("status") != "pending" and now - r.get("resolved", r.get("ts", 0)) > KEEP_DONE:
            f.unlink(missing_ok=True)
            continue
        out.append(r)
    out.sort(key=lambda r: (r.get("status") != "pending", -r.get("ts", 0)))
    return out


def pending() -> list[dict]:
    return [r for r in listing() if r.get("status") == "pending"]


def get(req_id: str) -> dict | None:
    if not req_id.startswith("r_") or not req_id[2:].isalnum():
        return None
    r = _read(requests_dir() / f"{req_id}.json", None)
    return r if isinstance(r, dict) else None


def save(r: dict) -> None:
    _write(requests_dir() / f"{r['id']}.json", r)


def submit(kind: str, name: str, **data) -> dict:
    """Valida y guarda una solicitud. Lanza TeamError si no tiene sentido (nombre inválido, repetida…)."""
    from .team_actions import ROLES, TeamError, check_name, existing_profiles
    if kind == "rumbo":
        return _submit_rumbo(name, data)
    name = check_name(name)
    if any(r["name"] == name and r["kind"] == kind for r in pending()):
        raise TeamError(T("ya hay una solicitud pendiente para {0} de {1}", kind, name))
    if kind == "alta":
        if name in existing_profiles():
            raise TeamError(T("ya existe un subagente «{0}»", name))
        if data.get("role") not in ROLES:
            raise TeamError(T("rol desconocido: ") + ", ".join(ROLES))
        if not (data.get("description") or ROLES[data["role"]]["description"]):
            raise TeamError(T("falta la descripción del rol (--descripcion)"))
        if bool(data.get("task_title")) != bool(data.get("task_body")):
            raise TeamError(T("para la primera tarea hacen falta el título y el pedido"))
    elif kind == "baja":
        if name not in existing_profiles():
            raise TeamError(T("no hay ningún subagente «{0}»", name))
    else:
        raise TeamError(T("solicitud desconocida"))
    r = {"id": "r_" + secrets.token_hex(5), "kind": kind, "name": name, "status": "pending",
         "ts": time.time(), "by": data.pop("by", "principal"),
         **{k: (str(v).strip()[:6000] if isinstance(v, str) else v) for k, v in data.items() if v not in (None, "")}}
    save(r)
    log.info("equipo: solicitud %s de %s para %s", r["id"], r["kind"], name)
    return r


def _submit_rumbo(slug: str, data: dict) -> dict:
    """Cambio de rumbo de un proyecto: lo redacta el agente principal a pedido del usuario; se aplica recién
    cuando el usuario lo aprueba. Guarda el rumbo de antes para mostrar qué cambia."""
    from . import projects, rumbo
    from .team_actions import TeamError
    slug = (slug or "").strip().lower()
    if not projects.exists(slug):
        raise TeamError(T("no existe el proyecto «{0}»", slug))
    if any(r["name"] == slug and r["kind"] == "rumbo" for r in pending()):
        raise TeamError(T("ya hay un cambio de rumbo pendiente para {0}: esperá a que el usuario lo resuelva", slug))
    before = rumbo.read(slug)
    after = rumbo.clean({**before, **{k: v for k, v in data.items() if k in rumbo.MAX and v is not None}})
    if after == rumbo.clean(before):
        raise TeamError(T("eso no cambia nada del rumbo actual"))
    motivo = str(data.get("motivo") or "").strip()[:400]
    if len(motivo) < 5:
        raise TeamError(T("falta el motivo (--motivo): qué dijo el usuario que cambió"))
    r = {"id": "r_" + secrets.token_hex(5), "kind": "rumbo", "name": slug, "status": "pending", "ts": time.time(),
         "by": data.get("by", "principal"), "before": before, "after": after, "motivo": motivo,
         "project_name": projects.name_of(slug)}
    save(r)
    log.info("equipo: solicitud %s de cambio de rumbo para %s", r["id"], slug)
    return r


def describe(r: dict) -> str:
    """Una línea para la tarjeta y para los avisos."""
    from .team_actions import ROLES
    if r["kind"] == "rumbo":
        return T("Cambiar el rumbo de «{0}»", r.get('project_name') or r['name'])
    if r["kind"] == "alta":
        role = ROLES.get(r.get("role") or "", {}).get("label", r.get("role", ""))
        return T("Dar de alta a «{0}» ({1})", r['name'], role)
    return T("Dar de baja a «{0}»", r['name']) + (T(" y mandar su carpeta a la papelera") if r.get("remove_workspace") else "")


# ---------------------------------------------------------------- novedades

def _news_path() -> Path:
    return settings.data_dir / "team-news.json"


def add_news(text: str) -> None:
    items = _read(_news_path(), [])
    items = [n for n in items if isinstance(n, dict)][-(MAX_NEWS - 1):]
    items.append({"ts": time.time(), "text": text[:400]})
    _write(_news_path(), items)


def take_news() -> list[str]:
    """Las novedades sin contar, y las da por contadas."""
    items = _read(_news_path(), [])
    if not items:
        return []
    _write(_news_path(), [])
    return [f"{time.strftime('%H:%M', time.localtime(n.get('ts', 0)))} {n.get('text', '')}"
            for n in items if isinstance(n, dict)]


def news_context(items: list[str]) -> str:
    if not items:
        return ""
    lines = "\n".join(f"- {t}" for t in items)
    return ("[Novedades del equipo desde el último mensaje (contexto para vos; mencionalas solo si vienen al "
            f"caso o si el usuario pregunta; para más detalle usá la skill equipo):\n{lines}]")


# ---------------------------------------------------------------- cambios en el tablero

def _snapshot_path() -> Path:
    return settings.data_dir / "team-watch.json"


def task_changes(tasks: list[dict]) -> list[dict]:
    """Compara el estado de las tareas con la última vez y devuelve las que pasaron a un estado notable.
    La primera vez (sin foto previa) solo guarda la foto."""
    before = _read(_snapshot_path(), None)
    now = {t["id"]: t["status"] for t in tasks}
    if now != before:
        _write(_snapshot_path(), now)
    if not isinstance(before, dict):
        return []
    # Una tarea que no estaba en la foto anterior puede ser nueva de verdad o una vieja que entró en la
    # ventana de las últimas N (por ejemplo, porque se archivaron otras al eliminar un proyecto): solo
    # cuenta si cambió de estado hace poco.
    recent = time.time() - FRESH

    def fresh(t: dict) -> bool:
        return max(float(t.get(k) or 0) for k in ("completed", "started", "created")) >= recent
    return [t for t in tasks if t["status"] in NOTABLE and before.get(t["id"]) != t["status"]
            and (t["id"] in before or fresh(t))]


def _one(text, n: int = 160) -> str:
    text = re.sub(r"\s+", " ", re.sub(r"[*_`#]+", "", str(text or ""))).strip()
    return text if len(text) <= n else text[: n - 1] + "…"


def change_text(t: dict, plain: bool = False) -> str:
    """plain: para una persona, sin el motivo técnico (el agente principal lo recibe entero)."""
    verb = T(NOTABLE[t["status"]])
    extra = ""
    if t["status"] == "done" and t.get("summary"):
        extra = ": " + _one(t["summary"])
    elif t["status"] == "blocked" and (t.get("error") or t.get("summary")):
        easy = plain and t.get("plain")
        extra = ": " + (f"{easy['what']} {easy['do']}" if easy else _one(t.get("error") or t.get("summary")))
    return T("{0} {1} la tarea «{2}» ({3}){4}", t["assignee"], verb, t["title"], t["id"], extra)


# ---------------------------------------------------------------- resolver

async def resolve(req_id: str, approve: bool, busy: bool = False) -> dict:
    """Aprueba (ejecuta) o rechaza una solicitud pendiente. Devuelve la solicitud actualizada."""
    from .team_actions import TeamError, assign_task, create_agent, delete_agent, set_agent_opencode
    r = get(req_id)
    if not r or r.get("status") != "pending":
        raise TeamError(T("esa solicitud ya no está pendiente"))
    if time.time() - r.get("ts", 0) > EXPIRE:
        r.update(status="expired", resolved=time.time(), message=T("Venció sin respuesta."))
        save(r)
        raise TeamError(T("la solicitud venció"))
    what = describe(r)
    if not approve:
        r.update(status="rejected", resolved=time.time(), message=T("El usuario la rechazó."))
        save(r)
        add_news(T("El usuario rechazó tu solicitud: {0}.", what))
        return r
    try:
        if r["kind"] == "rumbo":
            from . import rumbo
            try:
                await asyncio.to_thread(rumbo.write, r["name"], r["after"], r.get("motivo", ""))
            except rumbo.RumboError as e:
                raise TeamError(str(e)) from None
            msg = T("El rumbo de «{0}» quedó actualizado.", r.get('project_name') or r['name'])
        elif r["kind"] == "alta":
            await create_agent(r["name"], r.get("role", "custom"), r.get("description", ""), r.get("soul", ""))
            msg = T("{0} se sumó al equipo.", r['name'])
            if r.get("model"):
                from .nodes import short_model
                try:
                    await set_agent_opencode(r["name"], r["model"], how="asked")
                    msg += T(" Trabaja con {0}.", short_model(r["model"]))
                except TeamError as e:               # ya está creado: no es una falla del alta
                    msg += T(" Quedó con el modelo predeterminado: {0}.", e)
            if r.get("task_title"):
                t = await assign_task(r["name"], r["task_title"], r["task_body"], created_by="principal")
                msg += T(" Primera tarea asignada: «{0}» ({1}).", t['title'], t['id'])
        else:
            await delete_agent(r["name"], bool(r.get("remove_workspace")), busy)
            msg = T("{0} fue dado de baja (copia 30 días en la papelera del equipo).", r['name'])
    except TeamError as e:
        r.update(status="failed", resolved=time.time(), message=T("Aprobada, pero falló: {0}", e))
        save(r)
        add_news(T("El usuario aprobó «{0}», pero falló: {1}.", what, e))
        raise
    r.update(status="done", resolved=time.time(), message=msg)
    save(r)
    add_news(T("El usuario aprobó tu solicitud. {0}", msg))
    return r
