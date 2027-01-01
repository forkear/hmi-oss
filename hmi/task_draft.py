"""Tarea dictada: lo que la persona cuenta con sus palabras (o su voz) → borrador de tarea para el equipo.

El modelo principal de Hermes (el mismo cerebro del agente principal) lee el pedido junto con la lista de
subagentes y proyectos, y devuelve título, pedido, a quién se le asigna y, si lo pidió, los pasos que
siguen cuando termine ("y después que lo revise Cipher"). La persona revisa el borrador antes de asignarlo:
acá no se crea nada.
"""

from __future__ import annotations

import json
import logging
import re

import httpx

from .i18n import T
from . import i18n, providers, system

log = logging.getLogger("hmi.task_draft")

_THINK = re.compile(r"<think>.*?</think>", re.S)
MAX_STEPS = 4            # tarea principal + hasta 3 que la siguen


class DraftError(Exception):
    pass


PROMPT = """Convertís un pedido dicho en voz alta en tareas para un equipo de agentes de IA. Respondé SOLO con JSON válido, sin texto antes ni después.

Subagentes disponibles (id: qué hace):
{agents}

{project_line}

Formato:
{{"steps": [{{"agent": "<id>", "title": "<título corto, máx. 80 caracteres, sin punto final>", "body": "<qué tiene que hacer, claro y completo, en segunda persona>"}}]}}

Reglas:
- El primer paso es lo principal del pedido. Si la persona dice que cuando termine otro agente haga algo (revisar, probar, documentar…), agregá un paso por cada uno, en orden.
- "agent" tiene que ser uno de los ids de la lista. Si la persona nombra a uno de la lista, usá ese. Si no, elegí en cada paso al que mejor encaje por lo que hace: programar o cambiar algo es para quien programa; mirar cómo se ve o jugarlo, para quien revisa lo visual; buscar fallas de seguridad, para quien hace seguridad. Quien solo revisa no programa, salvo que no haya nadie más.
- En "body" poné todo lo que la persona pidió para ese paso (datos, criterios, cómo se verifica), sin inventar requisitos. En los pasos que siguen, aclarar que trabajan sobre lo que entregó el paso anterior.
- Escribí en el mismo idioma que la persona. Máximo {max_steps} pasos.
{project_rule}
Pedido: «{text}»"""


# lo que sabe hacer cada rol, dicho corto: la descripción la escribe cada uno y puede no decirlo
KNOWS = {"dev": "programa", "security": "revisa seguridad, no programa", "research": "investiga en la web", "writer": "escribe textos",
         "vision": "revisa lo visual, no programa", "architect": "planos de casas", "designer": "piezas 3D"}


def _agents_text(agents: list[dict]) -> str:
    return "\n".join(f"- {a['id']}: " + (f"[{KNOWS[a['role']]}] " if a.get("role") in KNOWS else "")
                     + (a.get('description') or 'sin descripción').strip()[:220] for a in agents) or "- (ninguno)"


def best_for(wanted: str, agents: list[dict], everyone: list[dict]) -> str:
    """Quién toma un paso que era para alguien que no está: uno con el mismo rol; si no, quien programa; si no, el primero."""
    role = next((a.get("role") for a in everyone if a["id"] == wanted), None)
    for want in (role, "dev"):
        for a in agents:
            if want and want != "custom" and a.get("role") == want:
                return a["id"]
    return agents[0]["id"] if agents else ""


def crew_of(slug: str, agents: list[dict], projects: list[dict]) -> list[dict]:
    """Los agentes que trabajan en el proyecto (sin proyecto, todos): a los demás no se les puede asignar."""
    team = next((p.get("members") for p in projects if p["slug"] == slug), None) if slug else None
    return agents if team is None else [a for a in agents if a["id"] in team]


def outsiders(text: str, crew: list[dict], everyone: list[dict]) -> list[str]:
    """Agentes que la persona nombró y no están en el proyecto: se le avisa en lugar de cambiarlos callado."""
    inside = {a["id"] for a in crew}
    return [a["id"] for a in everyone if a["id"] not in inside and re.search(rf"(?<!\w){re.escape(a['id'])}(?!\w)", text, re.I)]


