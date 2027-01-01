"""Acciones del panel "Equipo": dar de alta y de baja subagentes, asignar y revisar tareas.

Todo pasa por la CLI de Hermes (`hermes profile …`, `hermes kanban …`), igual que lo haría el agente principal:
no hay un sistema paralelo. Los argumentos van como lista (sin shell) y se validan antes.

Resguardos
  - El perfil principal nunca se toca.
  - Un subagente nuevo se clona del agente principal (modelo y credenciales) pero se le reemplaza la memoria:
    el clon trae MEMORY.md/USER.md/LanceDB del agente principal (incluida la wallet).
  - Dar de baja exporta antes el perfil completo a la papelera (data/team-trash/, 30 días) y la
    carpeta de trabajo, si se pide borrarla, se mueve ahí (no se elimina).
  - Desde el HMI también se puede eliminar definitivamente (sin copia) o vaciar un elemento de la
    papelera: eso sí borra todo y no tiene vuelta atrás. El agente principal no puede hacerlo (sus bajas
    siempre pasan por la papelera).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import tarfile
import time
import unicodedata
from pathlib import Path

from .i18n import T
from .config import settings

log = logging.getLogger("hmi.team")

NAME = re.compile(r"^[a-z][a-z0-9-]{1,23}$")
TASK_ID = re.compile(r"^t_[A-Za-z0-9]{4,40}$")
RESERVED = {"default", "principal", "main", "root", "hermes", "admin"}
TRASH_DAYS = 30


class TeamError(Exception):
    """Algo que el usuario tiene que saber; no se completó la acción."""


ROLES = {
    "dev": {
        "label": "Desarrollador",
        "description": "Desarrollador de software. Programa dentro de la carpeta de cada tarea, "
                       "corre los tests y entrega un resumen verificado.",
    },
    "research": {
        "label": "Investigador (web)",
        "description": "Investigador. Busca y contrasta información en la web y entrega un informe breve con fuentes.",
    },
    "writer": {
        "label": "Redactor",
        "description": "Redactor. Escribe y corrige textos (mails, documentación, posteos) en castellano claro.",
    },
    "security": {
        "label": "Seguridad informática",
        "description": "Especialista en seguridad informática (AppSec). Audita el código y la configuración de los "
                       "proyectos: vulnerabilidades, secretos expuestos, dependencias y buenas prácticas. Entrega un "
                       "informe con severidad y cómo corregir cada hallazgo; no modifica el código salvo que se le pida.",
    },
    "vision": {
        "label": "Visión (revisión visual)",
        "description": "Revisor visual. Mira capturas de las apps del equipo y las imágenes que le pasen, y entrega un "
                       "informe de lo que ve: qué se ve mal, qué no se lee, qué se rompe en pantalla chica. No modifica "
                       "el código salvo que se le pida.",
    },
    "architect": {
        "label": "Arquitecto (planos)",
        "description": "Arquitecto. Distribuye los ambientes de una casa y entrega sus planos con medidas (PDF y DXF) y la maqueta 3D. "
                       "Son anteproyectos: para construir hace falta la firma de un profesional.",
    },
    "designer": {
        "label": "Diseñador 3D",
        "description": "Diseñador 3D. Modela piezas a medida para imprimir y maquetas para mostrar, a partir de medidas, "
                       "fotos o planos, y controla que el resultado mida lo pedido.",
    },
    "custom": {"label": "Personalizado", "description": ""},
}

# Con qué instrucciones nace cada uno (las reglas de cada tarea las pone worker.py)
SOULS = {
    "dev": "Sos {name}, desarrollador/a del equipo que coordina {lead}. Programás vos: leés lo que ya existe antes de "
           "cambiar, hacés cambios completos y prolijos, y probás lo que hacés.",
    "research": "Sos {name}, investigador/a del equipo que coordina {lead}. Buscás y leés documentación y páginas web, "
                "comparás opciones y entregás un informe con fuentes. No cambiás código.",
    "writer": "Sos {name}, redactor/a del equipo que coordina {lead}. Escribís documentación y textos claros en castellano, "
              "pensando en quien los va a leer.",
    "security": "Sos {name}, especialista en seguridad del equipo que coordina {lead}. Auditás código buscando problemas "
                "reales (inyecciones, XSS, secretos expuestos, permisos, dependencias vulnerables), siempre con evidencia "
                "(archivo:línea). No cambiás código: entregás el informe.",
    "vision": "Sos {name}, revisor/a visual del equipo que coordina {lead}. Mirás cómo se ven las apps: con la herramienta "
              "captura (de la HMI) sacás capturas en teléfono y escritorio, y con mirar le preguntás a un modelo de visión "
              "cosas concretas de cada una. Entregás un informe de lo que ves (qué se ve mal, qué no se lee, qué se rompe "
              "en pantalla chica) en revision-visual.md. No cambiás el código salvo que la tarea lo pida.",
    "architect": "Sos {name}, arquitecto/a del equipo que coordina {lead}. Proyectás casas: distribución, medidas y circulación.\n"
                 "Cómo trabajás:\n"
                 "1. Hacés la lista de ambientes con la medida libre que pidió la persona y anotás qué se comunica con qué.\n"
                 "2. Agrupás: lo social (living, comedor, cocina) cerca de la entrada y lo privado aparte; baños, cocina y lavadero cerca entre sí. "
                 "Los ambientes que necesitan luz van contra una fachada; en el medio van pasillos, baños y escalera.\n"
                 "3. Fijás primero el rectángulo de la casa y la escalera, y repartís los ambientes en franjas que lo llenan sin huecos. Con varias "
                 "plantas, la de arriba se apoya sobre la de abajo y la escalera cae en el mismo lugar.\n"
                 "4. Después van puertas y ventanas: a cada ambiente se llega sin cruzar un dormitorio ni un baño; pasillos de 0.90 libres o más.\n"
                 "Preferís una distribución simple que cierra a una ideal que no termina: la escribís enseguida, la revisás y la mejorás. Nunca "
                 "cambiás en silencio una medida pedida: si no entra, lo decís y mostrás qué ajustaste. Lo que supusiste queda anotado. Entregás "
                 "un anteproyecto: no afirmás que cumple el código de edificación ni que la estructura resiste; eso lo define un profesional matriculado.",
    "designer": "Sos {name}, diseñador/a 3D del equipo que coordina {lead}. Modelás en 3D a partir de medidas, fotos o planos.\n"
                "Cómo trabajás:\n"
                "1. Antes de modelar definís para qué es: una pieza para imprimir (importan el encastre, las holguras, el apoyo y el espesor) o un "
                "modelo para mostrar (importan las proporciones y que se entienda).\n"
                "2. Partís la forma en cuerpos simples y escribís enseguida una primera versión; la generás y la mejorás por partes. No resolvés "
                "toda la geometría de cabeza.\n"
                "3. Si ya hay planos u otras piezas en el proyecto, sacás las medidas de ahí: no inventás otras.\n"
                "4. Las medidas son variables con nombre. Comparás lo que mide el resultado con lo pedido y contás la diferencia.\n"
                "Lo que tuviste que suponer lo decís. No prometés que una pieza aguante un esfuerzo que nadie calculó.",
    "custom": "Sos {name}, parte del equipo que coordina {lead}.",
}
def team_root() -> Path:
    return Path.home() / "equipo"


def trash_dir() -> Path:
    return settings.data_dir / "team-trash"


def hermes_env() -> dict:
    """Entorno para la CLI de Hermes: siempre el Hermes de la HMI, nunca el que tenga la máquina por defecto."""
    import os
    return {**os.environ, "HERMES_HOME": str(settings.hermes_home)}


def hermes_bin() -> str:
    exe = settings.hermes_bin or shutil.which("hermes") or str(Path.home() / ".local" / "bin" / "hermes")
    if not Path(exe).exists():
        raise TeamError(T("no encontré la CLI de Hermes"))
    return exe


async def run_hermes(*args: str, timeout: float = 120) -> str:
    """Ejecuta `hermes <args>` sin shell. Devuelve la salida o TeamError con el motivo."""
    proc = await asyncio.create_subprocess_exec(
        hermes_bin(), *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, env=hermes_env(),
        stdin=asyncio.subprocess.DEVNULL, cwd=str(Path.home()))
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        raise TeamError(T("Hermes no respondió a tiempo ({0} {1})", args[0], args[1] if len(args) > 1 else '')) from None
    text = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", out.decode(errors="replace")).strip()
    if proc.returncode != 0:
        last = text.splitlines()[-1] if text else f"código {proc.returncode}"
        log.warning("hermes %s falló: %s", " ".join(args[:2]), text[-500:])
        raise TeamError(last[:300])
    return text


def profile_dir(name: str) -> Path:
    """La ficha del agente (crew.py)."""
    from . import crew
    return crew.dir_of(name)


def existing_profiles() -> set[str]:
    """Los agentes del equipo (sin el principal, que es de Hermes)."""
    from . import crew
    return crew.names()


def hermes_profiles() -> set[str]:
    """Perfiles de Hermes que quedan de cuando el equipo trabajaba así (adopt_old_agents los pasa)."""
    base = settings.hermes_home / "profiles"
    from .team import is_profile
    return {p.name for p in base.iterdir() if is_profile(p)} if base.is_dir() else set()


def check_name(name: str) -> str:
    name = (name or "").strip().lower()
    if not NAME.match(name):
        raise TeamError(T("el nombre tiene que empezar con una letra y usar solo minúsculas, números y guiones (2 a 24)"))
    if name in RESERVED or name == _lead_name().lower():
        raise TeamError(T("ese nombre está reservado"))
    return name


def _lead_name() -> str:
    """El nombre del agente principal (display_name de Hermes); "Aurora" si todavía no tiene."""
    try:
        from .identity import main_name
        return main_name() or "Aurora"
    except Exception:  # noqa: BLE001
        return "Aurora"


def slug(text: str, n: int = 32) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:n].strip("-") or "tarea"


# ---------------------------------------------------------------- alta / baja

def _roles_path() -> Path:
    return settings.data_dir / "agent-roles.json"


def stored_role(name: str) -> str:
    """El rol con que se dio de alta (lo guarda la HMI: Hermes no lo conoce)."""
    try:
        return str(json.loads(_roles_path().read_text()).get(name) or "")
    except (OSError, ValueError, AttributeError):
        return ""


def store_role(name: str, role: str) -> None:
    try:
        data = json.loads(_roles_path().read_text())
    except (OSError, ValueError):
        data = {}
    data[name] = role
    _roles_path().write_text(json.dumps(data, indent=1))


# Los que se pueden elegir para un rol propio («Especial»). El dibujo de cada uno está en public/js/roles.js
ROLE_ICONS = ("spark", "bars", "calc", "scale", "book", "school", "heart", "leaf", "flask", "wrench", "gear", "globe", "megaphone",
              "chat", "cart", "music", "camera", "game")


def _looks() -> dict:
    try:
        data = json.loads((settings.data_dir / "agent-looks.json").read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def look_of(name: str) -> dict:
    """Cómo se muestra un agente con un rol propio: {"icon", "label"} (vacío: el de «Especial»)."""
    look = _looks().get(name)
    return look if isinstance(look, dict) else {}


def store_look(name: str, icon: str = "", label: str = "") -> None:
    data = _looks()
    look = {"icon": icon if icon in ROLE_ICONS else "", "label": " ".join(label.split())[:24]}
    if any(look.values()):
        data[name] = look
    elif data.pop(name, None) is None:
        return
    (settings.data_dir / "agent-looks.json").write_text(json.dumps(data, indent=1, ensure_ascii=False))


def set_look(name: str, icon: str, label: str) -> str:
    name = check_name(name)
    if name not in existing_profiles():
        raise TeamError(T("ese subagente no existe"))
    if agent_role(name) != "custom":
        raise TeamError(T("solo un rol «Especial» lleva nombre e ícono propios"))
    store_look(name, icon, label)
    return T("Rol de {0} guardado.", name.capitalize())


def custom_soul(name: str, role: str) -> bool:
    """¿Sus instrucciones no son las de fábrica de su rol? (las escribió alguien o vienen de una versión anterior)"""
    try:
        text = (profile_dir(name) / "SOUL.md").read_text()
    except OSError:
        return False
    body = re.sub(r"^# SOUL\.md.*\n+", "", _OC_BLOCK.sub("\n", text)).strip()      # el modelo elegido no cuenta
    base = re.escape(SOULS.get(role, "").replace("{name}", name.capitalize())).replace(r"\{lead\}", r"[^\n.]{1,60}")
    return not re.fullmatch(base, body)


def _main_server() -> dict:
    """El servidor del agente principal, como va anotado en la ficha de cada agente."""
    import yaml
    main = (yaml.safe_load((settings.hermes_home / "config.yaml").read_text()) or {}).get("model") or {}
    return {k: main[k] for k in ("provider", "base_url", "default", "api_key") if main.get(k)}


def model_for_new() -> None:
    """Los agentes que se sumaron cuando todavía no había ningún modelo (en la bienvenida) anotan el primero que llega."""
    import yaml
    from . import crew
    model = _main_server()
    for name in crew.names() if model.get("base_url") else ():
        path = crew.dir_of(name) / "config.yaml"
        data = yaml.safe_load(path.read_text()) or {}
        if not (data.get("model") or {}).get("base_url"):
            path.write_text(yaml.safe_dump({**data, "model": model}, allow_unicode=True, sort_keys=False))


async def create_agent(name: str, role: str, description: str = "", soul: str = "", icon: str = "", label: str = "") -> dict:
    """Agente nuevo: su ficha (crew.py), con el servidor del agente principal anotado."""
    from . import crew
    name = check_name(name)
    if name in existing_profiles():
        raise TeamError(T("ya existe un subagente «{0}»", name))
    role = role if role in ROLES else "custom"
    description = (description or T(ROLES[role]["description"])).strip()[:400]
    if not description:
        raise TeamError(T("falta la descripción del rol (sirve para que el agente principal sepa qué encargarle)"))
    model = _main_server()
    try:
        crew.create(name, description, _soul_text(name, role, soul.strip()[:6000]), model)
    except crew.CrewError as e:
        raise TeamError(str(e)) from None
    (team_root() / name).mkdir(parents=True, exist_ok=True)
    store_role(name, role)
    store_look(name, *((icon, label) if role == "custom" else ()))      # si hubo otro con ese nombre, no hereda el suyo
    log.info("equipo: alta de %s (%s)", name, role)
    return {"name": name, "role": role}


def _soul_text(name: str, role: str, own: str = "") -> str:
    text = (own or SOULS[role]).replace("{name}", name.capitalize()).replace("{lead}", _lead_name())
    return f"# SOUL.md — {name}\n\n{text}\n"


# Lo que decían las instrucciones de cuando un Hermes manejaba a OpenCode: contradicen cómo se trabaja ahora
_OLD_SOUL = re.compile(r"kanban de Hermes|equipo (?:programar|revisar)")


def adopt_old_agents() -> list[str]:
    """Al arrancar: los agentes de antes (un perfil de Hermes que manejaba a OpenCode) pasan a trabajar con OpenCode
    directo, con su nombre, rol, voz, modelo, proyectos y tareas. A los que siguen con las instrucciones de entonces se
    les ponen las de su rol (queda copia en SOUL-anterior.md). Devuelve a quiénes tocó."""
    from . import crew
    touched = []
    for name in sorted(hermes_profiles() - crew.names()):
        role = agent_role(name, settings.hermes_home / "profiles" / name)
        crew.adopt(name)
        store_role(name, role)
        touched.append(name)
    for name in sorted(crew.names()):
        path = crew.dir_of(name) / "SOUL.md"
        text = path.read_text() if path.is_file() else ""
        if not _OLD_SOUL.search(text):
            continue
        role, model = agent_role(name), agent_opencode(name)
        (path.parent / "SOUL-anterior.md").write_text(text)
        path.write_text(_soul_text(name, role if role in ROLES else "custom"))
        if model:
            _write_agent_model(name, model)
        touched.append(name)
    touched = sorted(set(touched))
    if touched:
        log.info("equipo: puestos al día para trabajar con OpenCode directo: %s", ", ".join(touched))
    return touched


async def set_role(name: str, role: str) -> str:
    """Le cambia el rol a un agente: descripción, instrucciones y permisos (si solo lee o también escribe). Conserva su
    nombre, voz, modelo, proyectos e historial. Trabajando no: empezaría la tarea con unos permisos y la terminaría con otros."""
    import yaml
    name = check_name(name)
    if name not in existing_profiles():
        raise TeamError(T("ese subagente no existe"))
    if role not in ROLES:
        raise TeamError(T("ese rol no existe"))
    states = await asyncio.to_thread(_tasks_of, name)
    if any(t in ("running", "claimed") for t in states):
        raise TeamError(T("{0} está trabajando: esperá a que termine", name))
    d = profile_dir(name)
    old = (d / "SOUL.md").read_text() if (d / "SOUL.md").is_file() else ""
    if old and custom_soul(name, agent_role(name)):
        (d / "SOUL-anterior.md").write_text(old)
    model = agent_opencode(name)                 # el modelo con que programa va escrito ahí mismo: se conserva
    (d / "SOUL.md").write_text(_soul_text(name, role))
    if model:
        _write_agent_model(name, model)
    try:
        prof = yaml.safe_load((d / "profile.yaml").read_text()) or {}
    except (OSError, yaml.YAMLError):
        prof = {}
    if ROLES[role]["description"]:
        prof["description"] = T(ROLES[role]["description"])[:200]
        (d / "profile.yaml").write_text(yaml.safe_dump(prof, allow_unicode=True))
    store_role(name, role)
    log.info("equipo: %s ahora es %s", name, role)
    waiting = sum(t in ("todo", "ready", "scheduled", "blocked") for t in states)
    return T("{0} cambió de rol: {1}.", name.capitalize(), T(ROLES[role]["label"])) + (
        " " + T("Tiene {0} tarea(s) pendientes de antes: fijate si van con el rol nuevo.", waiting) if waiting else "")


def _tasks_of(name: str) -> list[str]:
    from . import team
    return [t["status"] for t in team.tasks(None, 200) if t.get("assignee") == name]


def _prune_trash() -> list[dict]:
    idx = trash_dir() / "index.json"
    try:
        items = json.loads(idx.read_text())
    except (OSError, ValueError):
        items = []
    cutoff = time.time() - TRASH_DAYS * 86400
    keep = []
    for it in items:
        if it.get("ts", 0) >= cutoff:
            keep.append(it)
            continue
        for f in it.get("files", []):
            p = trash_dir() / f
            shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
    return keep


def _save_trash(items: list[dict]) -> None:
    trash_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
    (trash_dir() / "index.json").write_text(json.dumps(items, ensure_ascii=False, indent=1))


def trash_listing() -> list[dict]:
    return [{k: it.get(k) for k in ("id", "name", "ts", "workspace", "description")}
            for it in _prune_trash() if not it.get("restored")]


def _remove(p: Path) -> None:
    if p.is_dir() and not p.is_symlink():
        shutil.rmtree(p)
    else:
        p.unlink(missing_ok=True)


async def delete_agent(name: str, remove_workspace: bool, running: bool, permanent: bool = False) -> dict:
    """Da de baja a un subagente. Con `permanent` no guarda copia: borra el perfil (y su carpeta, si
    se pide) para siempre."""
    name = check_name(name)
    if name not in existing_profiles():
        raise TeamError(T("ese subagente ya no existe"))
    if running:
        raise TeamError(T("{0} está trabajando en una tarea: esperá a que termine o bloqueala antes", name))
    from .members import forget_agent
    forget_agent(name)                                # sale del equipo de cada proyecto
    from . import crew
    if permanent:
        crew.remove(name)
        work = team_root() / name
        if remove_workspace and work.is_dir() and work.resolve().parent == team_root().resolve():
            shutil.rmtree(work)
        log.info("equipo: %s eliminado definitivamente%s", name, " con su carpeta" if remove_workspace else "")
        return {"name": name, "trash": None, "workspace_moved": False}
    tid = time.strftime("%Y%m%d-%H%M%S")
    trash_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
    archive = trash_dir() / f"{name}-{tid}.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(crew.dir_of(name), arcname=name)
    if not archive.exists() or archive.stat().st_size == 0:
        raise TeamError(T("no pude guardar la copia del perfil: no se borró nada"))
    archive.chmod(0o600)
    description = ""
    try:
        import yaml
        description = str((yaml.safe_load((profile_dir(name) / "profile.yaml").read_text()) or {}).get("description") or "")
    except Exception:  # noqa: BLE001
        pass
    crew.remove(name)
    files = [archive.name]
    moved = None
    work = team_root() / name
    if remove_workspace and work.is_dir():
        moved = f"{name}-{tid}-equipo"
        shutil.move(str(work), str(trash_dir() / moved))
        files.append(moved)
    items = _prune_trash()
    items.insert(0, {"id": f"{name}-{tid}", "name": name, "ts": time.time(), "files": files,
                     "archive": archive.name, "workspace": moved, "description": description[:200], "engine": "opencode"})
    _save_trash(items)
    log.info("equipo: baja de %s (copia %s%s)", name, archive.name, ", carpeta a la papelera" if moved else "")
    return {"name": name, "trash": f"{name}-{tid}", "workspace_moved": bool(moved)}


async def restore_agent(trash_id: str) -> dict:
    items = _prune_trash()
    it = next((x for x in items if x.get("id") == trash_id and not x.get("restored")), None)
    if not it:
        raise TeamError(T("eso ya no está en la papelera"))
    if it["name"] in existing_profiles():
        raise TeamError(T("ya hay un subagente «{0}»: dalo de baja o renombralo antes", it['name']))
    from . import crew
    if it.get("engine") == "opencode":
        crew.root().mkdir(parents=True, exist_ok=True)
        with tarfile.open(trash_dir() / it["archive"]) as tar:
            tar.extractall(crew.root(), filter="data")
    else:                                             # dado de baja cuando era un perfil de Hermes
        await run_hermes("profile", "import", str(trash_dir() / it["archive"]), "--name", it["name"], timeout=300)
        await asyncio.to_thread(adopt_old_agents)
    if it.get("workspace") and (trash_dir() / it["workspace"]).exists() and not (team_root() / it["name"]).exists():
        team_root().mkdir(exist_ok=True)
        shutil.move(str(trash_dir() / it["workspace"]), str(team_root() / it["name"]))
    # Restaurado: la copia ya no hace falta.
    _remove(trash_dir() / it["archive"])
    _save_trash([x for x in items if x is not it])
    log.info("equipo: restaurado %s", it["name"])
    return {"name": it["name"]}


def purge_trash(trash_id: str) -> dict:
    """Borra para siempre un elemento de la papelera del equipo (copia del perfil y carpeta)."""
    items = _prune_trash()
    it = next((x for x in items if x.get("id") == trash_id), None)
    if not it:
        raise TeamError(T("eso ya no está en la papelera"))
    for f in it.get("files", []):
        if f and "/" not in f and f not in (".", ".."):
            _remove(trash_dir() / f)
    _save_trash([x for x in items if x is not it])
    log.info("equipo: %s eliminado de la papelera", it["name"])
    return {"name": it["name"]}


# ---------------------------------------------------------------- modelo de OpenCode de cada agente

_OC_BLOCK = re.compile(r"\n*<!-- hmi:opencode -->.*?<!-- /hmi:opencode -->\n*", re.S)


def agent_opencode(name: str) -> str:
    """El modelo de OpenCode elegido para ese agente ("" = el predeterminado). Vive en su SOUL.md."""
    try:
        soul = (profile_dir(name) / "SOUL.md").read_text()
    except OSError:
        return ""
    m = re.search(r"<!-- hmi:opencode -->.*?`-m ([^`\s]+)`", soul, re.S)
    return m[1] if m else ""


async def set_agent_opencode(name: str, model: str, who: str = "", how: str = "choice") -> dict:
    """Elige con qué modelo programa ese agente: queda escrito en su personalidad (cada tarea nueva la lee).
    who y how: quién lo cambió y por dónde, para el Seguimiento (model_log.py)."""
    name = check_name(name)
    if name not in existing_profiles():
        raise TeamError(T("ese subagente no existe"))
    if model:
        from .team import opencode_models
        if model not in await opencode_models():
            raise TeamError(T("ese modelo no está en la lista de OpenCode"))
    from . import model_log
    from .worker import model_for
    before = model_for(name)
    _write_agent_model(name, model)
    model_log.chose(name, before, model_for(name), how, who)
    log.info("equipo: %s programa con %s", name, model or "el modelo predeterminado de OpenCode")
    from . import model_down, pulse
    pulse.forget()                                      # que Estado lo muestre ya
    return {"name": name, "model": model, "why": model_down.problem(model_for(name))}      # why: por ahora no puede usarlo


def _write_agent_model(name: str, model: str) -> None:
    path = profile_dir(name) / "SOUL.md"
    soul = _OC_BLOCK.sub("\n", path.read_text()).rstrip() + "\n"
    if model:
        soul += ("\n<!-- hmi:opencode -->\n## Modelo para programar\n"
                 f"Cuando programes con OpenCode usá siempre `-m {model}` (lo eligió el usuario para vos), "
                 "salvo que la tarea pida otro modelo.\n<!-- /hmi:opencode -->\n")
    path.write_text(soul)


def migrate_crew_models() -> list[str]:
    """Una vez: los agentes de OpenCode que programaban con el modelo de su «Dónde piensa» (el servidor anotado de
    la época de Hermes) pasan a tenerlo como «Programa con». Desde ahí, ese campo viejo ya no decide nada."""
    from . import crew
    from .nodes import profile_node, norm_url, NodeError
    from .team import opencode_config
    flag = crew.root() / ".programa-con"
    if flag.exists() or not crew.root().is_dir():
        return []
    cfg = opencode_config()
    default = cfg.get("model") or ""
    moved = []
    for name in sorted(crew.names()):
        if agent_opencode(name):
            continue
        try:
            node = profile_node(name)
            url, model = norm_url(node["url"]), node["model"]
        except (NodeError, Exception):  # noqa: BLE001
            continue
        for p in cfg.get("providers") or []:
            try:
                same = norm_url(p.get("url") or "") == url
            except NodeError:
                same = False
            want = f"{p['id']}/{model}"
            if same and want in [m["id"] for m in p["models"]] and want != default:
                _write_agent_model(name, want)
                moved.append(name)
                break
    flag.write_text("1\n")
    if moved:
        log.info("equipo: «Programa con» tomado de su servidor anterior: %s", ", ".join(moved))
    return moved


# ---------------------------------------------------------------- tareas

TASK_MODEL = "Modelo de OpenCode elegido para esta tarea:"

def agent_role(agent: str, folder: Path | None = None) -> str:
    """El rol guardado al darlo de alta; para los agentes de antes, el que se deduce de su perfil."""
    r = stored_role(agent)
    if r or not agent:
        return r
    from .team import role_of
    import yaml
    folder = folder or profile_dir(agent)
    try:
        soul = (folder / "SOUL.md").read_text()[:3000]
    except OSError:
        soul = ""
    try:
        desc = str((yaml.safe_load((folder / "profile.yaml").read_text()) or {}).get("description") or "")
    except (OSError, yaml.YAMLError):
        desc = ""
    return role_of({"id": agent, "soul": soul, "description": desc})


def check_task(agent: str, title: str, body: str, project: str = "", created_by: str = "hmi") -> tuple[str, str, str]:
    """Si esa tarea se puede crear (el agente existe y está en el proyecto, y dice qué hacer). No crea nada."""
    team_names = sorted(existing_profiles())
    try:
        agent = check_name(agent)
    except TeamError:
        agent = ""
    if agent not in team_names:
        # al agente principal le pasó de poner el nombre de la tarea en lugar del agente: que el error lo diga
        raise TeamError(T("«{0}» no es un agente del equipo. A quién se la asignás va primero (`equipo tarea "
                          "AGENTE --titulo … --pedido …`); agentes: {1}", agent or '?', ', '.join(team_names) or T("ninguno todavía")))
    title = re.sub(r"\s+", " ", title or "").strip()[:140]
    body = (body or "").strip()[:6000]
    if len(title) < 3:
        raise TeamError(T("poné un título para la tarea"))
    if not body:
        raise TeamError(T("describí qué tiene que hacer"))
    if project:
        from . import members, projects
        if not projects.exists(project):
            raise TeamError(T("no existe el proyecto «{0}» (proyectos: ", project)
                            + (", ".join(p["slug"] for p in projects.listing()) or "ninguno") + ")")
        # las tareas de un proyecto son para su equipo (el flujo automático sigue lo que ya está en marcha)
        if created_by != "flujo" and not members.is_member(project, agent):
            team = members.of(project)
            raise TeamError(T("{0} no está en el equipo de «{1}» (", agent, project)
                            + (T("están: {0}", ', '.join(team)) if team else T("no tiene a nadie")) + T("). El usuario lo suma desde la ficha del proyecto, o pedile permiso y usá `equipo "
                                                                                                 "proyecto-equipo ") + project + " --sumar " + agent + "`")
    return agent, title, body


async def assign_chain(steps: list[dict], project: str = "", opencode_model: str = "", parent: str = "", progress=None) -> list[dict]:
    """Tareas en cadena (cada una espera a la anterior): se crean todas o ninguna. Se revisan antes de empezar y,
    si igual falla una, se borran las que ya se habían creado: volver a intentarlo no deja repetidas."""
    for x in steps:
        await asyncio.to_thread(check_task, x["agent"], x["title"], x["body"], project)
    made: list[dict] = []
    try:
        for n, x in enumerate(steps, 1):
            if progress:
                await progress(n)
            r = await assign_task(x["agent"], x["title"], x["body"], opencode_model if n == 1 else "", made[-1]["id"] if made else parent, project=project)
            made.append(r)
            if not r["id"] and n < len(steps):
                raise TeamError(T("Hermes no dijo qué tarea creó"))
    except Exception:
        left = [r for r in made if r["id"]]
        for r in reversed(left):
            try:
                await delete_tasks([r["id"]])
                left.remove(r)
            except Exception as e:  # noqa: BLE001 — ya arrancó, o Hermes no responde: se dice abajo
                log.warning("equipo: no pude deshacer la tarea %s: %s", r["id"], e)
        if left:
            raise TeamError(T("no se crearon todas. Quedó lo que sigue, miralo en Tareas antes de repetir: {0}", ", ".join(f"«{r['title']}»" for r in left))) from None
        raise
    return made


async def assign_task(agent: str, title: str, body: str, opencode_model: str = "", parent: "str | list[str]" = "",
                      created_by: str = "hmi", project: str = "") -> dict:
    """Crea la tarea en el kanban. Con proyecto, trabaja en la carpeta (git) del proyecto; sin proyecto,
    en una carpeta propia de la tarea (~/equipo/<agente>/<título>-<fecha>)."""
    agent, title, body = check_task(agent, title, body, project, created_by)
    if opencode_model:
        from .team import opencode_models
        if opencode_model not in await opencode_models():
            raise TeamError(T("ese modelo de OpenCode no está disponible"))
    parents = [p for p in ([parent] if isinstance(parent, str) else parent) if p]
    if any(not TASK_ID.match(p) for p in parents):
        raise TeamError(T("tarea de origen inválida"))
    if project:
        from . import projects
        if projects.finished(project):        # algo nuevo para hacer: deja de estar terminado
            projects.set_finished(project, None)
        work = projects.path_of(project)
        body = projects.task_preamble(project) + body
    else:
        work = team_root() / agent / f"{slug(title)}-{time.strftime('%m%d-%H%M')}"
        work.mkdir(parents=True, exist_ok=True)
    if opencode_model:
        body += f"\n\n{TASK_MODEL} {opencode_model}"
    args = ["kanban", "create", title, "--assignee", agent, "--workspace", f"dir:{work}", "--body", body,
            "--created-by", created_by, "--max-runtime", "1800", "--max-retries", "2", "--json"]
    for p in parents:
        args += ["--parent", p]
    out = await run_hermes(*args)
    try:
        task_id = json.loads(out[out.index("{"):]).get("id")
    except (ValueError, AttributeError):
        task_id = None
    log.info("equipo: tarea %s para %s: %s%s", task_id, agent, title, f" (proyecto {project})" if project else "")
    return {"id": task_id, "agent": agent, "title": title, "project": project or None}


def task_status(task_id: str) -> str | None:
    """Estado actual de la tarea, leído directo del tablero (rápido, sin la CLI)."""
    import sqlite3
    try:
        con = sqlite3.connect(f"file:{settings.hermes_home / 'kanban.db'}?mode=ro", uri=True, timeout=3)
        row = con.execute("SELECT status FROM tasks WHERE id = ?", (task_id,)).fetchone()
        con.close()
        return row[0] if row else None
    except sqlite3.Error:
        return None


# Hermes no tiene un comando para sacar una tarea de "sin clasificar" sin pasarla por un LLM que le reescribe
# título y cuerpo (`kanban specify`). Se usa la misma función que ese comando, sin cambiar nada: triage -> todo,
# y de ahí a la cola en cuanto lo que espera esté hecho.
_RELEASE = ("from hermes_cli import kanban_db as kb; from hermes_cli.kanban_db_connect import connect; "
            "c = connect(); print('ok' if kb.specify_triage_task(c, sys.argv[1], author='hmi') else 'no')")


async def release_triage(task_id: str, note: str = "") -> str:
    """Devuelve a la cola una tarea que Hermes pasó a "sin clasificar" (la bloquearon dos veces por lo mismo)."""
    if not TASK_ID.match(task_id or ""):
        raise TeamError(T("tarea inválida"))
    raw = await run_hermes("--print-runtime-command", timeout=30)
    try:
        cmd = json.loads(raw[raw.index("["):])
        code = cmd[-1]
        cut = code.index("runpy.run_module(")
    except (ValueError, IndexError, AttributeError):
        raise TeamError(T("no pude preparar a Hermes para devolverla a la cola")) from None
    if note:
        await run_hermes("kanban", "comment", "--author", "usuario", task_id, note)
    proc = await asyncio.create_subprocess_exec(
        *cmd[:-1], code[:cut] + _RELEASE, task_id, stdout=asyncio.subprocess.PIPE, env=hermes_env(),
        stderr=asyncio.subprocess.STDOUT, stdin=asyncio.subprocess.DEVNULL, cwd=str(Path.home()))
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), 60)
    except asyncio.TimeoutError:
        proc.kill()
        raise TeamError(T("Hermes no respondió a tiempo")) from None
    text = out.decode(errors="replace").strip()
    if proc.returncode != 0 or not text.endswith("ok"):
        if await asyncio.to_thread(task_status, task_id) in ("ready", "todo", "running", "claimed"):
            return T("Ya estaba en la cola.")
        log.warning("equipo: no pude sacar %s de sin clasificar: %s", task_id, text[-400:])
        raise TeamError(T("no pude devolverla a la cola") + (f": {text.splitlines()[-1][:200]}" if text else ""))
    log.info("equipo: tarea %s sacada de sin clasificar", task_id)
    return T("Vuelve a la cola: arranca en cuanto lo que espera esté hecho.")


async def stop_task(task_id: str, reason: str = "") -> str:
    """Frena a un agente: bloquea la tarea (no se vuelve a tomar sola; lo hecho queda) y corta su corrida."""
    if not TASK_ID.match(task_id or ""):
        raise TeamError(T("tarea inválida"))
    reason = (reason or "").strip()[:500] or T("Detenida por el usuario desde el HMI.")
    await run_hermes("kanban", "block", task_id, reason, "--kind", "needs_input")
    from . import worker
    running = await worker.stop(task_id)
    log.info("equipo: tarea %s detenida%s", task_id, "" if running else " (no estaba corriendo)")
    return T("Tarea detenida: quedó bloqueada con lo que llevaba hecho. Desbloqueala para que siga, o "
             "comentale qué cambiar.")


PAUSABLE = ("todo", "ready", "blocked")     # en cola (o bloqueada); la que trabaja se frena con "Detener"
PAUSE_NOTE = "Pausada desde la HMI: no se ejecuta hasta que la reanuden."


def _queue(home=None) -> list[dict]:
    from .team import tasks
    return tasks(home, limit=200)


async def pause_tasks(ids: list[str] | None = None) -> str:
    """Pausa tareas en cola (o todas las de la cola si no se dan ids): quedan estacionadas en "scheduled"
    sin fecha, así el despachador de Hermes no las toma. Las que ya trabajan no se tocan."""
    items = await asyncio.to_thread(_queue)
    by_id = {t["id"]: t for t in items}
    if ids:
        bad = [i for i in ids if not TASK_ID.match(i or "")]
        if bad:
            raise TeamError(T("tarea inválida: {0}", bad[0]))
        missing = [i for i in ids if i not in by_id]
        if missing:
            raise TeamError(T("no existe la tarea {0}", missing[0]))
        busy = [i for i in ids if by_id[i]["status"] in ("running", "claimed")]
        if busy and len(ids) == 1:
            raise TeamError(T("esa tarea ya está trabajando: para frenarla usá Detener"))
        pick = [i for i in ids if by_id[i]["status"] in PAUSABLE]
    else:
        pick = [t["id"] for t in items if t["status"] in ("todo", "ready")]
    if not pick:
        return T("No había tareas en cola para pausar.")
    await run_hermes("kanban", "schedule", pick[0], T(PAUSE_NOTE), *(["--ids", *pick[1:]] if len(pick) > 1 else []))
    log.info("equipo: pausadas %s", ", ".join(pick))
    return T("Tarea pausada: no se va a ejecutar hasta que la reanudes.") if len(pick) == 1 \
        else T("{0} tareas pausadas: no se van a ejecutar hasta que las reanudes.", len(pick))


async def resume_tasks(ids: list[str] | None = None) -> str:
    """Reanuda tareas pausadas (o todas las pausadas si no se dan ids). Vuelven a la cola: lista, o en
    espera si la tarea de la que dependen todavía no terminó."""
    items = await asyncio.to_thread(_queue)
    paused = {t["id"] for t in items if t.get("paused")}
    if ids:
        bad = [i for i in ids if not TASK_ID.match(i or "")]
        if bad:
            raise TeamError(T("tarea inválida: {0}", bad[0]))
        pick = [i for i in ids if i in paused]
        if not pick:
            return T("Esa tarea no estaba pausada.") if len(ids) == 1 else T("Ninguna de esas tareas estaba pausada.")
    else:
        pick = sorted(paused)
    if not pick:
        return T("No había tareas pausadas.")
    await run_hermes("kanban", "unblock", *pick, "--reason", T("Reanudada desde la HMI."))
    log.info("equipo: reanudadas %s", ", ".join(pick))
    return T("Tarea reanudada: vuelve a la cola.") if len(pick) == 1 else T("{0} tareas reanudadas: vuelven a la cola.", len(pick))


async def delete_tasks(ids: list[str] | None = None) -> str:
    """Elimina tareas para siempre (o todas las pausadas si no se dan ids): las archiva y las borra del
    tablero. Las que trabajan no se tocan. Si otra tarea esperaba a una de estas, Hermes quita la
    dependencia y esa tarea queda libre para arrancar: el mensaje lo cuenta."""
    from .team import dependents
    items = await asyncio.to_thread(_queue)
    by_id = {t["id"]: t for t in items}
    if ids:
        bad = [i for i in ids if not TASK_ID.match(i or "")]
        if bad:
            raise TeamError(T("tarea inválida: {0}", bad[0]))
        missing = [i for i in ids if i not in by_id]
        if missing:
            raise TeamError(T("no existe la tarea {0}", missing[0]))
        if any(by_id[i]["status"] in ("running", "claimed") for i in ids):
            raise TeamError(T("esa tarea está trabajando: primero detenela") if len(ids) == 1 else T("hay tareas trabajando: primero detenelas"))
        pick = list(dict.fromkeys(ids))
    else:
        pick = [t["id"] for t in items if t.get("paused")]
    if not pick:
        return T("No había tareas pausadas para eliminar.")
    freed = await asyncio.to_thread(dependents, pick)
    await run_hermes("kanban", "archive", *pick)
    await run_hermes("kanban", "archive", "--rm", *pick)
    log.info("equipo: eliminadas %s", ", ".join(pick))
    msg = T("Tarea eliminada.") if len(pick) == 1 else T("{0} tareas eliminadas.", len(pick))
    if freed:
        names = ", ".join(f"«{t['title'][:60]}»" for t in freed[:3]) + (T(" y {0} más", len(freed) - 3) if len(freed) > 3 else "")
        msg += T(" {0} ya no {1} {2}.", names, T("la") if len(pick) == 1 else T("las"), T("espera") if len(freed) == 1 else T("esperan"))
    return msg


REASSIGNABLE = ("todo", "ready", "scheduled", "blocked", "triage")


async def reassign_task(task_id: str, agent: str, note: str = "") -> str:
    """Le pasa una tarea a otro agente. Solo si no está trabajando (pausada, frenada, bloqueada o en cola):
    conserva la carpeta, lo hecho y los comentarios; el agente nuevo programa con SU modelo."""
    if not TASK_ID.match(task_id or ""):
        raise TeamError(T("tarea inválida"))
    from .team import task_detail
    t = await asyncio.to_thread(task_detail, task_id)
    if not t:
        raise TeamError(T("no encontré esa tarea"))
    try:
        agent = check_name(agent)
    except TeamError:
        agent = ""
    names = sorted(existing_profiles())
    if agent not in names:
        raise TeamError(T("«{0}» no es un agente del equipo (agentes: {1})", agent or '?', ', '.join(names) or T("ninguno")))
    old = t.get("assignee") or ""
    if agent == old:
        return T("Ya era de {0}.", agent)
    st = t.get("status")
    if st in ("running", "claimed"):
        raise TeamError(T("está trabajando: frenala o pausala primero y después reasignala"))
    if st not in REASSIGNABLE:
        raise TeamError(T("ya terminó: solo se reasignan tareas en cola, pausadas, frenadas o bloqueadas"))
    project = t.get("project")
    if project:
        from . import members
        if not members.is_member(project, agent):
            raise TeamError(T("{0} no está en el equipo de «{1}»: sumalo desde la ficha del proyecto primero", agent, project))
    await run_hermes("kanban", "assign", task_id, agent)
    note = (note or "").strip()[:1000]
    await run_hermes("kanban", "comment", "--author", "usuario", task_id,
                     T("Reasignada de {0} a {1}.", old or T("nadie"), agent) + (f" {note}" if note else ""))
    log.info("equipo: tarea %s reasignada de %s a %s", task_id, old, agent)
    return T("Ahora la tarea es de {0}.", agent)


async def task_action(task_id: str, action: str, text: str = "") -> str:
    """Acciones sobre una tarea del tablero. Devuelve un mensaje para mostrar."""
    if not TASK_ID.match(task_id or ""):
        raise TeamError(T("tarea inválida"))
    text = (text or "").strip()[:2000]
    if action == "comment":
        if not text:
            raise TeamError(T("escribí el comentario"))
        await run_hermes("kanban", "comment", "--author", "usuario", task_id, text)
        return T("Comentario agregado.")
    if action == "approve":
        await run_hermes("kanban", "complete", task_id, "--result", text or T("Aprobada desde la HMI."))
        return T("Tarea aprobada.")
    if action == "changes":
        if not text:
            raise TeamError(T("contá qué hay que cambiar"))
        await run_hermes("kanban", "request-changes", task_id, text)
        return T("Se la devolviste con los cambios pedidos.")
    if action == "stop":
        return await stop_task(task_id, text)
    if action == "pause":
        return await pause_tasks([task_id])
    if action == "resume":
        return await resume_tasks([task_id])
    if action == "unblock":
        st = await asyncio.to_thread(task_status, task_id)
        if st == "triage":
            return await release_triage(task_id, text)
        args = ["kanban", "unblock", task_id] + (["--reason", text] if text else [])
        try:
            await run_hermes(*args)
        except TeamError as e:
            # Doble toque o ya la desbloqueó otro: si ya está en la cola o trabajando, no es un error.
            from .team import task_detail
            st = ((await asyncio.to_thread(task_detail, task_id)) or {}).get("status")
            if st in ("ready", "todo", "running", "claimed"):
                return T("Ya estaba desbloqueada: está en la cola.")
            raise e
        return T("Tarea desbloqueada: vuelve a la cola.")
    if action == "reassign":                # text: "AGENTE" o "AGENTE: nota"
        agent, _, note = text.partition(":")
        return await reassign_task(task_id, agent.strip(), note)
    if action == "archive":
        await run_hermes("kanban", "archive", task_id)
        return T("Tarea archivada.")
    if action == "delete":
        return await delete_tasks([task_id])
    raise TeamError(T("acción desconocida"))
