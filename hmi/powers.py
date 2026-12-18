"""Poderes de cada subagente: qué skills y qué herramientas de Hermes tiene prendidas, y cuánto le ocupan.

Cada subagente es un perfil de Hermes clonado de la principal, así que nace con todas sus skills (también las
privadas: proyectos, cuentas, la red de la casa) y con todas sus herramientas. Acá se eligen:

  - skills → `skills.disabled` del config.yaml del perfil (Hermes no las muestra en su índice ni las carga).
  - herramientas → `platform_toolsets.cli` del perfil (las que recibe el agente cuando trabaja una tarea del kanban).

Costo en contexto: de cada skill, Hermes pone en el pedido solo una línea (nombre + descripción); el contenido lo
lee recién si la usa. Las herramientas sí pesan: se mide el JSON real que Hermes le manda al modelo, con el
tokenizador del servidor si responde (si no, una estimación por caracteres).
"""

from __future__ import annotations

import json
import logging
import re
import time
import urllib.request
from pathlib import Path

import yaml


log = logging.getLogger("hmi.powers")

# Herramientas (toolsets de Hermes) que se pueden elegir. Las de `REQUIRED` no se apagan: sin ellas el agente no
# puede trabajar una tarea (el kanban lo agrega Hermes aparte).
TOOLSETS = {
    "terminal": ("Terminal", "Correr comandos. Sin esto no puede usar «equipo programar» ni «equipo revisar»."),
    "file": ("Archivos", "Leer y escribir archivos (NOTAS.md, informes)."),
    "skills": ("Skills", "Leer sus skills. Sin esto no puede usar ninguna."),
    "web": ("Buscar en internet", "Buscar y leer páginas web."),
    "browser": ("Navegador", "Abrir páginas y la vista previa de los proyectos para mirarlas."),
    "vision": ("Ver imágenes", "Mirar capturas e imágenes."),
    "code_execution": ("Ejecutar Python suelto", "Correr scripts de Python a mano. En tareas de análisis suele "
                                                 "llevar a bucles: mejor que lo haga «equipo revisar»."),
    "clarify": ("Preguntar", "Hacerte una pregunta a mitad de la tarea."),
    "memory": ("Memoria propia", "Recordar cosas de una tarea a otra."),
    "session_search": ("Buscar charlas anteriores", "Buscar en sus conversaciones pasadas."),
    "todo": ("Lista de pendientes", "Llevar una lista de pasos dentro de la tarea."),
    "delegation": ("Delegar", "Lanzar ayudantes propios (más agentes dentro de la tarea)."),
    "computer_use": ("Control de escritorio", "Manejar el escritorio (mouse, teclado). Un subagente no lo necesita."),
    "connections": ("Conexiones", "Usar cuentas y servicios conectados (MCP)."),
    "cronjob": ("Tareas programadas", "Programar tareas que se repiten."),
    "image_gen": ("Generar imágenes", "Crear imágenes con un modelo."),
    "tts": ("Voz", "Generar audio hablado."),
}
REQUIRED = {"terminal", "file", "skills"}

# Skills que no deberían tener los subagentes: datos y cuentas personales, o caminos que contradicen las reglas
# del equipo (llamar a OpenCode u otro agente directo en vez de `equipo programar`).
PRIVATE_CATEGORIES = {"email", "social-media", "apple", "note-taking"}
_PRIVATE_TEXT = re.compile(r"~/|\b(?:his|her|my) (?:home|wifi|wi-fi|account|inbox|wallet)|\bwallet|\bpassword|"
                           r"\bimessage|\binbox|\bgmail\b|\btelegram\b|\baccount\b|\buse when [A-Z][a-z]+ (?:asks|wants)", re.I)
CONFLICT = {"equipo", "opencode", "claude-code", "codex", "hermes-agent", "hermes-agent-skill-authoring",
            "inspecting-hermes-desktop-dom", "computer-use"}

# Lo recomendado para cada clase (se marca en la ficha; no se prende ni apaga solo).
CLASS_SKILLS = {
    "dev": {"categories": {"software-development", "web"},
            "skills": {"docx", "xlsx", "pdf", "powerpoint", "microsoft-office", "grounded-citations",
                       "architecture-diagram", "claude-design", "popular-web-designs", "p5js", "design-md"}},
    "security": {"categories": {"web"},
                 "skills": {"requesting-code-review", "codebase-inspection", "systematic-debugging",
                            "grounded-citations", "sdlc-review"}},
    "research": {"categories": {"research", "web"}, "skills": {"pdf", "docx", "xlsx", "youtube-content"}},
    "writer": {"categories": set(), "skills": {"humanizer", "docx", "pdf", "grounded-citations"}},
}

CHARS_PER_TOKEN = 3.4          # para estimar cuando el servidor no tokeniza
_SKILL_LINE_OVERHEAD = 24       # lo que agrega Hermes por skill en el índice (viñeta, separadores)


class PowersError(Exception):
    pass


# ---------------------------------------------------------------- lectura del perfil

