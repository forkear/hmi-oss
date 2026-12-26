"""Lo que la persona pidió, contra lo que se planeó y lo que se hizo.

La verificación de siempre dice si el trabajo anda; no si es el que pidieron. Acá una consulta corta al modelo principal
compara las dos cosas, dos veces: al armar el plan (lo que dijo la persona contra lo que dicen las tareas) y al terminar
cada tarea (el pedido contra lo que quedó de verdad). Es una ayuda: si el modelo no contesta, todo sigue igual."""

from __future__ import annotations

import asyncio
import logging
import re
import subprocess
import time
from pathlib import Path

log = logging.getLogger("hmi.asked")

WORDS_FOR = 45 * 60         # lo que se dijo hace más que esto es otra conversación
MAX_WORK = 24000            # con más que esto el modelo compara de memoria y se equivoca: no se compara
_heard: dict[str, list[tuple[float, str, str]]] = {}      # persona → (cuándo, charla, qué dijo)


def hear(user: str, session: str, text: str) -> None:
    said = _heard.setdefault(user, [])
    said.append((time.time(), session, (text or "").strip()[:3000]))
    del said[:-12]


def words(user: str) -> str:
    """Lo que esa persona viene diciendo en la charla en curso, tal cual."""
    said = _heard.get(user) or []
    now = time.time()
    return "\n".join(f"- {t}" for at, s, t in said if t and s == said[-1][1] and now - at < WORDS_FOR)[-7000:]


def settled(user: str) -> None:
    """Arrancó el plan: lo que se diga desde acá es otro pedido."""
    _heard.pop(user, None)


async def _lines(system: str, text: str, most: int = 6) -> list[str]:
    from . import llm
    try:
        raw = await llm.complete([{"role": "system", "content": system}, {"role": "user", "content": text}], 500, temperature=0.1, read_timeout=90)
    except Exception as e:  # noqa: BLE001 — es un control de más: nunca frena el trabajo
        log.warning("no pude comparar con el pedido: %s", e)
        return []
    out = [re.sub(r"\s+", " ", ln.strip()[2:]).strip()[:260] for ln in (raw or "").splitlines() if ln.strip().startswith(("- ", "* "))]
    return [ln for ln in out if len(ln) > 5 and not re.match(r"nada\b|ningun", ln, re.I)][:most]


_SURE = """Otro control anotó reclamos sobre {what}. Muchos están mal. Para cada uno buscá en los textos y decidí:
- VALE: la persona pidió (o descartó) esa cosa concreta y se ve que no está, o que hay otra.
- VALE también si la persona dijo que algo no lo quería y el plan no lo aclara, o si ese trabajo lo hizo igual.
- NO: está, aunque sea dicho con otras palabras; se deduce; el texto no alcanza para saberlo; es de gusto («linda», «moderna»); \
es de quién lo hace, cómo se entrega o para qué; o el reclamo pide más detalle del que dio la persona.
Respondé un renglón por reclamo, en orden: el número, un motivo de hasta 12 palabras, y al final VALE o NO. Ejemplo: «2. la escalera figura en la planta baja: NO»."""


async def _sure(what: str, text: str, claims: list[str]) -> list[str]:
    """Los reclamos que siguen en pie en una segunda mirada: una alarma falsa molesta más que lo que ayuda una cierta."""
    if not claims:
        return []
    from . import llm
    asks = "\n".join(f"{i}. {c}" for i, c in enumerate(claims, 1))
    try:
        raw = await llm.complete([{"role": "system", "content": _SURE.format(what=what)}, {"role": "user", "content": f"{text}\n\nRECLAMOS:\n{asks}"}],
                                 500, temperature=0, read_timeout=90)
    except Exception as e:  # noqa: BLE001
        log.warning("no pude revisar los reclamos: %s", e)
        return []
    good = {int(m[1]) for m in re.finditer(r"^\W*(\d+)\b.*\bVALE\W*$", raw or "", re.M)}
    return [c for i, c in enumerate(claims, 1) if i in good]


_PLAN = """Comparás lo que dijo una persona con el plan de trabajo que se armó. Buscás lo que la persona pidió, o dijo que NO quería, y \
que en el plan no figura: medidas, lugares, cantidades, tamaños («gigantesco»), colores, cosas que descartó.
Lo que la persona dijo viene dictado: puede tener palabras mal escuchadas. Si algo no se entiende, no lo pongas. Si cambió de idea, vale lo último.
No cuentes lo que ya está dicho con otras palabras, ni saludos, ni preguntas, ni quién lo hace, ni el nombre del proyecto, ni pedidos sobre otra cosa.
Primero fijate en lo que dijo que NO quería («sin…», «no quiero…», «por ahora no»): si el plan no lo aclara, el equipo lo hace igual, así que va siempre.
Respondé un renglón por cosa que falta, empezando con «- ». Si no falta nada, respondé solo NADA."""


_REFUSES = re.compile(r"\b(?:no (?:quiero|quisiera|hace falta|necesito|pongas?|hagas?|agregues?|uses?|lleva|va)|sin|nada de|por ahora no|don't want|no need|without)\b", re.I)


