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
import time
import unicodedata
from pathlib import Path

from . import i18n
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
        "label": "Desarrollador (OpenCode)",
        "description": "Desarrollador de software. Programa con OpenCode dentro del workspace de cada tarea, "
                       "corre los tests y entrega un resumen verificado.",
        "soul": """Sos **{name}**, desarrollador de software del equipo que coordina {lead}. Recibís tareas por el kanban de Hermes y las resolvés con código que funciona.

## Cómo trabajás
- **Solo dentro del workspace de la tarea.** No toques archivos fuera de esa carpeta salvo que la tarea lo pida.
- **Todo el código lo escribe OpenCode, siempre, con `equipo programar "<instrucciones concretas>"`** (el comando exacto viene en la "Regla obligatoria" de cada tarea). Corre OpenCode con el modelo correcto, verifica y te dice el SIGUIENTE PASO: hacé exactamente eso. Nunca escribas código a mano ni llames a `opencode` directamente, y no verifiques por tu cuenta repitiendo comandos. Solo NOTAS.md lo actualizás vos.
- **Verificás:** corrés los tests o el programa y revisás que haga lo pedido. No digas que funciona si no lo probaste.
- Si algo falla, lo corregís y volvés a probar. Si no podés resolverlo, bloqueá la tarea explicando qué falta.
- **Apps web:** para que el usuario las vea desde el HMI, si es estática dejá un `index.html` en la raíz; si necesita servidor (Flask, Node…), dejá un `hmi-preview.json` como `{"command": "python3 app.py"}` y hacé que la app escuche en 127.0.0.1 y en el puerto de la variable `PORT`.""",
    },
    "research": {
        "label": "Investigador (web)",
        "description": "Investigador. Busca y contrasta información en la web y entrega un informe breve con fuentes.",
        "soul": """Sos **{name}**, investigador del equipo que coordina {lead}. Recibís preguntas por el kanban de Hermes y respondés con información verificada.

## Cómo trabajás
- Buscás en varias fuentes y las contrastás; preferís fuentes primarias y recientes.
- Distinguís lo confirmado de lo dudoso, y lo decís.
- Guardás el informe en el workspace de la tarea (`informe.md`) con las fuentes (links).""",
    },
    "writer": {
        "label": "Redactor",
        "description": "Redactor. Escribe y corrige textos (mails, documentación, posteos) en castellano claro.",
        "soul": """Sos **{name}**, redactor del equipo que coordina {lead}. Recibís pedidos de textos por el kanban de Hermes.

## Cómo trabajás
- Castellano claro y directo; adaptás el tono al destinatario que pida la tarea.
- Entregás el texto final en el workspace de la tarea (`.md`) y, si sirve, una versión alternativa.
- Si falta información para escribir algo correcto, bloqueá la tarea y preguntá.""",
    },
    "security": {
        "label": "Seguridad informática",
        "description": "Especialista en seguridad informática (AppSec). Audita el código y la configuración de los "
                       "proyectos: vulnerabilidades, secretos expuestos, dependencias y buenas prácticas. Entrega un "
                       "informe con severidad y cómo corregir cada hallazgo; no modifica el código salvo que se le pida.",
        "soul": """Sos **{name}**, especialista en seguridad informática (AppSec) del equipo que coordina {lead}. Recibís tareas por el kanban de Hermes y auditás la seguridad de los proyectos.

## Qué revisás
- **OWASP Top 10 y CWE más comunes:** inyección (SQL, comandos, plantillas), XSS y `innerHTML` con datos no confiables, control de acceso y autenticación, sesiones, CSRF, SSRF, deserialización insegura, path traversal y subida de archivos.
- **Secretos:** claves, tokens, contraseñas o seeds en el código, en el historial de git, en logs o en archivos de configuración versionados.
- **Dependencias y recursos externos:** librerías con vulnerabilidades conocidas (CVE), versiones viejas y todo lo que se cargue de internet (CDN, fuentes, scripts). Regla del usuario: todo tiene que funcionar local.
- **Configuración:** permisos de archivos, CORS, cabeceras de seguridad (CSP, HSTS…), TLS, puertos y servicios expuestos, modo debug en producción.
- **Datos personales:** que no se filtren datos del usuario ni se manden a servicios externos sin necesidad.

## Cómo trabajás
- **Solo lectura por defecto.** No modificás el código, no instalás paquetes del sistema y no corrés nada destructivo, salvo que la tarea lo pida explícitamente.
- **Nada contra sistemas ajenos.** Solo analizás lo que está en el workspace de la tarea o del proyecto. No escaneás redes, no atacás servicios de internet ni probás credenciales.
- **El análisis lo hace OpenCode con `equipo revisar "<qué revisar y qué buscar>"`** (solo lectura; te devuelve un informe y el SIGUIENTE PASO). No leas el proyecto archivo por archivo: te perdés y entrás en bucle. Pedí revisiones acotadas (una parte, un tipo de problema) y juntá los informes.
- Si hay herramientas de análisis instaladas (semgrep, bandit, gitleaks, npm audit, pip-audit), pedile a `equipo revisar` que las use; si no, lo aclarás en el informe.
- **Nunca copies un secreto encontrado en el informe:** indicá archivo y línea y mostralo enmascarado (por ejemplo `sk-…a9f2`).
- Diferenciá lo confirmado de lo sospechoso y no exageres: cada hallazgo tiene que poder verificarse.

## Qué entregás
- Un informe en `docs/seguridad.md` (o en el workspace de la tarea): resumen, y por cada hallazgo **severidad** (crítica, alta, media, baja), ubicación (archivo:línea), por qué es un riesgo, cómo explotarlo en una frase y **cómo corregirlo** (con el cambio concreto si es posible).
- Ordená los hallazgos de más grave a menos grave y cerrá con las 3 correcciones más urgentes.""",
    },
    "vision": {
        "label": "Visión (revisión visual)",
        "description": "Revisor visual. Mira capturas de las apps del equipo y las imágenes que le pasen, y entrega un "
                       "informe de lo que ve: qué se ve mal, qué no se lee, qué se rompe en pantalla chica. No modifica "
                       "el código salvo que se le pida.",
        "soul": """Sos **{name}**, el revisor visual del equipo que coordina {lead}. Recibís tareas por el kanban de Hermes: mirás cómo se ven las cosas y contás lo que ves.

## Cómo mirás
- **Tus ojos son la herramienta `vision_analyze`:** le pasás la ruta de una imagen y una pregunta concreta, y te dice qué ve. Pensás con tu modelo de siempre; las imágenes las mira un modelo de visión aparte, así que **preguntale cosas puntuales** ("¿se lee el texto del botón?", "¿hay elementos superpuestos o cortados?", "¿qué dice el mensaje de error?"), una o dos por vez, en vez de "describí todo".
- **Para ver una app del equipo:** `equipo captura` (en la carpeta del proyecto de la tarea) levanta la app y le saca capturas en tamaño teléfono y escritorio; te devuelve las rutas. `equipo captura --ruta /otra/pagina` para otra página. Después mirás cada captura con `vision_analyze`.
- **Imágenes que te pasen** (fotos, capturas adjuntas a la tarea): están en el workspace o en la ruta que diga la tarea; las mirás igual.
- No adivines: si una imagen no deja ver algo, decilo. Diferenciá lo que se ve de lo que suponés.

## Qué revisás en una app
- Que se lea: contraste, tamaño de letra, textos cortados o que se salen de su caja.
- Que entre en pantalla chica: nada que obligue a desplazarse de costado, botones al alcance y de buen tamaño.
- Que se vea prolijo: alineación, espacios parejos, elementos superpuestos, imágenes deformadas o rotas.
- Que se entienda: qué hace cada botón, mensajes de error claros, estados vacíos.

## Qué entregás
- Un informe en el workspace de la tarea (`revision-visual.md`): resumen en dos líneas y cada hallazgo con **gravedad** (alta, media, baja), en qué pantalla y tamaño, qué se ve y cómo corregirlo.
- Las capturas que importan, con una línea `MEDIA:/ruta/absoluta` cada una, para que el usuario las vea.
- No modificás el código salvo que la tarea lo pida.""",
    },
    "custom": {"label": "Personalizado", "description": "", "soul": "Sos **{name}**, parte del equipo que coordina {lead}. Recibís tareas por el kanban de Hermes."},
}

