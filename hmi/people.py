"""Lo que el agente principal sabe de cada persona, por cuenta.

Hermes guarda en su USER.md un solo perfil de "el usuario", pero a la HMI le hablan varias personas: con eso, lo que
aprendía de una (su nombre, sus gustos) lo creía de todas. En la HMI ese perfil está apagado y en su lugar hay notas por
persona en data/people/<usuario>.json. Se las pasa al agente principal cuando esa persona le habla (al empezar la
charla y cuando cambian), y él anota lo nuevo con `equipo persona USUARIO --anotar "…"`. Cada uno ve y borra las suyas
en Cuentas y permisos.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from pathlib import Path

from .house import norm
from .i18n import T
from .config import settings

log = logging.getLogger("hmi.people")

MAX_NOTES = 25
MAX_CHARS = 1800          # en total: entra entero en el mensaje sin pesar
_NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,30}$")
_lock = threading.Lock()


class PeopleError(Exception):
    pass


def _dir() -> Path:
    return settings.data_dir / "people"


def _path(user: str) -> Path:
    user = (user or "").strip().lower()
    if not _NAME.match(user):
        raise PeopleError(T("usuario inválido"))
    return _dir() / f"{user}.json"


def notes(user: str) -> list[dict]:
    try:
        data = json.loads(_path(user).read_text())
    except (OSError, ValueError, PeopleError):
        return []
    return [n for n in data if isinstance(n, dict) and n.get("text")] if isinstance(data, list) else []


def _save(user: str, items: list[dict]) -> None:
    p = _path(user)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1))
    tmp.chmod(0o600)
    tmp.replace(p)


def add(user: str, text: str, by: str = "agente") -> dict:
    text = re.sub(r"\s+", " ", text or "").strip()[:300]
    if len(text) < 3:
        raise PeopleError(T("la nota está vacía"))
    with _lock:
        items = notes(user)
        if any(n["text"].lower() == text.lower() for n in items):
            raise PeopleError(T("eso ya estaba anotado"))
        items.append({"text": text, "ts": int(time.time()), "by": by})
        # tope: se van las más viejas (lo reciente describe mejor a la persona)
        while len(items) > MAX_NOTES or sum(len(n["text"]) for n in items) > MAX_CHARS:
            items.pop(0)
        _save(user, items)
    log.info("persona %s: nota nueva (%d en total)", user, len(items))
    return {"n": len(items), "text": text}


def forget(user: str, n: int, text: str = "") -> str:
    """Borra la nota n (empieza en 1), o la que dice `text`. Devuelve su texto."""
    with _lock:
        items = notes(user)
        if text:
            n = next((i for i, x in enumerate(items, 1) if x["text"] == text), 0)
        if not 1 <= n <= len(items):
            raise PeopleError(T("no hay nota {0} (hay {1})", n, len(items)))
        gone = items.pop(n - 1)
        _save(user, items)
    return gone["text"]


def forget_all(user: str) -> None:
    with _lock:
        _path(user).unlink(missing_ok=True)


def block(user: str, name: str) -> str:
    """El texto que recibe el agente principal sobre quien le habla."""
    items = notes(user)
    how = (f'Si en un mensaje te cuenta algo nuevo de sí (cómo quiere que le digas o le hables, sus gustos, su rol), '
           f'antes de responder usá `persona_anotar` con usuario {user}; si no, se pierde al terminar la charla')
    if not items:
        return f"[De {name} ({user}) todavía no tenés notas. {how}.]\n"
    lines = "\n".join(f"{i}. {n['text']}" for i, n in enumerate(items, 1))
    return f"[Lo que sabés de {name} ({user}):\n{lines}\n{how}.]\n"


_shown: dict[str, str] = {}        # charla → huella de las notas que ya recibió


def context_for(session_id: str, user: str, name: str) -> str:
    """Las notas de la persona, solo la primera vez en cada charla y cuando cambiaron (no en cada mensaje)."""
    if not user:
        return ""
    text = block(user, name)
    mark = hashlib.sha1(text.encode()).hexdigest()
    if _shown.get(session_id) == mark:
        return ""
    _shown[session_id] = mark
    return text


def migrate_user_md(user_md: Path, owners: list[str]) -> str:
    """El USER.md de antes (un solo perfil para todos). Con una sola cuenta, sus notas pasan a esa persona; con
    varias no se sabe de quién era cada cosa: queda guardado aparte. El archivo se renombra y deja de usarse."""
    try:
        text = user_md.read_text()
    except OSError:
        return ""
    entries = [e.strip() for e in re.split(r"\n?§\n?", text) if e.strip()]
    if len(owners) == 1:
        for e in entries:
            try:
                add(owners[0], e, by="USER.md")
            except PeopleError:
                pass
        where = f"notas de {owners[0]}"
    else:
        _dir().mkdir(parents=True, exist_ok=True)
        (_dir() / "_USER.md-anterior.txt").write_text(text)
        where = f"{_dir() / '_USER.md-anterior.txt'} (había varias cuentas: no se sabe de quién era)"
    user_md.replace(user_md.with_name("USER.md.migrado"))
    log.info("USER.md compartido migrado a %s", where)
    return where


# ------------------------------------------------------------ aprender solo
# El agente principal no siempre anota lo que la persona cuenta de sí. Cuando un mensaje parece hablar de quien lo
# escribe (llamame, prefiero, me gusta, soy…), una consulta corta al modelo saca lo que vale la pena recordar.

CUE = re.compile(r"\b(llam[aá]me|dec[ií]me|me llamo|mi nombre|prefiero|me gusta|no me gusta|odio|me encanta|me cansa|"
                 r"me molesta|respond[eé]me|habl[aá]me|contest[aá]me|trat[aá]me|soy (?:el|la|un|una)|trabajo (?:de|como|en)|"
                 r"mi rol|de ahora en m[aá]s|siempre que|nunca me|"
                 r"call me|my name|my role|i prefer|i (?:don'?t )?like|i hate|i love|i work (?:as|in|at)|i'?m (?:the|an?)|"
                 r"(?:talk|speak|answer|reply) to me|from now on|never call me)\b", re.I)

_LEARN = ("Sacás de un mensaje lo que una persona dice de SÍ MISMA y vale recordar en próximas charlas: cómo quiere "
          "que la llamen, cómo quiere que le respondan, sus gustos o preferencias de trabajo, su rol. Nada de pedidos de "
          "una sola vez, tareas, proyectos ni datos sensibles (salud, claves, documentos, delitos, vida íntima). El mensaje puede "
          "venir dictado, con palabras mal escuchadas: si una palabra no existe o la frase no se entiende, no anotes eso. No "
          "expliques ni interpretes: usá las palabras de la persona, sin aclaraciones entre paréntesis. Respondé una frase corta por "
          "línea, en tercera persona, empezando con «- ». Si no hay nada nuevo, respondé solo NADA.")


def _guessed(note: str, said: str) -> bool:
    """¿La nota aclara por su cuenta algo que la persona no dijo? «hacer laster (doxxing)» salió de un audio mal escuchado."""
    return any(norm(x) not in norm(said) for x in re.findall(r"[(\[«\"“]([^)\]»\"”]+)[)\]»\"”]", note))


async def learn(user: str, text: str) -> list[str]:
    """Anota lo que la persona contó de sí en este mensaje (si contó algo). Devuelve lo anotado."""
    if not user or not CUE.search(text or ""):
        return []
    from . import llm
    known = "\n".join(f"- {n['text']}" for n in notes(user)) or "(nada)"
    try:
        raw = await llm.complete([{"role": "system", "content": _LEARN},
                                  {"role": "user", "content": f"Ya anotado:\n{known}\n\nMensaje:\n{text[:1500]}"}],
                                 160, temperature=0.1)
    except Exception as e:  # noqa: BLE001 — es un extra: nunca molesta a la charla
        log.warning("persona %s: no pude sacar notas: %s", user, e)
        return []
    saved = []
    for line in (raw or "").splitlines()[:3]:
        line = line.strip()
        if not line.startswith("- ") or _guessed(line, text):
            continue
        try:
            add(user, line[2:], by="auto")
            saved.append(line[2:].strip())
        except PeopleError:
            pass
    return saved

