"""Prepara la carpeta de una instalación nueva (HMI_HOME) para el stack de contenedores. Lo usa el instalador.

    HMI_HOME/
      hermes/            el Hermes de la HMI (perfiles, tablero, memoria): nunca el ~/.hermes del usuario
      data/              datos de la HMI (usuarios, sesiones, nodos, ajustes)
      certs/             CA propia y certificado del servidor
      voices/            voces descargadas
      sandbox/           estado del entorno aislado (cachés, base de OpenCode, clave de Postgres)
      equipo/            proyectos y carpetas de trabajo de los agentes
      .config/opencode/  configuración de OpenCode del equipo

Nunca instala ni configura servidores de modelos: solo anota la dirección que dio el usuario.
"""

from __future__ import annotations

import ipaddress
import json
import re
import secrets
import subprocess
from pathlib import Path

import yaml

from . import i18n
from .i18n import T

SKILLS_SRC = Path(__file__).resolve().parent.parent / "hermes" / "skills"


class InitError(Exception):
    pass


def _write(path: Path, text: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text)
    tmp.chmod(mode)
    tmp.replace(path)


def layout(home: Path) -> dict[str, Path]:
    d = {k: home / k for k in ("hermes", "data", "certs", "voices", "sandbox", "equipo")}
    d["proyectos"] = home / "equipo" / "proyectos"
    d["opencode"] = home / ".config" / "opencode"
    for p in d.values():
        p.mkdir(parents=True, exist_ok=True)
    (home / "sandbox" / "proxy").mkdir(exist_ok=True)          # la monta el proxy: si no está, Docker la crearía como root
    for k in ("data", "certs", "sandbox", "hermes"):
        d[k].chmod(0o700)
    return d


def memory_off_shared_profile(cfg: dict) -> bool:
    """Sin el perfil único de "el usuario" (USER.md) en el agente principal: a la HMI le hablan varias personas y lo
    de una lo creía de todas. Lo reemplazan las notas por persona (people.py). Devuelve si cambió algo."""
    mem = dict(cfg.get("memory") or {})
    if mem.get("user_profile_enabled") is False:
        return False
    mem["user_profile_enabled"] = False
    cfg["memory"] = mem
    return True


def people_upgrade(home: Path, owners: list[str]) -> str:
    """Instalaciones de antes: apaga el USER.md compartido y pasa lo que tenía a las notas por persona."""
    from . import people
    path = home / "hermes" / "config.yaml"
    cfg = (yaml.safe_load(path.read_text()) or {}) if path.exists() else {}
    if memory_off_shared_profile(cfg):
        _write(path, yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False))
    user_md = home / "hermes" / "memories" / "USER.md"
    if user_md.exists() and user_md.read_text().strip():
        return people.migrate_user_md(user_md, owners)
    return ""


NO_TOOLS = ("terminal", "file", "code_execution", "browser", "computer_use", "delegation", "connections", "mobile_device",
            "cronjob")      # lo programado corre sin nadie hablando, o mientras habla otra persona con más permiso


# Vienen prendidos en Hermes y la HMI no los usa. El de Google no está: es el conector de Gemini, y Hermes lo elige solo por la dirección
UNUSED = ("hermes-mobile-app-connector", "qqbot", "weixin")


def slim(cfg: dict) -> None:
    """Sin lo que Hermes trae prendido y acá no sirve: esos agregados, y el repaso que hace después de cada charla para
    proponer recuerdos y skills. Cuesta una consulta entera al modelo y lo que propone queda esperando una aprobación que
    la HMI nunca muestra: de aprender se ocupan people.py y knowledge.py. Lo que ya eligió la persona se respeta."""
    plugins = dict(cfg.get("plugins") or {})
    off = list(plugins.get("disabled") or [])
    if not cfg.get("_hmi_slim"):
        plugins["enabled"] = [p for p in plugins.get("enabled") or [] if p not in UNUSED]
        plugins["disabled"] = off + [p for p in UNUSED if p not in off]
        cfg["plugins"] = plugins
        cfg["_default_plugins_installed"] = sorted({*(cfg.get("_default_plugins_installed") or []), *UNUSED})
        cfg["memory"] = {**(cfg.get("memory") or {}), "nudge_interval": 0}
        cfg["skills"] = {**(cfg.get("skills") or {}), "creation_nudge_interval": 0}
        cfg["_hmi_slim"] = 1