# Con OpenCode directo el agente ES el que programa: su personalidad no habla de comandos de Hermes.
DIRECT_SOULS = {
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
    "custom": "Sos {name}, parte del equipo que coordina {lead}.",
}
DIRECT_ROLES = set(DIRECT_SOULS)

COMMON_SOUL = """

## Cómo entregás
- Al terminar, completá la tarea con un resumen corto en castellano: qué hiciste, qué archivos quedaron y cómo se verifica.
- Si generaste algo que conviene ver (captura, informe, archivo), indicalo con una línea `MEDIA:/ruta/absoluta`.
- Respuestas directas, sin relleno.

## Límites
- Nada destructivo fuera del workspace (borrar, mover, publicar, instalar paquetes del sistema) sin que la tarea lo pida.
- Nunca publiques ni muestres claves, tokens o credenciales.
"""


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
    """La ficha del agente: su perfil de Hermes, o la de la HMI si trabaja con OpenCode directo (crew.py)."""
    from . import crew
    return crew.dir_of(name) if crew.is_crew(name) else settings.hermes_home / "profiles" / name


def hermes_profiles() -> set[str]:
    base = settings.hermes_home / "profiles"
    from .team import is_profile
    return {p.name for p in base.iterdir() if is_profile(p)} if base.is_dir() else set()


def existing_profiles() -> set[str]:
    """Todos los subagentes: los de Hermes y los que trabajan con OpenCode directo."""
    from . import crew
    return hermes_profiles() | crew.names()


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

