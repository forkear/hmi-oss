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

import contextvars
import errno
import ipaddress
import json
import logging
import os
import re
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import urlparse

import httpx

from . import providers, yamlfile
from .i18n import T
from .config import settings

log = logging.getLogger("hmi.nodes")

KINDS = {"llamacpp": "llama.cpp", "ollama": "Ollama", "lmstudio": "LM Studio", "mlx": "MLX", "openai": "Compatible OpenAI", "internet": "Internet"}
CACHE_TTL = 60
ONLINE_TTL = 3600               # los modelos de un servicio de internet cambian cada tantas semanas
STALE = 600                 # pasado CACHE_TTL y hasta acá, se usa lo último que se supo y se pregunta de nuevo por detrás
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
    source: str = "manual"        # manual · hermes · opencode · cuenta
    account: str = ""             # el servicio de internet, si es una cuenta (providers.py)
    declared: dict = field(default_factory=dict)      # {"context": int, "sessions": int} cuando el servidor no lo dice
    # lo que se averigua al consultarlo
    ok: bool = False
    error: str = ""
    why: str = ""                 # por qué no responde: apagada · programa · nombre · tarda · cargando · clave · otro
    tried: float = 0              # cuándo se le preguntó
    seen: float = 0               # cuándo contestó por última vez, y qué modelos tenía (nodes-seen.json)
    last: list = field(default_factory=list)
    took: float | None = None
    models: list = field(default_factory=list)
    context: int | None = None    # contexto por sesión
    sessions: int | None = None
    busy: int | None = None       # sesiones procesando ahora (si el servidor lo informa)
    tokenize: bool = False        # sabe contar tokens exacto
    vision: list = field(default_factory=list)        # modelos que ven imágenes (si el servidor lo dice, o por el nombre)
    # qué sabe hacer cada modelo: {modelo: {chat, vision, video, audio, tools, thinking (None = no lo informa),
    #                                      context, max_context, params, quant, size_gb}}
    info: dict = field(default_factory=dict)

    def public(self) -> dict:
        d = asdict(self)
        d.pop("key", None)
        d["kind_label"] = KINDS.get(self.kind, "Sin detectar")
        d["has_key"] = bool(self.key)
        d["reach"] = reachable(self.url)
        return d


# ---------------------------------------------------------------- direcciones

