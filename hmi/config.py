"""Configuración. Todo se puede cambiar con variables de entorno (HMI_*)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from . import i18n

ROOT = Path(__file__).resolve().parent.parent


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


# El Hermes de la HMI. Nunca es, por defecto, el Hermes personal de la máquina (~/.hermes): la HMI trae el suyo y lo
# instala en su propia carpeta (o en su contenedor). Toda la HMI lo toma de acá: lecturas, la CLI y la API.
HERMES_HOME = Path(_env("HMI_HERMES_HOME", str(Path.home() / ".local" / "share" / "hmi" / "hermes"))).expanduser()


def _read_hermes_key() -> str:
    """API_SERVER_KEY del entorno o del .env del Hermes de la HMI."""
    key = _env("HERMES_API_KEY")
    if key:
        return key
    env_file = HERMES_HOME / ".env"
    try:
        for line in env_file.read_text().splitlines():
            if line.startswith("API_SERVER_KEY="):
                return line.split("=", 1)[1].strip().strip("'\"")
    except OSError:
        pass
    return ""


def _hermes_env() -> dict[str, str]:
    out = {}
    try:
        for line in (HERMES_HOME / ".env").read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip("'\"")
    except OSError:
        pass
    return out


def _hermes_vision() -> dict[str, str]:
    """Modelo de visión: HMI_VISION_URL/_MODEL/_KEY, o el auxiliary.vision de Hermes."""
    cfg: dict = {}
    try:
        import yaml
        data = yaml.safe_load((HERMES_HOME / "config.yaml").read_text()) or {}
        cfg = ((data.get("auxiliary") or {}).get("vision") or {})
    except Exception:  # noqa: BLE001 — sin Hermes local o sin PyYAML: solo variables de entorno
        pass
    env = _hermes_env()
    key = str(cfg.get("api_key") or "")
    if key.startswith("${") and key.endswith("}"):
        key = os.environ.get(key[2:-1]) or env.get(key[2:-1], "")
    return {"url": _env("HMI_VISION_URL", str(cfg.get("base_url") or "")).rstrip("/"),
            "model": _env("HMI_VISION_MODEL", str(cfg.get("model") or "")),
            "key": _env("HMI_VISION_KEY", key)}


def _hermes_embeddings() -> dict[str, str]:
    """Servicio de embeddings de la memoria LanceDB de Hermes (plugins.lancedb.embedding)."""
    cfg: dict = {}
    try:
        import yaml
        data = yaml.safe_load((HERMES_HOME / "config.yaml").read_text()) or {}
        cfg = (((data.get("plugins") or {}).get("lancedb") or {}).get("embedding") or {})
    except Exception:  # noqa: BLE001 — sin Hermes local o sin PyYAML: valores por defecto
        pass
    key_env = str(cfg.get("api_key_env") or "")
    key = (os.environ.get(key_env) or _hermes_env().get(key_env, "")) if key_env else ""
    return {"url": _env("HMI_EMBEDDINGS_URL", str(cfg.get("base_url") or "http://127.0.0.1:8300/v1")).rstrip("/"),
            "model": _env("HMI_EMBEDDINGS_MODEL", str(cfg.get("model") or "google/embeddinggemma-300m")),
            "key": _env("HMI_EMBEDDINGS_KEY", key)}


@dataclass(frozen=True)
class Settings:
    host: str = _env("HMI_HOST", "0.0.0.0")
    port: int = int(_env("HMI_PORT", "8200"))
    # HTTPS propio (por defecto). Detrás de nginx: HMI_TLS=0, HMI_HOST=127.0.0.1 y
    # HMI_TRUSTED_PROXIES=127.0.0.1 (solo de ahí se aceptan X-Forwarded-For / -Proto).
    tls: bool = _env("HMI_TLS", "1") != "0"
    trusted_proxies: str = _env("HMI_TRUSTED_PROXIES", "")
    cert_file: Path = Path(_env("HMI_CERT", str(ROOT / "certs" / "server.crt")))
    key_file: Path = Path(_env("HMI_KEY", str(ROOT / "certs" / "server.key")))
    public_dir: Path = ROOT / "public"
    data_dir: Path = Path(_env("HMI_DATA", str(ROOT / "data")))
    styles_url: str = _env("HMI_STYLES_URL", "https://hmi.forkear.com/estilos/lista.json")      # la galería de estilos (styles.py)

    # Hermes Agent API server (OpenAI-compatible)
    hermes_url: str = _env("HERMES_URL", "http://127.0.0.1:8642").rstrip("/")
    hermes_key: str = field(default_factory=_read_hermes_key)
    context_window: int = int(_env("HMI_CONTEXT_WINDOW", "120064"))

    # Visión: la HMI describe las fotos de la cámara y a Hermes solo le llega el texto.
    vision: dict = field(default_factory=_hermes_vision)

    # El Hermes de la HMI (ver HERMES_HOME arriba): perfiles, kanban, memoria, sesiones.
    hermes_home: Path = HERMES_HOME
    hermes_bin: str = _env("HMI_HERMES_BIN", "")          # vacío: el `hermes` del PATH
    # cómo se reinicia el Hermes de la HMI (nunca el que el usuario tenga para él)
    hermes_restart: str = _env("HMI_HERMES_RESTART", "systemctl --user restart hmi-hermes.service")
    embeddings: dict = field(default_factory=_hermes_embeddings)

    # Vista previa de los proyectos del equipo: https://p-<proyecto>.<preview_domain> (nginx → preview_port).
    preview_domain: str = _env("HMI_PREVIEW_DOMAIN", "")
    # prefijo de los nombres de las vistas previas (p-<proyecto>.<dominio>); otro si ese ya lo usa otra HMI del dominio
    preview_prefix: str = _env("HMI_PREVIEW_PREFIX", "p-")
    # detrás de un proxy (nginx, Caddy): sin TLS propio aunque escuche en todas las interfaces del contenedor
    behind_proxy: bool = _env("HMI_BEHIND_PROXY", "0") == "1"
    preview_port: int = int(_env("HMI_PREVIEW_PORT", "8210"))
    # Sin dominio (se entra por IP): cada vista previa abierta usa uno de estos puertos públicos, con su
    # propia sesión y sus cookies, separada de la HMI y de las otras. Vacío y sin dominio: no hay vista previa.
    preview_public: str = _env("HMI_PREVIEW_PUBLIC", "")
    preview_ports: str = _env("HMI_PREVIEW_APP_PORTS", "9100-9199")      # puertos internos para apps con servidor

    # Entorno aislado (sandbox/): el código de los proyectos corre en contenedores, nunca en esta máquina.
    # "docker" (lo normal) o "off" (solo para desarrollo/tests: corre en la máquina, sin aislamiento).
    sandbox: str = _env("HMI_SANDBOX", "docker")
    sandbox_image: str = _env("HMI_SANDBOX_IMAGE", "hmi-sandbox:1")
    sandbox_network: str = _env("HMI_SANDBOX_NETWORK", "hmi-sandbox")
    sandbox_state: Path = Path(_env("HMI_SANDBOX_STATE", str(Path.home() / ".local" / "share" / "hmi-sandbox")))
    # Instalación con el stack de contenedores (deploy/compose.yaml): OpenCode y `equipo` vienen dentro de la imagen
    # de trabajo, y el socket del equipo vive en un volumen de Docker (anda igual en Linux y en Mac).
    stack: bool = _env("HMI_STACK", "0") == "1"
    # Carpeta de esta máquina con proyectos para importar (project_import.py). En el stack se monta en /importar, solo
    # de lectura y solo en la app: los agentes no la ven. Vacío = importar desde una carpeta, apagado.
    import_dir: str = _env("HMI_IMPORT_DIR", "")
    import_mount: str = _env("HMI_IMPORT_MOUNT", "")

    # Voz
    stt_url: str = _env("HMI_STT_URL", "")
    stt_language: str = _env("HMI_STT_LANGUAGE", "")              # en qué idioma se habla, si nadie eligió ("" = el de la app)
    piper_voice: Path = Path(_env("HMI_PIPER_VOICE", str(ROOT / "voices" / "es_MX-claude-high.onnx")))
    voices_dir: Path = Path(_env("HMI_VOICES", str(ROOT / "voices")))      # voces de Piper descargadas
    voice_langs: str = _env("HMI_VOICE_LANGS", "")          # recorta el catálogo de voces a estos idiomas ("es,en"); vacío: todos
    screenshots_dir: Path = Path(_env("HMI_SCREENSHOTS", str(HERMES_HOME / "cache" / "screenshots")))

    # Seguridad
    disk_cap: float = float(_env("HMI_DISK_CAP", "5"))          # GB que puede ocupar un contenedor de trabajo; 0: sin tope
    session_days: int = int(_env("HMI_SESSION_DAYS", "30"))
    max_audio_bytes: int = 8 * 1024 * 1024
    max_image_bytes: int = 6 * 1024 * 1024
    max_text_chars: int = int(_env("HMI_MAX_TEXT", "12000"))   # largo máximo de un mensaje (se pueden pegar textos)


settings = Settings()