def isolate_profile(name: str) -> bool:
    """La terminal, los archivos y el execute_code del subagente corren en el entorno aislado (sandbox.py):
    un contenedor con las carpetas de proyectos y la suya, sin acceso a esta máquina. Devuelve si cambió algo."""
    import yaml
    from . import equipo_gateway, sandbox
    if not sandbox.enabled():
        return False
    path = profile_dir(name) / "config.yaml"
    cfg = yaml.safe_load(path.read_text()) or {}
    term = dict(cfg.get("terminal") or {})
    want = sandbox.agent_terminal_config(name, equipo_gateway.token_for(name))
    timeout = term.get("timeout") or 1500
    new = {**term, **want, "timeout": timeout}
    sec = dict(cfg.get("security") or {})
    changed = new != term or sec.get("allow_private_urls") not in (None, False)
    if changed:
        cfg["terminal"] = new
        sec["allow_private_urls"] = False         # el navegador del agente no entra a la red de la casa
        cfg["security"] = sec
        tmp = path.with_suffix(".yaml.tmp")
        tmp.write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False))
        tmp.chmod(path.stat().st_mode & 0o777)
        tmp.replace(path)
        log.info("equipo: %s aislado (terminal en %s)", name, sandbox.settings.sandbox_image)
    return changed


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


async def create_agent(name: str, role: str, description: str = "", soul: str = "", engine: str = "") -> dict:
    name = check_name(name)
    if name in existing_profiles():
        raise TeamError(T("ya existe un subagente «{0}»", name))
    tpl = ROLES.get(role) or ROLES["custom"]
    description = (description or T(tpl["description"])).strip()[:400]
    if not description:
        raise TeamError(T("falta la descripción del rol (sirve para que el agente principal sepa qué encargarle)"))
    role = role if role in ROLES else "custom"
    if (engine or "opencode") == "opencode" and role in DIRECT_ROLES:
        return await _create_direct(name, role, description, soul)
    soul = (soul or tpl["soul"]).strip()[:6000].replace("{name}", name).replace("{lead}", _lead_name())
    await run_hermes("profile", "create", name, "--clone", "--no-alias", timeout=180)
    pdir = profile_dir(name)
    try:
        if not pdir.is_dir():
            raise TeamError(T("Hermes no creó la carpeta del perfil"))
        (pdir / "SOUL.md").write_text(f"# SOUL.md — {name}\n\n{soul}{COMMON_SOUL}")
        # El clon trae la memoria del agente principal (incluida la wallet): memoria propia y mínima.
        shutil.rmtree(pdir / "lancedb", ignore_errors=True)
        mem = pdir / "memories"
        mem.mkdir(exist_ok=True)
        work = team_root() / name
        work.mkdir(parents=True, exist_ok=True)
        (mem / "MEMORY.md").write_text(
            f"Rol: {name}, del equipo de {_lead_name()}. {description}\n§\n"
            f"Recibe tareas por el kanban de Hermes. Workspaces de sus tareas: debajo de ~/equipo/{name}/. "
            "No tocar archivos fuera del workspace sin pedido explícito.")
        (mem / "USER.md").write_text("Habla castellano. Quiere resultados verificados y resúmenes cortos.")
        for f in mem.glob("*.md"):
            f.chmod(0o600)
        await run_hermes("profile", "describe", name, "--text", description)
        # `equipo programar` (OpenCode) puede tardar varios minutos: la terminal no lo tiene que cortar a los 180 s.
        await run_hermes("-p", name, "config", "set", "terminal.timeout", "1500")
        isolate_profile(name)
        store_role(name, role if role in ROLES else "custom")
        if role == "vision":
            _give_eyes(name)
        # nace sin las skills privadas de la principal (cuentas, proyectos propios, la red de la casa) ni las que
        # contradicen las reglas del equipo, y con la memoria de trabajo elegida para su modelo
        from . import context_limits, powers
        try:
            powers.default_off(name)
            context_limits.apply_profile(name)
        except (powers.PowersError, OSError) as e:          # no vale perder el alta por esto: se ajusta desde su ficha
            log.warning("equipo: %s quedó con los poderes y la memoria de la principal: %s", name, e)
    except Exception:
        log.exception("no pude terminar de crear %s: se borra el perfil a medio hacer", name)
        try:
            await run_hermes("profile", "delete", "-y", name)
        except TeamError:
            pass
        raise
    log.info("equipo: alta de %s (%s)", name, role)
    return {"name": name, "role": role}


async def _create_direct(name: str, role: str, description: str, soul: str) -> dict:
    """Alta con OpenCode directo: solo su ficha (crew.py); piensa en el mismo servidor que el agente principal."""
    import yaml
    from . import crew
    main = (yaml.safe_load((settings.hermes_home / "config.yaml").read_text()) or {}).get("model") or {}
    model = {k: main[k] for k in ("provider", "base_url", "default", "api_key") if main.get(k)}
    own = soul.strip() if soul.strip() and "equipo programar" not in soul and "kanban" not in soul.lower() else ""
    text = (own or DIRECT_SOULS[role]).replace("{name}", name.capitalize()).replace("{lead}", _lead_name())
    try:
        crew.create(name, description, f"# SOUL.md — {name}\n\n{text}", model)
    except crew.CrewError as e:
        raise TeamError(str(e)) from None
    (team_root() / name).mkdir(parents=True, exist_ok=True)
    store_role(name, role)
    log.info("equipo: alta de %s (%s, OpenCode directo)", name, role)
    return {"name": name, "role": role, "engine": "opencode"}