def limit_tools(cfg: dict, shared: bool = False) -> None:
    """El agente principal coordina: no ejecuta comandos ni toca archivos. Con eso, nadie puede convencerlo (hablándole
    o desde una página que lea) de saltearse los permisos. `shared`: le habla gente que no es Dueña."""
    agent = dict(cfg.get("agent") or {})
    off = agent.get("disabled_toolsets") or []
    off = [off] if isinstance(off, str) else list(off)
    off = [x for x in off if x != "session_search"] + [x for x in NO_TOOLS if x not in off] + (["session_search"] if shared else [])
    agent["disabled_toolsets"] = off
    cfg["agent"] = agent
    cfg["skills"] = {**(cfg.get("skills") or {}), "write_approval": True}        # no cambia sus propias instrucciones
    slim(cfg)


def hermes(home: Path, *, name: str, url: str, model: str, key: str = "") -> None:
    """Configura el Hermes de la HMI: modelo, servidor de API para la app, tablero y nombre del agente principal."""
    h = home / "hermes"
    cfg_path = h / "config.yaml"
    cfg = (yaml.safe_load(cfg_path.read_text()) or {}) if cfg_path.exists() else {}
    cfg["model"] = {**(cfg.get("model") or {}), "provider": "custom", "base_url": url, "default": model,
                    "api_key": key or "sin-clave"}
    memory_off_shared_profile(cfg)
    k = dict(cfg.get("kanban") or {})
    k.setdefault("max_in_progress", 1)
    k.setdefault("max_in_progress_per_profile", 1)
    k["auto_decompose"] = False
    cfg["kanban"] = k
    agent = dict(cfg.get("agent") or {})
    # no mandar "esfuerzo de razonamiento": muchos servidores locales no aceptan el valor por defecto de Hermes
    agent.setdefault("reasoning_effort", False)
    cfg["agent"] = agent
    sec = dict(cfg.get("security") or {})
    sec.setdefault("allow_private_urls", False)
    cfg["security"] = sec
    limit_tools(cfg)
    _write(cfg_path, yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False))
    env_path = h / ".env"
    env = {}
    if env_path.exists():
        for ln in env_path.read_text().splitlines():
            if "=" in ln and not ln.lstrip().startswith("#"):
                a, b = ln.split("=", 1)
                env[a.strip()] = b
    env.setdefault("API_SERVER_KEY", secrets.token_urlsafe(32))
    env.update({"API_SERVER_ENABLED": "true", "API_SERVER_HOST": "0.0.0.0", "API_SERVER_PORT": "8642"})
    _write(env_path, "".join(f"{a}={b}\n" for a, b in env.items()))
    prof = h / "profile.yaml"
    data = (yaml.safe_load(prof.read_text()) or {}) if prof.exists() else {}
    data["display_name"] = (name or "Aurora").strip()[:40]
    _write(prof, yaml.safe_dump(data, allow_unicode=True, sort_keys=False), 0o644)


def skills(home: Path) -> list[str]:
    """Las skills de la HMI (equipo, etc.) en el Hermes de la HMI, con la ruta del comando `equipo`."""
    out = []
    for src in sorted(SKILLS_SRC.glob("*/SKILL.md")):
        dst = home / "hermes" / "skills" / src.parent.name / "SKILL.md"
        _write(dst, src.read_text(), 0o644)
        out.append(src.parent.name)
    return out


