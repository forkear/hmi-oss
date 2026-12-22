"""Memoria de trabajo (contexto) de los subagentes y de OpenCode, por modelo: los sliders de "Ajustes del equipo".

Por qué importa: con un modelo local chico, pasados los ~50-90 mil tokens de conversación empieza a repetir el
mismo paso (los bucles). Lo que se elige acá es cuánta memoria cree tener cada uno, y de eso depende cuándo
resume (compacta) la charla:

  - Subagentes (Hermes): `model.context_length` en el config.yaml de cada subagente que usa ese modelo. Hermes
    compacta al 75 % (con ventanas de menos de 512K no deja hacerlo antes). Sin valor, usa lo que informa el
    servidor (en llama.cpp, el contexto de cada sesión/slot).
  - OpenCode: `limit.context` del modelo, en una copia de la configuración de OpenCode solo para el equipo
    (data/opencode-team.json; la tuya, ~/.config/opencode/opencode.json, no se toca). OpenCode compacta cuando
    lo que queda libre es menos que su reserva para responder (`limit.output`).

Cada cambio queda en un historial con la fecha: las estadísticas comparan cómo anduvieron las tareas con cada valor.
"""

from __future__ import annotations

import copy
import json
import logging
import time
from pathlib import Path

import yaml

from .i18n import T
from .config import settings

log = logging.getLogger("hmi.context")

MIN_WINDOW = 16 * 1024
STEP = 4 * 1024
UNKNOWN_MAX = 1024 * 1024          # modelos de afuera sin dato: hasta 1M
HERMES_COMPACT = 0.75              # Hermes: compacta al 75 % en ventanas < 512K
HERMES_SMALL = 512_000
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
    data.setdefault("agents", {})       # modelo de Hermes → tokens
    data.setdefault("opencode", {})     # "proveedor/modelo" de OpenCode → tokens
    data.setdefault("history", [])
    return data


def _save(data: dict) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    tmp.replace(p)


# ---------------------------------------------------------------- lo que tiene el servidor

def server_window(base_url: str) -> int | None:
    """Contexto por sesión del servidor de esa dirección, sea del tipo que sea (ver nodes.py). None si no se sabe."""
    if not str(base_url or "").startswith("http"):
        return None
    from .nodes import context_for
    return context_for(base_url)


# ---------------------------------------------------------------- subagentes (Hermes)

def _subagents() -> list[tuple[str, Path, dict]]:
    from .team_actions import existing_profiles, profile_dir
    out = []
    for name in sorted(existing_profiles()):
        prof = profile_dir(name)
        try:
            cfg = yaml.safe_load((prof / "config.yaml").read_text()) or {}
        except (OSError, yaml.YAMLError):
            continue
        out.append((name, prof, cfg))
    return out


def _agent_key(cfg: dict) -> str:
    """Nodo + modelo de un subagente: dos nodos con el mismo modelo no comparten la memoria elegida."""
    from .nodes import key_for
    m = cfg.get("model") or {}
    model = str(m.get("default") or "")
    return key_for(str(m.get("base_url") or ""), model) if model else ""


def agent_models() -> list[dict]:
    """Un renglón por nodo + modelo que usan los subagentes."""
    by: dict[str, dict] = {}
    for name, _, cfg in _subagents():
        key = _agent_key(cfg)
        if not key:
            continue
        m = cfg.get("model") or {}
        row = by.setdefault(key, {"key": key, "model": str(m.get("default") or ""), "base_url": str(m.get("base_url") or ""),
                                  "agents": []})
        row["agents"].append(name)
    data = load()
    out = []
    for key, row in by.items():
        server = server_window(row["base_url"])
        value = data["agents"].get(key)
        win = value or server
        out.append({**row, "server": server, "value": value, "max": server or UNKNOWN_MAX,
                    "compact_at": int(win * HERMES_COMPACT) if win and win < HERMES_SMALL else None})
    return out