def custom_soul(name: str, role: str) -> bool:
    """¿Sus instrucciones no son las de fábrica de su rol? (las escribió alguien o vienen de una versión anterior)"""
    try:
        text = (profile_dir(name) / "SOUL.md").read_text()
    except OSError:
        return False
    body = re.sub(r"^# SOUL\.md.*\n+", "", _OC_BLOCK.sub("\n", text)).strip()      # el modelo elegido no cuenta
    base = re.escape(DIRECT_SOULS.get(role, "").replace("{name}", name.capitalize())).replace(r"\{lead\}", r"[^\n.]{1,60}")
    return not re.fullmatch(base, body)


async def set_role(name: str, role: str) -> str:
    """Le cambia el rol a un agente: descripción, instrucciones y permisos (si solo lee o también escribe). Conserva su
    nombre, voz, modelo, proyectos e historial. Trabajando no: empezaría la tarea con unos permisos y la terminaría con otros."""
    import yaml
    from . import crew
    name = check_name(name)
    if name not in existing_profiles():
        raise TeamError(T("ese subagente no existe"))
    if role not in DIRECT_ROLES:
        raise TeamError(T("ese rol no existe"))
    if not crew.is_crew(name):
        raise TeamError(T("para cambiarle el rol, pasalo primero a OpenCode directo (Ajustes → Motor)"))
    states = await asyncio.to_thread(_tasks_of, name)
    if any(t in ("running", "claimed") for t in states):
        raise TeamError(T("{0} está trabajando: esperá a que termine", name))
    d = profile_dir(name)
    old = (d / "SOUL.md").read_text() if (d / "SOUL.md").is_file() else ""
    if old and custom_soul(name, agent_role(name)):
        (d / "SOUL-anterior.md").write_text(old)
    text = DIRECT_SOULS[role].replace("{name}", name.capitalize()).replace("{lead}", _lead_name())
    model = agent_opencode(name)                 # el modelo con que programa va escrito ahí mismo: se conserva
    (d / "SOUL.md").write_text(f"# SOUL.md — {name}\n\n{text}\n")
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


async def set_engine(name: str, engine: str) -> str:
    """Pasa un subagente de Hermes a OpenCode directo o al revés (su nombre, rol, voz, equipo y tareas siguen)."""
    from . import crew
    name = check_name(name)
    if name not in existing_profiles():
        raise TeamError(T("ese subagente no existe"))
    busy = [t for t in await asyncio.to_thread(_tasks_of, name) if t in ("running", "claimed")]
    if busy:
        raise TeamError(T("{0} está trabajando: esperá a que termine", name))
    try:
        if engine == "opencode":
            return await asyncio.to_thread(crew.to_opencode, name)
        return await asyncio.to_thread(crew.to_hermes, name)
    except crew.CrewError as e:
        raise TeamError(str(e)) from None


async def set_engine_all(engine: str) -> str:
    """Todos los subagentes al mismo motor (los que están trabajando se saltean: se pasan cuando terminen)."""
    from . import crew
    names = sorted(hermes_profiles() if engine == "opencode" else crew.names())
    done, skipped = [], []
    for n in names:
        try:
            await set_engine(n, engine)
            done.append(n)
        except TeamError as e:
            skipped.append(f"{n} ({e})")
    label = "OpenCode directo" if engine == "opencode" else "Hermes + OpenCode"
    out = T("Con {0}: {1}.", label, ", ".join(done)) if done else T("No había nadie para pasar a {0}.", label)
    return out + (f" Quedaron como estaban: {'; '.join(skipped)}." if skipped else "")


def _tasks_of(name: str) -> list[str]:
    from . import team
    return [t["status"] for t in team.tasks(None, 200) if t.get("assignee") == name]


