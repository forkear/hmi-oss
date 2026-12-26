"""Cuánto piensa cada agente antes de contestar.

Cada modelo acepta niveles distintos, y pedirle uno que no conoce puede dar error. Por eso se ofrecen solo los que se
sabe que acepta:
  - llama.cpp: los dice la plantilla del modelo (/props → chat_template);
  - Ollama: si el modelo piensa (`capabilities`), se le puede pedir que no lo haga;
  - modelos de internet: los niveles que informa OpenCode (`opencode models --verbose`, «variants»);
  - el resto: no se sabe, queda como viene.
El nivel elegido vive en la ficha del agente (effort.json). Si después cambia a un modelo que no lo acepta, trabaja
en Normal: nunca se manda un nivel dudoso.
"""

from __future__ import annotations

import json
import logging
import re
import time

import httpx

from .i18n import T

log = logging.getLogger("hmi.effort")

FILE = "effort.json"
CUTS, LEARNED = "effort-cuts.json", 30 * 86400      # se olvida al mes: el modelo o las tareas pueden haber cambiado
ORDER = ["off", "minimal", "low", "medium", "high", "xhigh", "max"]
LABELS = {"off": "Sin pensar", "minimal": "Mínimo", "low": "Poco", "medium": "Medio", "high": "Mucho", "xhigh": "Muchísimo", "max": "Máximo"}
_ALIAS = {"none": "off"}
CACHE = 600
_cache: dict[str, tuple[float, dict]] = {}


class EffortError(Exception):
    pass


def from_template(template: str) -> dict:
    """Niveles que acepta una plantilla de llama.cpp: {"levels": {nivel: opciones}, "default": nivel que usa sola}."""
    levels: dict[str, dict] = {}
    if "reasoning_effort" in template:
        m = re.search(r"reasoning_effort\s+not\s+in\s*[(\[]([^)\]]*)[)\]]", template)
        names = re.findall(r"['\"](\w+)['\"]", m[1]) if m else ["low", "medium", "high"]
        for n in names:
            lv = _ALIAS.get(n, n)
            if lv in ORDER:
                levels[lv] = {"chat_template_kwargs": {"reasoning_effort": n}}
    if "enable_thinking" in template:         # así y no reasoning_effort=off: llama.cpp suma enable_thinking=true y se contradicen
        levels["off"] = {"chat_template_kwargs": {"enable_thinking": False}}
    m = re.search(r"reasoning_effort\s+if\s+reasoning_effort\s+is\s+(?:not\s+none|defined)\s+else\s+['\"](\w+)['\"]", template)
    return {"levels": levels, "default": _ALIAS.get(m[1], m[1]) if m else ""}


def _local(url: str, model: str) -> dict:
    """Pregunta al servidor de la red (llama.cpp u Ollama)."""
    from .nodes import _client, _get, _post, base_of, listing, norm_url
    key = next((n.key for n in listing() if norm_url(n.url) == norm_url(url)), "")
    with _client(key) as c:
        props = _get(c, f"{base_of(url)}/props")
        if isinstance(props, dict) and props.get("chat_template"):
            return from_template(str(props["chat_template"]))
        show = _post(c, f"{base_of(url)}/api/show", {"model": model})
    if isinstance(show, dict) and "thinking" in (show.get("capabilities") or []):
        return {"levels": {"off": {"reasoningEffort": "none"}}, "default": ""}
    return {"levels": {}, "default": ""}


def _try(model: str, opts: dict) -> None:
    """Le hace al servidor de la red un pedido mínimo con ese nivel: si lo rechaza, no se guarda."""
    from .nodes import _client, listing, norm_url
    from .team import provider_urls
    pid, _, name = model.partition("/")
    url = provider_urls().get(pid)
    if not url:
        return
    key = next((n.key for n in listing() if norm_url(n.url) == norm_url(url)), "")
    body = {"model": name, "max_tokens": 1, "messages": [{"role": "user", "content": "hola"}],
            **{("reasoning_effort" if k == "reasoningEffort" else k): v for k, v in opts.items()}}
    try:
        with _client(key) as c:
            r = c.post(f"{norm_url(url)}/chat/completions", json=body, timeout=60)
    except httpx.HTTPError:
        raise EffortError(T("su servidor no responde: probá de nuevo cuando esté libre")) from None
    if r.status_code != 200:
        log.warning("esfuerzo: %s rechazó %s: %s", model, opts, r.text[:300])
        raise EffortError(T("el servidor rechazó ese nivel, así que lo dejé como estaba"))


def parse_variants(text: str) -> dict[str, list[str]]:
    """`opencode models --verbose` → {proveedor/modelo: [variantes]}."""
    out: dict[str, list[str]] = {}
    dec, i = json.JSONDecoder(), 0
    for m in re.finditer(r"^(\S+/\S+)\s*\n(?=\{)", text, re.M):
        if m.start() < i:
            continue
        try:
            d, i = dec.raw_decode(text, m.end())
        except ValueError:
            continue
        out[m[1]] = [str(k) for k in (d.get("variants") or {})]
    return out


