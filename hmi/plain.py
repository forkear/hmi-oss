"""Por qué se trabó una tarea, dicho para cualquiera: qué pasó y qué se puede hacer.

El motivo original (de OpenCode, de los tests o del servidor de modelos) no se pierde: la pantalla lo deja a un toque,
como detalle técnico. Si no se reconoce el motivo no se inventa nada: se muestra como vino."""

from __future__ import annotations

import re

from .i18n import T

# En orden: lo más concreto primero. Cada motivo, como lo dice el servicio o como lo escribe la HMI (en cualquiera de sus idiomas).
_RULES = [
    ("context", r"exceed_context_size|exceeds the available context|context.?length.?exceeded|maximum context length|"
                r"el pedido (?:ocupa|no entra)|the request (?:takes|doesn't fit|does not fit)"),
    ("balance", r"sin saldo|tope de gasto|out of (?:credit|balance)|insufficient.{0,20}(?:balance|credit|fund)|payment required"),
    ("key", r"clave.{0,40}rechaz|rechaz.{0,40}clave|invalid.{0,10}api.?key|unauthorized|rejects the account's key"),
    ("quota", r"cupo gratis|límite de uso|tope (?:por|del) día|usage limit|rate.?limit|too many requests|free quota|daily (?:cap|limit)"),
    ("model", r"model is unavailable|upstream request failed|no hay otro modelo|no other model|ya no está en|no longer on|"
              r"no contestó nada en|no hubo lugar en el servidor|connection (?:refused|error|reset)|econnrefused|no models? loaded"),
    ("place", r"docker|contenedor|container|sandbox"),
    ("clash", r"choca con|chocó con otra|conflicts? with another|clashed with another"),
    ("time", r"sin tiempo|out of time|tardó más de|took more than"),
    ("loop", r"repetía lo mismo|repitió \d+ veces|mismo problema|kept repeating|same problem"),
    ("long", r"se cortó por larga|cut off for being too long"),
    ("nothing", r"no cambió ningún archivo|didn't change any file"),
    ("missing", r"No module named|command not found|Cannot find module"),
    ("tests", r"FALLÓ|FAILED|prueba en el navegador|browser test|ImportError|inválido"),
]
_RULES = [(k, re.compile(rx, re.I)) for k, rx in _RULES]


# Solo lo que escribe la HMI al trabarse una tarea: si la frenó una persona o el agente contó el motivo, ya se entiende.
_OURS = re.compile(r"^(?:No pude terminarla: |Lo intenté \d+ veces y no salió: |Detenida automáticamente: |I couldn't finish it: |"
                   r"I tried \d+ times and it didn't work: |Stopped automatically: )")


def kind_of(reason: str) -> str:
    if not _OURS.search(reason or ""):
        return ""
    return next((k for k, rx in _RULES if rx.search(reason or "")), "")


def explain(reason: str) -> dict | None:
    """{"what", "do"}; None si no hace falta traducirlo o no se sabe qué es."""
    again = T("Tocá «Desbloquear» para que siga desde lo que ya hizo.")
    return {
        "context": lambda: {"what": T("El pedido era demasiado grande para su modelo."),
                            "do": T("Dividila en tareas más chicas, o elegile al agente un modelo con más contexto.")},
        "balance": lambda: {"what": T("La cuenta del servicio de su modelo se quedó sin saldo."), "do": T("Cargá saldo o elegile otro modelo.") + " " + again},
        "key": lambda: {"what": T("El servicio de su modelo rechazó la clave."), "do": T("Revisá la clave en Más → Servidores, o elegile otro modelo.") + " " + again},
        "quota": lambda: {"what": T("Se terminó el cupo del modelo que usa."), "do": T("Esperá a que se renueve o elegile otro modelo.") + " " + again},
        "model": lambda: {"what": T("Su modelo no respondía y no había otro para seguir."),
                          "do": T("Fijate que ese servidor esté prendido, o elegile otro modelo.") + " " + again},
        "place": lambda: {"what": T("Falló el lugar aislado donde trabajan los agentes, no la tarea."),
                          "do": again + " " + T("Si se repite, mirá la pantalla Estado.")},
        "clash": lambda: {"what": T("Otra tarea cambió los mismos archivos y no se pudieron juntar."),
                          "do": T("Tocá «Desbloquear» para que la rehaga sobre lo nuevo.")},
        "time": lambda: {"what": T("No le alcanzó el tiempo."), "do": T("Conviene dividirla en partes más chicas. Lo hecho quedó guardado.") + " " + again},
        "loop": lambda: {"what": T("Daba vueltas sobre lo mismo sin avanzar."),
                         "do": T("Escribile otra forma de resolverlo y desbloqueala, o pasásela a otro agente.")},
        "long": lambda: {"what": T("Pensó tanto que no llegó a hacerla."), "do": T("Conviene dividirla en partes más chicas.") + " " + again},
        "nothing": lambda: {"what": T("Terminó sin cambiar nada: no entendió qué hacer, o ya estaba hecho."),
                            "do": T("Escribile qué tendría que verse distinto al terminar y desbloqueala.")},
        "missing": lambda: {"what": T("Al proyecto le falta algo instalado para poder probarlo."),
                            "do": T("Pedile en un comentario que lo instale y desbloqueala.")},
        "tests": lambda: {"what": T("Lo que hizo no pasó las pruebas y no pudo corregirlo."),
                          "do": T("Tocá «Desbloquear» para que lo intente de nuevo, o pasásela a otro agente.")},
    }.get(kind_of(reason), lambda: None)()