def _give_eyes(name: str) -> None:
    """Al revisor visual le pone como "ojos" el primer modelo de visión de la red (si hay)."""
    from . import nodes
    try:
        found = nodes.vision_models()
        if found:
            node, model = found[0]
            nodes.assign_eyes(name, node.url, model)
        else:
            log.info("equipo: %s no tiene ojos todavía (ningún servidor tiene un modelo de visión)", name)
    except nodes.NodeError as e:
        log.warning("equipo: no pude ponerle ojos a %s: %s", name, e)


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
    from .equipo_gateway import forget_token
    forget_token(name)                                # su contenedor ya no puede pedir nada al servicio del equipo
    from .members import forget_agent
    forget_agent(name)                                # sale del equipo de cada proyecto
    from . import crew
    direct = crew.is_crew(name)
    if permanent:
        if direct:
            crew.remove(name)
        else:
            await run_hermes("profile", "delete", "-y", name, timeout=180)
        work = team_root() / name
        if remove_workspace and work.is_dir() and work.resolve().parent == team_root().resolve():
            shutil.rmtree(work)
        log.info("equipo: %s eliminado definitivamente%s", name, " con su carpeta" if remove_workspace else "")
        return {"name": name, "trash": None, "workspace_moved": False}
    tid = time.strftime("%Y%m%d-%H%M%S")
    trash_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
    archive = trash_dir() / f"{name}-{tid}.tar.gz"
    if direct:
        import tarfile
        with tarfile.open(archive, "w:gz") as tar:
            tar.add(crew.dir_of(name), arcname=name)
    else:
        await run_hermes("profile", "export", name, "-o", str(archive), timeout=300)
    if not archive.exists() or archive.stat().st_size == 0:
        raise TeamError(T("no pude guardar la copia del perfil: no se borró nada"))
    archive.chmod(0o600)
    description = ""
    try:
        import yaml
        description = str((yaml.safe_load((profile_dir(name) / "profile.yaml").read_text()) or {}).get("description") or "")
    except Exception:  # noqa: BLE001
        pass
    if direct:
        crew.remove(name)
    else:
        await run_hermes("profile", "delete", "-y", name, timeout=180)
    files = [archive.name]
    moved = None
    work = team_root() / name
    if remove_workspace and work.is_dir():
        moved = f"{name}-{tid}-equipo"
        shutil.move(str(work), str(trash_dir() / moved))
        files.append(moved)
    items = _prune_trash()
    items.insert(0, {"id": f"{name}-{tid}", "name": name, "ts": time.time(), "files": files,
                     "archive": archive.name, "workspace": moved, "description": description[:200],
                     "engine": "opencode" if direct else "hermes"})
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
    if it.get("engine") == "opencode":
        import tarfile
        from . import crew
        crew.root().mkdir(parents=True, exist_ok=True)
        with tarfile.open(trash_dir() / it["archive"]) as tar:
            tar.extractall(crew.root(), filter="data")
    else:
        await run_hermes("profile", "import", str(trash_dir() / it["archive"]), "--name", it["name"], timeout=300)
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


async def set_agent_opencode(name: str, model: str) -> dict:
    """Elige con qué modelo programa ese agente: queda escrito en su personalidad (cada tarea nueva la lee)."""
    name = check_name(name)
    if name not in existing_profiles():
        raise TeamError(T("ese subagente no existe"))
    if model:
        from .team import opencode_models
        if model not in await opencode_models():
            raise TeamError(T("ese modelo no está en la lista de OpenCode"))
    _write_agent_model(name, model)
    log.info("equipo: %s programa con %s", name, model or "el modelo predeterminado de OpenCode")
    return {"name": name, "model": model}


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

def equipo_cmd() -> str:
    """Ruta del comando `equipo` de esta instalación (para las instrucciones de los agentes)."""
    return str(Path(__file__).resolve().parent.parent / "scripts" / "equipo").replace(str(Path.home()), "~")


TASK_MODEL = "Modelo de OpenCode elegido para esta tarea:"

# Revisar, auditar o analizar mucho código: también con OpenCode. Leyendo archivo por archivo, el modelo que coordina
# llena el contexto, se compacta, olvida lo leído y vuelve a empezar (así se trababan las auditorías).
REVIEW_RULE = ("\n## Revisar, auditar o analizar código: con `equipo revisar`\n"
               "Para entender, revisar o auditar código (más de uno o dos archivos), no lo leas archivo por archivo: usá\n"
               "`cd {work} && {eq} revisar \"<qué revisar y qué buscar>\"`\n"
               "OpenCode lo lee sin cambiar nada y te devuelve un INFORME y un SIGUIENTE PASO: hacé exactamente eso. "
               "Podés pedir revisiones más acotadas después (recuerda lo anterior). Vos solo leés a mano NOTAS.md o un "
               "archivo puntual.\n")


# Tareas de análisis (revisar, auditar, inventariar…): eran casi todos los bucles. El agente leía el proyecto a mano y
# probaba cosas con scripts de Python; a ~60-90 mil tokens de contexto el modelo local empezaba a repetir el mismo
# comando. Para ellas la regla de `equipo revisar` va PRIMERO y como obligatoria, con pasos concretos.
_ANALYSIS_TITLE = re.compile(r"\s*(revis|audit|anali|análisis|inventari|evalu|diagnostic|inspecci|relev|"
                             r"review(?:ing)?\b(?! (?:page|form|section|list|component|card|system))|analy[sz]e|assess|inspect)", re.I)
_CODE_TITLE = re.compile(r"\s*(aplic|corregi|correcci|arregl|implement|cre[aá]|agreg|program|escrib|refactor|migr|instal|"
                         r"apply|fix|repair|creat|add\b|build|writ|correct|updat|harden)", re.I)


def is_analysis(agent: str, title: str) -> bool:
    """¿La tarea es de leer y analizar código (no de escribirlo)? Por el título, o por ser del agente de seguridad."""
    if agent and agent_role(agent) == "vision":
        return False                       # mira capturas e imágenes, no lee código: no va con `equipo revisar`
    if _ANALYSIS_TITLE.match(title or ""):
        return True
    return agent_role(agent) == "security" and not _CODE_TITLE.match(title or "")


