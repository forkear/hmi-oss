"""Asistente de instalación (la parte con menús). Lo arranca ./instalar adentro del contenedor de la HMI, ya con
Docker listo en la máquina: así se ve y anda igual en Linux y en Mac.

Pregunta el nombre del agente principal, la dirección del servidor de modelos (no instala ninguno: eso es del
usuario), cómo se va a entrar (nombres e IPs para el certificado) y la contraseña. Después prepara HMI_HOME con
stack_init y deja el resto (arrancar el stack, doctor) a ./instalar.

Variables que pasa ./instalar: HMI_HOME, HMI_HOST_IPS (las IPs de la máquina), HMI_HOSTNAME.
"""

from __future__ import annotations

import getpass
import os
import sys
from pathlib import Path

from .i18n import T

CYAN, MAG, GOLD, DIM, BOLD, OFF = "\033[96m", "\033[95m", "\033[93m", "\033[2m", "\033[1m", "\033[0m"
TTY = sys.stdin.isatty() and sys.stdout.isatty()


def c(code: str, text: str) -> str:
    return f"{code}{text}{OFF}" if TTY else text


def title(step: int, total: int, text: str) -> None:
    print()
    print(c(MAG, f"  // {step}/{total} ") + c(BOLD + CYAN, text.upper()))
    print(c(DIM, "  " + "─" * 58))


def ask(label: str, default: str = "", secret: bool = False) -> str:
    hint = c(DIM, f" [{default}]") if default else ""
    prompt = f"  {c(CYAN, '›')} {label}{hint}: "
    value = getpass.getpass(prompt) if secret else input(prompt)
    return value.strip() or default


def menu(label: str, options: list[str], default: int = 0) -> int:
    """Elegir con las flechas y Enter (o con el número, si no hay terminal interactiva)."""
    if not TTY:
        for i, o in enumerate(options, 1):
            print(f"    {i}. {o}")
        raw = ask(label, str(default + 1))
        return max(0, min(len(options) - 1, int(raw) - 1)) if raw.isdigit() else default
    import termios
    import tty
    print(f"  {c(CYAN, '›')} {label} {c(DIM, T("(flechas y Enter)"))}")
    sel = default

    def draw(first: bool) -> None:
        if not first:
            sys.stdout.write(f"\033[{len(options)}A")
        for i, o in enumerate(options):
            mark = c(MAG, "▸ ") + c(BOLD + CYAN, o) if i == sel else "  " + c(DIM, o)
            sys.stdout.write(f"\033[2K    {mark}\n")
        sys.stdout.flush()
    draw(True)
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        while True:
            ch = sys.stdin.read(1)
            if ch in ("\n", "\r"):
                return sel
            if ch == "\x1b" and sys.stdin.read(1) == "[":
                k = sys.stdin.read(1)
                sel = (sel - 1) % len(options) if k == "A" else (sel + 1) % len(options) if k == "B" else sel
            elif ch.isdigit() and 0 < int(ch) <= len(options):
                sel = int(ch) - 1
            draw(False)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


def ok(text: str) -> None:
    print(f"    {c(CYAN, '✓')} {text}")


def bad(text: str) -> None:
    print(f"    {c(MAG, '✗')} {text}")