def refused(said: str, plan: str) -> list[str]:
    """Lo que dijo que no quería y el plan ni nombra. Al modelo se le pasa: para él, si no está en el plan, está bien."""
    from .house import norm
    known, out = norm(plan), []
    for part in re.split(r"[.;\n!?]+", said):
        m = _REFUSES.search(part)
        nouns = [w for w in re.findall(r"\w{5,}", norm(part[m.end():])) if w not in ("ahora", "quiero", "momento", "solamente")] if m else []
        if nouns and nouns[0][:6] not in known:
            out.append(f"Dijo «{part.strip(' -')[:160]}» y el plan no lo aclara")
    return out[-3:]


async def missing(user: str, plan: str) -> list[str]:
    """Lo que la persona dijo y el plan se olvidó."""
    said = words(user)
    if len(said) < 40:
        return []
    text = f"LO QUE DIJO LA PERSONA:\n{said}\n\nEL PLAN:\n{plan[:9000]}"
    return await _sure("lo que a un plan de trabajo le falta de lo que dijo la persona", text, [*refused(said, plan), *await _lines(_PLAN, text)])


_WORK = """Controlás si un trabajo terminado cumple lo que se pidió. Te paso el PEDIDO y LO QUE QUEDÓ HECHO, sacado de los archivos por un programa.
Revisá el pedido punto por punto. Anotá solo los puntos del pedido que con seguridad NO se cumplen según lo que quedó hecho.
Si lo que quedó hecho no alcanza para saberlo, o podría estar resuelto de otra forma, no lo anotes. No inventes requisitos ni opines de calidad.
Respondé un renglón por punto que no se cumple, empezando con «- »: qué se pidió y qué hay en su lugar. Si se cumple todo, respondé solo NADA."""


async def short_of(request: str, done: str) -> list[str]:
    text = f"PEDIDO: {request}\n\nLO QUE QUEDÓ HECHO:\n{done}"
    return await _sure("lo que a un trabajo terminado le falta del pedido", text, await _lines(_WORK, text))


def _stays_home(model: str) -> bool:
    """¿Se le puede mostrar el trabajo al modelo principal? No, si está en internet y el agente trabaja sin salir de la red."""
    from . import nodes, system
    from .team import provider_urls
    main = system.models().get("main") or {}
    if not main.get("url"):
        return False
    if not nodes.outside(main["url"]):
        return True
    url = provider_urls().get(model.partition("/")[0], "")
    return not url or nodes.outside(url)


def work(base: Path, changed: list[str], kind: str) -> str:
    """Lo que quedó hecho, en texto. "" si es demasiado para compararlo bien."""
    if kind == "house":
        from . import house
        return "\n".join(f"- {x}" for x in house.facts(base)) if (base / house.FILE).is_file() else ""
    git = lambda *a: subprocess.run(["git", "-C", str(base), "-c", "core.quotepath=off", *a], capture_output=True, text=True, errors="replace", timeout=20).stdout      # noqa: E731
    files = [f for f in changed if not f.endswith(("NOTAS.md", ".lock", "package-lock.json", ".svg", ".min.js"))]
    if not files:
        return ""
    fresh = set(git("ls-files", "--others", "--exclude-standard").splitlines())
    out = [git("diff", "HEAD", "-U6", "--", *[f for f in files if f not in fresh])] if any(f not in fresh for f in files) else []
    for f in files:
        p = base / f
        if f in fresh and not p.is_symlink() and p.is_file() and p.resolve().is_relative_to(base.resolve()):
            if p.stat().st_size > MAX_WORK:
                return ""
            data = p.read_bytes()
            out.append(f"Archivo nuevo {f}:\n" + ("(no es de texto)" if b"\0" in data else data.decode(errors="replace")))
    text = "\n\n".join(x for x in out if x.strip())
    return "" if len(text) > MAX_WORK or not text.strip() else "(Solo lo que cambió en esta tarea: lo que el proyecto ya tenía no aparece.)\n" + text


def unmet(task: dict, changed: list[str], kind: str, model: str) -> list[str]:
    """Los puntos del pedido que no quedaron (bloqueante: va en el hilo de la tarea)."""
    try:
        if not _stays_home(model):
            return []
        done = work(Path(task["workspace"]), changed, kind)
        if not done:
            return []
        return asyncio.run(short_of(f"{task.get('title')}\n{(task.get('body') or '')[:7000]}", done))
    except Exception as e:  # noqa: BLE001
        log.warning("no pude comparar %s con su pedido: %s", task.get("id"), e)
        return []


_GOAL = """Escribís el objetivo de un proyecto para que lo lea el equipo: qué es, para quién y cómo tiene que ser. De dos a cinco frases, concretas, \
con lo que la persona pidió y lo que descartó. No inventes nada ni nombres agentes ni tareas. Lo que dijo la persona viene dictado: si algo \
no se entiende, dejalo afuera. Respondé solo el texto, sin título."""


async def goal(user: str, plan: str) -> str:
    from . import llm
    try:
        text = await llm.complete([{"role": "system", "content": _GOAL}, {"role": "user", "content": f"LO QUE DIJO LA PERSONA:\n{words(user)}\n\nEL PLAN QUE APROBÓ:\n{plan[:6000]}"}],
                                  400, temperature=0.2, read_timeout=60)
    except Exception as e:  # noqa: BLE001
        log.warning("no pude redactar el objetivo: %s", e)
        return ""
    return re.sub(r"^#+ .*\n", "", (text or "").strip()).strip()[:1000]