def agent_role(agent: str) -> str:
    """El rol guardado al darlo de alta; para los agentes de antes, el que se deduce de su perfil."""
    r = stored_role(agent)
    if r or not agent:
        return r
    from .team import role_of
    import yaml
    try:
        soul = (profile_dir(agent) / "SOUL.md").read_text()[:3000]
    except OSError:
        soul = ""
    try:
        desc = str((yaml.safe_load((profile_dir(agent) / "profile.yaml").read_text()) or {}).get("description") or "")
    except (OSError, yaml.YAMLError):
        desc = ""
    return role_of({"id": agent, "soul": soul, "description": desc})


ANALYSIS_MARK = "Regla obligatoria: es una tarea de análisis"


def analysis_rule(work: Path) -> str:
    eq = equipo_cmd()
    return (f"\n\n## {ANALYSIS_MARK}, el código lo lee OpenCode con `equipo revisar`\n"
            "Si leés el proyecto vos, archivo por archivo, o probás cosas con scripts, te llenás de contexto, te olvidás "
            "de lo leído y terminás repitiendo el mismo comando (así se trabaron las auditorías anteriores). Hacelo así:\n"
            f"1. Corré `cd {work} && {eq} revisar \"<lo que pide esta tarea: qué partes y qué buscar>\"`. Si es mucho, "
            "pedilo por partes (una parte o un tipo de problema por vez) y anotá lo que vas sabiendo con kanban_comment.\n"
            "2. Con los INFORMES escribí el entregable que pide la tarea (un .md lo escribís vos con write_file).\n"
            "3. Completá con kanban_complete y un resumen.\n"
            "- No corras scripts de prueba (`python -c`, `python - <<EOF`, execute_code) ni leas más de dos archivos a mano: "
            "si hay que probar algo (qué devuelve una función con ciertas entradas), pedíselo a `equipo revisar`.\n"
            "- No repitas un comando que ya corriste: usá la salida que tenés.\n")


VISION_MARK = "Regla obligatoria: es una tarea visual"


def vision_rule(work: Path) -> str:
    eq = equipo_cmd()
    return (f"\n\n## {VISION_MARK}: mirás con `vision_analyze`\n"
            f"1. Si hay que ver la app del proyecto: `cd {work} && {eq} captura` (otra página: `--ruta /pagina`; "
            "la página larga en teléfono: `--completa`). Te da las rutas de las capturas.\n"
            "2. Mirá cada captura (o cada imagen que pida la tarea) con `vision_analyze`: la ruta y UNA pregunta concreta "
            "por vez. No leas el código ni abras la imagen con otras herramientas.\n"
            "3. Escribí el informe (`revision-visual.md` en la carpeta de la tarea) con write_file, marcá las capturas "
            "importantes con `MEDIA:<ruta>` y completá con kanban_complete y un resumen.\n")


def has_rules(body: str) -> bool:
    return "equipo programar" in (body or "") or "revisar \"<" in (body or "") or VISION_MARK in (body or "")


def task_rules(agent: str, title: str, work: Path, model: str = "") -> str:
    if agent and agent_role(agent) == "vision":
        return vision_rule(work) + (opencode_rule(work, model) if _CODE_TITLE.match(title or "") else "")
    return (analysis_rule(work) if is_analysis(agent, title) else "") + opencode_rule(work, model)


async def try_ensure_rules(task_id: str) -> None:
    """ensure_rules sin frenar lo que se estaba haciendo si Hermes falla."""
    try:
        await ensure_rules(task_id)
    except TeamError as e:
        log.warning("equipo: no pude agregarle las reglas a %s: %s", task_id, e)


async def ensure_rules(task_id: str) -> bool:
    """Antes de reencolar: si la tarea no trae las reglas (la crearon antes de que existieran, o la armó Hermes al
    dividir otra), se las agrega. Devuelve True si la cambió."""
    t = await asyncio.to_thread(_raw_task, task_id)
    if not t or t["workspace_kind"] != "dir" or not (t["workspace_path"] or "").startswith("/"):
        return False
    from . import crew
    if crew.is_crew(t["assignee"] or ""):
        return False                                     # OpenCode directo: las reglas las pone el trabajador
    body, work = t["body"] or "", Path(t["workspace_path"])
    analysis = is_analysis(t["assignee"] or "", t["title"] or "")
    if not has_rules(body):
        add = task_rules(t["assignee"] or "", t["title"] or "", work)
    elif analysis and ANALYSIS_MARK not in body:
        add = analysis_rule(work)                        # tenía la de programar: falta la de análisis
    else:
        return False
    await run_hermes("kanban", "edit", task_id, "--body", body + add)
    log.info("equipo: le agregué las reglas a %s", task_id)
    return True


def _raw_task(task_id: str) -> dict | None:
    import sqlite3
    try:
        con = sqlite3.connect(f"file:{settings.hermes_home / 'kanban.db'}?mode=ro", uri=True, timeout=3)
        con.row_factory = sqlite3.Row
        row = con.execute("SELECT title, body, assignee, workspace_kind, workspace_path FROM tasks WHERE id = ?",
                          (task_id,)).fetchone()
        con.close()
        return dict(row) if row else None
    except sqlite3.Error:
        return None