def model_server() -> tuple[str, str, str, str]:
    """Pide la dirección del servidor de modelos hasta que responda. Devuelve (url, clave, modelo, tipo)."""
    from . import main_model, nodes
    if menu(T("¿Qué modelo de IA vas a usar?"), [T("Uno de mi red, que ya está andando"), T("Lo elijo después, en la app (Claude, GPT, Gemini o uno propio)")]) == 1:
        return main_model.LOCAL_URL, "", main_model.NONE, ""
    print(c(DIM, T("    La HMI no instala servidores de modelos: usa el que ya tengas (llama.cpp, Ollama, "
                   "LM Studio,\n    MLX o una API compatible con OpenAI, en esta máquina, en otra o en la "
                   "nube).")))
    print(c(DIM, T("    Si corre en esta misma máquina, usá host.docker.internal en vez de localhost.")))
    while True:
        url = ask(T("Dirección"), "http://host.docker.internal:8080/v1")
        url = url.replace("://localhost", "://host.docker.internal").replace("://127.0.0.1", "://host.docker.internal")
        key = ask(T("Clave (Enter si no pide)"), secret=True)
        try:
            n = nodes.probe(nodes.Node(id="x", url=nodes.norm_url(url), key=key))
        except nodes.NodeError as e:
            bad(str(e))
            continue
        if not n.ok or not n.models:
            bad(f"{n.url}: {T(n.error) if n.error else T("no ofrece ningún modelo")}")
            print(c(DIM, T("      Revisá que esté prendido y que escuche en la red (no solo en 127.0.0.1).")))
            if menu(T("¿Qué hacemos?"), [T("Probar otra dirección"), T("Seguir igual (lo configuro después en la app)")]) == 1:
                return n.url, key, "", ""
            continue
        ok(f"{nodes.KINDS.get(n.kind, n.kind)} · {T('{0} modelo(s)', len(n.models))}"
           + (T(" · {0}K por sesión", round(n.context / 1024)) if n.context else ""))
        i = menu(T("¿Con qué modelo trabaja el agente principal?"), [nodes.short_model(m) for m in n.models[:20]])
        return n.url, key, n.models[i], n.kind


ANSWERS_EN = {"name": "nombre", "models": "modelos", "key": "clave", "model": "modelo", "hosts": "entrar_por", "username": "usuario",
              "your_name": "tu_nombre", "password": "contrasena", "temporary": "provisoria"}


def from_answers(home: Path, path: Path) -> int:
    """Modo sin preguntas (./instalar --respuestas archivo.yaml), por ejemplo para que instale un agente de IA:

        nombre: Aurora
        modelos: http://192.168.1.30:8080/v1     # tu servidor de modelos; sin este renglón, se elige después en la app
        clave: ""                                 # si el servidor la pide
        modelo: ""                                # vacío: el primero que ofrezca
        entrar_por: [miservidor.lan, 192.168.1.10]
        usuario: ana
        tu_nombre: Ana
        contrasena: "..."                         # el archivo se puede borrar después
        provisoria: false                         # true: la app pide cambiarla al entrar

    Cada clave anda también en inglés: name, models, key, model, hosts, username, your_name, password.
    """
    import yaml
    from . import nodes, stack_init
    a = yaml.safe_load(path.read_text()) or {}
    a = {ANSWERS_EN.get(k, k): v for k, v in a.items()}
    url = str(a.get("modelos") or "")
    key = str(a.get("clave") or "")
    if not url:
        from . import main_model
        url, model = main_model.LOCAL_URL, main_model.NONE
    else:
        n = nodes.probe(nodes.Node(id="x", url=nodes.norm_url(url), key=key))
        if not n.ok:
            bad(T("el servidor de modelos {0} {1}", n.url, n.error))
            return 1
        url, model = n.url, str(a.get("modelo") or (n.models[0] if n.models else ""))
        if model not in n.models:
            bad(T("el servidor no tiene el modelo «{0}» (tiene: {1})", model, ', '.join(n.models[:5])))
            return 1
    stack_init.init(home, name=str(a.get("nombre") or "Aurora"), url=url, model=model, key=key,
                    hosts=[str(h) for h in a.get("entrar_por") or ["localhost"]], pw=str(a.get("contrasena") or ""),
                    owner=str(a.get("usuario") or "dueno"), owner_name=str(a.get("tu_nombre") or ""), temporary=bool(a.get("provisoria")))
    ok(T("preparada en {0} (modelo {1})", home, nodes.short_model(model)) if a.get("modelos") else T("preparada en {0} (el modelo se elige en la app)", home))
    return 0


