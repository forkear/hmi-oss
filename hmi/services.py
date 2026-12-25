"""Servicios de modelos en internet: cuánto se gastó hoy y este mes, cuánto queda (si el servicio lo dice) y el tope por
día que una persona les pone.

  - El gasto es el de la HMI (usage.py): no el de la cuenta, que se puede usar también en otro lado.
  - El saldo se consulta solo donde el servicio lo informa (DeepSeek, OpenRouter). En los demás no se inventa nada.
  - El tope se mira antes de cada tarea y mientras trabaja: al llegar, el agente sigue con otro modelo, igual que cuando
    se termina un cupo (model_down.py), hasta la medianoche. No frena las charlas con el agente principal.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import threading
import time

import httpx

from .config import settings
from .i18n import T

log = logging.getLogger("hmi.services")

FREE = "opencode-free"
UNITS = ("tokens", "usd")
CACHE = 300                         # el saldo se vuelve a consultar cada tanto
_lock = threading.Lock()
_left: dict[str, tuple[float, str]] = {}
_spent: tuple[float, dict] = (0.0, {})


class ServiceError(Exception):
    pass


def service_of(model: str, urls: dict[str, str] | None = None) -> str:
    """El servicio de un modelo de OpenCode ("" = está en la casa)."""
    from .model_down import is_free
    from .nodes import outside
    from .team import provider_urls
    if is_free(model):
        return FREE
    pid = model.partition("/")[0]
    url = (provider_urls() if urls is None else urls).get(pid, "")
    return "" if url and not outside(url) else pid


# ---------------------------------------------------------------- lo gastado

def _midnight(days: int = 0) -> float:
    return dt.datetime.combine(dt.date.today() + dt.timedelta(days=days), dt.time()).timestamp()


def spent(fresh: float = 20) -> dict[str, dict]:
    """{servicio: {"today": {"tokens", "usd"}, "month": {...}}}. Tokens: lo nuevo que leyó más lo que escribió."""
    global _spent
    if time.time() - _spent[0] < fresh and _spent[1].get("day") == _midnight():
        return _spent[1]["by"]
    from . import usage
    from .team import provider_urls
    usage.sync()
    today, month = _midnight(), dt.datetime.combine(dt.date.today().replace(day=1), dt.time()).timestamp()
    with usage._lock, usage._db() as con:
        rows = con.execute("SELECT model, at >= ? AS hoy, SUM(input + output) AS tokens, SUM(cost) AS usd FROM uso WHERE at >= ? "
                           "GROUP BY 1, 2", (today, month)).fetchall()
    urls, by = provider_urls(), {}
    for r in rows:
        sid = service_of(r["model"], urls) if "/" in r["model"] else ""
        if not sid:
            continue
        d = by.setdefault(sid, {k: {"tokens": 0, "usd": 0.0} for k in ("today", "month")})
        for k in ("today", "month") if r["hoy"] else ("month",):
            d[k]["tokens"] += r["tokens"] or 0
            d[k]["usd"] += r["usd"] or 0
    _spent = (time.time(), {"day": today, "by": by})
    return by


# ---------------------------------------------------------------- el tope por día

def _path():
    return settings.data_dir / "service-limits.json"


def limits() -> dict[str, dict]:
    try:
        d = json.loads(_path().read_text())
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in d.items() if isinstance(v, dict) and v.get("unit") in UNITS and (v.get("value") or 0) > 0} if isinstance(d, dict) else {}


def set_limit(sid: str, unit: str, value) -> None:
    """value 0 o vacío: sin tope."""
    if sid not in known():
        raise ServiceError(T("ese servicio no está en la lista"))
    try:
        v = float(value or 0)
    except (TypeError, ValueError):
        raise ServiceError(T("el tope tiene que ser un número")) from None
    if unit not in UNITS or not 0 <= v <= 1e12:                  # deja afuera también nan e infinito
        raise ServiceError(T("el tope tiene que ser un número"))
    with _lock:
        d = limits()
        d.pop(sid, None)
        if v:
            d[sid] = {"unit": unit, "value": v if unit == "usd" else max(1, int(v))}
        p = _path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(d))
        tmp.replace(p)
    log.info("servicios: tope de %s: %s %s", sid, v or "ninguno", unit if v else "")


def _amount(unit: str, value: float) -> str:
    return f"US$ {value:.2f}" if unit == "usd" else T("{0} tokens", f"{int(value):,}".replace(",", "."))


def over(model: str) -> dict | None:
    """{"kind", "why", "until"} si el servicio de ese modelo ya llegó a su tope de hoy."""
    caps = limits()
    if not caps:
        return None
    sid = service_of(model)
    cap = caps.get(sid)
    if not cap:
        return None
    used = (spent().get(sid) or {}).get("today", {}).get(cap["unit"], 0)
    if used < cap["value"]:
        return None
    return {"kind": "limit", "why": T("llegó al tope por día que le pusiste ({0})", _amount(cap["unit"], cap["value"])), "until": _midnight(1)}


# ---------------------------------------------------------------- lo que queda, donde el servicio lo dice

def _deepseek(d: dict) -> str:
    out = [f"{'US$' if b.get('currency') == 'USD' else b.get('currency') or ''} {float(b.get('total_balance') or 0):.2f}".strip()
           for b in d.get("balance_infos") or [] if isinstance(b, dict)]
    return T("Saldo: {0}", " + ".join(out)) if out else ""


def _openrouter(d: dict) -> str:
    d = d.get("data") or {}
    if d.get("limit_remaining") is not None:
        return T("A la clave le quedan US$ {0} de su tope", f"{float(d['limit_remaining']):.2f}")
    return T("La clave no tiene tope puesto en OpenRouter") if "usage" in d else ""


BALANCE = {"deepseek": ("https://api.deepseek.com/user/balance", _deepseek), "openrouter": ("https://openrouter.ai/api/v1/key", _openrouter)}


def left(sid: str, refresh: bool = False) -> str:
    """Lo que le queda a la cuenta, en palabras ("" = ese servicio no lo dice o no contestó)."""
    from .team import _auth
    key = str((_auth().get(sid) or {}).get("key") or "")
    if sid not in BALANCE or not key:
        return ""
    hit = _left.get(sid)
    if hit and not refresh and time.time() - hit[0] < CACHE:
        return hit[1]
    url, read = BALANCE[sid]
    try:
        r = httpx.get(url, headers={"Authorization": f"Bearer {key}"}, timeout=8)
        text = read(r.json()) if r.status_code == 200 else ""
        if r.status_code in (401, 403):                      # con esa clave no va a trabajar nadie: que se sepa ya
            from . import model_down
            model_down.mark(f"{sid}/", "key", model_down.explain("key", ""))
    except (httpx.HTTPError, ValueError, TypeError, AttributeError):
        text = ""
    _left[sid] = (time.time(), text)
    return text


# ---------------------------------------------------------------- para la pantalla

def known() -> dict[str, str]:
    """{servicio: nombre}: los gratis, las cuentas con clave y los servidores cargados que están en internet."""
    from .nodes import outside
    from .team import accounts, opencode_config
    out = {FREE: T("Gratis de OpenCode")}
    out.update({a["id"]: a["name"] for a in accounts()})
    out.update({p["id"]: p["name"] for p in opencode_config().get("providers") or [] if p["url"] and outside(p["url"])})
    return out


def listing(refresh: bool = False) -> list[dict]:
    from . import model_down
    by, caps, marks = spent(), limits(), model_down._load()
    none = {"tokens": 0, "usd": 0.0}
    out = []
    for sid, name in known().items():
        s = by.get(sid) or {}
        mark = marks.get(model_down.FREE if sid == FREE else f"{sid}/*")
        cap = caps.get(sid)
        full = bool(cap) and s.get("today", none)[cap["unit"]] >= cap["value"]
        out.append({"id": sid, "name": name, "today": s.get("today", none), "month": s.get("month", none), "limit": cap, "full": full,
                    "left": left(sid, refresh), "trouble": mark["why"] if mark else ""})
    return out
