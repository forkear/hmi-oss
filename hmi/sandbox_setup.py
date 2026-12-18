"""`python -m hmi.sandbox_setup [--aislar]`: lo que sandbox/setup.sh necesita de Python.

  - MODEL_HOSTS: los servidores de modelos (host:puerto) de OpenCode y de los perfiles de Hermes que están en la red
    local: el proxy del entorno aislado los deja pasar (todo lo demás de la red local queda cortado).
  - --aislar: pasa la terminal de cada subagente existente al entorno aislado (team_actions.isolate_profile).
"""

from __future__ import annotations

import ipaddress
import json
import socket
import sys
from pathlib import Path
from urllib.parse import urlparse

from .config import settings


def _private(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(socket.gethostbyname(host))
    except (OSError, ValueError):
        return False
    return ip.is_private or ip.is_loopback


def model_hosts() -> list[str]:
    urls = []
    try:
        cfg = json.loads((Path.home() / ".config" / "opencode" / "opencode.json").read_text())
        for prov in (cfg.get("provider") or {}).values():
            urls.append(((prov.get("options") or {}).get("baseURL") or ""))
    except (OSError, ValueError):
        pass
    import yaml
    for path in [settings.hermes_home / "config.yaml", *sorted((settings.hermes_home / "profiles").glob("*/config.yaml"))]:
        try:
            m = (yaml.safe_load(path.read_text()) or {}).get("model") or {}
        except (OSError, yaml.YAMLError):
            continue
        urls.append(m.get("base_url") or "" if isinstance(m, dict) else "")
    out = []
    for u in urls:
        p = urlparse(u)
        if not p.hostname:
            continue
        if p.hostname in ("localhost", "127.0.0.1", "::1"):
            continue                       # el contenedor no ve el localhost de la máquina
        hp = f"{p.hostname}:{p.port or (443 if p.scheme == 'https' else 80)}"
        if _private(p.hostname) and hp not in out:
            out.append(hp)
    return out


def main(argv: list[str]) -> int:
    if "--aislar" in argv:
        from .team_actions import existing_profiles, isolate_profile
        for name in existing_profiles():
            print(f"{name}: {'aislado' if isolate_profile(name) else 'ya estaba aislado'}")
        return 0
    print(" ".join(model_hosts()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
