"""Programas de consola: cómo se compilan, se ejecutan y se comprueban.

El agente lo deja escrito en `hmi-run.json`, en la raíz del proyecto:

    {"build": "make", "run": "./suma",
     "examples": [{"name": "Sumar dos números", "command": "./suma 2 3", "expect": "5"},
                  {"name": "Preguntando", "command": "./suma", "input": "2\n3\n", "expect": "5"}]}

Sin ese archivo se deduce de lo que hay (Makefile, main.c, main.py, Cargo.toml…). Al cerrar una tarea se compila y se corren los
ejemplos en el entorno aislado (`check`); en la app, la persona lo ejecuta en su terminal (terminal.py).
"""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path

from .i18n import T
from . import languages

FILE = "hmi-run.json"
MAX_EXAMPLES = 8
BUILD_TIMEOUT, RUN_TIMEOUT = 300, 30
_CTRL = re.compile(r"[\x00-\x1f\x7f]+")


def _cmd(v) -> str:
    """Un comando en un solo renglón: en la terminal, un salto de línea sería otro comando."""
    return _CTRL.sub(" ", v if isinstance(v, str) else "").strip()[:500]


def _own(base: Path) -> dict | None:
    from . import projects
    for f in dict.fromkeys((projects.meta(base) / FILE, base / FILE)):
        if f.is_symlink() or not f.is_file() or f.stat().st_size > 60_000:
            continue
        try:
            d = json.loads(f.read_text(errors="replace"))
        except (OSError, ValueError):
            return None
        return d if isinstance(d, dict) else None
    return None


def config(base: Path) -> dict | None:
    """{"lang", "build", "run", "args", "examples"} o None si no se sabe cómo se ejecuta."""
    d = _own(base)
    if d is None or not (_cmd(d.get("run")) or d.get("examples")):
        return detect(base)
    out = {"lang": language(base), "build": _cmd(d.get("build")), "run": _cmd(d.get("run")), "args": _cmd(d.get("args"))[:80], "screen": d.get("screen") is True,
           "examples": []}
    for x in (d.get("examples") if isinstance(d.get("examples"), list) else [])[:MAX_EXAMPLES]:
        if not isinstance(x, dict) or not _cmd(x.get("command")):
            continue
        code = x.get("exit")
        out["examples"].append({"name": _cmd(x.get("name"))[:80] or _cmd(x["command"])[:80], "command": _cmd(x["command"]),
                                "input": str(x.get("input") or "")[:4000], "expect": str(x.get("expect") or "")[:400],
                                "exit": code if isinstance(code, int) and not isinstance(code, bool) else 0})
    if out["lang"] == "go" and not out["build"] and (base / "go.mod").is_file():
        out["build"] = "go build -o /dev/null ."                  # la primera vez compila también su biblioteca: que no cuente como que se colgó
    if not out["run"] and out["examples"]:
        out["run"] = out["examples"][0]["command"]
    return out if out["run"] else None


_EXT = {".c": "c", ".cpp": "cpp", ".cc": "cpp", ".cxx": "cpp", ".py": "python", ".js": "node", ".mjs": "node", ".ts": "typescript", ".mts": "typescript", ".sh": "bash", ".php": "php", ".rb": "ruby",
        ".pl": "perl", ".lua": "lua", ".go": "go", ".rs": "rust", ".java": "java", ".cs": "csharp"}
_RUN = {"python": "python3 {}", "node": "node {}", "typescript": "node {}", "bash": "bash {}", "php": "php {}", "ruby": "ruby {}", "perl": "perl {}", "lua": "lua5.4 {}", "java": "java {}", "csharp": "dotnet run {} --"}


def _sources(base: Path) -> dict[str, list[Path]]:
    out: dict[str, list[Path]] = {}
    for d in (base, base / "src"):
        if d.is_dir() and not d.is_symlink():
            for f in sorted(d.iterdir()):
                if f.suffix in _EXT and f.is_file() and not f.is_symlink() and not re.match(r"(test_|conftest)", f.name) and not re.search(r"\.(d|test|spec|config)\.m?ts$", f.name):
                    out.setdefault(_EXT[f.suffix], []).append(f)
    return out