def _internet(model: str) -> dict:
    """Los niveles de un modelo de internet. OpenCode los trae en su catálogo: se consulta una vez por proveedor."""
    import asyncio
    from .team import _opencode_cmd
    pid = model.split("/", 1)[0]
    code, out = asyncio.run(_opencode_cmd(["models", pid, "--verbose"], 60))
    found = parse_variants(out) if code == 0 else {}
    now = time.time()
    for name, variants in found.items():
        levels = {_ALIAS.get(v, v): {"variant": v} for v in variants if _ALIAS.get(v, v) in ORDER}
        _cache[name] = (now, {"levels": levels, "default": ""})
    return _cache.get(model, (0, {"levels": {}, "default": ""}))[1]


def known(model: str) -> dict:
    """Niveles de ese modelo de OpenCode («proveedor/modelo»). Bloqueante: va en un hilo."""
    hit = _cache.get(model)
    if hit and time.time() - hit[0] < CACHE:
        return hit[1]
    from .team import provider_urls
    pid, _, name = model.partition("/")
    url = provider_urls().get(pid)
    try:
        info = _local(url, name) if url else _internet(model)
    except (httpx.HTTPError, OSError, ValueError, RuntimeError) as e:
        log.info("esfuerzo: no pude consultar %s: %s", model, e)
        info = {"levels": {}, "default": ""}
    _cache[model] = (time.time(), info)
    return info


def options(model: str) -> list[dict]:
    """Lo que se puede elegir, de menos a más. «Normal» (como viene el modelo) está siempre."""
    info = known(model) if model else {"levels": {}, "default": ""}
    dflt = info["default"]
    out = [{"id": lv, "label": LABELS[lv]} for lv in ORDER if lv in info["levels"] and lv != dflt]
    normal = {"id": "", "label": "Normal", "same": LABELS.get(dflt, "")}
    at = next((i for i, o in enumerate(out) if ORDER.index(o["id"]) > ORDER.index(dflt)), len(out)) if dflt in ORDER \
        else (1 if out and out[0]["id"] == "off" else 0)
    return out[:at] + [normal] + out[at:]


def chosen(agent: str) -> str:
    from .team_actions import profile_dir
    try:
        lv = json.loads((profile_dir(agent) / FILE).read_text()).get("level")
    except (OSError, ValueError, AttributeError):
        return ""
    return lv if lv in ORDER else ""


def choose(agent: str, level: str) -> str:
    from .team_actions import check_name, existing_profiles, profile_dir
    from .worker import model_for
    agent = check_name(agent)
    if agent not in existing_profiles():
        raise EffortError(T("ese subagente no existe"))
    if level:
        model = model_for(agent)
        opts = known(model)["levels"].get(level)
        if not opts:
            raise EffortError(T("su modelo no acepta ese nivel"))
        _try(model, opts)
    path = profile_dir(agent) / FILE
    if level:
        path.write_text(json.dumps({"level": level}))
    else:
        path.unlink(missing_ok=True)
    log.info("equipo: %s piensa: %s", agent, LABELS.get(level, "normal"))
    return LABELS.get(level, "Normal")


def less(agent: str, model: str, now: str = "") -> str:
    """El nivel para pensar menos que ahora: "low" si lo hay, después el más bajo que acepte ("" = no hay menos)."""
    k = known(model) if model else {"levels": {}, "default": ""}
    now = now or chosen(agent) or k.get("default") or ""
    top = ORDER.index(now) if now in ORDER else len(ORDER)
    under = [lv for lv in ORDER if lv in k["levels"] and ORDER.index(lv) < top]
    return "low" if "low" in under else under[0] if under else ""


def least(agent: str, model: str) -> str:
    """El nivel más bajo que acepta su modelo, si la persona no eligió uno ("" = queda como está)."""
    if chosen(agent) or not model:
        return ""
    return next((lv for lv in ORDER if lv in known(model)["levels"]), "")


def _cuts() -> dict:
    from .config import settings
    try:
        d = json.loads((settings.data_dir / CUTS).read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def learn(model: str, kind: str, level: str) -> None:
    """Con ese modelo y ese tipo de proyecto la respuesta se cortó pensando: la próxima tarea ya arranca con este nivel."""
    from .config import settings
    d = {k: v for k, v in _cuts().items() if time.time() - v.get("at", 0) < LEARNED}
    d[f"{model} {kind}"] = {"level": level, "at": int(time.time())}
    tmp = settings.data_dir / f"{CUTS}.tmp"
    tmp.write_text(json.dumps(d))
    tmp.replace(settings.data_dir / CUTS)


def learned(agent: str, model: str, kind: str) -> str:
    """El nivel que se aprendió, si la persona no eligió uno ("" = como viene)."""
    got = _cuts().get(f"{model} {kind}") or {}
    if chosen(agent) or not got or time.time() - got.get("at", 0) > LEARNED:
        return ""
    return got.get("level", "") if got.get("level") in known(model)["levels"] else ""


def for_run(agent: str, model: str, instead: str = "") -> tuple[str, dict, str]:
    """Para una corrida de OpenCode: (nivel que se aplica, configuración que se suma, variante a pedir). instead: otro
    nivel solo para esta tarea (ver less)."""
    level = instead or chosen(agent)
    opts = known(model)["levels"].get(level) if level and model else None
    if not opts:
        return "", {}, ""
    if "variant" in opts:
        return level, {}, opts["variant"]
    pid, _, name = model.partition("/")
    return level, {"provider": {pid: {"models": {name: {"options": opts}}}}}, ""
