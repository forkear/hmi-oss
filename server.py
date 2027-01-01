#!/usr/bin/env python3
"""HMI.

  python server.py                 arrancar el servidor (HTTPS)
  python server.py set-password    cambiar la contraseña de una cuenta (./hmictl contrasena)
  python server.py two-factor [remove|require USUARIO]    el doble factor de cada cuenta (./hmictl doble-factor)
"""

import argparse
import getpass
import logging
import re
import sys

import uvicorn


def set_password() -> int:
    """Con la app parada (./hmictl contrasena la para y la vuelve a prender): si no, ella pisaría las sesiones cerradas."""
    from hmi.app import passwords, sessions, users
    from hmi.i18n import T

    who = ""
    if users.any():
        names = [u["username"] for u in users.listing()]
        print(T("Cuentas: {0}", ", ".join(names)))
        who = names[0] if len(names) == 1 else input(T("¿De quién?") + " ").strip().lower()
        if who not in names:
            print(T("no existe ese usuario"))
            return 1
    pw = getpass.getpass(T("Contraseña nueva (mínimo 8 caracteres): "))
    if len(pw) < 8:
        print(T("Muy corta."))
        return 1
    if getpass.getpass(T("Repetila: ")) != pw:
        print(T("No coinciden."))
        return 1
    if who:
        users.set_password(who, pw)
        sessions.revoke_user(who)
    else:
        passwords.set(pw)
        sessions.revoke_all()
    print(T("Contraseña guardada: se cerraron sus sesiones abiertas."))
    return 0


def two_factor(action: str, who: str) -> int:
    """Con la app andando: ella ve el cambio en el archivo y cierra las sesiones de antes (users.cut)."""
    from hmi.config import settings
    from hmi.i18n import T
    from hmi.users import UserError, UserStore

    users = UserStore(settings.data_dir / "users.json")
    who = who.strip().lower()
    if action:
        try:
            users.tfa_off(who, ask=action == "require", close=True)
        except UserError as e:
            print(f"{e}: {who}")
            return 1
        print(T("Listo: {0} entra solo con su contraseña. Se cerraron sus sesiones abiertas.", who) if action == "remove"
              else T("Listo: la próxima vez que {0} entre, va a tener que asociar su teléfono. Se cerraron sus sesiones abiertas.", who))
        return 0
    says = {"on": T("activado"), "ask": T("lo asocia la próxima vez que entre"), "": T("sin activar")}
    for u in users.listing():
        print(f"   {u['username']:<20} {says[u['two_factor']]}")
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
        try:
            from hmi.stack_init import repair_cert
            if repair_cert(settings.cert_file):
                print("Certificado rehecho: tenía un nombre que los navegadores rechazaban. En los dispositivos no hay que hacer nada.")
        except Exception as e:                                           # noqa: BLE001 — con el que hay, arranca igual
            print(f"No pude revisar el certificado: {e}")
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
    parser.add_argument("command", nargs="?", default="serve", choices=["serve", "set-password", "two-factor"])
    parser.add_argument("action", nargs="?", default="", choices=["", "remove", "require"])
    parser.add_argument("user", nargs="?", default="")
    args = parser.parse_args()
    if args.command == "two-factor":
        sys.exit(two_factor(args.action, args.user))
    sys.exit(set_password() if args.command == "set-password" else serve())
