"""git sobre las carpetas de los proyectos, en esta máquina, sin dejar que el proyecto ejecute nada acá.

Los proyectos los tocan contenedores donde puede correr código no confiable (paquetes de npm/pip). Ese código
podría escribir en `.git/config` (core.fsmonitor, filtros, alias, include…) o en `.git/hooks`, y el próximo
`git status`/`git commit` de la HMI lo ejecutaría acá, fuera del entorno aislado. Por eso:

  - Todo git de la HMI sobre un proyecto pasa por `cmd()`: hooks apagados, fsmonitor apagado, protocolo ext prohibido.
  - Antes, `check()` lee `.git/config` (leer no ejecuta nada) y solo acepta claves conocidas e inofensivas.
    Si aparece otra, el proyecto queda frenado con un error claro hasta que alguien lo revise.
"""

from __future__ import annotations

import logging
import re
import subprocess
from pathlib import Path

from .i18n import T

log = logging.getLogger("hmi.gitsafe")

SAFE_OPTS = ["-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "protocol.ext.allow=never",
             "-c", "core.pager=cat", "-c", "diff.external=", "-c", "core.editor=true"]

# Claves de .git/config que se aceptan (en minúsculas, como las lista `git config --list`).
_ALLOWED = re.compile(
    r"^(core\.(repositoryformatversion|filemode|bare|logallrefupdates|ignorecase|precomposeunicode|symlinks|"
    r"quotepath|autocrlf|safecrlf|eol|sharedrepository)"
    r"|extensions\.(worktreeconfig|objectformat|noop)"
    r"|remote\.[^\s=]+\.(url|pushurl|fetch|push|tagopt|prune|mirror)"
    r"|branch\.[^\s=]+\.(remote|merge|rebase|pushremote|description)"
    r"|user\.(name|email)|init\.defaultbranch|pull\.(rebase|ff)|push\.(default|autosetupremote)"
    r"|commit\.gpgsign|tag\.gpgsign|gc\.[a-z]+|advice\.[a-z]+|color\.[a-z.]+|merge\.conflictstyle"
    r"|receive\.denycurrentbranch|fetch\.prune|rerere\.enabled|status\.showuntrackedfiles|hmi\.[a-z.]+)$")


class UnsafeRepo(RuntimeError):
    pass


_checked: dict[str, tuple] = {}


def _stamp(p: Path):
    try:
        st = p.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _worktree_of(base: Path, git: Path) -> Path | None:
    """El proyecto de una copia de tarea (<proyectos>/.ramas/<slug>--<tarea>, ver worker.open_branch). Su .git es un
    archivo, y el contenedor de la tarea lo puede reescribir: solo vale si apunta exactamente adonde lo puso git."""
    if base.parent.name != ".ramas" or "--" not in base.name or git.is_symlink() or not git.is_file():
        return None
    main = base.parent.parent / base.name.rsplit("--", 1)[0]
    target = main / ".git" / "worktrees" / base.name
    try:
        text = git.read_text()[:4096].strip()
    except (OSError, ValueError):
        return None
    if text != f"gitdir: {target}" and text != f"gitdir: {target.resolve()}":
        return None
    return main if target.is_dir() and not (target / "config.worktree").exists() else None


def check(path: str | Path) -> None:
    """Error si el repo tiene algo que haría ejecutar código a git en esta máquina."""
    base = Path(path)
    git = base / ".git"
    main = _worktree_of(base, git)
    if main:                                  # la copia de una tarea en paralelo: vale la configuración del proyecto
        return check(main)
    if git.is_symlink() or (git.exists() and not git.is_dir()):
        raise UnsafeRepo(T("{0}: .git no es una carpeta normal (¿la cambió el proyecto?); revisalo antes de seguir", base.name))
    cfg = git / "config"
    if not cfg.is_file():
        return
    stamp = _stamp(cfg)
    key = str(cfg)
    if _checked.get(key) == stamp:
        return
    r = subprocess.run(["git", "config", "--file", str(cfg), "--no-includes", "--name-only", "--list"],
                       capture_output=True, text=True, timeout=20)
    if r.returncode != 0:
        raise UnsafeRepo(T("{0}: no pude leer .git/config ({1})", base.name, (r.stderr or '').strip()[:200]))
    bad = sorted({k for k in r.stdout.split() if not _ALLOWED.match(k.lower())})
    if (git / "config.worktree").exists():
        bad.append("config.worktree")
    if bad:
        log.warning("repo con configuración de git sospechosa: %s → %s", base, bad)
        raise UnsafeRepo(T("{0}: .git/config tiene configuración que no corresponde ({1}). Puede ser código del "
                           "proyecto intentando ejecutar algo fuera del entorno aislado: no se toca este repo hasta "
                           "revisarlo", base.name, ', '.join(bad[:6])))
    _checked[key] = stamp


def cmd(path: str | Path, *args: str, extra: list[str] | None = None) -> list[str]:
    """`git <opciones seguras> -C path args…` (después de check())."""
    check(path)
    return ["git", *SAFE_OPTS, *(extra or []), "-C", str(path), *args]