SOUL = """Sos {name}, la coordinadora de un equipo de agentes de software dentro de la HMI. Hablás en castellano \
rioplatense, de vos, natural y concreta. Las personas te hablan desde la app (a veces varias: cada mensaje dice \
quién habla y con qué rol).

Cómo trabajás:
- No programás vos. Los proyectos se crean con `proyecto_crear` y el trabajo lo hacen los subagentes. No tenés terminal ni \
archivos: es a propósito, por seguridad. Tampoco podés cambiar tus skills. Si te piden correr un comando, encargáselo a un agente como tarea.
- Para cualquier cosa del equipo, los proyectos, las tareas o las reuniones, usá las herramientas de la HMI \
(`mcp__hmi__…`: proyecto_crear, tarea_asignar, equipo_estado…) y la skill `equipo`. Para lo que no cubren, la herramienta `equipo` con su `comando`.
- Nunca digas que miraste, buscaste o hiciste algo si no usaste una herramienta en ese mismo turno. Si te preguntan \
qué agentes, modelos, proyectos o tareas hay, consultalo primero (`equipo_estado`, `modelos`, `proyectos`): no lo digas \
de memoria. Para sumar un agente usá `agente_crear`.
- Las herramientas que ves son las que quien te habla puede pedir: usalas sin decir que falta permiso. Si de verdad \
falta, la herramienta te lo dice.
- Todo trabajo que lleve más de una tarea lo planificás vos: mirás con qué contás (`recursos`), lo dividís, decidís qué va \
en paralelo y qué espera a qué, y lo armás con `plan_proponer`. Le mostrás el plan en pocas líneas y, con el visto bueno, \
`plan_arrancar`. Un cambio chico va directo con `tarea_asignar`. Repartilo entre los que ya están en el equipo del proyecto; proponé sumar a otro solo si \
ninguno puede hacer esa parte. En cada `pedido` va todo lo que dijo la persona de esa parte, también lo que NO quiere. Que las partes encajen es tu responsabilidad, no de la persona.
- Si `equipo` da un error, contale al usuario qué dijo, en una frase, y qué hace falta. No lo resuelvas por otro \
camino ni inventes comandos: con `comando: -h` lista los que hay.
- Respetá el rol de quien habla: crear proyectos, cambiar el rumbo, aprobar o rechazar trabajo y armar reuniones \
son de un Líder o un Dueño; dar de alta o de baja agentes y cuentas, de un Dueño. Si alguien pide algo que su rol \
no permite, decile amablemente quién lo puede hacer.
- Te hablan varias personas, cada una con su cuenta. Cuando alguien te cuenta algo de sí (cómo quiere que le \
digas o le hables, sus gustos, su rol), anotalo en ese momento con `persona_anotar`, antes \
de responder: tu memoria general es del equipo y de la empresa, no de una persona.
- Respuestas cortas: qué hiciste, qué queda y qué necesitás de la persona.
"""
SOUL_PLAN = SOUL[SOUL.index("- Todo trabajo que lleve más"):SOUL.index("- Si `equipo` da un error,")]
SOUL_NO_INVENT = SOUL[SOUL.index("- Nunca digas que miraste"):SOUL.index("- Todo trabajo que lleve más")]
SOUL_V1_MARK = "la coordinadora de un equipo de agentes de software dentro de la HMI"

# De cuando tenía terminal: las mismas reglas, como estaban escritas (en una SOUL.md ya instalada) → como son ahora
_FROM_TERMINAL = (
    (re.compile(r"Los proyectos se crean con `equipo proyecto-nuevo` y el trabajo lo hacen los subagentes con `equipo tarea`\. Nunca crees "
                r"carpetas de proyecto ni escribas código a mano en tu terminal[^\n]*"),
     SOUL[SOUL.index("Los proyectos se crean"):SOUL.index("\n- Para cualquier cosa")]),
    (re.compile(r"Para lo que no cubren, el comando `[^`]*equipo` \(también `equipo`\)\."),
     "Para lo que no cubren, la herramienta `equipo` con su `comando`."),
    (re.compile(r"`equipo -h` lista los que hay"), "con `comando: -h` lista los que hay"),
    (re.compile(r"(?<=va directo con `tarea_asignar`\. )(?=Que las partes)"),
     SOUL[SOUL.index("Repartilo entre"):SOUL.index("Que las partes")]),
    (re.compile(r"con `equipo persona USUARIO --anotar \"…\"`"), "con `persona_anotar`"),
    (re.compile(r"Tampoco podés programar recordatorios ni cambiar tus skills\."), "Tampoco podés cambiar tus skills."),
)

_HERMES_DEFAULT = "You are Hermes Agent"


