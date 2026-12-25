"""Modelos que ahora no atienden, y con cuál seguir mientras tanto.

Un modelo puede dejar de servir a mitad de una tarea: se terminó el cupo gratis, la cuenta se quedó sin saldo, el
servicio lo sacó, el servidor de la casa se apagó o quedó cargado con poco contexto. OpenCode no lo dice: reintenta
callado (sin cupo, espera horas) y la tarea parece trabada. Acá se reconoce el rechazo en su registro, el modelo queda
anotado como caído por un rato y se elige otro:
  1. uno de los servidores propios que sirva para programar, primero los que tienen lugar libre;
  2. si era un modelo gratis de OpenCode, otro gratis. El cupo gratis es uno solo para todos: si se terminó, ninguno sirve.
Nunca al revés: el código de un agente que trabaja en la casa no sale a internet sin que lo decida una persona, ni se
pasa solo a un modelo que cobra.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time

from .config import settings
from .i18n import T

log = logging.getLogger("hmi.model_down")

FREE = "opencode/*free*"                # anotación que vale para todos los gratis
REST = {"quota": 3600, "balance": 3600, "context": 600, "down": 600}        # cuánto se lo deja descansar
_QUOTA = re.compile(r"(free )?usage limit|quota|too many requests|rate.?limit|\b429\b|limit reached", re.I)
_BALANCE = re.compile(r"insufficient.{0,20}(balance|credit|fund)|out of credit|billing|payment required|\b402\b", re.I)
_CONTEXT = re.compile(r"exceed_context_size|exceeds the available context|context.?length.?exceeded|maximum context length", re.I)
_DOWN = re.compile(r"upstream request failed|model is unavailable|model.{0,40}not (?:found|loaded)|unable to connect|"
                   r"connection (?:refused|error|reset)|econnrefused|cannot connect|fetch failed|\b50[0234]\b|overloaded|"
                   r"unauthorized|invalid.{0,10}api.?key|\b401\b|\b403\b|no models? loaded", re.I)
_lock = threading.Lock()


def is_free(model: str) -> bool:
    return model.startswith("opencode/") and "free" in model


def kind_of(text: str) -> str:
    """Qué clase de rechazo es ("" = no es del servicio: un error del trabajo, que se corrige trabajando)."""
    for kind, rx in (("context", _CONTEXT), ("balance", _BALANCE), ("quota", _QUOTA), ("down", _DOWN)):
        if rx.search(text or ""):
            return kind
    return ""


def explain(kind: str, model: str, detail: str = "") -> str:
    if kind == "quota":
        return T("se terminó el cupo gratis de OpenCode") if is_free(model) else T("el servicio llegó a su límite de uso")
    if kind == "balance":
        return T("la cuenta del servicio se quedó sin saldo")
    if kind == "context":
        m = re.search(r"\((\d+) tokens\).*?\((\d+) tokens\)", detail)
        return (T("el pedido ocupa {0} tokens y el modelo está cargado con {1}", m[1], m[2]) if m
                else T("el pedido no entra en el contexto del modelo"))
    return T("el modelo no atiende ({0})", detail[:120]) if detail else T("el modelo no atiende")


class Refused:
    """Mira el registro de OpenCode línea por línea y dice cuándo ya no vale la pena esperar: sin cupo o sin saldo, a la
    primera (se queda esperando horas); lo demás puede ser pasajero, a la tercera seguida."""

    TIMES = 3

    def __init__(self):
        self.count, self.why, self.gave_up = 0, "", False

    def __call__(self, line: str) -> bool:
        if line.startswith("{"):                       # un paso del trabajo: el modelo contesta
            self.count = 0
            return False
        if 'message="stream error"' not in line or "small=true" in line:
            return False
        self.count += 1
        if m := re.search(r'error\.error="((?:[^"\\]|\\.)*)', line):
            self.why = m[1].removeprefix("AI_APICallError: ").replace('\\"', '"').strip()[:200]
        self.gave_up = self.count >= self.TIMES or ("usage limit" in self.why.lower() or kind_of(self.why) == "balance")
        return self.gave_up


# ---------------------------------------------------------------- lo anotado

def _path():
    return settings.data_dir / "model-down.json"


def _load() -> dict[str, dict]:
    try:
        d = json.loads(_path().read_text())
    except (OSError, ValueError):
        return {}
    now = time.time()
    return {k: v for k, v in d.items() if isinstance(v, dict) and (v.get("until") or 0) > now} if isinstance(d, dict) else {}


def _save(d: dict) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False))
    tmp.replace(p)


def mark(model: str, kind: str, why: str) -> None:
    key = FREE if kind == "quota" and is_free(model) else model
    with _lock:
        _save({**_load(), key: {"kind": kind, "why": why, "until": time.time() + REST.get(kind, 600)}})
    log.info("modelos: %s no atiende: %s", key, why)


def clear(model: str) -> None:
    """Contestó: deja de estar caído (y si era gratis, hay cupo otra vez)."""
    with _lock:
        d = _load()
        left = {k: v for k, v in d.items() if k != model and not (k == FREE and is_free(model))}
        if left != d:
            _save(left)


def down(model: str) -> dict | None:
    """{"kind", "why", "until"} si está anotado como caído."""
    d = _load()
    return d.get(model) or (d.get(FREE) if is_free(model) else None)


# ---------------------------------------------------------------- con cuál trabajar

def problem(model: str) -> str:
    """Por qué ese modelo no puede trabajar ahora ("" = puede, hasta donde se sabe)."""
    if d := down(model):
        return d["why"]
    from . import nodes
    from .team import provider_urls
    pid, _, name = model.partition("/")
    url = provider_urls().get(pid, "")
    n = nodes.find(url) if url else None
    if n is None:
        return ""
    real = next((m for m in n.models if nodes.same_model(m, name)), name)
    return nodes.cannot_code(n, real)


def _own(free_places: dict[str, int]) -> list[str]:
    from . import nodes
    from .team import opencode_config, provider_urls
    pids = {}
    for pid, url in provider_urls().items():
        try:
            pids.setdefault(nodes.norm_url(url), pid)
        except nodes.NodeError:
            pass
    default = opencode_config().get("model") or ""
    found = []
    for n in nodes.listing():
        if not n.ok or n.url not in pids or nodes.outside(n.url):
            continue
        for m in n.models:
            if nodes.cannot_code(n, m):
                continue
            mid = nodes._opencode_id(pids[n.url], m)
            context = (n.info.get(m) or {}).get("context") or 0
            found.append(((free_places.get(n.url, 1) <= 0, mid != default, -context), mid))
    return [mid for _, mid in sorted(found)]


def substitute(model: str, free_places: dict[str, int] | None = None, tried: set[str] | None = None) -> str:
    """Con qué seguir en lugar de `model` ("" = no hay con qué). free_places: lugares libres por servidor."""
    from . import team
    skip = {model, *(tried or ())}
    own = [m for m in _own(free_places or {}) if m not in skip and not down(m)]
    if own:
        return own[0]
    if is_free(model):
        return next((m for m in team._models_cache[1] if is_free(m) and m not in skip and not down(m)), "")
    return ""