def _profile(name: str) -> Path:
    from .team_actions import check_name, existing_profiles, profile_dir
    name = check_name(name)
    if name not in existing_profiles():
        raise PowersError("ese subagente no existe")
    return profile_dir(name)


def _config(prof: Path) -> dict:
    try:
        return yaml.safe_load((prof / "config.yaml").read_text()) or {}
    except (OSError, yaml.YAMLError) as e:
        raise PowersError(f"no pude leer la configuración del agente ({type(e).__name__})") from None


def _write_config(prof: Path, cfg: dict) -> None:
    path = prof / "config.yaml"
    tmp = path.with_suffix(".yaml.tmp")
    tmp.write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False))
    tmp.chmod(path.stat().st_mode & 0o777)
    tmp.replace(path)


def _frontmatter(text: str) -> dict:
    m = re.match(r"---\s*\n(.*?)\n---", text, re.S)
    if not m:
        return {}
    try:
        return yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError:
        return {}


def skills_of(prof: Path) -> list[dict]:
    """Las skills instaladas en el perfil: {"name", "category", "description"}. Las de .archive no cuentan."""
    out = []
    base = prof / "skills"
    for f in sorted(base.glob("**/SKILL.md")):
        rel = f.relative_to(base).parts
        if any(p.startswith(".") for p in rel):
            continue
        try:
            meta = _frontmatter(f.read_text(errors="replace")[:4000])
        except OSError:
            continue
        name = str(meta.get("name") or f.parent.name).strip()
        out.append({"name": name, "category": rel[0] if len(rel) > 2 else name,
                    "description": " ".join(str(meta.get("description") or "").split())})
    return out


def is_private(skill: dict) -> bool:
    return skill["category"] in PRIVATE_CATEGORIES or bool(_PRIVATE_TEXT.search(skill["description"]))


def class_skill(role: str, skill: dict) -> bool:
    c = CLASS_SKILLS.get(role)
    return bool(c) and (skill["category"] in c["categories"] or skill["name"] in c["skills"])


def toolsets_of(cfg: dict) -> list[str]:
    return [str(x) for x in ((cfg.get("platform_toolsets") or {}).get("cli") or [])]


# ---------------------------------------------------------------- costo en contexto

def _tokenize_url(cfg: dict) -> str:
    base = str((cfg.get("model") or {}).get("base_url") or "").rstrip("/")
    return re.sub(r"/v1$", "", base) + "/tokenize" if base.startswith("http") else ""


def count_tokens(texts: list[str], url: str = "") -> tuple[list[int], bool]:
    """Tokens de cada texto con el tokenizador del servidor (exacto) o estimados. Devuelve (lista, exacto)."""
    if url:
        try:
            out = []
            for t in texts:
                req = urllib.request.Request(url, data=json.dumps({"content": t}).encode(),
                                             headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=15) as r:
                    out.append(len(json.load(r)["tokens"]))
            return out, True
        except (OSError, ValueError, KeyError):
            pass
    return [round(len(t) / CHARS_PER_TOKEN) for t in texts], False


# Hermes arma las herramientas con su propio código: se le pide el JSON del conjunto actual y del conjunto sin cada
# una (lo que se ahorra al apagarla: las que se cargan "a pedido" comparten un mismo puente).
_TOOLS_PROBE = r"""
import json, sys
from tools.schemas import get_tool_definitions
sets = [s for s in sys.argv[1].split(",") if s] + ["kanban"]
def blob(ss):
    return json.dumps(get_tool_definitions(enabled_toolsets=ss, quiet_mode=True), ensure_ascii=False)
out = {"_all": blob(sets)}
for s in sets:
    if s != "kanban":
        out[s] = blob([x for x in sets if x != s])
print(json.dumps(out))
"""

_cost_cache: dict[tuple, tuple[float, dict]] = {}
COST_TTL = 6 * 3600


def tool_costs(prof: Path, cfg: dict, enabled: list[str]) -> dict:
    """{"total": tokens de todas las herramientas del agente, "save": {toolset: lo que se ahorra apagándola},
    "exact": bool}. Se cachea por conjunto (medir cuesta unos segundos)."""
    key = (str(prof), tuple(sorted(enabled)))
    hit = _cost_cache.get(key)
    if hit and time.time() - hit[0] < COST_TTL:
        return hit[1]
    from . import hermes_py
    try:
        raw = json.loads(hermes_py.run(_TOOLS_PROBE, ",".join(enabled), hermes_home=prof, timeout=120))
    except (hermes_py.HermesPyError, ValueError) as e:
        log.warning("poderes: no pude medir las herramientas de %s: %s", prof.name, e)
        return {"total": None, "save": {}, "exact": False}
    names = list(raw)
    counts, exact = count_tokens([raw[n] for n in names], _tokenize_url(cfg))
    by = dict(zip(names, counts))
    total = by.pop("_all")
    res = {"total": total, "save": {k: max(0, total - v) for k, v in by.items()}, "exact": exact}
    _cost_cache[key] = (time.time(), res)
    return res