def build_prompt(text: str, agents: list[dict], projects: list[dict], project: str = "") -> str:
    if project:
        name = next((p.get("name") or p["slug"] for p in projects if p["slug"] == project), project)
        project_line = f"La tarea es para el proyecto «{name}» (id {project})."
        rule = ""
    else:
        listed = ", ".join(f"{p['slug']} ({p.get('name') or p['slug']})" for p in projects) or "ninguno"
        project_line = f"Proyectos existentes (id y nombre): {listed}."
        rule = ('- Si el pedido es claramente para uno de esos proyectos, agregá al JSON la clave "project" con su id; '
                'si no, no la pongas.\n')
    return PROMPT.format(agents=_agents_text(agents), project_line=project_line, project_rule=rule,
                         max_steps=MAX_STEPS, text=text.strip()[:3000])


def parse(raw: str, agents: list[dict], projects: list[dict], project: str = "") -> dict:
    """Lo que devolvió el modelo → borrador validado: agentes y proyecto que existen, textos recortados."""
    raw = _THINK.sub("", raw or "").strip()
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        raise DraftError(T("el modelo no devolvió un borrador"))
    try:
        data = json.loads(m.group(0))
    except ValueError as e:
        raise DraftError(T("el modelo devolvió un borrador ilegible")) from e
    ids = [a["id"] for a in agents]
    steps = []
    for s in (data.get("steps") if isinstance(data, dict) else None) or []:
        if not isinstance(s, dict):
            continue
        agent = str(s.get("agent") or "").strip().lower()
        if agent not in ids:
            agent = best_for(agent, agents, agents)
        title = re.sub(r"\s+", " ", str(s.get("title") or "")).strip().rstrip(".")[:140]
        body = str(s.get("body") or "").strip()[:6000]
        if title and body:
            steps.append({"agent": agent, "title": title, "body": body})
    if not steps:
        raise DraftError(T("no entendí qué tarea armar: probá contarlo de nuevo"))
    slugs = {p["slug"] for p in projects}
    chosen = project if project else str(data.get("project") or "").strip()
    chosen = chosen if chosen in slugs else ""
    crew = crew_of(chosen, agents, projects)
    for s in steps:
        if crew and s["agent"] not in {a["id"] for a in crew}:
            s["agent"] = best_for(s["agent"], crew, agents)
    return {"steps": steps[:MAX_STEPS], "project": chosen}


async def _complete(prompt: str) -> str:
    m = system.models().get("main")
    if not m:
        raise DraftError(T("no hay un modelo principal configurado en Hermes"))
    headers = {"Authorization": f"Bearer {m['key']}"} if m.get("key") else {}
    body = {"model": m["model"], "temperature": 0.2, "max_tokens": 1200,
            "messages": [{"role": "user", "content": i18n.prompt(prompt, i18n.current())}],
            "chat_template_kwargs": {"enable_thinking": False}}       # respuesta directa, sin razonamiento largo
    async with httpx.AsyncClient(timeout=httpx.Timeout(connect=5, read=90, write=20, pool=5)) as c:
        try:
            r = await c.post(f"{m['url']}/chat/completions", json=providers.ask(m["url"], body), headers=headers)
            if r.status_code == 400:                                  # servidores que no aceptan chat_template_kwargs
                body.pop("chat_template_kwargs")
                r = await c.post(f"{m['url']}/chat/completions", json=providers.ask(m["url"], body), headers=headers)
        except httpx.HTTPError as e:
            raise DraftError(T("el modelo principal no responde")) from e
    if r.status_code != 200:
        log.warning("borrador de tarea: HTTP %s: %s", r.status_code, r.text[:200])
        raise DraftError(T("el modelo principal respondió con error ({0})", r.status_code))
    try:
        from . import usage
        usage.record(m["url"], m["model"], r.json().get("usage"))
        return r.json()["choices"][0]["message"]["content"] or ""
    except (ValueError, KeyError, IndexError, TypeError) as e:
        raise DraftError(T("respuesta inválida del modelo")) from e


async def draft(text: str, agents: list[dict], projects: list[dict], project: str = "") -> dict:
    text = (text or "").strip()
    if len(text) < 4:
        raise DraftError(T("contá qué querés que haga el equipo"))
    if not agents:
        raise DraftError(T("todavía no hay subagentes: creá uno primero"))
    everyone, agents = agents, crew_of(project, agents, projects)
    if not agents:
        raise DraftError(T("este proyecto no tiene a nadie en su equipo: sumá a alguien desde su ficha"))
    raw = await _complete(build_prompt(text, agents, projects, project))
    out = parse(raw, everyone, projects, project)          # si igual eligió a alguien de afuera, lo toma uno con su mismo rol
    out["outside"] = outsiders(text, crew_of(out["project"], everyone, projects), everyone)
    log.info("borrador de tarea: %d paso(s) para %s", len(out["steps"]), ", ".join(s["agent"] for s in out["steps"]))
    return out
