#!/usr/bin/env python3
"""HMI.

  python server.py                 arrancar el servidor (HTTPS)
  python server.py set-password    definir o cambiar la contraseña (cierra todas las sesiones)
"""

import argparse
import getpass
import logging
import re
import sys

import uvicorn


def set_password() -> int:
    from hmi.app import passwords, sessions

    pw = getpass.getpass("Nueva contraseña (mínimo 8 caracteres): ")
    if len(pw) < 8:
        print("Muy corta.")
        return 1
    if getpass.getpass("Repetila: ") != pw:
        print("No coinciden.")
        return 1
    passwords.set(pw)
    sessions.revoke_all()
    print("Contraseña guardada. Se cerraron todas las sesiones abiertas.")
    return 0


def default_gateway() -> str:
    """La puerta de enlace de la ruta por defecto (/proc/net/route), o "" si no hay."""
    import socket
    import struct
    try:
        for line in open("/proc/net/route").read().splitlines()[1:]:
            f = line.split()
            if len(f) > 2 and f[1] == "00000000" and f[2] != "00000000":
                return socket.inet_ntoa(struct.pack("<L", int(f[2], 16)))
    except OSError:
        pass
    return ""


def serve() -> int:
    from hmi.config import settings

    tls = {}
    if settings.tls:
        if not settings.cert_file.exists() or not settings.key_file.exists():
            print(f"Faltan los certificados ({settings.cert_file}). Ver scripts/make-certs.sh")
            return 1
        tls = {"ssl_certfile": str(settings.cert_file), "ssl_keyfile": str(settings.key_file)}
    elif settings.host not in ("127.0.0.1", "::1", "localhost") and not settings.behind_proxy:
        print("Sin HTTPS solo se escucha en 127.0.0.1 (detrás de nginx). Revisá HMI_HOST / HMI_TLS.")
        return 1
    proxies = settings.trusted_proxies.strip()
    if not proxies and settings.behind_proxy:
        # en el stack el proxy de la máquina llega por la puerta de enlace de la red con salida: solo a esa se le cree
        proxies = default_gateway()
    uvicorn.run(
        "hmi.app:app",
        host=settings.host,
        port=settings.port,
        **tls,
        ws_max_size=12 * 1024 * 1024,
        # IP real y esquema del cliente, pero solo si vienen del proxy local (nginx)
        proxy_headers=bool(proxies),
        forwarded_allow_ips=proxies or None,
        server_header=False,
        log_level="info",
    )
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
                        datefmt="%H:%M:%S")
    # Los chequeos periódicos de salud no ensucian el log (el resto de pedidos a Hermes sí se ven).
    logging.getLogger("httpx").addFilter(
        lambda r: not any(x in r.getMessage() for x in ("/health ", "/audio/transcriptions \"HTTP/1.1 405"))
        and not re.search(r'GET .*"HTTP/\S+ 2', r.getMessage()))             # preguntar cómo está todo no es noticia
    parser = argparse.ArgumentParser(description="HMI")
    parser.add_argument("command", nargs="?", default="serve", choices=["serve", "set-password"])
    args = parser.parse_args()
    sys.exit(set_password() if args.command == "set-password" else serve())
