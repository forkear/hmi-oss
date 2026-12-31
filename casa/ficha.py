"""La ficha: lo que una aplicación necesita de la casa. Es el acuerdo entre HMI (que la escribe al publicar) y la casa (que la
cumple), por eso vive en un archivo solo y sin dependencias: lo usan los dos.

  {"v": 1, "slug": "gastos", "nombre": "Gastos", "tipo": "web" | "sitio",
   "carpeta": "public",                    sitio: dónde está el index.html ("" = la raíz)
   "comando": ".venv/bin/python app.py",   web: cómo arranca; $PORT es el puerto que le toca
   "preparar": "pip install …",            web: se corre al publicar (dependencias y migraciones)
   "entorno": {"CLAVE": "valor"}, "espera": 60,
   "guarda": ["db.sqlite3", "media/"],     lo que sobrevive a las versiones (con / al final, una carpeta)
   "base": true,                           quiere una base Postgres (la recibe en DATABASE_URL)
   "version": "a1b2c3d", "cambio": "qué trae esta versión"}
"""

from __future__ import annotations

import re

VERSION = 1
SLUG = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?")
_ENV = re.compile(r"[A-Z][A-Z0-9_]{0,40}")
_RUTA = re.compile(r"[\w][\w. -]*(?:/[\w][\w. -]*)*/?")
# Los pone la casa: si los cambiara la ficha, la aplicación no se vería o perdería su base
PROPIAS = {"PORT", "HOST", "DATABASE_URL", "SECRET_KEY", "HOME", "PATH", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "LD_PRELOAD", "AI_BASE_URL", "AI_API_KEY"}


class FichaError(ValueError):
    pass


def _texto(d: dict, k: str, n: int) -> str:
    v = d.get(k) or ""
    if not isinstance(v, str) or len(v) > n or "\0" in v:
        raise FichaError(k)
    return v.strip()


def ruta(v) -> str:
    """Una ruta de adentro de la aplicación: ni absoluta, ni con «..», ni oculta."""
    if not isinstance(v, str) or len(v) > 200 or not _RUTA.fullmatch(v) or ".." in v:
        raise FichaError(f"ruta: {str(v)[:60]}")
    return v


def revisar(d) -> dict:
    """La ficha limpia, o FichaError con el campo que está mal. Lo que no se conoce se descarta."""
    if not isinstance(d, dict):
        raise FichaError("ficha")
    if d.get("v") != VERSION:
        raise FichaError("v")
    if not isinstance(d.get("slug"), str) or not SLUG.fullmatch(d["slug"]) or "--" in d["slug"]:
        raise FichaError("slug")
    if d.get("tipo") not in ("web", "sitio"):
        raise FichaError("tipo")
    out = {"v": VERSION, "slug": d["slug"], "tipo": d["tipo"], "nombre": _texto(d, "nombre", 80) or d["slug"],
           "version": _texto(d, "version", 40), "cambio": _texto(d, "cambio", 200)}
    if d["tipo"] == "sitio":
        out["carpeta"] = ruta(d["carpeta"]).strip("/") if d.get("carpeta") else ""
        return out
    out["comando"] = _texto(d, "comando", 1000)
    if not out["comando"]:
        raise FichaError("comando")
    out["preparar"] = _texto(d, "preparar", 4000)
    env = d.get("entorno") or {}
    if not isinstance(env, dict) or len(env) > 60:
        raise FichaError("entorno")
    out["entorno"] = {k: str(v)[:4000] for k, v in env.items() if isinstance(k, str) and _ENV.fullmatch(k) and k not in PROPIAS}
    guarda = d.get("guarda") or []
    if not isinstance(guarda, list) or len(guarda) > 40:
        raise FichaError("guarda")
    out["guarda"] = list(dict.fromkeys(ruta(x) for x in guarda))
    limpias = [x.strip("/") for x in out["guarda"]]
    if any(a != b and a.startswith(b + "/") for a in limpias for b in limpias) or len(set(limpias)) != len(limpias):
        raise FichaError("guarda")
    out["base"] = bool(d.get("base"))
    try:
        out["espera"] = min(max(int(d.get("espera") or 60), 5), 600)
    except (TypeError, ValueError):
        raise FichaError("espera") from None
    return out
