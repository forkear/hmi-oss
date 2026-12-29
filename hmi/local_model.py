"""El modelo que HMI puede poner en esta misma máquina: cómo va, para mostrarlo. Lo baja y lo corre deploy/modelo.sh."""

from __future__ import annotations

import time

from .config import settings
from .i18n import T

SITUATIONS = ("no", "disponible", "falta", "preparando", "bajando", "comprobando", "esperando", "cargando", "listo", "fallo")


def state() -> dict:
    """{status, message, model, gpu, done, total}. status "" = no se sabe (una HMI vieja, o la máquina no tiene placa)."""
    out = {"status": "", "message": "", "model": "", "gpu": "", "done": 0, "total": 0, "when": 0}
    if not settings.stack:
        return out
    raw: dict[str, str] = {}
    for name in ("placa", "estado"):
        try:
            with open(settings.hermes_home.parent / "modelo" / name, encoding="utf-8", errors="replace") as f:
                raw.update(ln.split("=", 1) for ln in f.read(4000).splitlines() if "=" in ln)
        except OSError:
            pass
    if raw.get("situacion") not in SITUATIONS or raw["situacion"] == "no":
        return out

    def num(k: str) -> int:
        v = raw.get(k, "")[:16]
        return int(v) if v.isdecimal() else 0
    out.update(status=raw["situacion"], model=raw.get("modelo", "")[:80], gpu=raw.get("placa", "")[:80], done=num("hecho"), total=num("total"), when=num("cuando"))
    out["message"] = _explain(out["status"], raw.get("mensaje", "")[:300])
    if out["status"] == "preparando" and time.time() - out["when"] > 3600:
        out.update(status="fallo", message=T("La instalación del modelo quedó a mitad de camino."))
    return out


def _explain(status: str, m: str) -> str:
    code, _, rest = m.partition(" ")
    if status == "esperando":
        return T("Se cortó internet: sigue solo cuando vuelva.")
    if status == "falta":
        return T("Falta el controlador de la placa. En la máquina: {0}", "sudo deploy/instalar-placa.sh")
    if status != "fallo":
        return ""
    a = rest.split()
    if code == "disco" and len(a) == 2:
        return T("No hay lugar en el disco: hacen falta {0} GB y hay {1}.", *a)
    if code == "origen":
        return T("El sitio de donde se baja el modelo no lo entregó ({0}).", rest)
    if code == "arranque":
        return T("El modelo se bajó pero no arranca. El detalle: ./hmictl modelo logs")
    return m or T("No se pudo instalar el modelo.")