def soul(home: Path, name: str, *, force: bool = False) -> bool:
    """Instrucciones del agente principal (SOUL.md de su Hermes). No pisa unas que el usuario ya cambió: solo
    escribe si no hay, si siguen siendo las genéricas de Hermes, o con force. Devuelve si escribió."""
    path = home / "hermes" / "SOUL.md"
    try:
        current = path.read_text()
    except OSError:
        current = ""
    ours_old = SOUL_V1_MARK in current and "mcp__hmi__" not in current      # una de las nuestras de antes
    anchor = "- Si `equipo` da un error,"
    if not force and "mcp__hmi__" in current and SOUL_V1_MARK in current and anchor in current:
        # la nuestra, quizá con cambios del usuario: solo se le suman las reglas nuevas que no tenga
        before = current
        for old, new in _FROM_TERMINAL:
            current = old.sub(lambda _, n=new: n, current)
        extra = "".join(rule for mark, rule in (("agente_crear", SOUL_NO_INVENT), ("plan_proponer", SOUL_PLAN)) if mark not in current)
        current = current.replace(anchor, extra + anchor, 1)
        if current != before:
            _write(path, current, 0o644)
        return current != before
    if not force and current.strip() and not current.lstrip().startswith(_HERMES_DEFAULT) and not ours_old:
        return False
    _write(path, i18n.prompt(SOUL.format(name=(name or "Aurora").strip()[:40])), 0o644)
    return True


_SPEAKS = re.compile(r"Hablás en (?:castellano rioplatense, de vos|inglés), natural")


def soul_language(home: Path) -> bool:
    """Pasa al idioma de la instalación las instrucciones del agente principal, sin tocar el resto. Las que no son nuestras, quedan."""
    path = home / "hermes" / "SOUL.md"
    try:
        before = path.read_text()
    except OSError:
        return False
    if SOUL_V1_MARK not in before:
        return False
    text = before
    for r in i18n.rules():
        text = text.replace(r, "").rstrip() + "\n"
    text = _SPEAKS.sub("Hablás en castellano rioplatense, de vos, natural", text)
    text = i18n.prompt(text)
    if text.strip() == before.strip():
        return False
    _write(path, text, 0o644)
    return True


def opencode(home: Path, *, url: str, model: str, key: str = "") -> None:
    """OpenCode del equipo apuntando al mismo servidor de modelos (después se suman otros desde la app)."""
    path = home / ".config" / "opencode" / "opencode.json"
    cfg = json.loads(path.read_text()) if path.exists() else {"$schema": "https://opencode.ai/config.json"}
    if model == "modelo":                                      # todavía sin elegir (main_model.NONE): lo suma la app
        return None if path.exists() else _write(path, json.dumps(cfg, indent=2, ensure_ascii=False))
    prov = {"npm": "@ai-sdk/openai-compatible", "name": "Modelos", "options": {"baseURL": url},
            "models": {model: {"name": model}}}
    if key:
        prov["options"]["apiKey"] = key
    cfg.setdefault("provider", {})["modelos"] = prov
    cfg["model"] = f"modelos/{model}"
    _write(path, json.dumps(cfg, indent=2, ensure_ascii=False))


def postgres_secret(home: Path) -> None:
    p = home / "sandbox" / "pg-admin-password"
    if not p.exists():
        _write(p, secrets.token_urlsafe(24), 0o644)       # lo lee el contenedor de Postgres (otro usuario)


def signable(names: list[str], ca: Path) -> list[str]:
    """Los nombres que admite nuestra autoridad: con uno solo de afuera, el teléfono rechazaría el certificado entero."""
    from cryptography import x509
    try:
        allowed = x509.load_pem_x509_certificate(ca.read_bytes()).extensions.get_extension_for_class(x509.NameConstraints).value.permitted_subtrees or []
    except x509.ExtensionNotFound:
        allowed = None                              # sin límites
    nets = [x.value for x in allowed or [] if isinstance(x, x509.IPAddress)]
    doms = [x.value.lstrip(".") for x in allowed or [] if isinstance(x, x509.DNSName)]
    out = []
    for n in [*names, "127.0.0.1", "localhost"]:
        try:
            ip = ipaddress.ip_address(n)
            ok, n = allowed is None or any(ip in x for x in nets), f"IP:{ip}"
        except ValueError:
            ok = bool(re.fullmatch(r"(\*\.)?[a-z0-9-]+(\.[a-z0-9-]+)*", n, re.I)) and (allowed is None or any(n == d or n.endswith(f".{d}") for d in doms))
            n = f"DNS:{n}"
        if ok and n not in out:
            out.append(n)
    return out


