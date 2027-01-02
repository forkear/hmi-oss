"""Un proyecto contado con palabras (o con la voz) → nombre, tipo, rumbo y equipo para revisar antes de crearlo.

Es lo mismo que task_draft.py hace con una tarea, y usa el mismo modelo. Acá no se crea nada.
"""

from __future__ import annotations

import json
import logging
import re

from . import styles, task_draft
from .i18n import T
from .task_draft import DraftError

log = logging.getLogger("hmi.project_draft")

PROMPT = """Una persona cuenta un proyecto nuevo que quiere hacer. Convertilo en su ficha. Respondé SOLO con JSON válido, sin texto antes ni después.

Lo van a hacer estos agentes de IA (id: qué hace):
{agents}

Tipos de proyecto (id: qué es): {kinds}.

Nombres que ya están usados: {names}.

Formato:
{{"name": "<nombre corto y claro, 1 a 4 palabras, sin comillas>", "kind": "<id del tipo>", "lang": "<solo si el tipo es console: uno de {langs}>", "objetivo": "<qué es y para quién, 1 a 3 frases>", "prioridades": "<lo primero que tiene que funcionar, 1 a 3 viñetas con '- '>", "fuera": "<lo que la persona dijo que NO quiere, viñetas con '- '; vacío si no dijo nada>", "terminado": "<cómo se comprueba que está listo, 1 a 3 viñetas con '- '>", "team": ["<ids de quienes hacen falta, 1 a 4>"]}}

Reglas:
- Usá lo que contó la persona, sin inventarle funciones. Si dio un nombre, usá ese.
- "console" es para lo que se ejecuta en una terminal: un programa o un comando (como grep o ls), un script, un ejercicio, un algoritmo para aprender, un juego de texto, o si nombra un \
lenguaje como C, C++, C# (.NET), Rust, Go, Java o Bash sin hablar de una página. No lo conviertas en una web. En "lang" va el lenguaje que nombró; si no nombró ninguno, "python".
- Para algo con pantallas, botones o para usar desde el celular, una web. La más simple que alcance: si no hacen falta cuentas ni guardar datos para verlos después o desde otro lado, "static" (una página, un juego, una calculadora).
- Si guarda datos, tiene cuentas, la usan varias personas, sigue ubicaciones o muestra un mapa con cosas cargadas, "app". "django", "flask" y "fastapi" son solo para cuando la persona nombró esa tecnología o Python.
- En "team", solo ids de la lista. Si nombra a alguien, va. Si hay que programar, tiene que haber alguien que programe.
{styles}- Escribí la ficha como la escribiría quien lo pide: nunca digas «la persona» ni «el usuario» por quien lo cuenta. En su mismo idioma.

Lo que contó: «{text}»"""


def _text(v, n: int) -> str:
    if isinstance(v, list):
        v = "\n".join(f"- {str(x).strip().lstrip('- ')}" for x in v if str(x).strip())
    return re.sub(r"\n{3,}", "\n\n", str(v or "")).strip()[:n]


def _choices() -> dict[str, dict]:
    """Los estilos entre los que HMI propone uno: solo si la persona lo dejó así y hay más de uno."""
    have = styles.installed()
    return have if styles.default() == styles.AUTO and len(have) > 1 else {}


def _styles_text() -> str:
    if not (have := _choices()):
        return ""
    return ('- Sumá "style": el aspecto que mejor le queda si es una web, uno de: ' + "; ".join(f"{s['id']} ({s['about']['es']})" for s in have.values())
            + f' Si no hay un motivo claro, "{styles.BUILTIN}". Si la persona describió cómo quiere que se vea, "none".\n')


def _style(v) -> str:
    v = str(v or "").strip().lower()
    return v if (have := _choices()) and (v in have or v == styles.NONE) else ""


def build_prompt(text: str, agents: list[dict], names: list[str]) -> str:
    from .languages import NAMES
    from .projects import KINDS
    return PROMPT.format(styles=_styles_text(), langs=", ".join(NAMES), agents=task_draft._agents_text(agents), kinds=", ".join(f"{k}: {v['label']}" for k, v in KINDS.items()),
                         names=", ".join(names[:60]) or "ninguno", text=text.strip()[:3000])


def parse(raw: str, text: str, agents: list[dict]) -> dict:
    """Lo que devolvió el modelo → una ficha válida: tipo y agentes que existen, textos recortados."""
    from .projects import KINDS, guess_kind
    m = re.search(r"\{.*\}", task_draft._THINK.sub("", raw or ""), re.S)
    try:
        d = json.loads(m.group(0)) if m else None
    except ValueError:
        d = None
    if not isinstance(d, dict):
        raise DraftError(T("el modelo no devolvió un borrador"))
    name = re.sub(r"\s+", " ", str(d.get("name") or "")).strip(" «»\"'.")[:80]
    objective = _text(d.get("objetivo"), 1000)
    if len(name) < 2 or not objective:
        raise DraftError(T("no entendí qué proyecto armar: probá contarlo de nuevo"))
    kind = str(d.get("kind") or "").strip().lower()
    ids = [a["id"] for a in agents]
    team = [a for a in dict.fromkeys(str(x).strip().lower() for x in (d.get("team") if isinstance(d.get("team"), list) else [])) if a in ids]
    devs = [a["id"] for a in agents if a.get("role") == "dev"]
    if kind not in KINDS:
        kind = guess_kind(f"{name} {text}")
    from . import languages
    lang = languages.clean(d.get("lang")) or "python" if kind == "console" else ""
    if kind in ("static", "app", "django", "flask", "fastapi", "console") and devs and not set(team) & set(devs):
        team.insert(0, devs[0])                            # sin nadie que programe no arranca
    return {"name": name, "kind": kind, "lang": lang, "description": objective, "prioridades": _text(d.get("prioridades"), 1200),
            "style": _style(d.get("style")), "fuera": _text(d.get("fuera"), 1200), "terminado": _text(d.get("terminado"), 800), "members": team[:5] or ids[:1]}


async def draft(text: str, agents: list[dict], names: list[str]) -> dict:
    text = (text or "").strip()
    if len(text) < 4:
        raise DraftError(T("contá qué proyecto querés hacer"))
    out = parse(await task_draft._complete(build_prompt(text, agents, names)), text, agents)
    log.info("borrador de proyecto: %s, con %s", out["kind"], ", ".join(out["members"]) or "nadie")
    return out
