"""Contraseña (scrypt), sesiones por cookie y freno a la fuerza bruta."""

from __future__ import annotations

import hashlib
import ipaddress
import hmac
import json
import os
import secrets
import time
from pathlib import Path

COOKIE_NAME = "hmi_session"

_SCRYPT = {"n": 2**15, "r": 8, "p": 1, "maxmem": 64 * 1024 * 1024, "dklen": 32}


def _write_private(path: Path, data: dict) -> None:
    """Escribir JSON de forma atómica y legible solo por el usuario."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{secrets.token_hex(4)}.tmp")       # nombre propio: dos escrituras a la vez no chocan
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


class PasswordStore:
    def __init__(self, path: Path):
        self.path = path

    def is_set(self) -> bool:
        return self.path.exists()

    def set(self, password: str) -> None:
        salt = secrets.token_bytes(16)
        digest = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
        _write_private(self.path, {"salt": salt.hex(), "hash": digest.hex(), **{
            k: v for k, v in _SCRYPT.items() if k != "maxmem"}})

    def verify(self, password: str) -> bool:
        try:
            data = json.loads(self.path.read_text())
            salt = bytes.fromhex(data["salt"])
            expected = bytes.fromhex(data["hash"])
            digest = hashlib.scrypt(
                password.encode(), salt=salt, n=data["n"], r=data["r"], p=data["p"],
                maxmem=_SCRYPT["maxmem"], dklen=len(expected))
        except (OSError, KeyError, ValueError):
            return False
        return hmac.compare_digest(digest, expected)


class SessionStore:
    """Tokens opacos en la cookie; en disco solo se guarda su SHA-256."""

    def __init__(self, path: Path, ttl_days: int):
        self.path = path
        self.ttl = ttl_days * 86400
        self.cut = lambda user: 0.0               # desde cuándo valen las de esa cuenta (users.cut): se puede cerrar desde otro proceso
        try:
            self.sessions: dict[str, dict] = json.loads(path.read_text())
        except (OSError, ValueError):
            self.sessions = {}
        self._prune()

    @staticmethod
    def _key(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def _save(self) -> None:
        _write_private(self.path, self.sessions)

    def _prune(self) -> None:
        now = time.time()
        expired = [k for k, s in self.sessions.items() if now - s["seen"] > self.ttl]
        for k in expired:
            del self.sessions[k]
        if expired:
            self._save()

    def create(self, user_agent: str, user: str = "") -> str:
        token = secrets.token_urlsafe(32)
        now = time.time()
        self.sessions[self._key(token)] = {"created": now, "seen": now, "ua": user_agent[:200], "user": user}
        self._save()
        return token

    def user_of(self, token: str | None) -> str:
        """El usuario de una sesión válida ("" en las de antes de que hubiera usuarios: son del Dueño)."""
        s = self.sessions.get(self._key(token)) if token else None
        return str((s or {}).get("user") or "")

    def revoke_user(self, user: str, keep: str | None = None) -> None:
        """keep: la sesión desde la que lo pide, que sigue abierta."""
        before, mine = len(self.sessions), self._key(keep) if keep else ""
        self.sessions = {k: v for k, v in self.sessions.items() if v.get("user") != user or k == mine}
        if len(self.sessions) != before:
            self._save()

    def valid(self, token: str | None) -> bool:
        if not token:
            return False
        s = self.sessions.get(self._key(token))
        if not s:
            return False
        now = time.time()
        if now - s["seen"] > self.ttl or s["created"] < self.cut(str(s.get("user") or "")):
            del self.sessions[self._key(token)]
            self._save()
            return False
        if now - s["seen"] > 3600:  # vencimiento deslizante, sin escribir en cada request
            s["seen"] = now
            self._save()
        return True

    def revoke(self, token: str | None) -> None:
        if token and self.sessions.pop(self._key(token), None):
            self._save()

    def revoke_all(self) -> None:
        self.sessions = {}
        self._save()


class LoginLimiter:
    """Bloqueo progresivo por IP: 5 fallos → 1 min, y se duplica en cada tanda."""

    FREE_ATTEMPTS = 5

    def __init__(self):
        self.state: dict[str, dict] = {}

    @staticmethod
    def _who(ip: str) -> str:
        """En IPv6 cada casa tiene una red entera: cambiar de dirección adentro no da más intentos."""
        try:
            a = ipaddress.ip_address(ip)
        except ValueError:
            return ip
        if a.version == 6:
            return str(a.ipv4_mapped or ipaddress.ip_network((a, 64), strict=False))
        return ip

    def retry_after(self, ip: str) -> int:
        ip = self._who(ip)
        s = self.state.get(ip)
        if not s:
            return 0
        return max(0, int(s.get("until", 0) - time.time()))

    def failure(self, ip: str) -> None:
        ip, now = self._who(ip), time.time()
        if len(self.state) > 5000:             # que una lluvia de direcciones no ocupe memoria sin fin
            self.state = {k: v for k, v in self.state.items() if v["until"] > now}
        s = self.state.setdefault(ip, {"fails": 0, "until": 0})
        s["fails"] += 1
        if s["fails"] >= self.FREE_ATTEMPTS:
            rounds = s["fails"] - self.FREE_ATTEMPTS
            s["until"] = time.time() + min(3600, 60 * 2**rounds)

    def success(self, ip: str) -> None:
        self.state.pop(self._who(ip), None)
