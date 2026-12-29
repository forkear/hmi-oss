"""Contexto de OpenCode, por modelo: se elige en la ficha de cada modelo (Más → Servidores).

Por qué importa: con un modelo local chico, pasados los ~50-90 mil tokens de conversación empieza a repetir el
mismo paso (los bucles). Lo que se elige acá es cuánta memoria cree tener, y de eso depende cuándo resume (compacta)
la charla: `limit.context` del modelo, en una copia de la configuración de OpenCode solo para el equipo
(data/opencode-team.json; la tuya, ~/.config/opencode/opencode.json, no se toca). OpenCode compacta cuando lo que
queda libre es menos que su reserva para responder (`limit.output`).

Cada cambio queda en un historial con la fecha: las estadísticas comparan cómo anduvieron las tareas con cada valor.
"""

from __future__ import annotations

import copy
import json
import secrets
import logging
import time
from pathlib import Path

from .i18n import T
from .config import settings

log = logging.getLogger("hmi.context")

MIN_WINDOW = 16 * 1024
STEP = 4 * 1024
UNKNOWN_MAX = 1024 * 1024          # modelos de afuera sin dato: hasta 1M
FRESH = 600                        # s: el servidor puede haber cambiado su contexto
OPENCODE_DEFAULT_OUTPUT = 32_000   # reserva de respuesta de OpenCode si el modelo no dice


class ContextError(Exception):
    pass


def _path() -> Path:
    return settings.data_dir / "context-limits.json"


def load() -> dict:
    try:
        data = json.loads(_path().read_text())
    except (OSError, ValueError):
        data = {}
    data.setdefault("opencode", {})     # "proveedor/modelo" de OpenCode → tokens
    data.setdefault("history", [])
    return data


def _save(data: dict) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    tmp.replace(p)


# ---------------------------------------------------------------- OpenCode

def _host_opencode() -> Path:
    return Path.home() / ".config" / "opencode" / "opencode.json"


def team_opencode_path() -> Path:
    return settings.data_dir / "opencode-team.json"


def opencode_models() -> list[dict]:
    try:
        cfg = json.loads(_host_opencode().read_text())
    except (OSError, ValueError):
        return []
    from .nodes import context_for
    data = load()
    out = []
    for pid, prov in (cfg.get("provider") or {}).items():
        base = str(((prov or {}).get("options") or {}).get("baseURL") or "")
        for mid, m in ((prov or {}).get("models") or {}).items():
            key = f"{pid}/{mid}"
            lim = (m or {}).get("limit") or {}
            original = int(lim.get("context") or 0) or None
            server = context_for(base, mid) if base.startswith("http") else None
            value = data["opencode"].get(key)
            win = value or original or server
            reserve = int(lim.get("output") or 0) or OPENCODE_DEFAULT_OUTPUT
            output = _output_for(reserve, win)
            out.append({"model": key, "key": key, "name": str((m or {}).get("name") or mid), "base_url": base, "output": reserve,
                        "original": original, "server": server, "value": value,
                        "max": server or original or UNKNOWN_MAX,
                        "compact_at": max(0, win - output) if win else None})
    return out