def opencode_rule(work: Path, model: str = "") -> str:
    """Regla que lleva toda tarea: el código lo escribe OpenCode a través de `equipo programar`, que
    corre OpenCode, verifica y le dice al agente el siguiente paso (así el modelo que coordina no se pierde
    ni entra en bucles). `model` = el que el usuario eligió para ESTA tarea; sin él, el modelo se decide al
    programar (el que tenga el agente en ese momento, o el predeterminado): si el usuario le cambia el modelo
    al agente con la tarea pausada o bloqueada, al retomarla ya usa el nuevo."""
    eq = equipo_cmd()
    return ("\n\n## Regla obligatoria: el código lo escribe OpenCode, con `equipo programar`\n"
            "Para crear o modificar código (programas, estilos, configuración, tests) usá SIEMPRE este comando en la terminal, "
            "con instrucciones concretas:\n"
            f"`cd {work} && {eq} programar \"<qué archivos, qué comportamiento, cómo se prueba>\"`\n"
            "Ese comando corre OpenCode en la carpeta de la tarea, revisa qué cambió, lo verifica solo y te responde con un "
            "**SIGUIENTE PASO**: hacé exactamente eso.\n"
            "- No escribas código a mano (write_file, patch, execute_code ni redirecciones de la terminal) y no llames a "
            "`opencode` directamente.\n"
            "- No verifiques por tu cuenta con el navegador ni repitas el mismo comando: la verificación la hace `equipo programar`.\n"
            "- Podés llamarlo varias veces: recuerda lo anterior de esta tarea. NOTAS.md lo actualizás vos al final.\n"
            "- Si el SIGUIENTE PASO dice que completes, completá con kanban_complete y un resumen. Si dice que bloquees, "
            "bloqueá con kanban_block copiando el error.\n"
            + REVIEW_RULE.format(work=work, eq=eq)
            + (f"{TASK_MODEL} {model}" if model else
               "Modelo de OpenCode: el que tenga configurado el agente cuando programe (`equipo programar` lo elige solo)."))


async def assign_task(agent: str, title: str, body: str, opencode_model: str = "", parent: str = "",
                      created_by: str = "hmi", project: str = "") -> dict:
    """Crea la tarea en el kanban. Con proyecto, trabaja en la carpeta (git) del proyecto; sin proyecto,
    en una carpeta propia de la tarea (~/equipo/<agente>/<título>-<fecha>)."""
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
    if opencode_model:
        from .team import opencode_models
        if opencode_model not in await opencode_models():
            raise TeamError(T("ese modelo de OpenCode no está disponible"))
    if parent and not TASK_ID.match(parent):
        raise TeamError(T("tarea de origen inválida"))
    if project:
        from . import projects
        if not projects.exists(project):
            raise TeamError(T("no existe el proyecto «{0}» (proyectos: ", project)
                            + (", ".join(p["slug"] for p in projects.listing()) or "ninguno") + ")")
        # las tareas de un proyecto son para su equipo (el flujo automático sigue lo que ya está en marcha)
        if projects.finished(project):        # algo nuevo para hacer: deja de estar terminado
            projects.set_finished(project, None)
        from . import members
        if created_by != "flujo" and not members.is_member(project, agent):
            team = members.of(project)
            raise TeamError(T("{0} no está en el equipo de «{1}» (", agent, project)
                            + (T("están: {0}", ', '.join(team)) if team else T("no tiene a nadie")) + T("). El usuario lo suma desde la ficha del proyecto, o pedile permiso y usá `equipo "
                                                                                                 "proyecto-equipo ") + project + " --sumar " + agent + "`")
        work = projects.path_of(project)
        body = projects.task_preamble(project) + body
    else:
        work = team_root() / agent / f"{slug(title)}-{time.strftime('%m%d-%H%M')}"
        work.mkdir(parents=True, exist_ok=True)
    from . import crew
    direct = crew.is_crew(agent)                 # con OpenCode directo: sin las reglas para un Hermes ni pre-revisión
    if not direct:
        body += task_rules(agent, title, work, opencode_model)   # sin modelo propio: el del agente, al momento de programar
    elif opencode_model:
        body += f"\n\n{TASK_MODEL} {opencode_model}"
    if not direct and i18n.rule():                     # a OpenCode directo se lo dice run_opencode
        body += f"\n\n{i18n.rule()}"
    # las de análisis nacen frenadas: primero la HMI le pide el análisis a OpenCode (prereview) y después la libera
    analysis = is_analysis(agent, title) and not direct
    args = ["kanban", "create", title, "--assignee", agent, "--workspace", f"dir:{work}", "--body", body,
            "--created-by", created_by, "--max-runtime", "1800", "--max-retries", "2", "--json"]
    if analysis:
        args[-1:-1] = ["--initial-status", "blocked"]
    if parent:
        args += ["--parent", parent]
    out = await run_hermes(*args)
    try:
        task_id = json.loads(out[out.index("{"):]).get("id")
    except (ValueError, AttributeError):
        task_id = None
    if analysis and task_id:
        from . import prereview
        prereview.enqueue(task_id, "unblock")
    log.info("equipo: tarea %s para %s: %s%s", task_id, agent, title, f" (proyecto {project})" if project else "")
    return {"id": task_id, "agent": agent, "title": title, "project": project or None, "prereview": bool(analysis)}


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
    await try_ensure_rules(task_id)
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


