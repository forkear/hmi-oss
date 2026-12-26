"""Rumbo de un proyecto: hacia dónde va, escrito por el usuario. Vive en el AGENTS.md del proyecto (que los
agentes no pueden tocar), así lo leen las reuniones y también cada agente en cada tarea.

    # Nombre
    <objetivo: qué es y para quién>          ← la descripción que se escribió al crear el proyecto

    ## Rumbo
    ### Prioridades ahora
    …
    ### Fuera de alcance
    …
    ### Terminado cuando
    …

    ## Para el equipo …
"""

from __future__ import annotations

import json
import logging
import re

from .i18n import T
from . import projects
from .llm import LLMError, complete

log = logging.getLogger("hmi.rumbo")

PARTS = [("prioridades", "Prioridades ahora"), ("fuera", "Fuera de alcance"), ("terminado", "Terminado cuando")]
EMPTY = "(Describir el objetivo del proyecto.)"
UNDO = "Se deshizo un cambio"
MAX = {"objetivo": 1000, "prioridades": 1200, "fuera": 1200, "terminado": 800}


class RumboError(Exception):
    pass


def parse(text: str) -> dict:
    """AGENTS.md → {objetivo, prioridades, fuera, terminado} (vacío lo que no está)."""
    lines = text.splitlines()
    out = {k: "" for k in ("objetivo", *[p[0] for p in PARTS])}
    i = next((n for n, ln in enumerate(lines) if ln.startswith("# ")), -1)
    if i < 0:
        return out
    obj = []
    j = i + 1
    while j < len(lines) and not lines[j].startswith("## "):
        obj.append(lines[j])
        j += 1
    out["objetivo"] = "\n".join(obj).strip()
    start = next((n for n, ln in enumerate(lines) if ln.strip() == "## Rumbo"), -1)
    if start >= 0:
        cur = None
        for ln in lines[start + 1:]:
            if ln.startswith("## "):
                break
            head = re.match(r"^###\s+(.+?)\s*$", ln)
            if head:
                cur = next((k for k, label in PARTS if label.lower() == head.group(1).lower()), None)
                continue
            if cur:
                out[cur] += ln + "\n"
        for k, _ in PARTS:
            out[k] = out[k].strip()
    return out


def render(text: str, r: dict) -> str:
    """Reescribe el objetivo y la sección "## Rumbo" de un AGENTS.md; el resto queda igual."""
    lines = text.splitlines()
    i = next((n for n, ln in enumerate(lines) if ln.startswith("# ")), -1)
    if i < 0:
        raise RumboError(T("el AGENTS.md del proyecto no tiene título"))
    j = i + 1
    while j < len(lines) and not lines[j].startswith("## "):
        j += 1
    rest = lines[j:]
    # sacar la sección vieja de rumbo (si estaba)
    if rest and rest[0].strip() == "## Rumbo":
        k = 1
        while k < len(rest) and not rest[k].startswith("## "):
            k += 1
        rest = rest[k:]
    block = [lines[i], "", (r.get("objetivo") or "").strip() or EMPTY, ""]
    parts = [(label, (r.get(k) or "").strip()) for k, label in PARTS]
    if any(v for _, v in parts):
        block += ["## Rumbo"]
        for label, v in parts:
            if v:
                block += [f"### {label}", v, ""]
    return "\n".join(lines[:i] + block + rest).rstrip("\n") + "\n"


def clean(r: dict) -> dict:
    return {k: re.sub(r"\n{3,}", "\n\n", str(r.get(k) or "")).strip()[:n] for k, n in MAX.items()}


def read(slug: str) -> dict:
    if not projects.exists(slug):
        raise RumboError(T("ese proyecto no existe"))
    try:
        return parse((projects.meta(projects.path_of(slug)) / projects.AGENTS).read_text(errors="replace"))
    except OSError:
        return parse("")


def write(slug: str, r: dict, motivo: str = "") -> dict:
    """Guarda el rumbo en AGENTS.md y hace un commit solo de ese archivo (con el motivo, para la historia)."""
    if not projects.exists(slug):
        raise RumboError(T("ese proyecto no existe"))
    r = clean(r)
    if len(r["objetivo"]) < 5:
        raise RumboError(T("escribí el objetivo del proyecto"))
    path = projects.meta(projects.path_of(slug)) / projects.AGENTS       # en un importado, .hmi/ (con su propio git)
    try:
        old = path.read_text(errors="replace")
    except OSError:
        old = f"# {projects.name_of(slug)}\n"
    new = render(old, r)
    if new != old:
        projects.set_finished(slug, None)          # rumbo nuevo: hay algo más para hacer
        path.write_text(new)
        try:
            projects._git(path.parent, "add", projects.AGENTS)
            msg = ["-m", "Rumbo del proyecto"] + (["-m", motivo.strip()[:400]] if motivo.strip() else [])
            projects._git(path.parent, "commit", "-q", *msg, "--", projects.AGENTS)
        except projects.ProjectError as e:
            log.warning("rumbo de %s guardado sin commit: %s", slug, e)
        log.info("rumbo de %s actualizado", slug)
    return r