def agent_window(key: str) -> int | None:
    """La memoria con la que trabaja un subagente en ese nodo + modelo (la elegida, o la del servidor)."""
    for row in agent_models():
        if row["key"] == key:
            return row["value"] or row["server"]
    return None


def _apply_agent(prof: Path, cfg: dict, value: int | None) -> bool:
    m = dict(cfg.get("model") or {})
    if (m.get("context_length") or None) == value:
        return False
    if value:
        m["context_length"] = int(value)
    else:
        m.pop("context_length", None)
    cfg["model"] = m
    path = prof / "config.yaml"
    tmp = path.with_suffix(".yaml.tmp")
    tmp.write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False))
    tmp.chmod(path.stat().st_mode & 0o777)
    tmp.replace(path)
    return True


def apply_profile(name: str) -> None:
    """A un subagente nuevo (o que cambió de modelo) le aplica lo elegido para su modelo."""
    data = load()
    for n, prof, cfg in _subagents():
        if n == name:
            _apply_agent(prof, cfg, data["agents"].get(_agent_key(cfg)))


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
    data = load()
    out = []
    for pid, prov in (cfg.get("provider") or {}).items():
        base = str(((prov or {}).get("options") or {}).get("baseURL") or "")
        for mid, m in ((prov or {}).get("models") or {}).items():
            key = f"{pid}/{mid}"
            lim = (m or {}).get("limit") or {}
            original = int(lim.get("context") or 0) or None
            server = server_window(base)
            value = data["opencode"].get(key)
            win = value or original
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
    """Copia de la configuración de OpenCode con los límites elegidos. La usan `equipo programar` y `equipo revisar`."""
    try:
        cfg = json.loads(_host_opencode().read_text())
    except (OSError, ValueError):
        return None
    data = load()
    team = copy.deepcopy(cfg)
    for key, value in data["opencode"].items():
        pid, _, mid = key.partition("/")
        m = (((team.get("provider") or {}).get(pid) or {}).get("models") or {}).get(mid)
        if not isinstance(m, dict) or not value:
            continue
        lim = dict(m.get("limit") or {})
        lim["context"] = int(value)
        lim["output"] = _output_for(int(lim.get("output") or 0) or OPENCODE_DEFAULT_OUTPUT, int(value))
        m["limit"] = lim
    p = team_opencode_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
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
    if not p.is_file() or p.stat().st_mtime < host.stat().st_mtime or p.stat().st_mtime < _path_mtime():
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


def set_limit(kind: str, model: str, value) -> str:
    """kind "agents" (`model` = nodo::modelo, ver nodes.key_for) u "opencode" ("proveedor/modelo").
    value None = volver al del modelo."""
    data = load()
    if kind == "agents":
        row = next((r for r in agent_models() if r["key"] == model), None)
        if not row:
            raise ContextError(T("ningún subagente usa ese modelo en ese servidor"))
        v = _check(value, row["max"])
        changed = 0
        for name, prof, cfg in _subagents():
            if _agent_key(cfg) == model:
                changed += _apply_agent(prof, cfg, v)
        who = ", ".join(row["agents"])
    elif kind == "opencode":
        row = next((r for r in opencode_models() if r["model"] == model), None)
        if not row:
            raise ContextError(T("OpenCode no tiene ese modelo configurado"))
        v = _check(value, row["max"])
        who = "OpenCode"
    else:
        raise ContextError(T("tipo desconocido"))
    if v:
        data[kind][model] = v
    else:
        data[kind].pop(model, None)
    data["history"].append({"at": int(time.time()), "kind": kind, "model": model, "value": v})
    data["history"] = data["history"][-200:]
    _save(data)
    if kind == "opencode":
        write_team_opencode()
    log.info("contexto: %s %s → %s", kind, model, v or "el del modelo")
    return T("Memoria de {0}: {1}. Vale desde la próxima tarea.", who, _k(v) if v else T("la del modelo"))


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
    return {"agents": agent_models(), "opencode": opencode_models(), "min": MIN_WINDOW, "step": STEP,
            "compact_ratio": HERMES_COMPACT}