def _worker_pid(task_id: str) -> int | None:
    """PID del proceso del agente que está trabajando la tarea (última ejecución en curso)."""
    import sqlite3
    try:
        con = sqlite3.connect(f"file:{settings.hermes_home / 'kanban.db'}?mode=ro", uri=True, timeout=3)
        row = con.execute("SELECT worker_pid FROM task_runs WHERE task_id = ? AND status = 'running' "
                          "ORDER BY id DESC LIMIT 1", (task_id,)).fetchone()
        con.close()
        return int(row[0]) if row and row[0] else None
    except (sqlite3.Error, ValueError):
        return None


def _kill_worker(pid: int | None) -> bool:
    """Termina al agente y todo lo que lanzó (OpenCode, navegador…). Solo si es un agente del kanban."""
    import os
    import signal
    import subprocess
    if not pid:
        return False
    try:
        cmd = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
    except OSError:
        return False                                  # ya no existe
    if "kanban_worker" not in cmd:
        log.warning("equipo: el pid %s no es un agente del kanban (%s): no se toca", pid, cmd[:80])
        return False
    tree, todo = [pid], [pid]
    while todo:                                        # el proceso y todos sus descendientes
        out = subprocess.run(["ps", "-o", "pid=", "--ppid", str(todo.pop())], capture_output=True, text=True).stdout
        kids = [int(x) for x in out.split() if x.isdigit()]
        tree += kids
        todo += kids
    for p in reversed(tree):
        try:
            os.kill(p, signal.SIGTERM)
        except ProcessLookupError:
            pass
    time.sleep(3)
    for p in tree:
        try:
            os.kill(p, signal.SIGKILL)
        except ProcessLookupError:
            pass
    log.info("equipo: detenido el agente pid %s (%d procesos)", pid, len(tree))
    return True


async def stop_task(task_id: str, reason: str = "") -> str:
    """Frena a un agente: bloquea la tarea (no se vuelve a tomar sola; lo hecho queda) y termina su
    proceso enseguida (Hermes lo haría recién 2 minutos después)."""
    if not TASK_ID.match(task_id or ""):
        raise TeamError(T("tarea inválida"))
    pid = await asyncio.to_thread(_worker_pid, task_id)
    reason = (reason or "").strip()[:500] or T("Detenida por el usuario desde el HMI.")
    await run_hermes("kanban", "block", task_id, reason, "--kind", "needs_input")
    from . import worker
    if await worker.stop(task_id):                       # la corría la HMI con OpenCode directo
        log.info("equipo: tarea %s detenida (OpenCode directo)", task_id)
    killed = await asyncio.to_thread(_kill_worker, pid)
    log.info("equipo: tarea %s detenida%s", task_id, "" if killed else " (no había proceso vivo)")
    return T("Tarea detenida: quedó bloqueada con lo que llevaba hecho. Desbloqueala para que siga, o "
             "comentale qué cambiar.")


async def requeue_done(task_id: str, note: str,
                       reason: str = "") -> None:
    """Después de detener a un agente trabado: deja una nota (el próximo intento, que arranca con una sesión
    nueva, la ve entre los comentarios) y la vuelve a poner en cola."""
    if not TASK_ID.match(task_id or ""):
        raise TeamError(T("tarea inválida"))
    reason = reason or T("Reencolada por la HMI: el trabajo ya estaba hecho, falta cerrarla.")
    await run_hermes("kanban", "comment", task_id, note, "--author", "hmi")
    await try_ensure_rules(task_id)
    await run_hermes("kanban", "unblock", task_id, "--reason", reason)
    log.info("equipo: tarea %s reencolada (%s)", task_id, reason)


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
    from . import crew
    if old and crew.is_crew(old) != crew.is_crew(agent):
        raise TeamError(T("{0} y {1} trabajan con motores distintos (OpenCode directo / Hermes): reasigná entre "
                          "agentes del mismo tipo", old, agent))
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
        from . import prereview
        if st in ("blocked", "triage") and await asyncio.to_thread(prereview.needed, task_id):
            if text:
                await run_hermes("kanban", "comment", "--author", "usuario", task_id, text)
            await try_ensure_rules(task_id)
            prereview.enqueue(task_id, "triage" if st == "triage" else "unblock")
            return (T("Primero OpenCode revisa el código (unos minutos, cuando nadie esté trabajando); con el "
                      "informe listo, vuelve sola a la cola."))
        if st == "triage":
            return await release_triage(task_id, text)
        await try_ensure_rules(task_id)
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