def skill_tokens(skills: list[dict]) -> list[int]:
    return [round((len(s["name"]) + len(s["description"]) + _SKILL_LINE_OVERHEAD) / CHARS_PER_TOKEN) for s in skills]


def _text_tokens(path: Path) -> int:
    try:
        return round(len(path.read_text(errors="replace")) / CHARS_PER_TOKEN)
    except OSError:
        return 0


# Instrucciones propias de Hermes (reglas, formato de herramientas, fecha…): no se pueden ver ni cambiar desde acá.
# Estimado comparando las sesiones más cortas de los subagentes con lo que sí se mide.
HERMES_BASE_TOKENS = 4000


# ---------------------------------------------------------------- vista y cambios

def view(name: str, measure: bool = True) -> dict:
    """Todo lo que muestra la sección "Poderes" de la ficha del agente."""
    prof = _profile(name)
    cfg = _config(prof)
    from .team_actions import agent_role
    role = agent_role(prof.name)
    disabled = {str(x) for x in ((cfg.get("skills") or {}).get("disabled") or [])}
    enabled_ts = toolsets_of(cfg)
    skills = skills_of(prof)
    toks = skill_tokens(skills)
    skill_rows = [{**s, "on": s["name"] not in disabled, "tokens": t, "private": is_private(s),
                   "conflict": s["name"] in CONFLICT, "class": class_skill(role, s)} for s, t in zip(skills, toks)]
    costs = tool_costs(prof, cfg, enabled_ts) if measure else {"total": None, "save": {}, "exact": False}
    known = [k for k in TOOLSETS] + [t for t in enabled_ts if t not in TOOLSETS]
    tool_rows = [{"id": k, "label": TOOLSETS.get(k, (k, ""))[0], "lose": TOOLSETS.get(k, ("", ""))[1],
                  "on": k in enabled_ts, "required": k in REQUIRED, "tokens": costs["save"].get(k)} for k in known]
    from . import context_limits
    model = str((cfg.get("model") or {}).get("default") or "")
    window = context_limits.agent_window(model)
    personal = _text_tokens(prof / "SOUL.md") + _text_tokens(prof / "memories" / "MEMORY.md") \
        + _text_tokens(prof / "memories" / "USER.md")
    on_skills = sum(r["tokens"] for r in skill_rows if r["on"])
    start = {"tools": costs["total"], "skills": on_skills, "personal": personal, "hermes": HERMES_BASE_TOKENS,
             "exact_tools": costs["exact"]}
    start["total"] = sum(v for k, v in start.items() if k in ("tools", "skills", "personal", "hermes") and v)
    return {"agent": prof.name, "role": role, "model": model, "window": window, "start": start,
            "skills": skill_rows, "tools": tool_rows}


def set_power(name: str, kind: str, item: str, on: bool) -> str:
    """Prende o apaga una skill o una herramienta del agente. Devuelve un mensaje corto."""
    prof = _profile(name)
    cfg = _config(prof)
    item = str(item or "").strip()
    if kind == "skill":
        if item not in {s["name"] for s in skills_of(prof)}:
            raise PowersError("esa skill no está instalada en el agente")
        sk = dict(cfg.get("skills") or {})
        disabled = [str(x) for x in (sk.get("disabled") or [])]
        disabled = [x for x in disabled if x != item] + ([] if on else [item])
        sk["disabled"] = sorted(set(disabled))
        cfg["skills"] = sk
    elif kind == "tool":
        if item not in TOOLSETS and item not in toolsets_of(cfg):
            raise PowersError("herramienta desconocida")
        if item in REQUIRED and not on:
            raise PowersError(f"«{TOOLSETS[item][0]}» no se puede apagar: sin eso no puede trabajar")
        pt = dict(cfg.get("platform_toolsets") or {})
        cur = toolsets_of(cfg)
        cur = [x for x in cur if x != item] + ([item] if on else [])
        pt["cli"] = sorted(set(cur))
        cfg["platform_toolsets"] = pt
    else:
        raise PowersError("tipo desconocido")
    _write_config(prof, cfg)
    label = TOOLSETS.get(item, (item,))[0] if kind == "tool" else item
    log.info("poderes: %s %s %s", prof.name, "prendió" if on else "apagó", label)
    return f"{prof.name}: «{label}» {'prendida' if on else 'apagada'}. Vale desde su próxima tarea."


def default_off(name: str) -> list[str]:
    """Apaga en el agente las skills privadas y las que contradicen las reglas del equipo (al darlo de alta, y una
    vez para los que ya existían). Devuelve las que apagó."""
    prof = _profile(name)
    cfg = _config(prof)
    sk = dict(cfg.get("skills") or {})
    disabled = {str(x) for x in (sk.get("disabled") or [])}
    off = [s["name"] for s in skills_of(prof) if (is_private(s) or s["name"] in CONFLICT) and s["name"] not in disabled]
    if off:
        sk["disabled"] = sorted(disabled | set(off))
        cfg["skills"] = sk
        _write_config(prof, cfg)
        log.info("poderes: a %s le apagué %s", prof.name, ", ".join(off))
    return off
