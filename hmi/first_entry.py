"""La primera vez: entrar leyendo un QR de la pantalla de la máquina, sin escribir usuario ni contraseña.

El QR lleva un código que sirve una sola vez y vence en un día. Vale solo mientras la cuenta tenga la contraseña provisoria que puso el
instalador y que se ve en esa misma pantalla: no abre nada que ella no abriera. Va después del «#» de la dirección: no queda en ningún
registro y abrir la página no lo gasta, lo manda la app (/api/enter).

  python -m hmi.first_entry https://192.168.1.50     dibuja el QR (nada, si ya no hace falta)
"""

from __future__ import annotations

import json
import secrets
import sys
import time

from .config import settings

LASTS = 24 * 3600


def _path():
    return settings.data_dir / "entrada.json"


def _read() -> dict:
    try:
        d = json.loads(_path().read_text())
        return d if isinstance(d, dict) and float(d.get("until") or 0) > time.time() and d.get("token") else {}
    except (OSError, ValueError, TypeError):
        return {}


def _waiting(users) -> str:
    """La cuenta que todavía tiene la contraseña del instalador."""
    return next((u["username"] for u in users.listing() if (users.get(u["username"]) or {}).get("temporary")), "")


def token(users) -> str:
    """El código de ahora, o uno nuevo si se usó o venció. "" si ya nadie tiene la contraseña provisoria."""
    if not _waiting(users):
        forget()
        return ""
    now = _read()
    if not now or now["until"] - time.time() < LASTS / 4:
        now = {"token": secrets.token_urlsafe(15), "until": time.time() + LASTS}
        from .auth import _write_private
        _write_private(_path(), now)
    return now["token"]


def use(users, given: str) -> str:
    """El usuario que entra con ese código, o "". Lo gasta."""
    who, now = _waiting(users), _read()
    if not who or not now or not given or not secrets.compare_digest(str(now["token"]).encode(), given.encode()):
        return ""
    if users.two_factor(who)["on"] or users.two_factor(who)["ask"]:
        return ""
    forget()
    return who


def forget() -> None:
    _path().unlink(missing_ok=True)


def main(address: str) -> int:
    from casa.vinculo import dibujo

    from .users import UserStore
    code = token(UserStore(settings.data_dir / "users.json"))
    if code:
        print(dibujo(f"{address}/#entrar={code}"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1].rstrip("/")))
