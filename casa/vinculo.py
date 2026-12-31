"""Conectar una Infra con HMI sin copiar la clave: un código corto que sirve una sola vez, o el QR que lo lleva.

El código no viaja. HMI manda una prueba de que lo sabe, atada a la huella del certificado de quien le contestó: si alguien se metió
en el medio, la huella es otra y la prueba no sirve. Infra contesta con la clave y su propia prueba, así HMI tampoco se conecta a una
máquina que no lo sabía. Probar códigos con una prueba robada es lento a propósito (scrypt).

Lo usan los dos lados: casa/puerta.py y hmi/casa.py. Solo biblioteca estándar.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from itertools import groupby

ABC = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"          # sin las que se confunden (0 y O, 1, I y L)
LARGO = 8
DURA = 24 * 3600
_QR = re.compile(r"(HTTPS://[A-Z0-9.-]{1,200}:\d{1,5})/V/([0-9A-Z]{8})/([0-9A-F]{32})")


def nuevo() -> str:
    return "".join(secrets.choice(ABC) for _ in range(LARGO))


def lindo(codigo: str) -> str:
    return f"{codigo[:4]}-{codigo[4:]}"


def limpio(texto: str) -> str:
    """El código como lo escriba la persona (minúsculas, espacios, guion), o "" si no es uno."""
    c = re.sub(r"[\s-]", "", texto).upper()
    return c if len(c) == LARGO and all(x in ABC for x in c) else ""


def texto_qr(maquina: str, puerto: int, codigo: str, huella: str) -> str:
    """En mayúsculas el QR sale más chico. Es una dirección de Infra: si se lee con la cámara común, ahí se explica qué hacer."""
    return f"https://{maquina}:{puerto}/v/{codigo}/{huella}".upper()


def leer_qr(texto: str) -> tuple[str, str, str] | None:
    """(dirección, código, huella)"""
    m = _QR.fullmatch(texto.strip().upper())
    return (m[1].lower(), m[2], m[3].lower()) if m and limpio(m[2]) else None


def prueba(codigo: str, huella: str, quien: str, *partes: str) -> str:
    k = hashlib.scrypt(codigo.encode(), salt=f"hmi-infra:{huella}".encode(), n=2**14, r=8, p=1, dklen=32)
    return hmac.new(k, "\n".join((quien, *partes)).encode(), hashlib.sha256).hexdigest()


def dibujo(texto: str, grande: bool = False) -> str:
    """El QR para una terminal, con los colores puestos para que se lea con cualquier fondo: dos filas por renglón. `grande`: solo fondos
    de color y espacios, para el monitor de una máquina sin escritorio (la letra de la consola de Debian no tiene medios bloques)."""
    import segno
    borde = 2
    m = [bytes(r) for r in segno.make(texto, error="l", micro=False).matrix]
    n = len(m) + 2 * borde

    def claro(y: int, x: int) -> bool:
        return not (borde <= y < n - borde and borde <= x < n - borde and m[y - borde][x - borde])
    if grande:
        return "\n".join("".join(f"\033[{47 if c else 40}m{'  ' * len(list(g))}" for c, g in groupby(claro(y, x) for x in range(n))) + "\033[0m" for y in range(n))
    filas = ("".join(" ▄▀█"[2 * claro(y, x) + (y + 1 >= n or claro(y + 1, x))] for x in range(n)) for y in range(0, n, 2))
    return "\n".join(f"\033[1;37;40m{f}\033[0m" for f in filas)