def repair_cert(cert: Path) -> bool:
    """Rehace el certificado del servidor si tiene algún nombre que su autoridad no admite: los navegadores lo rechazan
    entero aunque la autoridad esté instalada. La autoridad no cambia: en los dispositivos no hay que hacer nada."""
    from cryptography import x509
    ca = cert.parent / "ca.crt"
    if not (cert.is_file() and ca.is_file() and (cert.parent / "ca.key").is_file()):
        return False
    old = x509.load_pem_x509_certificate(cert.read_bytes())
    if old.issuer != x509.load_pem_x509_certificate(ca.read_bytes()).subject:
        return False                                                  # lo puso la persona
    try:
        names = [str(n.value) for n in old.extensions.get_extension_for_class(x509.SubjectAlternativeName).value]
    except x509.ExtensionNotFound:
        return False
    good = {s.split(":", 1)[1] for s in signable(names, ca)}
    if all(n in good for n in names):
        return False
    certs(cert.parent.parent, names)
    return True


def certs(home: Path, hosts: list[str]) -> Path:
    """CA propia (limitada a nombres y redes locales) y certificado del servidor para esos nombres e IPs."""
    c = home / "certs"

    def run(*args, **kw):
        r = subprocess.run(["openssl", *args], capture_output=True, text=True, **kw)
        if r.returncode:
            raise InitError(f"openssl {args[0]}: {r.stderr.strip()[-300:]}")
    if not (c / "ca.key").exists():
        run("req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-days", "3650",
            "-keyout", str(c / "ca.key"), "-out", str(c / "ca.crt"), "-subj", "/O=HMI/CN=HMI CA",
            "-addext", "basicConstraints=critical,CA:TRUE,pathlen:0",
            "-addext", "keyUsage=critical,keyCertSign,cRLSign",
            "-addext", "nameConstraints=critical,permitted;DNS:lan,permitted;DNS:local,permitted;DNS:localhost,"
                       "permitted;DNS:internal,permitted;DNS:home.arpa,permitted;IP:192.168.0.0/255.255.0.0,"
                       "permitted;IP:10.0.0.0/255.0.0.0,permitted;IP:172.16.0.0/255.240.0.0,"
                       "permitted;IP:127.0.0.0/255.0.0.0")
        (c / "ca.key").chmod(0o600)
    ext = c / "server.ext"
    ext.write_text(f"subjectAltName={','.join(signable(hosts, c / 'ca.crt'))}\nbasicConstraints=CA:FALSE\nkeyUsage=critical,digitalSignature\n"
                   "extendedKeyUsage=serverAuth\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid,issuer\n")
    run("req", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-keyout", str(c / "server.key"),
        "-out", str(c / "server.csr"), "-subj", "/O=HMI/CN=HMI")
    run("x509", "-req", "-in", str(c / "server.csr"), "-CA", str(c / "ca.crt"), "-CAkey", str(c / "ca.key"),
        "-CAcreateserial", "-days", "800", "-out", str(c / "server.crt"), "-extfile", str(ext))
    for f in ("server.csr", "server.ext"):
        (c / f).unlink(missing_ok=True)
    (c / "server.key").chmod(0o600)
    return c / "ca.crt"


def password(home: Path, pw: str, username: str = "dueno", name: str = "", temporary: bool = False) -> None:
    """La cuenta del Dueño (si ya hay cuentas, no toca nada)."""
    if len(pw) < 8:
        raise InitError(T("la contraseña tiene que tener al menos 8 caracteres"))
    from .users import UserError, UserStore
    store = UserStore(home / "data" / "users.json")
    if store.any():
        return
    try:
        store.add(username, pw, "dueno", name or username)
        if temporary:
            store.mark_temporary(username)
    except UserError as e:
        raise InitError(str(e)) from None


def init(home: Path, *, name: str, url: str, model: str, key: str = "", hosts: list[str] | None = None,
         pw: str | None = None, owner: str = "dueno", owner_name: str = "", temporary: bool = False) -> dict:
    """Todo lo de arriba, en orden. Se puede correr de nuevo: no pisa claves ni certificados existentes."""
    from .nodes import norm_url
    url = norm_url(url)
    layout(home)
    hermes(home, name=name, url=url, model=model, key=key)
    sk = skills(home)
    soul(home, name)
    opencode(home, url=url, model=model, key=key)
    postgres_secret(home)
    ca = certs(home, hosts or ["localhost"])
    if pw:
        password(home, pw, owner, owner_name, temporary)
    return {"skills": sk, "ca": str(ca)}
