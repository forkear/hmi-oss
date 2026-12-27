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
from email.utils import parsedate_to_datetime

import httpx

from .config import settings
from .i18n import T

log = logging.getLogger("hmi.model_down")

FREE = "opencode/*free*"                # anotación que vale para todos los gratis
REST = {"quota": 1800, "balance": 3600, "key": 3600, "context": 600, "down": 600}     # sin hora de vuelta: cada cuánto se reintenta
_QUOTA = re.compile(r"(free )?usage limit|quota|too many requests|rate.?limit|\b429\b|limit reached", re.I)
_BALANCE = re.compile(r"insufficient.{0,20}(balance|credit|fund|quota)|out of credit|credit.balance|spend(ing)?.{0,3}(cap|limit)|"
                      r"organization_usage_limit|billing|payment required|\b402\b", re.I)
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
        return T("la cuenta del servicio se quedó sin saldo o llegó a su tope de gasto")
    if kind == "key":
        return T("el servicio rechaza la clave de la cuenta")
    if kind == "context":
        m = re.search(r"\((\d+) tokens\).*?\((\d+) tokens\)", detail)
        return (T("el pedido ocupa {0} tokens y el modelo está cargado con {1}", m[1], m[2]) if m
                else T("el pedido no entra en el contexto del modelo"))
    return T("el modelo no atiende ({0})", detail[:120]) if detail else T("el modelo no atiende")


def _when(until: float) -> str:
    t = time.localtime(until)
    if t[:3] == time.localtime()[:3]:
        return T("vuelve cerca de las {0}", time.strftime("%H:%M", t))
    return T("vuelve el {0} cerca de las {1}", time.strftime("%d/%m", t), time.strftime("%H:%M", t))


# ---------------------------------------------------------------- preguntarle al servicio
# OpenCode muestra el error pero no la hora en que se renueva el cupo, que viene en la respuesta (retry-after). Ante un
# rechazo, la HMI hace un pedido mínimo por su cuenta y la lee. Así no hay que conocer las reglas de cada empresa.

SERVICES = {
    "opencode": "https://opencode.ai/zen/v1", "openrouter": "https://openrouter.ai/api/v1", "deepseek": "https://api.deepseek.com/v1",
    "openai": "https://api.openai.com/v1", "groq": "https://api.groq.com/openai/v1", "mistral": "https://api.mistral.ai/v1",
    "xai": "https://api.x.ai/v1", "google": "https://generativelanguage.googleapis.com/v1beta/openai",
    "anthropic": "https://api.anthropic.com/v1",
}
BRIEF = 180                             # hasta tantos segundos conviene esperar en vez de cambiar de modelo
_UNITS = {"ms": 0.001, "s": 1, "m": 60, "h": 3600}


def _wait(headers, body: str) -> float | None:
    """En cuántos segundos dice el servicio que se puede volver (None = no lo dice)."""
    try:
        if v := headers.get("retry-after-ms"):
            return float(v) / 1000
        if v := headers.get("retry-after"):
            return float(v) if re.fullmatch(r"[\d.]+", v) else max(0.0, parsedate_to_datetime(v).timestamp() - time.time())
    except (TypeError, ValueError):
        pass
    m = re.search(r'(?:try again in|retry in|"retryDelay":\s*")\s*((?:[\d.]+\s*(?:ms|h|m|s))+)', body, re.I)
    return sum(float(n) * _UNITS[u.lower()] for n, u in re.findall(r"([\d.]+)\s*(ms|h|m|s)", m[1], re.I)) if m else None


def _ask(model: str) -> tuple[int, float | None, str] | None:
    """(código, espera, texto) de un pedido mínimo a ese servicio; None si no se le puede preguntar. La clave viaja solo
    a la dirección de su propio servicio."""
    from .nodes import find, outside
    from .team import _auth, provider_urls
    pid, _, name = model.partition("/")
    url, key = provider_urls().get(pid, ""), ""
    if url:
        if not outside(url):
            return None
        key = getattr(find(url), "key", "") or ""
    elif pid in SERVICES:
        url, key = SERVICES[pid], str((_auth().get(pid) or {}).get("key") or ("public" if is_free(model) else ""))
    if not url or not key:
        return None
    ask = {"model": name, "messages": [{"role": "user", "content": "hola"}],
           "max_completion_tokens" if pid == "openai" else "max_tokens": 16}
    path, headers = "/chat/completions", {"Authorization": f"Bearer {key}"}
    if pid == "anthropic":
        path, headers = "/messages", {"x-api-key": key, "anthropic-version": "2023-06-01"}
    try:
        r = httpx.post(url.rstrip("/") + path, json=ask, headers=headers, timeout=12)
    except httpx.HTTPError:
        return None
    return r.status_code, _wait(r.headers, r.text), r.text[:2000]


