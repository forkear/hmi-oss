"""Doble factor: el código de 6 números que da una app del teléfono (TOTP, RFC 6238), y los códigos de respaldo.

La clave se comparte con la app una sola vez: en la computadora se lee el QR; en el propio teléfono, donde no hay con qué
leerlo, el mismo enlace `otpauth://` abre la app con la cuenta cargada. Queda activo recién cuando la persona escribe un código
bueno: así nadie se queda afuera por un QR que no llegó a leer.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import struct
import time
from urllib.parse import quote, urlencode

STEP = 30
AROUND = 1                                # un código de antes o de después: el reloj del teléfono puede estar corrido
BACKUPS = 8
WAIT = 900                                # lo que dura una clave sin confirmar

_pending: dict[str, tuple[str, float]] = {}


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode()


def code_at(secret: str, step: int) -> str:
    h = hmac.new(base64.b32decode(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    at = h[-1] & 15
    return f"{(struct.unpack('>I', h[at:at + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


def matches(secret: str, code: str, after: int = 0) -> int:
    """El paso al que corresponde el código, o 0. `after`: el último usado; el mismo código no sirve dos veces."""
    now, found = int(time.time()) // STEP, 0
    for step in range(now - AROUND, now + AROUND + 1):
        if hmac.compare_digest(code_at(secret, step).encode(), code.encode()) and step > after:
            found = step
    return found


def clean(code: str) -> str:
    return re.sub(r"[\s-]+", "", str(code or "")).lower()[:40]


def new_backups() -> list[str]:
    abc = "abcdefghjkmnpqrstuvwxyz23456789"        # sin las que se confunden (i, l, o, 0, 1)
    return ["-".join("".join(secrets.choice(abc) for _ in range(4)) for _ in range(4)) for _ in range(BACKUPS)]


def digest(backup: str) -> str:
    return hashlib.sha256(clean(backup).encode()).hexdigest()      # 78 bits al azar: no hace falta uno lento


def qr(text: str) -> dict:
    """{"size", "path"} para dibujarlo en un SVG, o {} si no se puede (queda la clave para copiar)."""
    try:
        import segno
    except ImportError:
        return {}
    rows = [bytes(r) for r in segno.make(text, error="m", micro=False).matrix]
    path = []
    for y, row in enumerate(rows):
        for run in re.finditer(rb"\x01+", row):
            path.append(f"M{run.start()} {y}h{len(run[0])}v1h-{len(run[0])}z")
    return {"size": len(rows), "path": "".join(path)}


def pending(user: str, fresh: bool = False) -> str:
    """La clave que esa persona está por confirmar. La misma mientras dura, así no cambia si se equivoca de código."""
    now = time.time()
    for k in [k for k, (_, until) in _pending.items() if until < now]:
        del _pending[k]
    if fresh or user not in _pending:
        _pending[user] = (new_secret(), now + WAIT)
    return _pending[user][0]


def waiting(user: str) -> str:
    secret, until = _pending.get(user, ("", 0))
    return secret if until > time.time() else ""


def forget(user: str) -> None:
    _pending.pop(user, None)


def setup(user: str, place: str, fresh: bool = False) -> dict:
    """Lo que la pantalla necesita para asociar el teléfono."""
    secret = pending(user, fresh)
    issuer = f"HMI {place}".strip()
    uri = f"otpauth://totp/{quote(issuer)}:{quote(user)}?" + urlencode({"secret": secret, "issuer": issuer}, quote_via=quote)
    return {"uri": uri, "key": " ".join(secret[i:i + 4] for i in range(0, len(secret), 4)), "qr": qr(uri)}