def norm_url(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    if providers.of(url):
        return url
    if not _URL.match(url):
        raise NodeError(T("la dirección tiene que ser como http://192.168.1.30:8080/v1"))
    return url if url.endswith("/v1") else f"{url}/v1"


def base_of(url: str) -> str:
    """La raíz del servidor (sin /v1): ahí están /props, /api/tags, etc."""
    return re.sub(r"/v1/?$", "", (url or "").rstrip("/"))


def node_id(url: str) -> str:
    host = re.sub(r"^https?://", "", base_of(url)).lower()
    return re.sub(r"[^a-z0-9]+", "-", host).strip("-")[:60] or "nodo"


def same_model(a: str, b: str) -> bool:
    """llama.cpp informa la ruta del archivo, y en la configuración suele estar solo el nombre."""
    return (a or "").rsplit("/", 1)[-1] == (b or "").rsplit("/", 1)[-1]


def reachable(url: str) -> bool | None:
    """¿Los contenedores de trabajo llegan a ese servidor? Los de la red local, solo si están en la lista del proxy: los que
    había al instalar (HMI_MODEL_HOSTS) y los que se sumaron desde la app (model_access.py). None = no se sabe."""
    from . import model_access
    allowed = os.environ.get("HMI_MODEL_HOSTS", "").split() + model_access.listed()
    p = urlparse(url)
    if not allowed or not p.hostname:
        return None
    try:
        private = ipaddress.ip_address(p.hostname).is_private
    except ValueError:
        private = "." not in p.hostname or p.hostname.endswith((".lan", ".local", ".home", ".internal"))
    return not private or f"{p.hostname}:{p.port or (443 if p.scheme == 'https' else 80)}" in allowed


_outside: dict[str, tuple[float, bool]] = {}
NET_SESSIONS = 16               # un servicio de internet no informa cupo: atiende varios pedidos a la vez


def outside(url: str) -> bool:
    """¿Esa dirección está en internet? Entonces lo que lee un agente ahí sale de la red, aunque se haya cargado
    como un servidor más. Un nombre con dominio propio que apunta a una máquina de la casa no cuenta."""
    host = urlparse(url).hostname or ""
    if not host:
        return False
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        pass
    if "." not in host or host.endswith((".lan", ".local", ".home", ".internal")):
        return False
    hit = _outside.get(host)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    try:
        out = any(ipaddress.ip_address(a[4][0].split("%")[0]).is_global for a in socket.getaddrinfo(host, None))
    except (OSError, ValueError):
        out = True                                  # no se sabe: mejor avisar de más
    _outside[host] = (time.time(), out)
    return out


def _sessions(n: "Node") -> int:
    return n.sessions or (NET_SESSIONS if outside(n.url) else 1)


def short_model(model: str) -> str:
    """Nombre corto de un modelo: sin carpeta, sin .gguf ni el sufijo de archivo partido."""
    return re.sub(r"-0000\d-of-0000\d$", "", (model or "").rsplit("/", 1)[-1].removesuffix(".gguf"))


# ---------------------------------------------------------------- HTTP (se reemplaza en los tests)

def _client(key: str = "", url: str = "") -> httpx.Client:
    return httpx.Client(timeout=httpx.Timeout(6, connect=3), headers=providers.headers(url, key))


def _get(c: httpx.Client, url: str) -> dict | None:
    try:
        r = c.get(url)
        return r.json() if r.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        return None


def _why(e: Exception) -> str:
    """La causa de fondo de que no haya conexión: con eso se sabe dónde mirar."""
    seen: list[BaseException] = []
    x: BaseException | None = e
    while x and x not in seen:
        seen.append(x)
        x = x.__cause__ or x.__context__
    if any(isinstance(x, socket.gaierror) for x in seen):
        return "nombre"
    if any(isinstance(x, ConnectionRefusedError) for x in seen):
        return "programa"                             # la máquina contesta, y ahí no hay nadie escuchando
    if isinstance(e, httpx.ConnectTimeout) or any(isinstance(x, OSError) and x.errno in (errno.EHOSTUNREACH, errno.ENETUNREACH, errno.EHOSTDOWN) for x in seen):
        return "apagada"
    return "tarda" if isinstance(e, httpx.TimeoutException) else "otro"


def _models(c: httpx.Client, url: str) -> tuple[dict | None, str]:
    """(lo que contestó, "") o (None, por qué no)."""
    try:
        r = c.get(f"{url}/models", **({"params": {"limit": 1000}} if providers.of(url) == "anthropic" else {}))
        d = r.json() if r.status_code == 200 else None
    except httpx.HTTPError as e:
        return None, _why(e)
    except ValueError:
        return None, "otro"
    if isinstance(d, dict):
        return d, ""
    return None, {401: "clave", 403: "clave", **({400: "clave"} if providers.of(url) == "google" else {}), 503: "cargando"}.get(r.status_code, "otro")      # 503: llama.cpp mientras carga el modelo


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


NOT_CHAT = re.compile(r"embed|rerank|whisper|tts|bge-|e5-", re.I)      # modelos que no conversan: no programan
# Modelos que ven, por el nombre (cuando el servidor no lo informa): Qwen-VL, LLaVA, Gemma 3, MiniCPM-V, Pixtral…
VISION_NAME = re.compile(r"(?:\b|[-_/.])(vl|vlm|vision|llava|bakllava|moondream|pixtral|minicpm-?v|internvl|gemma-?3|"
                         r"llama-?3\.2-?vision|smolvlm|idefics|florence|molmo)(?:\b|[-_/.])", re.I)


def _params(n) -> str:
    return f"{n / 1e9:.0f}B" if isinstance(n, (int, float)) and n >= 1e9 else f"{n / 1e6:.0f}M" if n else ""


def _llamacpp(c: httpx.Client, node: Node, payload: dict) -> None:
    base = base_of(node.url)
    props = _get(c, f"{base}/props") or {}
    sees = props.get("modalities") or {}
    if sees.get("vision"):
        node.vision = list(node.models)
    template, caps = str(props.get("chat_template") or ""), props.get("chat_template_caps") or {}
    meta = {str(m.get("id")): m.get("meta") or {} for m in payload.get("data") or [] if isinstance(m, dict)}
    for m in node.models if len(node.models) == 1 else []:      # con varios (modo router), /props no dice de cuál habla
        d = meta.get(m) or {}
        node.info[m] = {**{k: sees.get(k) for k in ("vision", "video", "audio")},
                        "tools": caps.get("supports_tools"),
                        "thinking": ("enable_thinking" in template or "reasoning_effort" in template) if template else None,
                        "max_context": d.get("n_ctx_train"), "params": _params(d.get("n_params")),
                        "quant": str(d.get("ftype") or props.get("model_ftype") or "").split(" - ")[0],
                        "size_gb": round(d["size"] / 1e9, 1) if d.get("size") else None}
    n = (props.get("default_generation_settings") or {}).get("n_ctx") or props.get("n_ctx")
    node.context = int(n) if n else None
    slots = _get(c, f"{base}/slots")
    if isinstance(slots, list):
        node.sessions = len(slots) or None
        node.busy = sum(1 for s in slots if isinstance(s, dict) and s.get("is_processing"))
    elif props.get("total_slots"):
        node.sessions = int(props["total_slots"])
    node.tokenize = True


def _ollama(c: httpx.Client, node: Node, payload: dict) -> None:
    base = base_of(node.url)
    if not node.models:
        return
    show = _post(c, f"{base}/api/show", {"model": node.models[0]}) or {}
    for i, model in enumerate(node.models[:12]):
        one = show if i == 0 else (_post(c, f"{base}/api/show", {"model": model}) or {})
        caps = one.get("capabilities") or []
        if "vision" in caps:
            node.vision.append(model)
        d = one.get("details") or {}
        node.info[model] = {**({k: k in caps for k in ("vision", "tools", "thinking", "audio")} if caps else {}),
                            "chat": "completion" in caps if caps else None, "params": d.get("parameter_size") or "",
                            "quant": d.get("quantization_level") or "",
                            "max_context": next((v for k, v in (one.get("model_info") or {}).items() if k.endswith(".context_length")), None)}
    # num_ctx configurado en el modelo (parameters) manda; si no, el máximo del modelo (model_info)
    params = str(show.get("parameters") or "")
    m = re.search(r"num_ctx\s+(\d+)", params)
    if m:
        node.context = int(m.group(1))
    else:
        info = show.get("model_info") or {}
        ctx = next((v for k, v in info.items() if k.endswith(".context_length")), None)
        node.context = int(ctx) if ctx else None


def _lmstudio(c: httpx.Client, node: Node, payload: dict) -> None:
    lms = _get(c, f"{base_of(node.url)}/api/v0/models") or {}
    node.vision = [str(m["id"]) for m in lms.get("data") or [] if isinstance(m, dict) and m.get("type") == "vlm" and m.get("id")]
    for m in lms.get("data") or []:
        if isinstance(m, dict) and m.get("id"):
            caps = m.get("capabilities")
            node.info[str(m["id"])] = {"chat": m.get("type") != "embeddings", "vision": m.get("type") == "vlm",
                                       "tools": "tool_use" in caps if isinstance(caps, list) else None,
                                       "context": m.get("loaded_context_length"), "max_context": m.get("max_context_length"),
                                       "quant": m.get("quantization") or "", "loaded": m.get("state") == "loaded"}
    for m in (_get(c, f"{base_of(node.url)}/api/v1/models") or {}).get("models") or []:       # desde LM Studio 0.4
        i = node.info.get(str(m.get("key"))) if isinstance(m, dict) else None
        if i and i["chat"]:
            i.update(loads=True, params=m.get("params_string") or "", size_gb=round((m.get("size_bytes") or 0) / 1e9, 1) or None)
    for m in lms.get("data") or []:
        if not isinstance(m, dict) or m.get("type") == "embeddings":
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
    pid = providers.of(node.url)
    with (_client(node.key, node.url) if pid else _client(node.key)) as c:
        payload, node.why = _models(c, node.url)
        node.tried = time.time()
        node.took = round(time.monotonic() - t0, 2)
        if payload is None:
            node.ok, node.error = False, T("no responde (o no es una API compatible con OpenAI)")
            return node
        node.ok, node.error = True, ""
        if pid:
            node.kind = "internet"
            node.models, node.info = providers.models(pid, payload)
            node.vision = [m for m in node.models if node.info[m].get("vision")]
            return node
        node.models = sorted({str(m.get("id")) for m in payload.get("data") or [] if isinstance(m, dict) and m.get("id")})[:60]
        if not node.kind:
            node.kind = _detect(c, node, payload)
        try:
            ADAPTERS.get(node.kind, lambda c, n, p: None)(c, node, payload)
        except (ValueError, TypeError) as e:
            log.info("nodos: %s no informó bien sus datos (%s)", node.url, e)
    node.vision = sorted(set(node.vision) | {m for m in node.models if VISION_NAME.search(m)})
    # lo declarado completa (o corrige) lo que el servidor no dice
    if node.declared.get("context"):
        node.context = node.context or int(node.declared["context"])
    if node.declared.get("sessions"):
        node.sessions = node.sessions or int(node.declared["sessions"])
    for m in node.models:
        i = node.info.setdefault(m, {})
        if NOT_CHAT.search(m):
            i["chat"] = False
        elif i.get("chat") is None:
            i["chat"] = True
        if m in node.vision:
            i["vision"] = True
        i["context"] = i.get("context") or (node.context if i["chat"] and i.get("loaded") is not False else None)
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


def _seen_path() -> Path:
    return _path().with_name("nodes-seen.json")


_seen_lock = threading.Lock()


def _remember(n: Node) -> None:
    """Cuándo contestó y con qué modelos: para decirlo cuando no contesta. Se escribe si cambió algo o pasaron diez minutos."""
    with _seen_lock:
        try:
            d = json.loads(_seen_path().read_text())
            was = d.get(n.url) or {}
            at, models = float(was.get("at") or 0), [str(x) for x in was.get("models") or []]
        except (OSError, ValueError, AttributeError, TypeError):
            d, at, models = {}, 0.0, []
        if not n.ok:
            hit = _cache.get(n.url)                  # lo de esta sesión es más exacto que lo escrito
            n.seen, n.last = (hit[1].seen, hit[1].last) if hit and hit[1].seen > at else (at, models)
            return
        n.seen, n.last = n.tried, n.models[:6]
        if n.last != models or n.tried - at > 600:
            tmp = _seen_path().with_suffix(".tmp")
            tmp.write_text(json.dumps({**(d if isinstance(d, dict) else {}), n.url: {"at": n.tried, "models": n.last}}, ensure_ascii=False))
            tmp.replace(_seen_path())


def _discovered() -> list[Node]:
    """Los servidores que ya usan Hermes (principal y subagentes) y OpenCode."""
    import yaml
    from .team import account_keys
    out: list[Node] = []
    accounts = account_keys()
    # los de OpenCode no: su servidor sale de su modelo para programar (que ya está entre los de OpenCode)
    homes = ([settings.hermes_home] + sorted((settings.hermes_home / "profiles").glob("*"))
             if (settings.hermes_home / "profiles").is_dir() else [settings.hermes_home])
    for home in homes:
        try:
            m = yamlfile.load(home / "config.yaml").get("model") or {}
        except (OSError, yaml.YAMLError):
            continue
        if m.get("default") == "modelo" and "//modelo:" in str(m.get("base_url")):      # instalada sin elegir modelo (main_model.NONE)
            continue
        if providers.of(str(m.get("base_url") or "")) in accounts:      # una cuenta de internet: está en online()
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
    out, ask = [], []
    for url, n in by_url.items():
        n.id = n.id or node_id(url)
        n.name = n.name or re.sub(r"^https?://", "", base_of(url))
        hit = _cache.get(url)
        age = time.time() - hit[0] if hit else STALE
        if not hit or refresh or age >= STALE or hit[1].declared != n.declared:
            ask.append(n)
            out.append(n)
            continue
        out.append(hit[1])
        if age >= CACHE_TTL and url not in _asking:           # uno apagado tarda segundos en no contestar: nadie lo espera
            _asking.add(url)
            threading.Thread(target=contextvars.copy_context().run, args=(_again, n, hit), daemon=True).start()
    if len(ask) == 1:
        probe(ask[0])
    elif ask:
        with ThreadPoolExecutor(min(8, len(ask))) as pool:       # a la vez: se espera al más lento, no a la suma
            list(pool.map(lambda x: x[0].run(probe, x[1]), [(contextvars.copy_context(), n) for n in ask]))
    for n in ask:
        _remember(n)
        _cache[n.url] = (time.time(), n)
    return out


def online(refresh: bool = False) -> list[Node]:
    """Las cuentas de internet con clave, consultadas. Van aparte de listing() a propósito: nada de lo que HMI decide sola
    (repartir el trabajo, mirar fotos, el modelo de las aplicaciones) puede terminar mandando datos afuera."""
    from .team import account_keys
    have = {d.get("url") for d in _saved()}
    out, ask = [], []
    for pid, key in account_keys().items():
        p = providers.KNOWN.get(pid)
        if not p or p.get("code_only") or p["url"] in have:
            continue
        n = Node(id=pid, url=p["url"], name=p["name"], kind="internet", key=key, source="cuenta", account=pid)
        hit = _cache.get(n.url)
        if hit and hit[1].key == key and not refresh and time.time() - hit[0] < (ONLINE_TTL if hit[1].ok else CACHE_TTL):
            out.append(hit[1])
            continue
        ask.append(n)
        out.append(n)
    if ask:
        with ThreadPoolExecutor(min(8, len(ask))) as pool:
            list(pool.map(lambda x: x[0].run(probe, x[1]), [(contextvars.copy_context(), n) for n in ask]))
    for n in ask:
        _remember(n)
        _cache[n.url] = (time.time(), n)
    return out


def fresh(url: str, age: float = 15) -> Node | None:
    """El servidor preguntándole ahora, si lo que se sabe tiene más de `age` segundos."""
    n = find(url)
    hit = _cache.get(n.url) if n else None
    if not hit or time.time() - hit[0] <= age:
        return n
    new = Node(**{**asdict(n), "ok": False, "error": "", "models": [], "vision": [], "info": {}, "context": None, "sessions": None})
    probe(new)
    if n.ok and not new.ok:                                   # ocupado puede tardar en contestar: una segunda oportunidad
        probe(new)
    _remember(new)
    _cache[new.url] = (time.time(), new)
    return new


def check(url: str) -> Node:
    """«Volver a probar»: le pregunta ahora, solo a ese."""
    n = fresh(url, -1)
    if not n:
        raise NodeError(T("ese servidor ya no está"))
    return n


_asking: set[str] = set()


def _again(n: Node, old: tuple[float, Node]) -> None:
    try:
        probe(n)
        _remember(n)
        if _cache.get(n.url) is old:                          # si mientras tanto lo cambiaron o sacaron, esto ya no vale
            _cache[n.url] = (time.time(), n)
    finally:
        _asking.discard(n.url)


def find(url: str) -> Node | None:
    try:
        url = norm_url(url)
    except NodeError:
        return None
    return next((n for n in (online() if providers.of(url) else []) + listing() if n.url == url), None)


def add(url: str, name: str = "", key: str = "", declared: dict | None = None) -> Node:
    url = norm_url(url)
    node = probe(Node(id=node_id(url), url=url, name=(name or "").strip()[:60] or re.sub(r"^https?://|[:/].*$", "", base_of(url))[:60], key=key, declared=_clean(declared)))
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


def rename(url: str, name: str) -> Node:
    """Cómo se llama esa computadora en la app. En OpenCode cambia solo el nombre que se muestra, no su clave: los
    agentes que la usan y sus estadísticas siguen igual."""
    url, name = norm_url(url), " ".join((name or "").split())[:60]
    if not name:
        raise NodeError(T("escribí un nombre"))
    n = find(url)
    if n is None:
        raise NodeError(T("ese nodo no está en la lista"))
    saved = _saved()
    entry = next((d for d in saved if d.get("url") == url), None)
    if entry is None:
        entry = {"id": n.id, "url": url, "kind": n.kind, "key": n.key, "declared": {}}
        saved.append(entry)
    entry["name"] = name
    _save(saved)
    _cache.pop(url, None)
    return find(url)


_KEEP = ("eval_batch_size", "flash_attention", "num_experts", "offload_kv_cache_to_gpu")      # lo que se puede volver a pedir
_loading: set[str] = set()


def load_model(url: str, model: str, context: int) -> Node:
    """Carga un modelo de LM Studio con ese contexto (hay que descargarlo y volver a cargarlo). Queda un solo modelo
    de charla en memoria: dos no suelen entrar en la placa. Si falla, vuelve a poner lo que había. Tarda: en un hilo."""
    n = find(url)
    i = (n.info.get(model) or {}) if n and n.ok else {}
    if not i.get("loads"):
        raise NodeError(T("ese servidor no deja cambiar el contexto desde acá"))
    top = i.get("max_context") or 0
    if not 4096 <= context <= max(top, 4096):
        raise NodeError(T("el contexto tiene que estar entre 4K y {0}K", top // 1024))
    if n.url in _loading:
        raise NodeError(T("ya se está cargando un modelo en ese servidor"))
    _loading.add(n.url)
    api = f"{base_of(n.url)}/api/v1/models"
    try:
        with _client(n.key) as c:
            now = [(str(m.get("key")), x) for m in (_get(c, api) or {}).get("models") or [] if m.get("type") == "llm"
                   for x in m.get("loaded_instances") or []]

            def load(key: str, ctx: int, cfg: dict) -> str:
                body = {"model": key, "context_length": ctx, **{k: cfg[k] for k in _KEEP if k in cfg}}
                try:
                    r = c.post(f"{api}/load", json=body, timeout=httpx.Timeout(300, connect=5))
                except httpx.HTTPError as e:
                    return type(e).__name__
                if r.status_code == 200:
                    return ""
                try:
                    err = r.json().get("error")
                    return str(err.get("message") if isinstance(err, dict) else err)[:200]
                except (ValueError, AttributeError):
                    return f"HTTP {r.status_code}"

            for _, x in now:
                try:
                    r = c.post(f"{api}/unload", json={"instance_id": x.get("id")}, timeout=httpx.Timeout(60, connect=5))
                except httpx.HTTPError as e:
                    raise NodeError(T("no pude descargar el modelo que estaba ({0})", type(e).__name__)) from None
                if r.status_code != 200:
                    raise NodeError(T("no pude descargar el modelo que estaba ({0})", f"HTTP {r.status_code}"))
            mine = next((x.get("config") or {} for k, x in now if k == model), {})
            why = load(model, context, mine)
            if why:
                back = [load(k, int((x.get("config") or {}).get("context_length") or 8192), x.get("config") or {}) for k, x in now]
                raise NodeError(T("con {0}K no se cargó ({1}); quedó como estaba", context // 1024, why) if not any(back)
                                else T("con {0}K no se cargó ({1}), y tampoco volvió el de antes: revisá LM Studio", context // 1024, why))
    finally:
        _loading.discard(n.url)
        _cache.pop(n.url, None)
    log.info("nodos: %s cargó %s con %s de contexto", n.name, model, context)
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

def context_for(url: str, model: str = "") -> int | None:
    """Contexto por sesión del nodo de esa dirección (lo que informa el servidor, o lo declarado)."""
    n = find(url)
    if n and n.ok and model:
        return next((i.get("context") for m, i in n.info.items() if same_model(m, model)), None) or n.context
    return n.context if n and n.ok else (n.declared.get("context") if n else None)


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
        return path, yamlfile.load(path)
    except (OSError, yaml.YAMLError) as e:
        raise NodeError(T("no pude leer la configuración de {0}: {1}", agent, e)) from None


def profile_node(agent: str) -> dict:
    """{"url", "model"} anotados en su config.yaml (de la época de Hermes: ver team_actions.migrate_crew_models)."""
    _, cfg = _profile_cfg(agent)
    m = cfg.get("model") or {}
    return {"url": str(m.get("base_url") or ""), "model": str(m.get("default") or "")}


def agent_node(agent: str, body: str = "") -> dict:
    """{"url", "model"} con que trabaja un subagente: el servidor de su modelo para programar;
    url "" si ese modelo está en internet (gratis de OpenCode o una cuenta): no ocupa lugar en ningún servidor.
    Si el suyo ahora no puede trabajar, el que lo reemplaza (model_down.py).
    `body`: el pedido de una tarea, que puede traer su propio modelo."""
    p = place(agent, body)
    return {"url": p["url"], "model": p["model"]}


def place(agent: str, body: str = "") -> dict:
    """agent_node con el modelo como lo llama OpenCode ("id"), y si no es el elegido, por qué ("why")."""
    _profile_cfg(agent)                                   # que exista
    from .worker import model_now
    now = model_now(agent, body)
    return {**now, **place_of(now["id"])}


def place_of(mid: str) -> dict:
    """{"url", "model"} de un modelo de OpenCode."""
    from .team import provider_urls
    pid, _, model = mid.partition("/")
    url = provider_urls().get(pid, "")
    return {"url": norm_url(url), "model": model} if url else {"url": "", "model": mid}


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

def slots() -> dict[str, int]:
    """Cuántas tareas atiende cada servidor a la vez, lo use hoy un agente o no: una tarea puede llevar otro modelo."""
    main_url = _main_url()
    return {n.url: 0 if not n.ok else max(1, _sessions(n) - (1 if n.url == main_url else 0)) for n in listing()}


def capacity() -> dict:
    """Cuántos subagentes pueden trabajar a la vez sin hacerse esperar: las sesiones de los servidores que usan,
    menos una en el servidor del agente principal (la charla con las personas no espera detrás de una tarea).

    {"total": n, "by_node": [{"url","name","sessions","reserved","agents":[...]}], "notes": [...]}"""
    from . import sharing
    from .team_actions import existing_profiles
    main_url = _main_url()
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
        sessions = _sessions(n)
        reserved = 1 if url == main_url and sessions > 1 else 0
        if url == main_url and sessions == 1:
            notes.append(T("{0} tiene una sola sesión y la comparte con la charla: mientras un subagente trabaja, "
                           "las respuestas esperan.", name))
        usable = min(len(names), sessions - reserved)
        total += usable
        by_node.append({"url": url, "name": name, "sessions": sessions, "reserved": reserved, "agents": names,
                        "usable": usable})
        if n.sessions is None and not outside(url):
            notes.append(T("{0} no informa cuántas sesiones atiende: cuento 1 (declaralo si son más).", name))
    return {"total": max(total, 1) if agents or cloud else 0, "by_node": by_node, "notes": notes, "sharing": sharing.options(),
            "lent": sharing.lent() if any(b["reserved"] for b in by_node) else ""}


MIN_CODE = 32 * 1024            # con menos contexto un agente no llega a leer el proyecto y contestar
_MOVE_FIRST = ("research", "security", "vision", "docs", "custom")       # los que menos sufren un modelo más chico


def cannot_code(node: Node, model: str) -> str:
    """Por qué ese modelo no sirve para que trabaje un agente ("" = sirve, hasta donde se sabe)."""
    i = node.info.get(model) or {}
    if not node.ok:
        return T("no responde")
    if i.get("chat") is False:
        return T("no conversa: sirve para buscar en textos")
    if i.get("tools") is False:
        return T("no sabe usar herramientas")
    if i.get("loads") and i.get("loaded") is False:
        return T("no está cargado")
    if i.get("context") and i["context"] < MIN_CODE:
        return T("tiene {0}K de contexto y hacen falta {1}K", round(i["context"] / 1024), MIN_CODE // 1024)
    if reachable(node.url) is False:
        return T("los agentes todavía no llegan a ese servidor: corré ./hmictl actualizar en la máquina")
    return ""


def spread() -> dict:
    """Cómo repartir los agentes para que trabajen más a la vez. No cambia nada: devuelve los cambios a hacer.
    {"now", "best", "moves": [{"agent", "model", "node", "short"}], "cant": [{"name", "model", "why"}]}"""
    from .team import provider_urls, role_of, profiles
    from .worker import model_for
    cap = capacity()
    pids = {}
    for pid, url in provider_urls().items():
        try:
            pids.setdefault(norm_url(url), pid)
        except NodeError:
            pass
    held = {n["url"]: list(n["agents"]) for n in cap["by_node"] if n["url"]}
    away = {u: held.pop(u) for u in list(held) if outside(u)}
    main_url = next((n["url"] for n in cap["by_node"] if n["url"] and n["reserved"]), "") or _main_url()
    used = {a: model_for(a).partition("/")[2] for names in held.values() for a in names}
    spots, cant = {}, []
    for n in listing():
        why = {m: cannot_code(n, m) for m in n.models}
        if outside(n.url):      # mandar código a internet lo decide una persona, agente por agente: ni se suma ni se saca a nadie
            if n.url not in away:
                cant.append({"name": n.name, "url": n.url, "kind": n.kind, "model": "", "why": T("está en internet: elegilo vos en cada agente")})
            continue
        good = [m for m in n.models if not why[m]]
        if not good or n.url not in pids:
            chat = [m for m in n.models if (n.info.get(m) or {}).get("chat") is not False]
            cant.append({"name": n.name, "url": n.url, "kind": n.kind, "model": short_model(chat[0]) if chat else "",
                         "why": why[chat[0]] if chat and why[chat[0]] else T("no responde") if not n.ok else T("no tiene un modelo que converse")})
            continue
        mine = [m for m in good if any(same_model(m, used[a]) for a in held.get(n.url, []))]
        slots = (n.sessions or 1) - (1 if n.url == main_url and (n.sessions or 1) > 1 else 0)
        # el que ya usan ahí; si no, uno que ya use el equipo; si no, el cargado con más contexto
        known = [m for m in good if any(same_model(m, u) for u in used.values())]
        pick = (mine or known or sorted(good, key=lambda m: -((n.info.get(m) or {}).get("context") or 0)))[0]
        spots[n.url] = {"node": n, "model": pick, "slots": slots, "agents": list(held.get(n.url, []))}
    for url, names in held.items():                      # un servidor que ya no sirve: sus agentes también se mudan
        if url not in spots:
            spots[url] = {"node": None, "model": "", "slots": 0, "agents": list(names)}
    roles = {p["id"]: role_of(p) for p in profiles() if not p.get("main")}
    order = lambda a: (_MOVE_FIRST.index(roles.get(a)) if roles.get(a) in _MOVE_FIRST else 99, a)          # noqa: E731
    ratio = lambda s, extra=0: (len(s["agents"]) + extra) / s["slots"] if s["slots"] else (float("inf") if s["agents"] else 0)      # noqa: E731
    moved = {}
    for _ in range(200):
        to = min((s for s in spots.values() if s["slots"]), key=lambda s: ratio(s, 1), default=None)
        frm = max(spots.values(), key=ratio, default=None)
        if not to or not frm or frm is to or not frm["agents"] or ratio(frm) - ratio(to, 1) < 1:
            break
        a = min(frm["agents"], key=order)
        frm["agents"].remove(a)
        to["agents"].append(a)
        moved[a] = to
    cloud = sum(n["usable"] for n in cap["by_node"] if not n["url"] or n["url"] in away)
    best = cloud + sum(min(len(s["agents"]), s["slots"]) for s in spots.values())
    moves = [{"agent": a, "model": _opencode_id(pids[s["node"].url], s["model"]), "node": s["node"].name,
              "short": short_model(s["model"])} for a, s in sorted(moved.items())]
    if best <= cap["total"]:
        best, moves = cap["total"], []
    return {"now": cap["total"], "best": best, "moves": moves, "cant": cant}


def _opencode_id(pid: str, model: str) -> str:
    """Cómo figura ese modelo en OpenCode (puede estar con la ruta entera del archivo)."""
    from .team import opencode_config
    ids = [m["id"] for p in opencode_config().get("providers") or [] if p["id"] == pid for m in p["models"]]
    return next((i for i in ids if same_model(i, model)), f"{pid}/{model.rsplit('/', 1)[-1]}")


def _main_url() -> str:
    from . import system
    try:
        return norm_url((system.models().get("main") or {}).get("url") or "")
    except NodeError:
        return ""
