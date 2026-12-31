"""Importar una instalación anterior de la HMI (la que corría directo en la máquina) a una instalación nueva.

    python -m hmi.importer --desde ~/codigos/hmi --hermes ~/.hermes --a $HMI_HOME            (muestra qué haría)
    python -m hmi.importer --desde ~/codigos/hmi --hermes ~/.hermes --a $HMI_HOME --copiar   (lo hace)

Solo **copia** (nunca mueve ni cambia nada del origen) y nunca pisa lo que ya exista en el destino.

Qué copia:
  - los proyectos del equipo (equipo/proyectos) y las carpetas de trabajo de cada subagente;
  - los subagentes de Hermes: su personalidad (SOUL.md), su memoria, su descripción y su rol;
  - los datos de la HMI que tienen sentido en otra instalación (rumbo y miembros de los proyectos, reuniones y
    sus horarios, méritos, avisos, memoria de trabajo elegida).

Qué NO copia:
  - la memoria del agente principal del origen: suele ser un agente personal (cuentas, datos privados). El
    agente principal nuevo arranca limpio;
  - claves, sesiones, certificados, tokens ni configuraciones de servidores (cada instalación tiene los suyos);
  - el tablero de tareas de Hermes (sus rutas y estados son de la otra instalación).

Valores de versiones viejas que usaban el nombre del agente principal anterior como modo (por ejemplo, en los
avisos) se traducen a "principal". Ese nombre se lee del Hermes de origen (su display_name).
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from .i18n import T

DATA_FILES = ["agent-roles.json", "coders.json", "agent-looks.json", "project-members.json", "meeting-schedules.json", "team-news.json", "context-limits.json",
              "flows.json", "team-watch.json"]
DATA_DIRS = ["meetings", "team-requests"]
PROFILE_FILES = ["SOUL.md", "profile.yaml", "memories/MEMORY.md", "memories/USER.md", "hmi-role"]
LEGACY: dict[str, str] = {}             # {"<nombre del agente principal anterior>": "principal"} (ver main)


def old_main_name(src_hermes: Path) -> str:
    import yaml
    try:
        return str((yaml.safe_load((src_hermes / "profile.yaml").read_text()) or {}).get("display_name") or "").strip()
    except (OSError, ValueError):
        return ""


def _legacy(value):
    if isinstance(value, dict):
        return {k: _legacy(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_legacy(v) for v in value]
    if isinstance(value, str) and value.lower() in LEGACY:
        return LEGACY[value.lower()]
    return value


def plan(src_hmi: Path, src_hermes: Path, src_team: Path, dst: Path) -> list[tuple[str, Path, Path]]:
    """[(qué, origen, destino)] de lo que se copiaría (solo lo que existe en el origen y no en el destino)."""
    out: list[tuple[str, Path, Path]] = []

    def add(what: str, a: Path, b: Path) -> None:
        if a.exists() and not b.exists():
            out.append((what, a, b))
    for p in sorted((src_team / "proyectos").glob("*")) if (src_team / "proyectos").is_dir() else []:
        add("proyecto", p, dst / "equipo" / "proyectos" / p.name)
    profiles = src_hermes / "profiles"
    for prof in sorted(profiles.glob("*")) if profiles.is_dir() else []:
        if not (prof / "config.yaml").exists():
            continue
        for f in PROFILE_FILES:
            add(f"subagente {prof.name}", prof / f, dst / "hermes" / "profiles" / prof.name / f)
        add(f"trabajo de {prof.name}", src_team / prof.name, dst / "equipo" / prof.name)
    for f in DATA_FILES:
        add("dato", src_hmi / "data" / f, dst / "data" / f)
    for d in DATA_DIRS:
        add("datos", src_hmi / "data" / d, dst / "data" / d)
    return out


def profile_configs(dst: Path, names: set[str]) -> None:
    """Un subagente importado arranca con la configuración del Hermes nuevo (modelo, tablero), sin la terminal:
    la HMI lo aísla sola al arrancar."""
    import yaml
    base = yaml.safe_load((dst / "hermes" / "config.yaml").read_text()) or {}
    base.pop("terminal", None)
    for name in names:
        cfg = dst / "hermes" / "profiles" / name / "config.yaml"
        if not cfg.exists():
            cfg.parent.mkdir(parents=True, exist_ok=True)
            cfg.write_text(yaml.safe_dump(base, allow_unicode=True, sort_keys=False))
            cfg.chmod(0o600)


def copy(items: list[tuple[str, Path, Path]]) -> int:
    n = 0
    for _, a, b in items:
        b.parent.mkdir(parents=True, exist_ok=True)
        if a.is_dir():
            shutil.copytree(a, b, symlinks=True, ignore=shutil.ignore_patterns("node_modules", ".venv", "__pycache__"))
        elif a.suffix == ".json":
            try:
                b.write_text(json.dumps(_legacy(json.loads(a.read_text())), ensure_ascii=False, indent=1))
            except ValueError:
                shutil.copy2(a, b)
        else:
            shutil.copy2(a, b)
        n += 1
    return n


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=T("Importar una instalación anterior de la HMI (solo copia)."))
    ap.add_argument("--desde", "--from", dest="desde", required=True, help=T("carpeta de la HMI anterior (la que tiene data/)"))
    ap.add_argument("--hermes", required=True, help=T("carpeta del Hermes anterior (por ejemplo ~/.hermes)"))
    ap.add_argument("--equipo", "--team", dest="equipo", help=T("carpeta del equipo anterior (por defecto ~/equipo)"))
    ap.add_argument("--a", "--to", dest="a", required=True, help=T("carpeta de la instalación nueva (HMI_HOME)"))
    ap.add_argument("--copiar", "--copy", dest="copiar", action="store_true", help=T("copiar de verdad (sin esto, solo muestra el plan)"))
    a = ap.parse_args(argv)
    src_hmi, src_hermes = Path(a.desde).expanduser(), Path(a.hermes).expanduser()
    src_team = Path(a.equipo).expanduser() if a.equipo else Path.home() / "equipo"
    dst = Path(a.a).expanduser()
    if not (dst / "hermes").is_dir():
        print(T("El destino no es una instalación nueva preparada (falta hermes/): corré ./instalar primero."))
        return 2
    name = old_main_name(src_hermes)
    if name:
        LEGACY[name.lower()] = "principal"
    items = plan(src_hmi, src_hermes, src_team, dst)
    if not items:
        print(T("No hay nada para importar (o ya estaba todo)."))
        return 0
    for what, a_, b in items:
        print(f"  {what:<22} {a_}  →  {b}")
    if not a.copiar:
        print("\n" + T("{0} cosa(s). Nada se copió todavía: agregá --copiar para hacerlo.", len(items)))
        return 0
    n = copy(items)
    profile_configs(dst, {w.split(" ", 1)[1] for w, _, _ in items if w.startswith("subagente ")})
    print("\n" + T("Listo: {0} cosa(s) copiadas. Los subagentes nuevos se aíslan solos al arrancar la HMI; revisá su "
                   "modelo en su ficha (Ajustes → Programa con).", n))
    return 0


if __name__ == "__main__":
    sys.exit(main())
