"""`hmi doctor`: revisa que la instalación ande y, si algo falla, dice qué y cómo arreglarlo.

    python -m hmi.doctor            (adentro del stack: ./hmictl doctor lo corre en el contenedor de la app)
"""

from __future__ import annotations

import os
import shutil
import ssl
import subprocess
import sys
import time
from dataclasses import dataclass

import httpx

from .config import settings
from .i18n import T

CYAN, MAG, GOLD, DIM, OFF = "\033[96m", "\033[95m", "\033[93m", "\033[2m", "\033[0m"


@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""
    fix: str = ""
    warn: bool = False


def _docker(*args: str, timeout: float = 60) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)


def check_home() -> Check:
    home = os.environ.get("HMI_HOME") or str(settings.data_dir.parent)
    try:
        probe = settings.data_dir / ".doctor"
        probe.write_text("ok")
        probe.unlink()
    except OSError as e:
        return Check(T("Carpeta de la HMI"), False, T("{0}: no se puede escribir ({1})", home, e),
                     T("Revisá que la carpeta sea de tu usuario (HMI_UID/HMI_GID en deploy/.env)."))
    free = shutil.disk_usage(settings.data_dir).free / 2**30
    if free < 5:
        return Check(T("Carpeta de la HMI"), True, T("{0} · quedan {1:.1f} GB libres", home, free), T("Liberá espacio: los proyectos y las imágenes de trabajo crecen."), warn=True)
    return Check(T("Carpeta de la HMI"), True, T("{0} · {1:.0f} GB libres", home, free))


def check_hermes() -> Check:
    from .config import _hermes_env
    key = os.environ.get("HERMES_API_KEY") or _hermes_env().get("API_SERVER_KEY", "")
    try:
        r = httpx.get(f"{settings.hermes_url}/health", headers={"Authorization": f"Bearer {key}"}, timeout=8)
        ok = r.status_code == 200
    except httpx.HTTPError as e:
        return Check(T("Hermes de la HMI"), False, T("{0} no responde ({1})", settings.hermes_url, type(e).__name__),
                     T("Mirá sus mensajes: ./hmictl logs hermes"))
    return Check(T("Hermes de la HMI"), ok, f"{settings.hermes_url} · {T('responde') if ok else f'error {r.status_code}'}",
                 "" if ok else T("La clave de la API no coincide: volvé a correr ./instalar (no borra nada)."))


def check_nodes() -> list[Check]:
    from . import nodes
    items = nodes.listing(refresh=True)
    if not items:
        return [Check(T("Servidores de modelos"), False, T("no hay ninguno configurado"),
                      T("Sumá uno en Más → Servidores (una dirección http://IP:puerto/v1)."))]
    out = []
    for n in items:
        if not n.ok:
            local = any(h in n.url for h in ("localhost", "127.0.0.1"))
            out.append(Check(T("Modelos · {0}", n.name), False, n.error,
                             T("Adentro de los contenedores, «localhost» es el contenedor: usá host.docker.internal.")
                             if local else T("Revisá que el servidor esté prendido y escuche en la red (no solo en 127.0.0.1), y que "
                                             "esta máquina lo alcance.")))
            continue
        bits = [nodes.KINDS.get(n.kind, n.kind), T("{0} modelo(s)", len(n.models))]
        if n.context:
            bits.append(T("{0}K por sesión", round(n.context / 1024)))
        if n.sessions:
            bits.append(T("{0} sesión(es)", n.sessions))
        out.append(Check(T("Modelos · {0}", n.name), True, " · ".join(bits)))
    return out


def check_guard() -> list[Check]:
    if not settings.stack:
        return []
    r = _docker("version", "--format", "{{.Server.Version}}", timeout=20)
    if r.returncode:
        return [Check(T("Guardián de Docker"), False, (r.stderr or r.stdout).strip()[-200:], "./hmictl logs guard")]
    out = [Check(T("Guardián de Docker"), True, f"Docker {r.stdout.strip()}")]
    bad = _docker("run", "--rm", "--privileged", "--label", "hmi-sandbox=1", settings.sandbox_image, "true", timeout=30)
    refused = bad.returncode != 0 and "hmi-docker-guard" in (bad.stderr + bad.stdout)
    out.append(Check(T("Guardián rechaza lo peligroso"), refused,
                     T("un contenedor privilegiado fue rechazado") if refused else T("¡un contenedor privilegiado NO fue rechazado!"),
                     "" if refused else T("No uses la instalación hasta revisar hmi/docker_guard.py y deploy/compose.yaml.")))
    return out


