"""Reunión de ideas: el equipo propone proyectos nuevos y la persona decide.

Es corta a propósito: el principal abre en una frase (quien escucha ya conoce sus proyectos), cada uno propone una
sola idea, votan y quedan las tres mejores. De cada una se escribe el plan entero: objetivo, prioridades, qué queda
afuera, cuándo está terminado, quiénes lo hacen y las primeras tareas.

Aprobar una idea la pone en marcha (launch): crea el proyecto con ese plan, encarga las primeras tareas y prende sus
reuniones automáticas «cuando se queda sin trabajo», así el equipo sigue solo hasta terminarlo. Una idea nunca se
aprueba sola: eso lo decide siempre una persona.

Es pasajera: al terminarla, lo que no se aprobó se borra, y si la persona se va sin terminar la espera LIFE. No quedan
minutas ni vuelven ideas viejas: de cada idea se recuerda solo el título y cómo terminó, para que no la repitan.

De qué parten: los proyectos que hay, lo que ya propusieron (y por qué se descartó), el lineamiento general
(data/guideline.json: a qué se dedican, qué les interesa, qué no) y, si quien la pide quiere, lo que el principal sabe
de esa persona.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import threading
import time

from . import i18n, meeting, minutes
from .config import settings
from .i18n import T
from .meeting import Meeting, MeetingError, _json, clean_say, transcript_text

log = logging.getLogger("hmi.ideas")

KEY = "_ideas"                       # el tema con el que se guarda la que está sin terminar (no es un proyecto)
LIFE = 24 * 3600                     # lo que espera una reunión que nadie terminó
SEEN = 60                            # títulos que se recuerdan
KEEP = 3                             # ideas que quedan para decidir
WORDS = {"opening": 30, "ideas": 45, "closing": 30}
SIZES = ("chico", "mediano", "grande")
_lock = threading.Lock()


# ------------------------------------------------------------ el lineamiento general

PARTS = {"quienes": 600, "interesa": 800, "evitar": 600}


def _path():
    return settings.data_dir / "guideline.json"


def guideline() -> dict:
    try:
        d = json.loads(_path().read_text())
    except (OSError, ValueError):
        d = {}
    return {k: str((d if isinstance(d, dict) else {}).get(k) or "") for k in PARTS}


def set_guideline(d: dict) -> dict:
    out = {k: re.sub(r"\n{3,}", "\n\n", str(d.get(k) or "")).strip()[:n] for k, n in PARTS.items()}
    with _lock:
        p = _path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(out, ensure_ascii=False, indent=1))
        os.replace(tmp, p)
    return out


GUIDELINE_PROMPT = """Alguien te cuenta a qué se dedica y qué le interesa, para que su equipo de agentes le proponga proyectos que le sirvan. Ordenalo sin inventar nada que no haya dicho. Respondé SOLO con JSON válido:
{{"quienes": "<quiénes son o a qué se dedican, 1 o 2 frases>", "interesa": "<qué les interesa o les serviría; viñetas con '- ' o vacío>", "evitar": "<qué no quieren; viñetas con '- ' o vacío>"}}
Lo que no dijo ahora pero ya estaba, dejalo como estaba. Escribí en castellano, en forma impersonal: nunca asumas el género de quien habla.

Lo que ya estaba: {current}

