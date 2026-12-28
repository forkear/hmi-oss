"""Reunión del equipo: el agente principal modera y cada subagente cuenta, propone y vota.

Rondas fijas, con final:
  1. apertura (el principal)
  2. reportes: cada subagente cuenta qué hizo, qué encontró y en qué se trabó
  3. ideas: cada uno le pone un reparo a alguna propuesta de los otros y propone hasta 2 mejoras
  4. votación: todos puntúan (1 a 5) las propuestas de los demás, viendo los reparos; cada voto pesa según el
     votos (todos valen lo mismo)

Para que sea corta: intervenciones breves, en las de seguimiento no reporta quien no tuvo tareas nuevas, y la voz
de cada intervención se sintetiza mientras el modelo ya escribe la siguiente.
  5. cierre: el principal resume

Los agentes hablan directo con el modelo principal, SIN herramientas y SIN sesiones de Hermes: no tocan
archivos, no crean tareas y nada queda guardado (ni en Hermes ni en su memoria). La reunión vive solo en
memoria del servidor; las propuestas que la persona aprueba se convierten en tareas desde el panel.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable

from . import i18n, llm
from .i18n import T
from .config import settings

log = logging.getLogger("hmi.meeting")

_THINK = re.compile(r"<think>.*?</think>", re.S)
MAX_AGENTS = 6
MAX_IDEAS = 2            # por agente
REPORT_WORDS = 50        # el reporte de cada uno, en voz alta
IDEA_WORDS = 70          # reparo + ideas


MeetingError = llm.LLMError


# ------------------------------------------------------------ contexto de cada agente

def _read(path: Path, n: int) -> str:
    try:
        text = path.read_text(errors="replace").strip()
    except OSError:
        return ""
    return text if len(text) <= n else text[:n].rstrip() + "…"


def persona(agent: dict, home: Path | None = None) -> str:
    """Quién es: descripción + su SOUL.md (recortado)."""
    home = home or settings.hermes_home
    from .team_actions import profile_dir
    path = home if agent.get("main") else (profile_dir(agent["id"]) if home == settings.hermes_home else home / "profiles" / agent["id"])
    soul = _read(path / "SOUL.md", 1800)
    return f"{agent.get('description') or ''}\n\n{soul}".strip()


def task_lines(tasks: list[dict], agent: str, limit: int = 8) -> str:
    """Sus tareas recientes, en pocas líneas: qué era, cómo terminó, qué entregó o qué falló."""
    out = []
    for t in [t for t in tasks if t.get("assignee") == agent][:limit]:
        line = f"- «{t['title']}» ({t.get('status')})"
        if t.get("took"):
            line += f", tardó {round(t['took'] / 60) or 1} min"
        if t.get("runs", 0) > 1:
            line += f", {t['runs']} intentos"
        if t.get("summary"):
            line += f". Entregó: {t['summary'][:500]}"
        if t.get("error"):
            line += f". Error: {t['error'][:200]}"
        for c in (t.get("comments") or [])[:2]:
            line += f". Comentario de {c.get('author')}: {c.get('body', '')[:160]}"
        out.append(line)
    return "\n".join(out) or "- (no tuvo tareas recientes)"


def project_brief(p: dict | None) -> str:
    if not p:
        return "La reunión es sobre todo el trabajo del equipo (todos los proyectos)."
    commits = "\n".join(f"- {c['subject']}" for c in (p.get("history") or [])[:10]) or "- (sin cambios todavía)"
    notes = (p.get("notes") or "").strip()
    notes = notes if len(notes) <= 3000 else notes[:3000] + "…"
    from .rumbo import text_for_agents
    rumbo = text_for_agents(p["rumbo"]) if (p.get("rumbo") or {}).get("objetivo") else \
        f"Descripción: {p.get('description') or 'sin descripción'}"
    return (f"La reunión es sobre el proyecto «{p.get('name')}».\n{rumbo}\n"
            f"Últimos cambios en el repositorio:\n{commits}\n\nNOTAS.md del proyecto:\n{notes or '(vacío)'}")


# ------------------------------------------------------------ prompts

RULES = ("Estás en una reunión corta del equipo, hablada en voz alta. Hablás como vos mismo, en primera persona, "
         "en el idioma de la reunión (castellano rioplatense, de vos), natural y concreto, sin markdown, sin listas, "
         "sin emojis. Nada de saludos largos ni de repetir lo que ya se dijo. En esta reunión no usás herramientas ni "
         "ejecutás nada: solo hablás.\n"
         "REGLA DE HECHOS: lo que contás de tu trabajo sale SOLO de tus tareas del tablero (abajo). No inventes "
         "archivos, líneas, números, vulnerabilidades, tests ni resultados que no estén ahí. Si una tarea quedó "
         "bloqueada o trabada, decilo tal cual. Si no tuviste tareas o no tenés nada concreto, decilo en una frase: "
         "es mejor decir poco que inventar.\n"
         "ACTITUD CRÍTICA: no sos complaciente. Mirás lo que proponen los demás desde tu especialidad y buscás el "
         "problema: qué cuesta, qué puede romper, si choca con el rumbo, si ya está hecho, si hay algo más simple. "
         "Nunca digas «buena idea» o «estoy de acuerdo» a secas: si apoyás algo, decí por qué y qué le cambiarías. "
         "Discrepar con nombre y motivo es lo que se espera de vos; nadie se ofende.")


def system_prompt(agent: dict, name: str, brief: str, tasks_text: str, since: bool = False) -> str:
    head = ("TUS HECHOS — tus tareas nuevas o que cambiaron de estado desde la última reunión (lo anterior ya se habló)"
            if since else "TUS HECHOS — tus tareas recientes en el tablero (lo único que podés contar de tu trabajo)")
    return (f"Sos {name}. {persona(agent)}\n\n{RULES}\n\n{brief}\n\n{head}:\n{tasks_text}")


_DAYS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


def today(ts: float) -> str:
    t = time.localtime(ts)
    return f"{_DAYS[t.tm_wday]} {t.tm_mday}/{t.tm_mon}/{t.tm_year}"


def transcript_text(lines: list[dict]) -> str:
    return "\n".join(f"{x['name']}: {x['text']}" for x in lines) or "(todavía nadie habló)"


def opening_prompt(names: list[str], brief_title: str, since: bool = False, idle: list[str] | None = None,
                   no_priorities: bool = False) -> str:
    ask = (" Además, decí en una frase que el proyecto no tiene prioridades en su rumbo y que, para que las ideas apunten "
           "bien, el usuario te las cuente después." if no_priorities else "")
    return _opening(names, brief_title, since, idle) + ask


def _opening(names: list[str], brief_title: str, since: bool = False, idle: list[str] | None = None) -> str:
    quiet = (f" {', '.join(idle)} no {'tuvo' if len(idle) == 1 else 'tuvieron'} tareas nuevas: decilo al pasar, "
             f"{'no reporta' if len(idle) == 1 else 'no reportan'}.") if idle else ""
    if not names:
        return (f"Abrí la reunión ({brief_title}) en 1 o 2 frases: cómo vienen las propuestas que el usuario aprobó en la "
                "reunión anterior (en pocas palabras); nadie tuvo tareas nuevas desde entonces, así que van directo a "
                "las ideas. Máximo 35 palabras.")
    if since:
        return (f"Abrí la reunión ({brief_title}) en 1 o 2 frases: cómo vienen las propuestas que el usuario aprobó la "
                f"vez pasada (en pocas palabras) y pedile a {', '.join(names)} que cuenten lo nuevo, breve.{quiet} "
                "Máximo 35 palabras.")
    return (f"Abrí la reunión ({brief_title}) en 1 o 2 frases: de qué es y pedile a {', '.join(names)} que cuenten "
            "breve qué hicieron. Máximo 30 palabras.")


def report_prompt(transcript: str, since: bool = False) -> str:
    what = "SOLO lo nuevo desde la última reunión (lo ya hablado no se repite)" if since else "tu trabajo"
    return (f"Lo que se dijo hasta ahora:\n{transcript}\n\nTe toca. Contá {what} en 2 o 3 frases, lo más importante: "
            "qué terminaste o en qué estás, y si algo te trabó. Sin detalles técnicos largos ni títulos enteros de "
            f"tareas. Según TUS HECHOS (nada que no esté ahí). Máximo {REPORT_WORDS} palabras.")


def balance_text(reviews_left: int, new_code: bool, recent: list[dict] | None, priorities: bool) -> str:
    """Las reglas de equilibrio, para el pedido de ideas."""
    if not new_code:
        rev = ("Desde la reunión anterior no hubo código nuevo: NO propongas revisiones ni auditorías (no hay nada nuevo "
               "que revisar).")
    elif reviews_left <= 0:
        rev = "Ya hay una propuesta de revisión o auditoría en esta reunión: NO propongas otra."
    else:
        rev = "Como mucho UNA propuesta de revisión o auditoría en toda la reunión, y solo si hace falta de verdad."
    recent_txt = ("Tareas recientes del proyecto (no propongas lo mismo ni algo muy parecido):\n"
                  + "\n".join(f"- {t['title']}" for t in (recent or [])[:25]) + "\n") if recent else ""
    prio = ("Cada idea dice a qué prioridad del rumbo sirve." if priorities else
            "El rumbo no tiene prioridades: proponé lo que acerque el OBJETIVO del proyecto (funcionalidades que vea el "
            "usuario), no más controles.")
    return (f"EQUILIBRIO: lo primero son las funcionalidades que acercan el objetivo y las prioridades del proyecto; "
            f"calidad y seguridad, solo si algo concreto lo pide. {rev} {prio}\n{recent_txt}")


def ideas_prompt(transcript: str, proposed: list[dict] | None = None, me: str = "", balance: str = "") -> str:
    listed = [{"n": i, **p} for i, p in enumerate(proposed or [])]
    others = [p for p in listed if p.get("by") != me]
    taken = "\n".join(f"{p['n']}. {p['title']} (de {'vos' if p.get('by') == me else p['by_name']}"
                      + (", de una reunión anterior, espera la decisión del usuario" if p.get("carried") else "")
                      + f"): {str(p.get('body') or '')[:220]}" for p in listed)
    taken = (f"Propuestas que ya están sobre la mesa:\n{taken}\nNo las repitas ni propongas variantes.\n") if listed else ""
    taken += ("PRIMERO, el reparo: elegí la propuesta de otro que te parezca más floja, riesgosa, cara o fuera de foco "
             "(mirándola desde tu especialidad) y decí en voz alta, con el nombre de quien la propuso, el problema "
             "concreto o cómo hacerla más simple. Estar de acuerdo sin más no suma nada. Si de verdad todas te "
             "parecen bien, decí cuál dejarías para después y por qué.\n") if others else ""
    return (f"Lo que se dijo hasta ahora:\n{transcript}\n\n{taken}{balance}"
            "Ronda de ideas. Pensá qué mejoraría el proyecto o el trabajo del equipo, teniendo en cuenta lo que "
            "contaron todos. "
            f"Proponé como mucho {MAX_IDEAS} ideas concretas que se puedan hacer como una tarea, en línea con el "
            "objetivo y las prioridades del proyecto; nunca algo de 'Fuera de alcance'. Si según 'Terminado cuando' "
            "el objetivo ya está cumplido, o no tenés nada que valga la pena, decilo y dejá la lista vacía: no "
            "propongas por proponer.\n"
            "Respondé SOLO con JSON válido, sin texto antes ni después:\n"
            '{"say": "<lo que decís en voz alta: tu reparo (si hay propuestas de otros) y tus ideas, máximo '
            + str(IDEA_WORDS) + ' palabras>", '
            + ('"reparos": [{"n": <número de la propuesta>, "why": "<el problema o la alternativa, una frase>"}], '
               if others else "")
            + '"ideas": [{"title": "<título corto de la tarea, máx. 80 caracteres>", '
            '"body": "<qué hay que hacer y cómo se verifica, en segunda persona, 2 a 5 frases>", '
            '"kind": "<funcionalidad | calidad | seguridad>", '
            '"serves": "<a qué prioridad u objetivo del rumbo sirve, en pocas palabras>", '
            '"agent": "<id del agente que debería hacerla>"}]}')


# Acuerdo a secas: elogia sin ningún pero. Se le pide una vez que lo diga de nuevo con un reparo.
_AGREE = re.compile(r"buena idea|buen[ao] propuesta|muy buen[ao]|excelente|genial|me parece (?:bien|perfecto|muy|clave|fundamental)"
                    r"|estoy de acuerdo|coincido|totalmente|apoyo (?:la|lo|esa|eso)|me sumo|sumo a lo|tiene raz[oó]n"
                    r"|(?:good|great) (?:idea|proposal|point)|i(?: fully| totally)? agree|excellent|sounds (?:good|great)|i support|is right\b", re.I)
_DOUBT = re.compile(r"\b(?:pero|aunque|sin embargo|ojo|riesgo|cuidado|no estoy de acuerdo|no coincido|en cambio|discrepo|"
                    r"me preocupa|el problema|dudo|duda|no me convence|no convence|antes de|primero|cuesta|caro|"
                    r"innecesari|despu[eé]s|para m[aá]s adelante|no urge|no hace falta|m[aá]s simple|en vez de|salvo|"
                    r"but|however|although|risk|careful|disagree|instead|concern|worr|problem|doubt|not convinced|before|"
                    r"first|costs?|expensive|unnecessar|later|not urgent|simpler|unless|except)", re.I)


def only_agrees(say: str, objections: list) -> bool:
    """Habló de lo de otros solo para estar de acuerdo, sin un reparo."""
    return not objections and bool(_AGREE.search(say or "")) and not _DOUBT.search(say or "")


def critique_prompt() -> str:
    return ("Solo estuviste de acuerdo, sin ningún reparo. Repetilo: nombrá a quién y el problema, riesgo, costo o "
            "alternativa más simple que le ves a al menos una propuesta de otro (completá \"reparos\"), y después tus "
            "ideas. Mismo JSON, mismo largo o menos.")


def parse_objections(raw: str, proposals: list[dict], me: str) -> list[tuple[int, str]]:
    """Los reparos del JSON de ideas a propuestas de otros: [(n, por qué)]."""
    out = []
    for r in (_json(raw).get("reparos") or [])[:3]:
        if not isinstance(r, dict):
            continue
        try:
            n = int(r.get("n"))
        except (TypeError, ValueError):
            continue
        why = re.sub(r"\s+", " ", str(r.get("why") or "")).strip()[:240]
        if why and 0 <= n < len(proposals) and proposals[n]["by"] != me and n not in [x for x, _ in out]:
            out.append((n, why))
    return out


def vote_prompt(proposals: list[dict], me: str, agent_ids: list[str]) -> str:
    from .proposals import KINDS

    def item(i: int, p: dict) -> str:
        objs = "".join(f"\n   Reparo de {o['name']}: {o['why']}" for o in p.get("objections") or [])
        kind = f" ({KINDS.get(p.get('kind'), '')})" if p.get("kind") else ""
        serves = f"\n   Sirve a: {p['serves']}" if p.get("serves") else ""
        sim = (f"\n   OJO: se parece a «{p['similar']['title']}» ({p['similar']['where']})" if p.get("similar") else "")
        return f"{i}. [{p['by_name']}]{kind} {p['title']}: {p['body'][:400]}{serves}{sim}{objs}"
    items = "\n".join(item(i, p) for i, p in enumerate(proposals) if p["by"] != me and not p.get("carried"))
    return (f"Estas son las propuestas de la reunión:\n{items}\n\n"
            "Puntuá cada una de 1 (mala idea o no conviene ahora) a 5 (hay que hacerla ya), pensando en "
            "lo que más le sirve al proyecto según su rumbo. Una propuesta que cae en 'Fuera de alcance', o que sigue "
            "agregando cosas cuando el proyecto ya cumple 'Terminado cuando', vale 1. Sé exigente y usá toda la escala: "
            "3 es «está bien pero no urge», y 5 se lo das como mucho a una. Tené en cuenta los reparos: si uno es "
            "cierto, baja el puntaje. Una que se parece a otra o a una tarea reciente vale 1 o 2. Una funcionalidad que "
            "acerca el objetivo vale más que otro control de calidad o seguridad sin un motivo concreto. "
            "En 'why' poné el punto débil principal, aunque la votes alto. "
            "Agentes que existen: "
            + ", ".join(agent_ids) + ".\nRespondé SOLO con JSON válido:\n"
            '{"votes": [{"n": <número de la propuesta>, "score": <1 a 5>, "why": "<por qué, una frase corta>"}]}')


def closing_prompt(transcript: str, ranked: list[dict]) -> str:
    top = "\n".join(f"- {p['title']} (propuesta de {p['by_name']}, puntaje {p['score']})"
                    + "".join(f"; reparo de {o['name']}: {o['why']}" for o in (p.get("objections") or [])[:2])
                    for p in ranked[:5]) or "- (no hubo propuestas)"
    return (f"Lo que se dijo:\n{transcript}\n\nPropuestas ordenadas por los votos del equipo:\n{top}\n\n"
            "Cerrá la reunión en 2 o 3 frases: las propuestas mejor votadas (y el reparo más serio, si hubo uno) y "
            "que quedan para que el usuario las apruebe o las descarte. No decidas ni asignes nada: eso lo "
            "decide el usuario. Máximo 50 palabras.")


def minutes_prompt(transcript: str, ranked: list[dict], user_approved: list[str] | None = None) -> str:
    props = "\n".join(f"- {p['title']} (de {p['by_name']}, puntaje {p['score']})" for p in ranked if not p.get("carried")) \
        or "- (no hubo propuestas nuevas)"
    drift = ""
    if user_approved:
        drift = ("\n\nDesde la reunión anterior el usuario aprobó estas propuestas:\n" + "\n".join(f"- {t}" for t in user_approved)
                 + "\nSi alguna NO encaja con el objetivo o cae en 'Fuera de alcance' del rumbo, agregá al final una viñeta "
                 "'Rumbo: …' que lo señale en una frase, solo como información (no propongas cambiar el rumbo). Si todas "
                 "encajan, no agregues esa viñeta.")
    return (f"Escribí la minuta de esta reunión para leerla en la próxima. Lo que se dijo:\n{transcript}\n\n{drift}"
            f"Propuestas nuevas:\n{props}\n\nNo pongas título ni fecha (se agregan solos). Formato: viñetas cortas en castellano, sin saludos. Una viñeta por "
            "participante con lo principal que contó (trabajo hecho, hallazgos, bloqueos), y al final una viñeta "
            "con las propuestas y que quedan para que decida el usuario. Máximo 180 palabras. Solo la minuta.")


# ------------------------------------------------------------ hechos: que no inventen

# Lo concreto que se puede verificar contra los datos: archivos, ids de tareas, CVE/CWE, archivo:línea y números de
# dos cifras o más (porcentajes, cantidades). Lo que no aparece en los datos del agente es invento.
_CONCRETE = re.compile(r"\b[\w./-]+\.(?:py|js|mjs|ts|tsx|jsx|json|md|html|css|sh|yml|yaml|toml|txt|sql|env)\b"
                       r"|\bt_[0-9a-f]{6,}\b|\bC(?:VE|WE)-\d[\d-]*\b|\b\d{2,}(?:[.,]\d+)?\s*%?", re.I)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").lower())


def ungrounded(text: str, facts: str) -> list[str]:
    """Lo concreto que dice `text` y no aparece en `facts` (sus tareas, el proyecto, lo que ya se dijo)."""
    base = _norm(facts)
    digits = set(re.findall(r"\d+", re.sub(r"\b\d{1,2}/\d{1,2}/\d{2,4}\b|\b\d{4}-\d{2}-\d{2}\b", " ", base)))
    out = []
    for m in _CONCRETE.finditer(text or ""):
        tok = m.group(0).strip().rstrip(".,")
        low = tok.lower()
        if re.fullmatch(r"\d+(?:[.,]\d+)?\s*%?", low):
            num = re.sub(r"\D.*", "", low)
            if num in digits:
                continue
        elif low in base or low.split("/")[-1] in base:
            continue
        if tok not in out:
            out.append(tok)
    return out


def drop_sentences(text: str, bad: list[str]) -> str:
    """Saca las oraciones que contienen algo inventado (último recurso, si reescribir no alcanzó)."""
    parts = re.split(r"(?<=[.!?])\s+", text or "")
    keep = [p for p in parts if not any(b.lower() in p.lower() for b in bad)]
    return " ".join(keep).strip()


def rewrite_prompt(bad: list[str]) -> str:
    return ("Mencionaste cosas que NO están en tus hechos: " + ", ".join(bad[:8]) + ". Reescribí lo que dijiste sin "
            "inventar: solo lo que está en tus tareas del tablero y lo que ya se dijo en la reunión. Mismo largo o menos, "
            "mismo tono, solo el texto que vas a decir.")


# ------------------------------------------------------------ respuestas del modelo

def clean_say(text: str) -> str:
    text = _THINK.sub("", text or "").strip()
    text = re.sub(r"[*_#`>]+", "", text)
    return re.sub(r"\s+", " ", text).strip()[:1200]


LIMITS = {"opening": 40, "reports": REPORT_WORDS, "ideas": IDEA_WORDS, "closing": 60}


def trim_words(text: str, limit: int) -> str:
    """Corta en el final de una oración para no pasarse mucho del largo pedido (el modelo a veces se estira).
    Siempre queda al menos la primera oración."""
    if len(text.split()) <= limit * 1.15:
        return text
    out, n = [], 0
    for part in re.split(r"(?<=[.!?])\s+", text):
        w = len(part.split())
        if out and n + w > limit * 1.15:
            break
        out.append(part)
        n += w
    return " ".join(out)


def clean_minutes(text: str) -> str:
    text = _THINK.sub("", text or "").strip()
    text = re.sub(r"\*\*|__", "", text)
    return text[:2500]


def _json(raw: str) -> dict:
    raw = _THINK.sub("", raw or "").strip()
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        return {}
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def parse_ideas(raw: str, me: str, agent_ids: list[str]) -> tuple[str, list[dict]]:
    """JSON de la ronda de ideas → (lo que dice, propuestas válidas). Si no vino JSON, se usa el texto como dicho."""
    data = _json(raw)
    if not data:
        return clean_say(raw), []
    ideas = []
    for it in (data.get("ideas") or [])[:MAX_IDEAS]:
        if not isinstance(it, dict):
            continue
        title = re.sub(r"\s+", " ", str(it.get("title") or "")).strip().rstrip(".")[:120]
        body = str(it.get("body") or "").strip()[:3000]
        agent = str(it.get("agent") or "").strip().lower()
        if title and body:
            from .proposals import classify
            ideas.append({"title": title, "body": body, "agent": agent if agent in agent_ids else me,
                          "kind": classify(title, body, str(it.get("kind") or "")),
                          "serves": re.sub(r"\s+", " ", str(it.get("serves") or "")).strip()[:140]})
    return clean_say(str(data.get("say") or "")), ideas


def parse_votes(raw: str, proposals: list[dict], me: str) -> dict[int, dict]:
    out = {}
    for v in (_json(raw).get("votes") or []):
        if not isinstance(v, dict):
            continue
        try:
            n, score = int(v.get("n")), int(round(float(v.get("score"))))
        except (TypeError, ValueError):
            continue
        if 0 <= n < len(proposals) and proposals[n]["by"] != me and not proposals[n].get("carried") and 1 <= score <= 5:
            out[n] = {"score": score, "why": re.sub(r"\s+", " ", str(v.get("why") or "")).strip()[:200]}
    return out


def rank(proposals: list[dict]) -> list[dict]:
    """Promedio de los votos (sin votos queda en 0), de mayor a menor; el orden de llegada desempata."""
    for p in proposals:
        votes = p.get("votes") or []
        p["score"] = round(sum(v["score"] for v in votes) / len(votes), 1) if votes else 0
    return sorted(proposals, key=lambda p: (p.get("step") or 0, -p["score"], p["n"]))


def order_prompt(proposals: list[dict]) -> str:
    return ("El proyecto está vacío. ¿En qué orden conviene hacer estas propuestas? Primero lo que las demás necesitan (el programa antes que su "
            "Makefile, sus tests o su documentación).\n" + "\n".join(f"{p['n']}. «{p['title']}»: {p['body'][:200]}" for p in proposals)
            + '\nRespondé SOLO con JSON: {"orden": [<números, el primero primero>]}')


def set_order(proposals: list[dict], raw: str) -> None:
    m = re.search(r"\{.*\}", raw or "", re.S)
    try:
        order = json.loads(m.group(0)).get("orden") if m else None
    except (ValueError, AttributeError):
        order = None
    ns = {p["n"] for p in proposals}
    order = [n for n in dict.fromkeys(x for x in order if isinstance(x, int)) if n in ns] if isinstance(order, list) else []
    if set(order) == ns:                       # incompleto o inventado: queda el de los votos
        for p in proposals:
            p["step"] = order.index(p["n"]) + 1


# ------------------------------------------------------------ modelo

async def complete(messages: list[dict], max_tokens: int = 500, temperature: float = 0.7) -> str:
    return await llm.complete(messages, max_tokens, temperature)


# ------------------------------------------------------------ la reunión

Emit = Callable[[dict], Awaitable[None]]
Say = Callable[[dict], Awaitable[None]]


@dataclass
class Meeting:
    id: str
    project: str
    project_name: str
    people: list[dict]                 # el principal primero, después los subagentes
    started: float = field(default_factory=time.time)
    phase: str = "opening"             # opening · reports · ideas · votes · closing · done · stopped · error
    lines: list[dict] = field(default_factory=list)
    proposals: list[dict] = field(default_factory=list)
    error: str = ""
    task: asyncio.Task | None = None
    history: str = ""                  # minuta anterior y decisiones (vacío si es la primera)
    summary: str = ""                  # minuta de esta reunión (al terminar)
    covered: dict = field(default_factory=dict)    # tareas repasadas en esta reunión → su estado
    saved: bool = False
    auto: bool = False                 # reunión automática (sin pantalla ni voz)
    reported: int = 0                  # tareas nuevas que había para contar
    user_approved: list = field(default_factory=list)   # títulos que aprobó el usuario (no las automáticas)
    review_quota: int = 1              # revisiones o auditorías que caben (2 si el rumbo las pide)
    new_code: bool = True              # hubo código nuevo desde la reunión anterior (si no, nada que revisar)
    recent: list = field(default_factory=list)     # tareas recientes del proyecto {"id","title"} (para las parecidas)
    priorities: bool = True            # el rumbo tiene prioridades (si no, el principal se las pide al usuario)
    dropped: list = field(default_factory=list)    # propuestas que quedaron fuera por el equilibrio
    fresh: bool = False                # el proyecto está vacío: importa qué se hace primero
    kind: str = ""                     # "ideas": propone proyectos nuevos (ideas.py)

    @property
    def main(self) -> dict:
        return self.people[0]

    @property
    def subs(self) -> list[dict]:
        return self.people[1:]

    def snapshot(self) -> dict:
        return {"id": self.id, "project": self.project, "project_name": self.project_name, "phase": self.phase,
                "started": self.started, "error": self.error, "summary": self.summary, "followup": bool(self.history), "auto": self.auto,
                "people": [{"id": p["id"], "name": p["name"], "main": p.get("main", False)} for p in self.people],
                "lines": self.lines, "proposals": rank(list(self.proposals)), "dropped": list(self.dropped),
                "priorities": self.priorities, "kind": self.kind}


def plan_turns(n_subs: int) -> int:
    """Cuántas intervenciones habladas tiene una reunión: apertura + reporte e ideas de cada uno + cierre."""
    return 2 + 2 * n_subs


class Stage:
    """Lo que sale de una reunión (voz y avisos) va en fila, en orden, sin frenarla: mientras se sintetiza la voz de una
    intervención, el modelo ya escribe la siguiente."""

    def __init__(self, mt: Meeting, emit: Emit, say: Say, limits: dict[str, int]):
        self.mt, self.emit, self.say, self.limits = mt, emit, say, limits
        self.tail: asyncio.Task | None = None

    def out(self, fn: Callable[[dict], Awaitable[None]], arg: dict) -> None:
        prev = self.tail

        async def go() -> None:
            if prev is not None:
                await asyncio.gather(prev, return_exceptions=True)
            try:
                await fn(arg)
            except Exception:                     # noqa: BLE001 — un aviso que falla no corta la reunión
                log.exception("reunión %s: no pude publicar", self.mt.id)
        self.tail = asyncio.create_task(go())

    async def flush(self) -> None:
        if self.tail is not None:
            await asyncio.gather(self.tail, return_exceptions=True)

    async def speak(self, p: dict, text: str, phase: str) -> None:
        text = re.sub(rf"^\s*\**{re.escape(p['name'])}\**\s*:\s*", "", clean_say(text), flags=re.I)   # "Dev: …"
        text = trim_words(text, self.limits.get(phase, IDEA_WORDS))
        if not text:
            return
        line = {"n": len(self.mt.lines), "agent": p["id"], "name": p["name"], "main": p.get("main", False),
                "text": text, "phase": phase}
        self.mt.lines.append(line)
        self.out(self.say, line)

    def proposals_changed(self) -> None:
        self.out(self.emit, {"type": "meeting_proposals", "id": self.mt.id, "proposals": [dict(p) for p in rank(list(self.mt.proposals))],
                             "dropped": list(self.mt.dropped)})

    def phase(self, name: str) -> None:
        self.mt.phase = name
        self.out(self.emit, {"type": "meeting_phase", "id": self.mt.id, "phase": name})

    async def stopped(self) -> None:
        self.mt.phase = "stopped"
        if self.tail is not None:
            self.tail.cancel()
        await self.emit({"type": "meeting_phase", "id": self.mt.id, "phase": "stopped"})

    async def failed(self, e: Exception) -> None:
        self.mt.phase, self.mt.error = "error", str(e)
        await self.flush()
        await self.emit({"type": "meeting_phase", "id": self.mt.id, "phase": "error", "error": str(e)})


async def run(mt: Meeting, tasks: list[dict], project: dict | None, emit: Emit, say: Say) -> None:
    """Corre la reunión de punta a punta. `say` publica (y hace sonar) cada intervención; `emit`, los cambios de fase."""
    from . import usage
    usage.scope.set({"kind": "meeting", "slug": mt.project or ""})
    i18n.use("")                      # es de todos: en el idioma de la instalación, la empiece quien la empiece
    since = bool(mt.history)
    brief = f"Hoy es {today(mt.started)}.\n" + project_brief(project) + (f"\n\n{mt.history}" if since else "")
    brief_title = f"sobre {mt.project_name}" if mt.project else "sobre el trabajo del equipo"
    ids = [p["id"] for p in mt.subs]
    # todo lo que existe hoy queda repasado: en la próxima, solo cuenta lo que cambie o aparezca de acá en adelante
    mt.covered = {t["id"]: t.get("status") for t in tasks}

    def sys_for(p: dict) -> dict:
        lines = task_lines(tasks, p["id"]) if not since or any(t.get("assignee") == p["id"] for t in tasks) \
            else "- (nada nuevo desde la última reunión)"
        return {"role": "system", "content": system_prompt(p, p["name"], brief, lines, since)}

    st = Stage(mt, emit, say, LIMITS)
    speak, phase, flush, proposals_changed = st.speak, st.phase, st.flush, st.proposals_changed

    async def grounded(p: dict, msgs: list[dict], raw: str) -> str:
        """Lo que va a decir, sin inventos: si nombra archivos, tareas o números que no están en sus datos, se le
        pide que lo reescriba una vez; si sigue, se sacan esas oraciones."""
        text = clean_say(raw)
        facts = msgs[0]["content"] + "\n" + transcript_text(mt.lines)
        bad = ungrounded(text, facts)
        if not bad:
            return text
        log.info("reunión %s: %s dijo cosas que no están en sus datos: %s", mt.id, p["name"], bad)
        try:
            again = clean_say(await complete(msgs + [{"role": "assistant", "content": text},
                                                     {"role": "user", "content": rewrite_prompt(bad)}], 320, temperature=0.2))
        except MeetingError:
            again = ""
        if again and not (still := ungrounded(again, facts)):
            return again
        cut = drop_sentences(again or text, still if again else bad)
        return cut or T("No tengo nada concreto para contar desde la última reunión.")

    try:
        # en las de seguimiento, quien no tuvo tareas nuevas no reporta: lo dice el principal al abrir
        has_news = lambda p: not since or any(t.get("assignee") == p["id"] for t in tasks)   # noqa: E731
        reporters = [p for p in mt.subs if has_news(p)]
        idle = [p["name"] for p in mt.subs if not has_news(p)]
        phase("opening")
        raw = await complete([sys_for(mt.main), {"role": "user", "content": opening_prompt(
            [p["name"] for p in reporters], brief_title, since, idle, no_priorities=bool(mt.project) and not mt.priorities)}], 200)
        await speak(mt.main, raw, "opening")

        if reporters:
            phase("reports")
        for p in reporters:
            msgs = [sys_for(p), {"role": "user", "content": report_prompt(transcript_text(mt.lines), since)}]
            raw = await complete(msgs, 220, temperature=0.3)
            await speak(p, await grounded(p, msgs, raw), "reports")

        phase("ideas")
        from .proposals import is_review, similar_to

        def reviews_used() -> int:
            return sum(1 for x in mt.proposals if not x.get("carried") and is_review(x["title"]))

        for p in mt.subs:
            balance = balance_text(mt.review_quota - reviews_used(), mt.new_code, mt.recent, mt.priorities)
            msgs = [sys_for(p), {"role": "user", "content": ideas_prompt(transcript_text(mt.lines), mt.proposals, p["id"], balance)}]
            raw = await complete(msgs, 700)
            said, ideas = parse_ideas(raw, p["id"], ids)
            objections = parse_objections(raw, mt.proposals, p["id"])
            if any(x["by"] != p["id"] for x in mt.proposals) and only_agrees(said, objections):
                log.info("reunión %s: %s solo estuvo de acuerdo; le pido un reparo", mt.id, p["name"])
                try:
                    again = await complete(msgs + [{"role": "assistant", "content": raw},
                                                   {"role": "user", "content": critique_prompt()}], 700)
                    said2, ideas2 = parse_ideas(again, p["id"], ids)
                    if said2:
                        said, ideas, objections = said2, ideas2, parse_objections(again, mt.proposals, p["id"])
                except MeetingError:
                    pass
            if said:
                said = await grounded(p, [sys_for(p), {"role": "user", "content": "Decí tus ideas en voz alta."}], said)
            for n, why in objections:
                mt.proposals[n].setdefault("objections", []).append({"by": p["id"], "name": p["name"], "why": why})
            for it in ideas:
                # equilibrio: una revisión o auditoría de más (o sin código nuevo que revisar) queda fuera
                if is_review(it["title"]) and (not mt.new_code or reviews_used() >= mt.review_quota):
                    why = (T("no hubo código nuevo desde la reunión anterior") if not mt.new_code
                           else T("ya había una revisión o auditoría en esta reunión"))
                    mt.dropped.append({"title": it["title"], "by_name": p["name"], "kind": it.get("kind"), "why": why})
                    log.info("reunión %s: dejé fuera «%s» de %s (%s)", mt.id, it["title"], p["name"], why)
                    continue
                same = similar_to(it["title"], [{"title": x["title"], "where": T("propuesta de {0}", x["by_name"])}
                                                for x in mt.proposals] +
                                  [{"title": t["title"], "where": T("tarea reciente"), "id": t.get("id")} for t in mt.recent])
                mt.proposals.append({"n": len(mt.proposals), "by": p["id"], "by_name": p["name"], "votes": [],
                                     "status": "pending", **it, **({"similar": same} if same else {})})
            await speak(p, said or T("Por ahora no tengo nada para proponer."), "ideas")
            if ideas or objections:
                proposals_changed()

        if any(not x.get("carried") for x in mt.proposals):
            phase("votes")
            for p in mt.people:
                if not any(x["by"] != p["id"] and not x.get("carried") for x in mt.proposals):
                    continue
                raw = await complete([sys_for(p), {"role": "user", "content": vote_prompt(mt.proposals, p["id"], ids)}],
                                     500, temperature=0.3)
                for n, v in parse_votes(raw, mt.proposals, p["id"]).items():
                    mt.proposals[n]["votes"].append({"by": p["id"], "name": p["name"], **v})
                proposals_changed()

        if mt.fresh and len(mt.proposals) > 1:
            try:
                set_order(mt.proposals, await complete([sys_for(mt.main), {"role": "user", "content": order_prompt(mt.proposals)}], 100, temperature=0.1))
                proposals_changed()
            except MeetingError:
                pass

        phase("closing")
        raw = await complete([sys_for(mt.main), {"role": "user", "content": closing_prompt(transcript_text(mt.lines), rank(list(mt.proposals)))}], 180)
        await speak(mt.main, raw, "closing")
        try:            # la minuta no se dice en voz alta: queda para la próxima reunión
            mt.summary = clean_minutes(await complete([sys_for(mt.main), {"role": "user", "content": minutes_prompt(
                transcript_text(mt.lines), rank(list(mt.proposals)), mt.user_approved)}], 500, temperature=0.2))
        except MeetingError as e:
            log.warning("reunión %s: no pude escribir la minuta: %s", mt.id, e)
            mt.summary = "\n".join(f"- {x['name']}: {x['text'][:200]}" for x in mt.lines if x["phase"] == "reports")
        phase("done")
        await flush()
        log.info("reunión %s: %d intervenciones, %d propuestas", mt.id, len(mt.lines), len(mt.proposals))
    except asyncio.CancelledError:
        await st.stopped()
        raise
    except MeetingError as e:
        await st.failed(e)
