"""Avisos en el teléfono aunque la app esté cerrada (Web Push).

Cada dispositivo que los activa deja su suscripción (data/push-subs.json, por persona). La HMI firma los avisos con su
par de claves VAPID (data/vapid.pem, se crea solo) y el navegador los muestra con el service worker (public/sw.js),
que no los muestra si la app está a la vista (ahí ya aparece la tarjeta).

En iPhone y iPad los avisos llegan solo con la app instalada en la pantalla de inicio (Safari → Compartir → Agregar).
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import threading
from pathlib import Path

from .i18n import T
from .config import settings

log = logging.getLogger("hmi.push")
_lock = threading.Lock()


def _vapid_path() -> Path:
    return settings.data_dir / "vapid.pem"


def _subs_path() -> Path:
    return settings.data_dir / "push-subs.json"


def _vapid():
    from py_vapid import Vapid01
    p = _vapid_path()
    if p.exists():
        return Vapid01.from_file(str(p))
    v = Vapid01()
    v.generate_keys()
    p.parent.mkdir(parents=True, exist_ok=True)
    v.save_key(str(p))
    p.chmod(0o600)
    return v


def public_key() -> str:
    """La clave pública (formato que pide pushManager.subscribe)."""
    from cryptography.hazmat.primitives import serialization
    raw = _vapid().public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _load() -> dict:
    try:
        return json.loads(_subs_path().read_text())
    except (OSError, ValueError):
        return {}


def _save(data: dict) -> None:
    p = _subs_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    tmp.chmod(0o600)
    tmp.replace(p)


def _valid(sub) -> bool:
    return isinstance(sub, dict) and str(sub.get("endpoint") or "").startswith("https://") \
        and isinstance(sub.get("keys"), dict) and sub["keys"].get("p256dh") and sub["keys"].get("auth")


def subscribe(user: str, sub: dict) -> int:
    if not _valid(sub):
        raise ValueError(T("suscripción inválida"))
    with _lock:
        data = _load()
        mine = [s for s in data.get(user, []) if s.get("endpoint") != sub["endpoint"]]
        mine.append({"endpoint": sub["endpoint"], "keys": {"p256dh": sub["keys"]["p256dh"], "auth": sub["keys"]["auth"]}})
        data[user] = mine[-6:]                       # hasta 6 dispositivos por persona
        _save(data)
    return len(data[user])


def unsubscribe(user: str, endpoint: str) -> None:
    with _lock:
        data = _load()
        data[user] = [s for s in data.get(user, []) if s.get("endpoint") != endpoint]
        _save(data)


def forget(user: str) -> None:
    with _lock:
        data = _load()
        if data.pop(user, None) is not None:
            _save(data)


def devices(user: str) -> int:
    return len(_load().get(user, []))


def _send(user: str, payload: str) -> int:
    from pywebpush import WebPushException, webpush
    sent, gone = 0, []
    for sub in _load().get(user, []):
        try:
            webpush(sub, payload, vapid_private_key=str(_vapid_path()),
                    vapid_claims={"sub": "mailto:avisos@hmi.invalid"}, ttl=6 * 3600, timeout=10)
            sent += 1
        except WebPushException as e:
            code = getattr(getattr(e, "response", None), "status_code", 0)
            if code in (404, 410):                    # el dispositivo dio de baja la suscripción
                gone.append(sub["endpoint"])
            else:
                log.warning("aviso a %s: %s", user, str(e)[:200])
        except Exception as e:  # noqa: BLE001 — sin red, etc.: no frena nada
            log.warning("aviso a %s: %s", user, str(e)[:200])
    for ep in gone:
        unsubscribe(user, ep)
    return sent


async def notify(user: str, title: str, body: str, data: dict | None = None) -> int:
    if not _load().get(user):
        return 0
    _vapid()
    payload = json.dumps({"title": title[:120], "body": body[:300], "data": data or {}}, ensure_ascii=False)
    return await asyncio.to_thread(_send, user, payload)


async def notify_all(title: str, body: str, data: dict | None = None, need: str = "team") -> int:
    """A cada persona con avisos activos cuyo rol puede ver eso."""
    from .runtime import users
    from .users import allowed
    total = 0
    for user in list(_load()):
        u = users.get(user)
        if u is None and users.any():           # la cuenta ya no está
            continue
        role = (u or {}).get("role") or "dueno"
        if allowed(role, need):
            total += await notify(user, title, body, data)
    return total