def check_sandbox() -> list[Check]:
    if settings.sandbox != "docker":
        return [Check(T("Entorno aislado"), False, T("apagado (HMI_SANDBOX)"), T("Los agentes trabajarían sin aislamiento."), warn=True)]
    r = _docker("image", "inspect", settings.sandbox_image, "--format", "{{.Id}}", timeout=20)
    if r.returncode:
        return [Check(T("Imagen de trabajo"), False, T("falta {0}", settings.sandbox_image), T("Volvé a correr ./instalar."))]
    out = [Check(T("Imagen de trabajo"), True, settings.sandbox_image)]
    # Desde un contenedor de trabajo: la máquina y la red de la casa NO, internet por el proxy SÍ
    import ipaddress
    gw = ipaddress.ip_network(os.environ.get("HMI_SANDBOX_SUBNET", "172.31.250.0/24")).network_address + 1
    script = (f"for p in 22 80 443 8443 8450 8642; do timeout 3 bash -c 'exec 3<>/dev/tcp/{gw}/'$p 2>/dev/null "
              "&& echo ABIERTO:$p; done; "
              "curl -s -o /dev/null -m 10 -w 'WEB:%{http_code}' https://example.com || echo WEB:fallo")
    r = _docker("run", "--rm", "--label", "hmi-sandbox=1", "--network", settings.sandbox_network,
                settings.sandbox_image, "bash", "-c", script, timeout=90)
    text = r.stdout + r.stderr
    leaks = [ln for ln in text.split() if ln.startswith("ABIERTO:")]
    out.append(Check(T("Aislamiento de los agentes"), not leaks,
                     T("no ven esta máquina") if not leaks else T("un contenedor de trabajo llega a esta máquina ({0})", ', '.join(leaks)),
                     "" if not leaks else T("En Linux: sudo sandbox/install-firewall.sh (una sola vez).")))
    web = "WEB:200" in text or "WEB:30" in text
    out.append(Check(T("Salida a internet (proxy)"), web, T("los agentes pueden instalar paquetes") if web else T("no salen a internet"),
                     "" if web else "./hmictl logs proxy", warn=not web))
    return out


def check_certs() -> Check:
    try:
        info = ssl._ssl._test_decode_cert(str(settings.cert_file))         # noqa: SLF001 — solo leer la fecha
        left = (ssl.cert_time_to_seconds(info["notAfter"]) - time.time()) / 86400
    except (OSError, ValueError, KeyError) as e:
        return Check(T("Certificado"), False, T("no se pudo leer ({0})", e), T("Volvé a correr ./instalar."))
    if left < 30:
        return Check(T("Certificado"), left > 0, T("vence en {0:.0f} días", left), T("Hay que renovarlo antes de esa fecha."), warn=left > 0)
    return Check(T("Certificado"), True, T("vence en {0:.0f} días", left))


def run() -> list[Check]:
    checks: list[Check] = [check_home(), check_hermes(), *check_nodes(), *check_guard(), *check_sandbox()]
    if settings.tls:
        checks.append(check_certs())
    return checks


def main() -> int:
    color = sys.stdout.isatty()
    c = (lambda code, t: f"{code}{t}{OFF}") if color else (lambda code, t: t)
    print(c(CYAN, "\n  HMI · doctor\n"))
    checks = run()
    for ch in checks:
        mark = c(GOLD, "!") if ch.warn else (c(CYAN, "✓") if ch.ok else c(MAG, "✗"))
        print(f"  {mark} {ch.name}: {ch.detail}")
        if ch.fix and (not ch.ok or ch.warn):
            print(c(DIM, f"      → {ch.fix}"))
    bad = [ch for ch in checks if not ch.ok and not ch.warn]
    print()
    print(c(CYAN, T("  Todo en orden.")) if not bad else c(MAG, T("  {0} cosa(s) para arreglar.", len(bad))))
    print()
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