def _net(base: Path) -> bool:
    return any(f.suffix in (".csproj", ".fsproj", ".sln", ".slnx") for f in base.iterdir()) if base.is_dir() else False


def language(base: Path) -> str:
    if (base / "Cargo.toml").is_file():
        return "rust"
    if (base / "go.mod").is_file():
        return "go"
    if _net(base):
        return "csharp"
    found = _sources(base)
    for lang in ("rust", "go", "java", "csharp", "cpp", "c"):              # con un compilado, los .sh y .py suelen ser ayudas
        if lang in found:
            return lang
    return max(found, key=lambda k: len(found[k]), default="")


def _binary(makefile: str) -> str:
    """El programa que arma un Makefile: lo que pide su primera regla."""
    names = dict(re.findall(r"^([A-Z_]+)\s*[:?]?=\s*(\S+)\s*$", makefile, re.M))
    rules = [(t.strip(), d.split()) for t, d in re.findall(r"^([^\s#.:=][^:=\n]*):(?!=)([^\n=]*)$", makefile, re.M)]
    if not rules:
        return ""
    target, deps = rules[0]
    if target in ("all", "build", "default") and deps:
        target = deps[0]
    target = re.sub(r"\$[({](\w+)[)}]", lambda m: names.get(m[1], ""), target)
    return target if re.fullmatch(r"[\w./-]+", target) and target not in ("all", "clean", "run", "test") else ""


def detect(base: Path) -> dict | None:
    """Cómo se ejecuta, por lo que hay en la carpeta. Una web no es un programa de consola."""
    def out(lang, run, build=""):
        return {"lang": lang, "build": build, "run": run, "args": "", "screen": False, "examples": [], "guessed": True}
    if (base / "index.html").is_file() or any(base.glob("*/index.html")):
        return None
    if (base / "Cargo.toml").is_file():
        return out("rust", "cargo run --quiet", "cargo build --quiet")
    if any(f.suffix in (".csproj", ".fsproj") for f in base.iterdir()):
        return out("csharp", "dotnet run --no-build --", "dotnet build -v q --nologo")
    found = _sources(base)
    lang = language(base)
    if not lang:
        return None
    if lang == "go":
        return out("go", "go run .", "go build -o /dev/null ." if (base / "go.mod").is_file() else "") if (base / "go.mod").is_file() or any(f.parent == base for f in found.get("go", [])) else None
    files = found[lang]
    names = [shlex.quote(str(f.relative_to(base))) for f in files]
    mk = next((base / n for n in ("Makefile", "makefile") if (base / n).is_file()), None)
    if lang in ("c", "cpp") and mk:
        binary = _binary(mk.read_text(errors="replace"))
        return out(lang, binary if "/" in binary else f"./{binary}", "make") if binary else None
    main = next((n for f, n in zip(files, names) if f.stem.lower() in ("main", "app", "program", "programa", "index")), names[0] if len(names) == 1 else "")
    if lang in ("c", "cpp"):
        same = [n for f, n in zip(files, names) if f.parent == files[0].parent]
        mains = sum(bool(re.search(r"\bint\s+main\s*\(", f.read_text(errors="replace"))) for f in files)
        if mains != 1:
            return None
        return out(lang, "/tmp/programa", f"{'gcc' if lang == 'c' else 'g++'} -Wall -o /tmp/programa {' '.join(same)}" + (" -lm" if lang == "c" else ""))
    if not main:
        return None
    if lang == "rust":
        return out("rust", "/tmp/programa", f"rustc -o /tmp/programa {main}")
    return out(lang, _RUN[lang].format(main))


def describe(base: Path, lang: str = "") -> dict:
    """Para la ficha del proyecto: cómo se ejecuta y si falta instalar su lenguaje."""
    cfg = config(base) or {"lang": "", "build": "", "run": "", "args": "", "screen": False, "examples": []}
    cfg["lang"] = cfg["lang"] or lang
    cfg["label"] = languages.NAMES.get(cfg["lang"], "")
    cfg["examples"] = [{k: x[k] for k in ("name", "command", "input")} for x in cfg["examples"]]
    if need := languages.missing(cfg["lang"]):
        cfg["missing"] = need
    return cfg