def _output_for(output: int, window: int | None) -> int:
    """Con poca memoria, la reserva para responder no puede comerse la mitad: se achica (mínimo 4K)."""
    if not window:
        return output
    return min(output, max(4096, window // 4))


def write_team_opencode() -> Path | None:
    """Copia de la configuración de OpenCode con los límites elegidos. La usa el trabajador."""
    try:
        cfg = json.loads(_host_opencode().read_text())
    except (OSError, ValueError):
        return None
    from .nodes import context_for
    chosen = load()["opencode"]
    team = copy.deepcopy(cfg)
    rows = [(prov, f"{pid}/{mid}", mid, m) for pid, prov in (team.get("provider") or {}).items()
            for mid, m in ((prov or {}).get("models") or {}).items()]
    for prov, key, mid, m in rows:
        if not isinstance(m, dict):
            continue
        value = chosen.get(key)
        if not value and not (m.get("limit") or {}).get("context"):
            # sin un número OpenCode no resume nunca, y la tarea se corta al llenar el servidor: va el del servidor
            base = str((prov.get("options") or {}).get("baseURL") or "")
            value = context_for(base, mid) if base.startswith("http") else None
        if not value:
            continue
        lim = dict(m.get("limit") or {})
        lim["context"] = int(value)
        lim["output"] = _output_for(int(lim.get("output") or 0) or OPENCODE_DEFAULT_OUTPUT, int(value))
        m["limit"] = lim
    p = team_opencode_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(f".{secrets.token_hex(4)}.tmp")       # propio: dos agentes pueden arrancar en el mismo instante
    tmp.write_text(json.dumps(team, ensure_ascii=False, indent=1))
    tmp.chmod(0o644)
    tmp.replace(p)
    return p


def team_opencode_config() -> Path | None:
    """La copia del equipo, al día con la configuración de OpenCode (si la cambiaste, se vuelve a armar)."""
    p = team_opencode_path()
    host = _host_opencode()
    if not host.is_file():
        return None
    if not p.is_file() or p.stat().st_mtime < max(host.stat().st_mtime, _path_mtime(), time.time() - FRESH):
        return write_team_opencode()
    return p


def _path_mtime() -> float:
    try:
        return _path().stat().st_mtime
    except OSError:
        return 0


# ---------------------------------------------------------------- cambios

def _check(value, top: int) -> int | None:
    if value in (None, "", 0):
        return None
    try:
        v = int(value)
    except (TypeError, ValueError):
        raise ContextError(T("valor inválido")) from None
    if v < MIN_WINDOW:
        raise ContextError(T("el mínimo es {0}K", MIN_WINDOW // 1024))
    if v > top:
        raise ContextError(T("el servidor tiene {0}K por sesión: no se puede pasar de eso", top // 1024))
    return v


def set_limit(model: str, value) -> str:
    """`model` = "proveedor/modelo" de OpenCode. value None = volver al del modelo."""
    data = load()
    row = next((r for r in opencode_models() if r["model"] == model), None)
    if not row:
        raise ContextError(T("OpenCode no tiene ese modelo configurado"))
    v = _check(value, row["max"])
    if v:
        data["opencode"][model] = v
    else:
        data["opencode"].pop(model, None)
    data["history"].append({"at": int(time.time()), "kind": "opencode", "model": model, "value": v})
    data["history"] = data["history"][-200:]
    _save(data)
    write_team_opencode()
    log.info("contexto: %s → %s", model, v or "el del modelo")
    return T("Contexto para programar: {0}. Vale desde la próxima tarea.", _k(v) if v else T("el del servidor"))


def _k(n: int | None) -> str:
    return f"{round(n / 1024)}K" if n else "—"


def mark_server(note: str) -> None:
    """Anota un cambio en el servidor de modelos (cuantización, temperatura…): las estadísticas empiezan un grupo nuevo."""
    data = load()
    data["history"].append({"at": int(time.time()), "kind": "server", "note": (note or "").strip()[:200]})
    data["history"] = data["history"][-200:]
    _save(data)


def server_at(ts: float) -> str:
    """Qué cambio de servidor regía en ese momento ("" = antes de anotar ninguno)."""
    note = ""
    for h in load()["history"]:
        if h["at"] > ts:
            break
        if h.get("kind") == "server":
            note = h.get("note") or "cambio en el servidor"
    return note


def value_at(kind: str, model: str, ts: float) -> int | None:
    """Qué valor había elegido en ese momento (para las estadísticas). None = el del modelo."""
    v = None
    for h in load()["history"]:
        if h["at"] > ts:
            break
        if h["kind"] == kind and h["model"] == model:
            v = h["value"]
    return v


def info() -> dict:
    return {"opencode": opencode_models(), "min": MIN_WINDOW, "step": STEP}