def main() -> int:
    from . import stack_init
    home = Path(os.environ.get("HMI_HOME") or "")
    if not home.is_absolute():
        print(T("Falta HMI_HOME (lo pasa ./instalar)."))
        return 2
    if os.environ.get("HMI_SETUP_FILE"):
        try:
            return from_answers(home, Path(os.environ["HMI_SETUP_FILE"]))
        except (stack_init.InitError, OSError, ValueError) as e:
            bad(str(e))
            return 1
    total = 5
    print(c(CYAN, "\n  ╔══════════════════════════════════════════════════════════╗"))
    print(c(CYAN, "  ║") + c(BOLD + MAG, "   HMI ") + c(DIM, T("· tu equipo de agentes, en tu hardware               ")) + c(CYAN, "║"))
    print(c(CYAN, "  ╚══════════════════════════════════════════════════════════╝"))
    print(c(DIM, T("    Carpeta: {0}", home)))

    title(1, total, T("El agente principal"))
    print(c(DIM, T("    Coordina al equipo y es con quien hablás. Podés cambiarle el nombre cuando quieras.")))
    name = ask(T("Nombre"), "Aurora")

    title(2, total, T("Servidor de modelos"))
    url, key, model, _ = model_server()

    title(3, total, T("Cómo vas a entrar"))
    ips = [i for i in (os.environ.get("HMI_HOST_IPS") or "").split() if i]
    host = os.environ.get("HMI_HOSTNAME") or ""
    names = [h for h in [f"{host}.local" if host and "." not in host else host, *ips] if h]
    print(c(DIM, T("    El certificado vale para estos nombres e IPs (la app se abre con https://<uno>:puerto).")))
    for n_ in names:
        print(f"      · {n_}")
    extra = ask(T("¿Otros? (separados por coma, Enter para ninguno)"))
    names += [x.strip() for x in extra.split(",") if x.strip()]

    title(4, total, T("Tu cuenta (Dueño)"))
    print(c(DIM, T("    Después, desde la app (Más → Personas), podés sumar a otras personas con "
                   "su rol.")))
    while True:
        owner = ask(T("Usuario"), T("dueno")).lower()
        import re as _re
        if _re.match(r"^[a-z0-9][a-z0-9._-]{1,30}$", owner):
            break
        bad(T("usuario: letras minúsculas, números, punto o guion (2 a 31)"))
    owner_name = ask(T("Tu nombre"), owner.capitalize())
    while True:
        pw = ask(T("Contraseña para entrar (mínimo 8)"), secret=True)
        if len(pw) < 8:
            bad(T("muy corta"))
            continue
        if ask(T("Repetila"), secret=True) != pw:
            bad(T("no coinciden"))
            continue
        break

    title(5, total, T("Resumen"))
    print(T("    Agente principal: {0}", c(BOLD, name)))
    from .main_model import NONE
    from .nodes import short_model
    print(T("    Modelos: {0}", "" if model == NONE else url) + (f" · {short_model(model)}" if model and model != NONE else c(GOLD, T(" (sin modelo: configuralo en la app)"))))
    print(T("    Entrás por: {0}", ', '.join(names) or 'localhost'))
    print(T("    Tu cuenta: {0} (Dueño)", owner))
    if menu(T("¿Lo preparo?"), [T("Sí, preparar"), T("No, salir sin cambios")]) != 0:
        return 1
    try:
        res = stack_init.init(home, name=name, url=url, model=model or "modelo", key=key,
                              hosts=names or ["localhost"], pw=pw, owner=owner, owner_name=owner_name)
    except stack_init.InitError as e:
        bad(str(e))
        return 1
    ok(T("Hermes de la HMI configurado ({0})", ', '.join(res['skills'])))
    ok(T("certificados y tu cuenta listos"))
    print()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (KeyboardInterrupt, EOFError):
        print(T("\n  Cancelado: no se cambió nada más."))
        sys.exit(130)
