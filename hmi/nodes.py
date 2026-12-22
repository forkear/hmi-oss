"""Nodos de modelos: los servidores de inferencia que usa la HMI, sea cual sea el hardware o el programa.

Cada nodo es un servidor con API compatible con OpenAI (`…/v1`). Lo que la HMI necesita saber de él no está en esa
API, así que cada tipo de servidor tiene un adaptador que lo averigua a su manera:

  | tipo      | cómo se reconoce            | contexto por sesión            | sesiones      | contar tokens |
  |-----------|-----------------------------|--------------------------------|---------------|---------------|
  | llamacpp  | GET /props                  | /props → n_ctx                 | /slots        | POST /tokenize|
  | ollama    | GET /api/tags               | POST /api/show (num_ctx)       | declarado     | estimado      |
  | lmstudio  | GET /api/v0/models          | loaded_context_length          | declarado     | estimado      |
  | mlx       | /v1/models con owned_by mlx | declarado                      | declarado     | estimado      |
  | openai    | solo /v1/models             | declarado                      | declarado     | estimado      |

"Declarado" = lo pone el usuario al sumar el nodo: `data/nodes.json`. La HMI solo lee lo que informa cada
servidor: nunca instala, configura ni cambia un servidor de modelos (eso es del usuario).
La lista de nodos junta los guardados con los que ya usan Hermes (agente principal y subagentes) y OpenCode.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import httpx

from .i18n import T
from .config import settings

log = logging.getLogger("hmi.nodes")

KINDS = {"llamacpp": "llama.cpp", "ollama": "Ollama", "lmstudio": "LM Studio", "mlx": "MLX", "openai": "Compatible OpenAI"}
CACHE_TTL = 60
CHARS_PER_TOKEN = 3.4
_URL = re.compile(r"^https?://[A-Za-z0-9.\-]+(:\d{1,5})?(/[A-Za-z0-9._~\-/]*)?$")


class NodeError(Exception):
    pass


@dataclass
class Node:
    id: str
    url: str                      # base de la API compatible OpenAI, termina en /v1
    name: str = ""
    kind: str = ""                # llamacpp · ollama · lmstudio · mlx · openai ("" = sin detectar todavía)
    key: str = ""
    source: str = "manual"        # manual · hermes · opencode
    declared: dict = field(default_factory=dict)      # {"context": int, "sessions": int} cuando el servidor no lo dice
    # lo que se averigua al consultarlo
    ok: bool = False
    error: str = ""
    took: float | None = None
    models: list = field(default_factory=list)
    context: int | None = None    # contexto por sesión
    sessions: int | None = None
    busy: int | None = None       # sesiones procesando ahora (si el servidor lo informa)
    tokenize: bool = False        # sabe contar tokens exacto
    vision: list = field(default_factory=list)        # modelos que ven imágenes (si el servidor lo dice, o por el nombre)

    def public(self) -> dict:
        d = asdict(self)
        d.pop("key", None)
        d["kind_label"] = KINDS.get(self.kind, "Sin detectar")
        d["has_key"] = bool(self.key)
        return d


# ---------------------------------------------------------------- direcciones

def norm_url(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    if not _URL.match(url):
        raise NodeError(T("la dirección tiene que ser como http://192.168.1.30:8080/v1"))
    return url if url.endswith("/v1") else f"{url}/v1"


def base_of(url: str) -> str:
    """La raíz del servidor (sin /v1): ahí están /props, /api/tags, etc."""
    return re.sub(r"/v1/?$", "", (url or "").rstrip("/"))


def node_id(url: str) -> str:
    host = re.sub(r"^https?://", "", base_of(url)).lower()
    return re.sub(r"[^a-z0-9]+", "-", host).strip("-")[:60] or "nodo"


def short_model(model: str) -> str:
    """Nombre corto de un modelo: sin carpeta, sin .gguf ni el sufijo de archivo partido."""
    return re.sub(r"-0000\d-of-0000\d$", "", (model or "").rsplit("/", 1)[-1].removesuffix(".gguf"))


# ---------------------------------------------------------------- HTTP (se reemplaza en los tests)

def _client(key: str = "") -> httpx.Client:
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    return httpx.Client(timeout=httpx.Timeout(6, connect=3), headers=headers)


def _get(c: httpx.Client, url: str) -> dict | None:
    try:
        r = c.get(url)
        return r.json() if r.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        return None


def _post(c: httpx.Client, url: str, body: dict) -> dict | None:
    try:
        r = c.post(url, json=body)
        return r.json() if r.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        return None


# ---------------------------------------------------------------- adaptadores

def _detect(c: httpx.Client, node: Node, models_payload: dict) -> str:
    base = base_of(node.url)
    props = _get(c, f"{base}/props")
    if isinstance(props, dict) and ("default_generation_settings" in props or "n_ctx" in props or "build_info" in props):
        return "llamacpp"
    tags = _get(c, f"{base}/api/tags")
    if isinstance(tags, dict) and isinstance(tags.get("models"), list):
        return "ollama"
    lms = _get(c, f"{base}/api/v0/models")
    if isinstance(lms, dict) and isinstance(lms.get("data"), list) and any(
            isinstance(m, dict) and ("state" in m or "max_context_length" in m) for m in lms["data"]):
        return "lmstudio"
    owners = {str(m.get("owned_by") or "").lower() for m in (models_payload.get("data") or []) if isinstance(m, dict)}
    if any("mlx" in o for o in owners):
        return "mlx"
    return "openai"


# Modelos que ven, por el nombre (cuando el servidor no lo informa): Qwen-VL, LLaVA, Gemma 3, MiniCPM-V, Pixtral…
VISION_NAME = re.compile(r"(?:\b|[-_/.])(vl|vlm|vision|llava|bakllava|moondream|pixtral|minicpm-?v|internvl|gemma-?3|"
                         r"llama-?3\.2-?vision|smolvlm|idefics|florence|molmo)(?:\b|[-_/.])", re.I)


def _llamacpp(c: httpx.Client, node: Node) -> None:
    base = base_of(node.url)
    props = _get(c, f"{base}/props") or {}
    if (props.get("modalities") or {}).get("vision"):
        node.vision = list(node.models)
    n = (props.get("default_generation_settings") or {}).get("n_ctx") or props.get("n_ctx")
    node.context = int(n) if n else None
    slots = _get(c, f"{base}/slots")
    if isinstance(slots, list):
        node.sessions = len(slots) or None
        node.busy = sum(1 for s in slots if isinstance(s, dict) and s.get("is_processing"))
    elif props.get("total_slots"):
        node.sessions = int(props["total_slots"])
    node.tokenize = True


def _ollama(c: httpx.Client, node: Node) -> None:
    base = base_of(node.url)
    if not node.models:
        return
    show = _post(c, f"{base}/api/show", {"model": node.models[0]}) or {}
    for i, model in enumerate(node.models[:12]):
        caps = (show if i == 0 else (_post(c, f"{base}/api/show", {"model": model}) or {})).get("capabilities") or []
        if "vision" in caps:
            node.vision.append(model)
    # num_ctx configurado en el modelo (parameters) manda; si no, el máximo del modelo (model_info)
    params = str(show.get("parameters") or "")
    m = re.search(r"num_ctx\s+(\d+)", params)
    if m:
        node.context = int(m.group(1))
    else:
        info = show.get("model_info") or {}
        ctx = next((v for k, v in info.items() if k.endswith(".context_length")), None)
        node.context = int(ctx) if ctx else None


def _lmstudio(c: httpx.Client, node: Node) -> None:
    lms = _get(c, f"{base_of(node.url)}/api/v0/models") or {}
    node.vision = [str(m["id"]) for m in lms.get("data") or [] if isinstance(m, dict) and m.get("type") == "vlm" and m.get("id")]
    for m in lms.get("data") or []:
        if not isinstance(m, dict):
            continue
        if m.get("state") == "loaded" and m.get("loaded_context_length"):
            node.context = int(m["loaded_context_length"])
            return
    first = next((m for m in lms.get("data") or [] if isinstance(m, dict) and m.get("max_context_length")), None)
    node.context = int(first["max_context_length"]) if first else None


ADAPTERS = {"llamacpp": _llamacpp, "ollama": _ollama, "lmstudio": _lmstudio}


def probe(node: Node) -> Node:
    """Consulta el nodo: si responde, qué modelos tiene, de qué tipo es, contexto y sesiones."""
    t0 = time.monotonic()
    with _client(node.key) as c:
        payload = _get(c, f"{node.url}/models")
        node.took = round(time.monotonic() - t0, 2)
        if not isinstance(payload, dict):
            node.ok, node.error = False, T("no responde (o no es una API compatible con OpenAI)")
            return node
        node.ok, node.error = True, ""
        node.models = sorted({str(m.get("id")) for m in payload.get("data") or [] if isinstance(m, dict) and m.get("id")})[:60]
        if not node.kind:
            node.kind = _detect(c, node, payload)
        try:
            ADAPTERS.get(node.kind, lambda c, n: None)(c, node)
        except (ValueError, TypeError) as e:
            log.info("nodos: %s no informó bien sus datos (%s)", node.url, e)
    node.vision = sorted(set(node.vision) | {m for m in node.models if VISION_NAME.search(m)})
    # lo declarado completa (o corrige) lo que el servidor no dice
    if node.declared.get("context"):
        node.context = node.context or int(node.declared["context"])
    if node.declared.get("sessions"):
        node.sessions = node.sessions or int(node.declared["sessions"])
    return node


# ---------------------------------------------------------------- la lista

def _path() -> Path:
    return settings.data_dir / "nodes.json"


def _saved() -> list[dict]:
    try:
        return list((json.loads(_path().read_text()) or {}).get("nodes") or [])
    except (OSError, ValueError):
        return []


def _save(nodes: list[dict]) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"nodes": nodes}, ensure_ascii=False, indent=1))
    tmp.chmod(0o600)                                  # puede tener claves
    tmp.replace(p)


def _discovered() -> list[Node]:
    """Los servidores que ya usan Hermes (principal y subagentes) y OpenCode."""
    import yaml
    out: list[Node] = []
    # los de OpenCode no: su servidor sale de su modelo para programar (que ya está entre los de OpenCode)
    homes = ([settings.hermes_home] + sorted((settings.hermes_home / "profiles").glob("*"))
             if (settings.hermes_home / "profiles").is_dir() else [settings.hermes_home])
    for home in homes:
        try:
            m = (yaml.safe_load((home / "config.yaml").read_text()) or {}).get("model") or {}
        except (OSError, yaml.YAMLError):
            continue
        if str(m.get("base_url") or "").startswith("http"):
            try:
                out.append(Node(id="", url=norm_url(str(m["base_url"])), source="hermes"))
            except NodeError:
                pass
    try:
        from .team import opencode_path
        for pid, prov in ((json.loads(opencode_path().read_text()).get("provider") or {}).items()):
            url = str(((prov or {}).get("options") or {}).get("baseURL") or "")
            if url.startswith("http"):
                try:
                    out.append(Node(id="", url=norm_url(url), name=str((prov or {}).get("name") or pid), source="opencode",
                                    key=str(((prov or {}).get("options") or {}).get("apiKey") or "")))
                except NodeError:
                    pass
    except Exception:  # noqa: BLE001 — sin OpenCode, solo los de Hermes
        pass
    return out


_cache: dict[str, tuple[float, Node]] = {}


def listing(refresh: bool = False) -> list[Node]:
    """Todos los nodos, consultados (cada uno con 60 s de memoria). Sin repetir la misma dirección."""
    by_url: dict[str, Node] = {}
    for d in _saved():
        n = Node(**{k: v for k, v in d.items() if k in ("id", "url", "name", "kind", "key", "declared")}, source="manual")
        by_url[n.url] = n
    for n in _discovered():
        if n.url not in by_url:
            by_url[n.url] = n
        elif not by_url[n.url].key and n.key:
            by_url[n.url].key = n.key
    out = []
    for url, n in by_url.items():
        n.id = n.id or node_id(url)
        n.name = n.name or re.sub(r"^https?://", "", base_of(url))
        hit = _cache.get(url)
        if hit and not refresh and time.time() - hit[0] < CACHE_TTL and hit[1].declared == n.declared:
            out.append(hit[1])
            continue
        probe(n)
        _cache[url] = (time.time(), n)
        out.append(n)
    return out


def find(url: str) -> Node | None:
    try:
        url = norm_url(url)
    except NodeError:
        return None
    return next((n for n in listing() if n.url == url), None)


def add(url: str, name: str = "", key: str = "", declared: dict | None = None) -> Node:
    url = norm_url(url)
    node = probe(Node(id=node_id(url), url=url, name=(name or "").strip()[:60], key=key, declared=_clean(declared)))
    if not node.ok:
        raise NodeError(T("el servidor {0} {1}", url, node.error))
    saved = [d for d in _saved() if d.get("url") != url]
    saved.append({"id": node.id, "url": url, "name": node.name, "kind": node.kind, "key": key, "declared": node.declared})
    _save(saved)
    _cache.pop(url, None)
    log.info("nodos: sumé %s (%s, %s)", url, node.kind, ", ".join(node.models[:3]))
    return node


def declare(url: str, context: int | None = None, sessions: int | None = None) -> Node:
    """Anota lo que el servidor no informa (contexto por sesión, sesiones)."""
    url = norm_url(url)
    saved = _saved()
    entry = next((d for d in saved if d.get("url") == url), None)
    if entry is None:
        n = find(url)
        if n is None:
            raise NodeError(T("ese nodo no está en la lista"))
        entry = {"id": n.id, "url": url, "name": n.name, "kind": n.kind, "key": n.key, "declared": {}}
        saved.append(entry)
    decl = dict(entry.get("declared") or {})
    for k, v in (("context", context), ("sessions", sessions)):
        if v is None:
            continue
        if v:
            decl[k] = v
        else:
            decl.pop(k, None)
    entry["declared"] = _clean(decl)
    _save(saved)
    _cache.pop(url, None)
    return find(url)


def remove(url: str) -> None:
    url = norm_url(url)
    saved = [d for d in _saved() if d.get("url") != url]
    _save(saved)
    _cache.pop(url, None)


def _clean(declared: dict | None) -> dict:
    out = {}
    for k, lo, hi in (("context", 2048, 4_194_304), ("sessions", 1, 64)):
        v = (declared or {}).get(k)
        if v in (None, "", 0):
            continue
        try:
            v = int(v)
        except (TypeError, ValueError):
            raise NodeError(T("{0}: tiene que ser un número", k)) from None
        if not lo <= v <= hi:
            raise NodeError(T("{0}: entre {1} y {2}", k, lo, hi))
        out[k] = v
    return out


# ---------------------------------------------------------------- lo que usan los demás módulos

def context_for(url: str) -> int | None:
    """Contexto por sesión del nodo de esa dirección (lo que informa el servidor, o lo declarado)."""
    n = find(url)
    return n.context if n and n.ok else (n.declared.get("context") if n else None)


def count_tokens(url: str, texts: list[str]) -> tuple[list[int], bool]:
    """Tokens de cada texto: exacto si el nodo sabe contarlos (llama.cpp), si no estimado. (lista, exacto)."""
    n = find(url) if url else None
    if n and n.ok and n.tokenize:
        try:
            out = []
            with _client(n.key) as c:
                for t in texts:
                    r = c.post(f"{base_of(n.url)}/tokenize", json={"content": t})
                    r.raise_for_status()
                    out.append(len(r.json()["tokens"]))
            return out, True
        except (httpx.HTTPError, ValueError, KeyError):
            pass
    return [round(len(t) / CHARS_PER_TOKEN) for t in texts], False


def key_for(url: str, model: str) -> str:
    """Clave de un modelo en un nodo: dos nodos con el mismo modelo no se pisan (memoria de trabajo, estadísticas)."""
    try:
        return f"{node_id(norm_url(url))}::{model}"
    except NodeError:
        return model


# ---------------------------------------------------------------- en qué servidor trabaja cada subagente

def _profile_cfg(agent: str) -> tuple[Path, dict]:
    import yaml
    from .team_actions import existing_profiles, profile_dir
    if agent not in existing_profiles():
        raise NodeError(T("no existe el subagente «{0}»", agent))
    path = profile_dir(agent) / "config.yaml"
    try:
        return path, (yaml.safe_load(path.read_text()) or {})
    except (OSError, yaml.YAMLError) as e:
        raise NodeError(T("no pude leer la configuración de {0}: {1}", agent, e)) from None


def profile_node(agent: str) -> dict:
    """{"url", "model"} anotados en su config.yaml (el modelo de Hermes; en los de OpenCode, el de antes)."""
    _, cfg = _profile_cfg(agent)
    m = cfg.get("model") or {}
    return {"url": str(m.get("base_url") or ""), "model": str(m.get("default") or "")}


def agent_node(agent: str) -> dict:
    """{"url", "model"} con que trabaja un subagente. Los de OpenCode: el servidor de su modelo para programar;
    url "" si ese modelo está en internet (gratis de OpenCode o una cuenta): no ocupa lugar en ningún servidor."""
    from . import crew
    if not crew.is_crew(agent):
        return profile_node(agent)
    _profile_cfg(agent)                                   # que exista
    from .team import provider_urls
    from .worker import model_for
    mid = model_for(agent)
    pid, _, model = mid.partition("/")
    url = provider_urls().get(pid, "")
    if not url:
        return {"url": "", "model": mid}
    return {"url": norm_url(url), "model": model}


def assign(agent: str, url: str, model: str = "") -> str:
    """Pasa un subagente a trabajar en otro servidor (y modelo). Vale desde su próxima tarea."""
    import yaml
    url = norm_url(url)
    node = find(url)
    if node is None or not node.ok:
        raise NodeError(T("ese servidor no está en la lista o no responde"))
    model = model or (node.models[0] if node.models else "")
    if model not in node.models:
        raise NodeError(T("el servidor no tiene el modelo «{0}»", model))
    path, cfg = _profile_cfg(agent)
    m = dict(cfg.get("model") or {})
    if m.get("base_url") == url and m.get("default") == model:
        return T("{0} ya trabaja en {1} con {2}.", agent, node.name, short_model(model))
    m.update({"base_url": url, "default": model, "provider": "custom"})
    if node.key:
        m["api_key"] = node.key
    m.pop("context_length", None)         # la memoria de trabajo es por servidor + modelo: se aplica la del nuevo
    m.pop("aliases", None)
    cfg["model"] = m
    tmp = path.with_suffix(".yaml.tmp")
    tmp.write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False))
    tmp.chmod(0o600)
    tmp.replace(path)
    from . import context_limits
    context_limits.apply_profile(agent)
    log.info("nodos: %s ahora trabaja en %s con %s", agent, url, model)
    return T("{0} trabaja ahora en {1} con {2}. Vale desde su próxima tarea.", agent, node.name, short_model(model))


def agent_eyes(agent: str) -> dict:
    """{"url", "model"} del modelo con que un subagente mira imágenes (vacío: el suyo, si ve)."""
    _, cfg = _profile_cfg(agent)
    v = ((cfg.get("auxiliary") or {}).get("vision") or {}) if isinstance(cfg.get("auxiliary"), dict) else {}
    if not isinstance(v, dict) or not v.get("base_url"):
        return {"url": "", "model": ""}
    return {"url": str(v.get("base_url") or ""), "model": str(v.get("model") or "")}


def assign_eyes(agent: str, url: str, model: str = "") -> str:
    """Los "ojos" de un subagente: el modelo de visión al que Hermes le pasa las imágenes (vision_analyze).
    Así piensa con su modelo de siempre y mira con otro, aunque ese tenga poco contexto. url vacía: los saca."""
    import yaml
    path, cfg = _profile_cfg(agent)
    aux = dict(cfg.get("auxiliary") or {}) if isinstance(cfg.get("auxiliary"), dict) else {}
    if not url:
        aux.pop("vision", None)
        msg = T("{0} ya no tiene ojos propios: mira con su modelo de siempre, si ve imágenes.", agent)
    else:
        url = norm_url(url)
        node = find(url)
        if node is None or not node.ok:
            raise NodeError(T("ese servidor no está en la lista o no responde"))
        model = model or (node.vision[0] if node.vision else "")
        if model not in node.models:
            raise NodeError(T("el servidor no tiene el modelo «{0}»", model))
        v = {"provider": "custom", "base_url": url, "model": model, "api_key": node.key or "", "timeout": 180}
        aux["vision"] = {**(aux.get("vision") or {}), **v} if isinstance(aux.get("vision"), dict) else v
        msg = T("{0} mira ahora con {1} en {2}.", agent, short_model(model), node.name) + \
            ("" if model in node.vision else T(" Ojo: no sé si ese modelo ve imágenes."))
    cfg["auxiliary"] = aux
    if not aux:
        cfg.pop("auxiliary")
    tmp = path.with_suffix(".yaml.tmp")
    tmp.write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False))
    tmp.chmod(0o600)
    tmp.replace(path)
    log.info("nodos: ojos de %s → %s %s", agent, url or "(los suyos)", model)
    return msg


def vision_models() -> list[tuple[Node, str]]:
    """(servidor, modelo) de todos los modelos que ven, de los servidores que responden."""
    return [(n, m) for n in listing() if n.ok for m in n.vision]


# ---------------------------------------------------------------- cuántos trabajan a la vez

def capacity() -> dict:
    """Cuántos subagentes pueden trabajar a la vez sin hacerse esperar: las sesiones de los servidores que usan,
    menos una en el servidor del agente principal (la charla con las personas no espera detrás de una tarea).

    {"total": n, "by_node": [{"url","name","sessions","reserved","agents":[...]}], "notes": [...]}"""
    from .team_actions import existing_profiles
    import yaml
    main_url = ""
    try:
        main_url = norm_url(str(((yaml.safe_load((settings.hermes_home / "config.yaml").read_text()) or {})
                                 .get("model") or {}).get("base_url") or ""))
    except (OSError, yaml.YAMLError, NodeError):
        pass
    agents: dict[str, list[str]] = {}
    cloud: list[str] = []
    for a in sorted(existing_profiles()):
        try:
            url = agent_node(a)["url"]
            if not url:
                cloud.append(a)
                continue
            url = norm_url(url)
        except NodeError:
            continue
        agents.setdefault(url, []).append(a)
    by_node, total, notes = [], 0, []
    if cloud:                                 # modelos de internet: no esperan lugar en un servidor de la casa
        total += len(cloud)
        by_node.append({"url": "", "name": "Internet", "sessions": None, "reserved": 0, "agents": cloud,
                        "usable": len(cloud)})
    for url, names in agents.items():
        n = find(url)
        name = n.name if n else url
        if not n or not n.ok:
            notes.append(T("{0} no responde: {1} no van a poder trabajar.", name, ', '.join(names)))
            by_node.append({"url": url, "name": name, "sessions": 0, "reserved": 0, "agents": names, "usable": 0})
            continue
        sessions = n.sessions or 1
        reserved = 1 if url == main_url and sessions > 1 else 0
        if url == main_url and sessions == 1:
            notes.append(T("{0} tiene una sola sesión y la comparte con la charla: mientras un subagente trabaja, "
                           "las respuestas esperan.", name))
        usable = min(len(names), sessions - reserved)
        total += usable
        by_node.append({"url": url, "name": name, "sessions": sessions, "reserved": reserved, "agents": names,
                        "usable": usable})
        if n.sessions is None:
            notes.append(T("{0} no informa cuántas sesiones atiende: cuento 1 (declaralo si son más).", name))
    return {"total": max(total, 1) if agents or cloud else 0, "by_node": by_node, "notes": notes}


def apply_capacity() -> tuple[int, bool]:
    """Anota en el Hermes de la HMI cuántos subagentes trabajan a la vez (kanban.max_in_progress) y uno por
    agente. Devuelve (valor, cambió). Hermes lo lee al arrancar: si cambió, hay que reiniciarlo."""
    import yaml
    want = capacity()["total"] or 1
    path = settings.hermes_home / "config.yaml"
    try:
        cfg = yaml.safe_load(path.read_text()) or {}
    except (OSError, yaml.YAMLError):
        return want, False
    k = dict(cfg.get("kanban") or {})
    if k.get("max_in_progress") == want and k.get("max_in_progress_per_profile") == 1:
        return want, False
    k.update({"max_in_progress": want, "max_in_progress_per_profile": 1})
    cfg["kanban"] = k
    tmp = path.with_suffix(".yaml.tmp")
    tmp.write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False))
    tmp.chmod(path.stat().st_mode & 0o777)
    tmp.replace(path)
    log.info("nodos: subagentes a la vez → %s", want)
    return want, True