Lo que contó: «{text}»"""


async def draft_guideline(text: str) -> dict:
    text = (text or "").strip()
    if len(text) < 8:
        raise MeetingError(T("contá un poco más"))
    data = _json(await meeting.complete([{"role": "user", "content": GUIDELINE_PROMPT.format(
        current=json.dumps(guideline(), ensure_ascii=False), text=text[:3000])}], 700, 0.2))
    if not data:
        raise MeetingError(T("no pude ordenarlo: probá contarlo de nuevo"))
    return {k: str(data.get(k) or "").strip()[:n] for k, n in PARTS.items()}


# ------------------------------------------------------------ de qué parten

def _ago(ts: float) -> str:
    d = int((time.time() - (ts or 0)) / 86400)
    return "hoy" if d < 1 else "ayer" if d == 1 else f"hace {d} días"


def projects_text(items: list[dict], tasks: list[dict]) -> str:
    from .projects import KINDS
    out = []
    for p in items[:30]:
        mine = [t for t in tasks if t.get("project") == p["slug"]]
        done = sum(t.get("status") == "done" for t in mine)
        state = "archivado" if p.get("archived") else "terminado" if p.get("finished") else "en marcha"
        out.append(f"- «{p['name']}» ({KINDS.get(p.get('kind') or '', {}).get('label') or 'importado'}, {state}, último cambio {_ago(p.get('updated'))}"
                   + (f", {done} tareas recientes hechas" if done else "") + f"): {(p.get('description') or 'sin descripción')[:160]}")
    return "\n".join(out) or "- (todavía no hay proyectos)"


def _seen_path():
    return settings.data_dir / "ideas-seen.json"


def seen() -> list[dict]:
    """Lo que ya se propuso: título, cómo terminó y el motivo si se descartó. No se muestra en ningún lado."""
    try:
        d = json.loads(_seen_path().read_text())
    except (OSError, ValueError):
        return []
    return [x for x in d if isinstance(x, dict) and x.get("title")] if isinstance(d, list) else []


def finish(proposals: list[dict] = ()) -> None:
    """Se terminó la reunión: se borra entera y de sus ideas (más las de `proposals`) quedan los títulos."""
    with _lock:
        out = {x["title"]: x for x in seen()}
        for p in [*(p for m in minutes.load(KEY) for p in m.get("proposals") or []), *proposals]:
            if p.get("title"):
                out.pop(p["title"], None)                  # al final: las últimas son las que se conservan
                out[p["title"]] = {"title": p["title"], "status": p.get("status") if p.get("status") in ("approved", "discarded") else "",
                                   **({"reason": p["reason"]} if p.get("reason") else {})}
        p = _seen_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(list(out.values())[-SEEN:], ensure_ascii=False, indent=1))
        os.replace(tmp, p)
        minutes.forget(KEY)


def waiting() -> dict | None:
    """La reunión que quedó sin terminar, si tiene algo para decidir y no venció."""
    m = next(iter(minutes.load(KEY)[-1:]), None)
    if not m or time.time() - (m.get("date") or 0) > LIFE or not any(p.get("status") == "pending" for p in m.get("proposals") or []):
        return None
    return m


def past_text(past: list[dict]) -> str:
    """Lo que ya se propuso: que no lo repitan y que aprendan de los descartes."""
    st = {"approved": "se aprobó y se hizo proyecto", "discarded": "se DESCARTÓ"}
    return "\n".join(f"- «{p['title']}»: {st.get(p.get('status'), 'no la eligió')}" + (f", porque {p['reason']}" if p.get("reason") else "")
                     for p in past[-25:])


def brief(items: list[dict], tasks: list[dict], past: list[dict], notes: list[str]) -> str:
    g = guideline()
    parts = ["PROYECTOS QUE YA HAY:\n" + projects_text(items, tasks)]
    if any(g.values()):
        parts.append("LINEAMIENTO GENERAL (lo escribió el usuario; vale más que todo lo demás):\n" + "\n".join(
            f"{label}: {g[k]}" for k, label in (("quienes", "Quiénes son"), ("interesa", "Qué les interesa"), ("evitar", "Qué NO quieren")) if g[k]))
    if notes:
        parts.append("Lo que se sabe de quien pidió la reunión (para orientarte: NO lo cites ni lo cuentes, la reunión la ven otras personas):\n"
                     + "\n".join(f"- {n}" for n in notes))
    if t := past_text(past):
        parts.append("IDEAS DE REUNIONES ANTERIORES (no las repitas ni propongas variantes; aprendé de por qué se descartaron):\n" + t)
    return "\n\n".join(parts)


# ------------------------------------------------------------ lo que se le pide a cada uno

RULES = ("Estás en una reunión de ideas, cortísima y hablada en voz alta: el equipo propone PROYECTOS NUEVOS y el usuario decide. "
         "Hablás en primera persona, en castellano rioplatense, de vos, natural y concreto, sin markdown, sin listas ni emojis. "
         "Una o dos frases por vez. NO enumeres ni describas los proyectos que ya hay: el usuario los conoce. Sin saludos, sin "
         "repetir lo que dijo otro y sin elogios.\n"
         "No inventes datos sobre el usuario ni sobre sus proyectos: lo que digas de ellos sale de lo que está abajo.")


def _kinds() -> str:
    from .projects import KINDS
    return ", ".join(f"{k} ({v['label']})" for k, v in KINDS.items())


def system_prompt(agent: dict, context: str) -> str:
    return f"Sos {agent['name']}. {meeting.persona(agent)[:900]}\n\n{RULES}\n\n{context}"


def opening_prompt() -> str:
    return ("Abrí la reunión en UNA frase: decí qué hilo o qué hueco ves en lo que se viene haciendo y pedí ideas. No nombres los "
            f"proyectos uno por uno. Máximo {WORDS['opening']} palabras.")


def idea_prompt(transcript: str, proposals: list[dict], me: str, different: bool) -> str:
    table = "\n".join(f"{p['n']}. «{p['title']}» (de {p['by_name']}): {p['body'][:220]}" for p in proposals)
    others = [p for p in proposals if p["by"] != me]
    return (f"Lo que se dijo:\n{transcript}\n\n" + (f"Ideas sobre la mesa:\n{table}\n\n" if table else "")
            + ("A vos te toca proponer algo DISTINTO de lo que se viene haciendo: otro tipo de proyecto, otro tema u otro público.\n" if different else "")
            + "Proponé UN proyecto nuevo, el mejor que se te ocurra desde tu especialidad, que le sirva a este usuario y que el equipo "
            "pueda hacer acá. Tiene que poder verse y probarse. Un programa de consola también vale, si a este usuario le sirve. Para el celular se hace una web pensada para el celular (no se publican "
            "apps en las tiendas). Si no tenés nada que valga la pena, decilo y no propongas.\n"
            + ("Si a una idea de otro le ves un problema serio, ponelo en \"reparos\".\n" if others else "")
            + "Respondé SOLO con JSON válido:\n"
            f'{{"say": "<lo que decís en voz alta: nombrá tu idea y contá qué es; máximo {WORDS["ideas"]} palabras>", '
            + ('"reparos": [{"n": <número>, "why": "<el problema, una frase corta>"}], ' if others else "")
            + '"idea": {"name": "<nombre del proyecto, máx. 50 caracteres>", "what": "<qué es y qué se puede hacer con él, 2 frases>", '
            '"for": "<para quién>", "why": "<por qué ahora, una frase>", "based": "<en qué dato de los de arriba se apoya, una frase>", '
            f'"size": "<{" | ".join(SIZES)}>"}}}}')


def vote_prompt(proposals: list[dict], me: str) -> str:
    items = "\n".join(f"{p['n']}. [{p['by_name']}] «{p['title']}»: {p['body']} Para: {p['for']}. Por qué: {p['why']}. Tamaño: {p['size']}."
                      + (f" OJO: se parece a «{p['similar']['title']}» ({p['similar']['where']})." if p.get("similar") else "")
                      + "".join(f" Reparo de {o['name']}: {o['why']}." for o in p.get("objections") or [])
                      for p in proposals if p["by"] != me)
    return (f"Ideas de proyectos:\n{items}\n\nPuntuá cada una de 1 a 5 pensando en cuánto le serviría a este usuario y si el equipo puede "
            "terminarla bien. Usá toda la escala: 3 es «está bien»; un 5, como mucho a una. Una que va contra el lineamiento general o que "
            "ya existe vale 1.\nRespondé SOLO con JSON válido:\n"
            '{"votes": [{"n": <número>, "score": <1 a 5>, "why": "<por qué, una frase corta>"}]}')


def closing_prompt(kept: list[dict]) -> str:
    names = ", ".join(f"«{p['title']}»" for p in kept)
    return (f"Quedaron para decidir: {names}. " if kept else "No quedó ninguna idea que valga la pena. ") + (
        f"Cerrá en UNA frase, diciendo cuál te parece la mejor y por qué, y que decide el usuario. Máximo {WORDS['closing']} palabras."
        if kept else "Decilo en una frase, sin vueltas.")


def plan_prompt(p: dict, team: list[dict]) -> str:
    crew = "\n".join(f"- {a['id']}: {(a.get('description') or '')[:140]}" for a in team)
    objs = "".join(f"\nReparo de {o['name']}: {o['why']}" for o in p.get("objections") or [])
    return (f"Escribí el plan completo de este proyecto nuevo. El equipo lo va a hacer SOLO, sin preguntar: tiene que quedar claro hasta "
            f"dónde llega.\n«{p['title']}»: {p['body']}\nPara: {p['for']}\nPor qué: {p['why']}\nTamaño: {p['size']}{objs}\n\n"
            f"Agentes que hay:\n{crew}\n\nTipos de proyecto: {_kinds()}. Elegí el más simple que alcance.\n"
            "Respondé SOLO con JSON válido, en castellano:\n"
            '{"kind": "<tipo de proyecto>", "lang": "<solo si es console: el lenguaje, ej. python, c, go>", "objetivo": "<qué es y para quién, 1 a 3 frases>", '
            '"prioridades": "<lo primero que tiene que funcionar; 2 a 4 viñetas con \'- \'>", '
            '"fuera": "<qué NO se hace, para que no crezca de más; 2 a 4 viñetas con \'- \'>", '
            '"terminado": "<cómo se comprueba que está listo; 2 a 4 viñetas con \'- \', concretas>", '
            '"team": ["<ids de los agentes que hacen falta, 2 a 4>"], '
            '"tasks": [{"agent": "<id>", "title": "<título corto>", "body": "<qué hacer y cómo se verifica, en segunda persona, 2 a 5 frases>"}]}\n'
            "En tasks poné de 1 a 3 tareas, en el orden en que se hacen: la primera deja algo que ya se puede abrir y probar.")


# ------------------------------------------------------------ lo que contestan

def _line(v, n: int) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip()[:n]


def parse_idea(raw: str) -> tuple[str, dict | None]:
    data = _json(raw)
    if not data:
        return clean_say(raw), None
    it = data.get("idea") if isinstance(data.get("idea"), dict) else {}
    title, body = _line(it.get("name"), 60).strip("«»\"' ."), _line(it.get("what"), 600)
    size = _line(it.get("size"), 20).lower()
    idea = {"title": title, "body": body, "for": _line(it.get("for"), 160), "why": _line(it.get("why"), 240), "based": _line(it.get("based"), 240),
            "size": size if size in SIZES else "mediano"} if title and body else None
    return clean_say(str(data.get("say") or "")), idea


def _bullets(v) -> str:
    if isinstance(v, list):
        v = "\n".join(f"- {x}" for x in v)
    return str(v or "").strip()


def parse_plan(raw: str, p: dict, ids: list[str]) -> dict:
    """El plan, completo aunque el modelo se haya olvidado algo: sin alcance ni final, el equipo no sabría cuándo parar."""
    from .projects import KINDS, guess_kind
    d = _json(raw)
    kind = str(d.get("kind") or "").strip().lower()
    tasks = []
    for t in (d.get("tasks") if isinstance(d.get("tasks"), list) else [])[:3]:
        if isinstance(t, dict) and _line(t.get("title"), 120) and str(t.get("body") or "").strip():
            agent = str(t.get("agent") or "").strip().lower()
            tasks.append({"agent": agent if agent in ids else p["by"], "title": _line(t["title"], 120), "body": str(t["body"]).strip()[:3000]})
    if not tasks:
        tasks = [{"agent": p["by"], "title": T("Primera versión que se pueda probar"),
                  "body": T("Armá una primera versión simple de «{0}»: {1} Tiene que poder abrirse y probarse.", p["title"], p["body"])}]
    team = [a for a in dict.fromkeys(str(x).strip().lower() for x in (d.get("team") if isinstance(d.get("team"), list) else [])) if a in ids]
    team = list(dict.fromkeys([*team, *(t["agent"] for t in tasks)]))
    from . import languages
    return {"lang": languages.clean(d.get("lang")), "kind": kind if kind in KINDS else guess_kind(f"{p['title']} {p['body']}"),
            "objetivo": str(d.get("objetivo") or "").strip()[:1000] or f"{p['body']} Para: {p['for']}.",
            "prioridades": _bullets(d.get("prioridades"))[:1200] or "- " + T("Que la primera versión funcione de punta a punta."),
            "fuera": _bullets(d.get("fuera"))[:1200] or "- " + T("Funciones que no hagan falta para el objetivo."),
            "terminado": _bullets(d.get("terminado"))[:800] or "- " + T("Hace lo que dice el objetivo y se puede probar sin errores."),
            "team": team[:5], "tasks": tasks}


def pick(proposals: list[dict]) -> list[dict]:
    """Las mejores, y al menos una distinta de lo de siempre si le fue bien."""
    new = [p for p in meeting.rank(list(proposals)) if p["score"] >= 2.5 or not p["votes"]]
    kept = new[:KEEP]
    if len(new) > KEEP and not any(p.get("different") for p in kept):
        other = next((p for p in new[KEEP:] if p.get("different") and p["score"] >= 3), None)
        if other:
            kept[-1] = other
    return kept


# ------------------------------------------------------------ la reunión

def prepare(people: list[dict], notes: list[str]) -> tuple[Meeting, str]:
    import secrets
    from . import projects, team
    context = brief(projects.listing(), team.tasks(None, 200), seen(), notes)
    mt = Meeting(id=secrets.token_hex(4), project=KEY, project_name=T("Ideas para proyectos nuevos"), people=people, kind="ideas")
    mt.recent = [{"title": p["name"]} for p in projects.listing()]
    return mt, context


async def run(mt: Meeting, context: str, emit, say) -> None:
    from . import usage
    from .proposals import similar_to
    usage.scope.set({"kind": "meeting", "slug": ""})
    i18n.use("")
    st = meeting.Stage(mt, emit, say, WORDS)
    sys_for = lambda p: {"role": "system", "content": system_prompt(p, context)}  # noqa: E731
    old = [{"title": p["title"], "where": T("idea de otra reunión")} for p in seen()]
    try:
        st.phase("opening")
        await st.speak(mt.main, await meeting.complete([sys_for(mt.main), {"role": "user", "content": opening_prompt()}], 120), "opening")

        st.phase("ideas")
        for i, p in enumerate(mt.subs):
            different = i == len(mt.subs) - 1              # al último, que ya escuchó a los demás
            raw = await meeting.complete([sys_for(p), {"role": "user", "content": idea_prompt(
                transcript_text(mt.lines), mt.proposals, p["id"], different)}], 500)
            said, idea = parse_idea(raw)
            for n, why in meeting.parse_objections(raw, mt.proposals, p["id"]):
                mt.proposals[n].setdefault("objections", []).append({"by": p["id"], "name": p["name"], "why": why})
            if idea:
                same = similar_to(idea["title"], [{"title": x["title"], "where": T("propuesta de {0}", x["by_name"])} for x in mt.proposals]
                                  + [{**t, "where": T("un proyecto que ya hay")} for t in mt.recent] + old)
                mt.proposals.append({"n": len(mt.proposals), "by": p["id"], "by_name": p["name"], "agent": p["id"], "votes": [], "objections": [],
                                     "status": "pending", "different": different, **idea, **({"similar": same} if same else {})})
            await st.speak(p, said or T("Por ahora no tengo nada para proponer."), "ideas")
            st.proposals_changed()

        if mt.proposals:
            st.phase("votes")
            for p in mt.people:
                if any(x["by"] != p["id"] for x in mt.proposals):
                    raw = await meeting.complete([sys_for(p), {"role": "user", "content": vote_prompt(mt.proposals, p["id"])}], 400, 0.3)
                    for n, v in meeting.parse_votes(raw, mt.proposals, p["id"]).items():
                        mt.proposals[n]["votes"].append({"by": p["id"], "name": p["name"], **v})
                    st.proposals_changed()

        kept = pick(mt.proposals)
        gone = [p for p in mt.proposals if p not in kept]
        mt.dropped = [{"title": p["title"], "by_name": p["by_name"], "why": T("tuvo menos votos")} for p in gone]
        mt.proposals = [p for p in mt.proposals if p not in gone]
        for p in kept:
            p["planning"] = True                       # todavía no se puede aprobar: falta escribir el plan
        st.proposals_changed()

        st.phase("closing")
        await st.speak(mt.main, await meeting.complete([sys_for(mt.main), {"role": "user", "content": closing_prompt(kept)}], 120), "closing")
        # mientras suena el cierre, se escribe el plan de cada una
        ids = [a["id"] for a in _team()]
        for p in kept:
            p["plan"] = await _plan(p, ids)
            p.pop("planning", None)
            st.proposals_changed()
        mt.summary = "\n".join(f"- {p['by_name']}: «{p['title']}», {p['body']}" for p in kept) or T("Nadie propuso nada que valga la pena.")
        st.phase("done")
        await st.flush()
        log.info("reunión de ideas %s: %d ideas, quedaron %d", mt.id, len(kept) + len(gone), len(kept))
    except asyncio.CancelledError:
        await st.stopped()
        raise
    except MeetingError as e:
        await st.failed(e)
    finally:
        for p in mt.proposals:
            p.pop("planning", None)                    # si se cortó, el plan se escribe al aprobarla


def _team() -> list[dict]:
    from . import team
    return [p for p in team.profiles() if not p["main"]]


async def _plan(p: dict, ids: list[str]) -> dict:
    try:
        raw = await meeting.complete([{"role": "user", "content": plan_prompt(p, await asyncio.to_thread(_team))}], 1500, 0.3)
    except MeetingError as e:
        log.warning("ideas: no pude escribir el plan de «%s»: %s", p["title"], e)
        raw = ""
    return parse_plan(raw, p, ids)


# ------------------------------------------------------------ ponerla en marcha

AUTO = {"enabled": True, "mode": "libre", "top": 3, "min_score": 3.5}      # se reúnen cuando se quedan sin trabajo


async def launch(p: dict) -> dict:
    """La idea aprobada → un proyecto andando: rumbo completo, equipo, primeras tareas y reuniones automáticas."""
    from . import meeting_schedule as sched
    from . import members, project_memory, projects, rumbo, team_actions, team_requests
    ids = [a["id"] for a in await asyncio.to_thread(_team)]
    if not ids:
        raise MeetingError(T("no hay agentes para hacerlo"))
    if p.get("by") not in ids:                          # quien la propuso ya no está
        p = {**p, "by": ids[0]}
    if not p.get("plan"):                               # la reunión se cortó antes de escribirlo
        p["plan"] = await _plan(p, ids)
    plan = parse_plan(json.dumps(p["plan"]), p, ids)

    def build() -> dict:
        name = p["title"]
        for i in range(2, 30):                          # ya hay uno que se llama igual
            if not projects.exists(projects.slugify(name)) and not projects.path_of(projects.slugify(name) or "x").exists():
                break
            name = f"{p['title']} {i}"
        r = projects.create(name, plan["objetivo"], plan["kind"], plan.get("lang") or "")
        try:
            members.set_members(r["slug"], plan["team"])
            rumbo.write(r["slug"], {k: plan[k] for k in ("objetivo", "prioridades", "fuera", "terminado")}, T("Idea del equipo que aprobaste en una reunión"))
        except Exception:
            projects.delete(r["slug"])                  # recién creado y sin nada adentro: que no quede a medias
            raise
        return r
    try:
        r = await asyncio.to_thread(build)
    except (projects.ProjectError, members.MembersError, rumbo.RumboError, OSError) as e:
        raise MeetingError(str(e)) from e
    slug, made, prev = r["slug"], [], ""
    for t in plan["tasks"]:                             # una detrás de otra: cada una sigue sobre lo que dejó la anterior
        try:
            task = await team_actions.assign_task(t["agent"], t["title"], t["body"], parent=prev, created_by="reunion", project=slug)
        except team_actions.TeamError as e:
            log.warning("ideas: %s arranca sin «%s»: %s", slug, t["title"], e)
            break                                       # las reuniones automáticas lo retoman
        prev = task["id"] or ""
        made.append(task["id"])
    await asyncio.to_thread(sched.update, slug, **sched.clean_config({**sched.DEFAULTS, **AUTO}), state="active", empty=0, pending=None,
                            waiting=None, idle_since=None)
    sched.note(slug, T("prendidas: cuando el proyecto se quede sin trabajo"), "config")
    asyncio.create_task(asyncio.to_thread(project_memory.project_created, r["name"], slug, plan["objetivo"]))
    await asyncio.to_thread(team_requests.add_news, T("El usuario aprobó la idea «{0}»: ya es un proyecto ({1}) con {2} tareas encargadas, y el equipo "
                                                      "sigue solo hasta terminarlo.", r["name"], slug, len(made)))
    log.info("ideas: «%s» en marcha (%s), %d tareas", r["name"], slug, len(made))
    return {"project": slug, "name": r["name"], "tasks": made}