def history(slug: str, limit: int = 20) -> list[dict]:
    """Cómo fue cambiando el rumbo: cada commit de "Rumbo del proyecto" (y el de creación), con su motivo."""
    if not projects.exists(slug):
        return []
    try:
        out = projects._git(projects.meta(projects.path_of(slug)), "log", f"-{limit}", "--format=%h%x1f%ct%x1f%s%x1f%b%x1e",
                            "--", projects.AGENTS, check=False)
    except Exception:  # noqa: BLE001
        return []
    items = []
    for rec in out.split("\x1e"):
        parts = rec.strip().split("\x1f")
        if len(parts) < 3:
            continue
        h, ts, subject = parts[:3]
        body = parts[3].strip() if len(parts) > 3 else ""
        items.append({"hash": h, "ts": int(ts or 0), "subject": subject, "motivo": body})
    return items


def undo(slug: str) -> dict:
    """Vuelve el rumbo a como estaba antes del último cambio. Queda en la historia como un cambio más."""
    hist = [h for h in history(slug, 60) if h["subject"] == "Rumbo del proyecto"]
    # cada "deshacer" ya anuló el cambio que lo precede: se saltean de a pares, así "deshacé" dos veces
    # vuelve dos pasos atrás (y no va y viene entre los dos últimos)
    pending, last = 0, None
    for h in hist:
        if h["motivo"].startswith((UNDO, "A change was undone")):
            pending += 1
        elif pending:
            pending -= 1
        else:
            last = h
            break
    if last is None:
        raise RumboError(T("el rumbo no tiene cambios para deshacer"))
    try:
        old = projects._git(projects.meta(projects.path_of(slug)), "show", f"{last['hash']}^:{projects.AGENTS}")
    except projects.ProjectError as e:
        raise RumboError(T("no encontré la versión anterior ({0})", e)) from None
    before = parse(old)
    if len(before.get("objetivo") or "") < 5:
        before["objetivo"] = read(slug).get("objetivo") or ""
    return write(slug, before, f"{T(UNDO)} ({last['motivo'] or T('sin motivo')})")


def text_for_agents(r: dict) -> str:
    """El rumbo como lo leen los agentes en la reunión."""
    out = [f"Objetivo del proyecto (lo definió el usuario): {r.get('objetivo') or '(sin definir)'}"]
    for k, label in PARTS:
        if r.get(k):
            out.append(f"{label}: {r[k]}")
    return "\n".join(out)


PROMPT = """El usuario te cuenta con sus palabras hacia dónde quiere llevar su proyecto «{name}». Ordenalo en el rumbo del proyecto, sin inventar nada que no haya dicho. Respondé SOLO con JSON válido:
{{"objetivo": "<qué es y para quién, 1 a 3 frases>", "prioridades": "<en qué conviene avanzar ahora; viñetas con '- ' o vacío>", "fuera": "<qué NO hay que hacer; viñetas con '- ' o vacío>", "terminado": "<cómo se sabe que está listo; viñetas con '- ' o vacío>"}}
Si algo no lo dijo, dejalo vacío, salvo el objetivo: si no lo dijo, usá el actual. Escribí en forma impersonal ("sin que se pidan", "que el usuario lo pida"): nunca asumas el género de quien habla (nada de "él" ni "ella").

Objetivo actual: {current}

Lo que contó: «{text}»"""


async def draft(slug: str, text: str) -> dict:
    text = (text or "").strip()
    if len(text) < 8:
        raise RumboError(T("contá un poco más hacia dónde querés llevar el proyecto"))
    cur = read(slug)
    from . import usage
    usage.scope.set({"slug": slug})
    try:
        raw = await complete([{"role": "user", "content": PROMPT.format(
            name=projects.name_of(slug), current=cur.get("objetivo") or "(sin definir)", text=text[:3000])}],
            max_tokens=800, temperature=0.2)
    except LLMError as e:
        raise RumboError(str(e)) from e
    raw = re.sub(r"<think>.*?</think>", "", raw or "", flags=re.S)
    m = re.search(r"\{.*\}", raw, re.S)
    try:
        data = json.loads(m.group(0)) if m else None
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise RumboError(T("no pude ordenarlo: probá contarlo de nuevo"))
    out = clean(data)
    if len(out["objetivo"]) < 5:
        out["objetivo"] = cur.get("objetivo") or ""
    return out