def verdict(model: str, kind: str, detail: str = "") -> dict:
    """Qué pasa de verdad con ese modelo: {"kind", "why", "until"}. kind "brief": pasajero, se espera hasta `until`."""
    now = time.time()
    got = _ask(model) if kind in ("quota", "balance", "down") else None
    if got:
        code, wait, text = got
        if code < 300:
            return {"kind": "brief", "why": "", "until": now + 5}
        if _BALANCE.search(text) and not (code == 429 and wait):         # con hora de vuelta no es falta de saldo
            kind = "balance"
        elif code in (401, 403):
            kind = "key"
        elif code == 429:
            if wait is not None and wait <= BRIEF:
                return {"kind": "brief", "why": "", "until": now + max(wait, 1)}
            kind = "quota"
            if wait:
                until = now + min(wait, 31 * 86400)
                return {"kind": kind, "why": f"{explain(kind, model)}; {_when(until)}", "until": until}
    return {"kind": kind, "why": explain(kind, model, detail), "until": now + REST.get(kind, 600)}


class Refused:
    """Mira el registro de OpenCode línea por línea y dice cuándo ya no vale la pena esperar: sin cupo o sin saldo, a la
    primera (se queda esperando horas); lo demás puede ser pasajero, a la tercera seguida. Con `model`, ante un límite
    le pregunta al servicio: si se levanta enseguida, deja que OpenCode espere."""

    TIMES = 3

    def __init__(self, model: str = ""):
        self.model, self.count, self.why, self.gave_up, self.verdict = model, 0, "", False, None

    def __call__(self, line: str) -> bool:
        if line.startswith("{"):                       # un paso del trabajo: el modelo contesta
            self.count = 0
            return False
        if 'message="stream error"' not in line or "small=true" in line:
            return False
        self.count += 1
        if m := re.search(r'error\.error="((?:[^"\\]|\\.)*)', line):
            self.why = m[1].removeprefix("AI_APICallError: ").replace('\\"', '"').strip()[:200]
        kind = kind_of(self.why)
        if self.model and kind in ("quota", "balance"):
            self.verdict = verdict(self.model, kind, self.why)
            self.gave_up = self.verdict["kind"] != "brief" or self.count >= self.TIMES
        else:
            self.gave_up = self.count >= self.TIMES or "usage limit" in self.why.lower() or kind == "balance"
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


def _keys(model: str) -> list[str]:
    """Las anotaciones que lo alcanzan: la suya y la de todos los que comparten su cupo o su cuenta."""
    return [model, FREE if is_free(model) else model.partition("/")[0] + "/*"]


def mark(model: str, kind: str, why: str, until: float = 0) -> None:
    if kind == "limit":                       # el tope se vuelve a calcular cada vez: si lo suben, vale enseguida
        return
    whole = kind == "quota" if is_free(model) else kind in ("balance", "key")          # el cupo gratis o la cuenta son de todos
    key = _keys(model)[1 if whole else 0]
    with _lock:
        _save({**_load(), key: {"kind": kind, "why": why, "until": until or time.time() + REST.get(kind, 600)}})
    log.info("modelos: %s no atiende: %s", key, why)


def clear(model: str) -> None:
    """Contestó: deja de estar caído (y los que comparten su cupo o su cuenta, también)."""
    with _lock:
        d = _load()
        left = {k: v for k, v in d.items() if k not in _keys(model)}
        if left != d:
            _save(left)


def down(model: str) -> dict | None:
    """{"kind", "why", "until"} si está anotado como caído."""
    from . import services
    d = _load()
    return next((d[k] for k in _keys(model) if k in d), None) or services.over(model)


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
    real = next((m for m in n.models if nodes.same_model(m, name)), "")
    if n.ok and n.models and not real and n.kind in ("ollama", "lmstudio") and len(n.models) < 60:      # los demás atienden con cualquier nombre
        return T("ese modelo ya no está en {0}", n.name)
    return nodes.cannot_code(n, real or name)


OVERHEAD = 9000             # tokens que OpenCode suma a cualquier pedido: sus instrucciones y las herramientas


def too_big(model: str, text: str) -> str:
    """Por qué ese pedido no entra en el modelo ("" = entra, o no se sabe cuánto contexto tiene)."""
    from . import nodes
    from .team import provider_urls
    pid, _, name = model.partition("/")
    url = provider_urls().get(pid, "")
    n = nodes.find(url) if url else None
    if n is None or not n.ok:
        return ""
    room = next((i.get("context") for m, i in n.info.items() if nodes.same_model(m, name)), None) or n.context or 0
    need = OVERHEAD + len(text) // 4                     # de menos antes que de más: si entra justo, que lo intente
    return T("el pedido ocupa unos {0} mil tokens y el modelo está cargado con {1} mil", round(need / 1000), round(room / 1000)) if room and need > room else ""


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