# ---------------------------------------------------------------- comprobación

def _tail(text: str, n: int = 12) -> str:
    lines = [ln[:300] for ln in text.replace("\r", "").splitlines() if ln.strip()]
    return "\n".join(lines[-n:])


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def check(base: Path, changed: list[str]) -> list[tuple[bool, str]]:
    """Compila y corre los ejemplos, como lo haría la persona. Lo que sale mal vuelve al agente para que lo corrija."""
    from . import sandbox
    own = base / FILE
    cfg = config(base)
    if own.is_file() and _own(base) is None:
        return [(False, T("{0}: FALLÓ", FILE) + "\n" + T("no es un JSON válido"))]
    if not cfg:
        return [(False, T("{0}: FALLÓ", FILE) + "\n" + T("falta decir cómo se ejecuta: poné \"run\" y al menos un ejemplo en {0}", FILE))]
    try:
        languages.ensure(cfg["lang"])
    except languages.LanguageError as e:
        return [(False, T("{0}: no se pudo verificar ({1})", FILE, e))]
    out: list[tuple[bool, str]] = []
    try:
        if cfg["build"]:
            r = sandbox.run(["bash", "-c", cfg["build"]], base, timeout=BUILD_TIMEOUT)
            if r.timed_out:
                return [(False, T("{0}: tardó más de {1} s", cfg["build"], BUILD_TIMEOUT) + " (FALLÓ)")]
            if r.returncode != 0:
                return [(False, T("{0}: FALLÓ", cfg["build"]) + "\n" + _tail(f"{r.stdout}\n{r.stderr}", 25))]
            out.append((True, T("compila: {0}", cfg["build"])))
        if not cfg["examples"]:
            if cfg.get("guessed"):
                out.append((False, T("{0}: FALLÓ", FILE) + "\n" + T("falta el archivo, con al menos un ejemplo que se pueda ejecutar")))
            elif not cfg["screen"]:
                out.append((False, T("{0}: FALLÓ", FILE) + "\n" + T("falta al menos un ejemplo en \"examples\"")))
        for x in cfg["examples"]:
            out.append(_try(base, cfg, x, sandbox))
    except (sandbox.SandboxError, OSError) as e:
        out.append((False, T("{0}: no se pudo verificar ({1})", FILE, e)))
    return out


def _try(base: Path, cfg: dict, x: dict, sandbox) -> tuple[bool, str]:
    # cada ejemplo va en su contenedor: lo que se compiló en /tmp hay que volver a hacerlo
    again = f"{{ {cfg['build']}; }} >/dev/null 2>&1 || exit 97\n" if "/tmp/" in cfg["build"] else ""
    script = again + 'exec < <(printf %s "$1")\n' + x["command"]
    r = sandbox.run(["bash", "-c", script, "hmi", x["input"]], base, timeout=RUN_TIMEOUT)
    label = f"«{x['command']}»"
    said = _tail(f"{r.stdout}\n{r.stderr}")
    if cfg["screen"] and r.timed_out:            # un juego o un editor: no termina solo
        return True, T("{0}: arranca", label)
    if r.timed_out:
        return False, T("{0}: tardó más de {1} s", label, RUN_TIMEOUT) + " (FALLÓ)\n" + T(
            "no terminó solo. Si espera que le escriban, poné las respuestas en \"input\" (un renglón por respuesta)") + (f"\n{said}" if said else "")
    if r.returncode != x["exit"]:
        return False, T("{0}: FALLÓ", label) + "\n" + T("terminó con código {0} y se esperaba {1}", r.returncode, x["exit"]) + (f"\n{said}" if said else "")
    if x["expect"] and _flat(x["expect"]) not in _flat(f"{r.stdout}\n{r.stderr}"):
        return False, T("{0}: FALLÓ", label) + "\n" + T("tenía que mostrar «{0}» y mostró:", x["expect"][:120]) + "\n" + (said or T("(nada)"))
    first = said.splitlines()[-1][:120] if said else T("(sin salida)")
    return True, T("{0} → {1}", label, first)
