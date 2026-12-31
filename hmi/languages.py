"""Los lenguajes con los que pueden trabajar los agentes.

Los de siempre vienen en la imagen de trabajo (sandbox/Dockerfile). Go, Rust, Java y C# (.NET) son pesados y no los usa todo el
mundo: se bajan la primera vez que un proyecto los necesita, de su sitio oficial, y se comprueba su huella (sha256) antes de abrirlos. Se
instalan desde el entorno aislado en sandbox/cache/langs/<id>, y de ahí los ven todos los contenedores, de solo lectura: ningún
proyecto los puede cambiar.
"""

from __future__ import annotations

import logging
import platform
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from .i18n import T

log = logging.getLogger("hmi.languages")

# id: (nombre, lo que hay en la imagen)
BUILT_IN = {"c": "C", "cpp": "C++", "python": "Python", "typescript": "TypeScript", "node": "JavaScript (Node)", "bash": "Bash", "php": "PHP", "ruby": "Ruby", "perl": "Perl", "lua": "Lua"}

_GO = "https://go.dev/dl/go1.27.5.linux-{}.tar.gz"
_RUST = "https://static.rust-lang.org/dist/2026-12-24/{}-1.101.0-{}-unknown-linux-gnu.tar.xz"
_JAVA = "https://github.com/adoptium/temurin25-binaries/releases/download/jdk-25.0.5.1%2B2/OpenJDK25U-jdk_{}_linux_hotspot_25.0.5.1_2.tar.gz"
_NET = "https://builds.dotnet.microsoft.com/dotnet/Sdk/10.0.405/dotnet-sdk-10.0.405-linux-{}.tar.gz"      # 10: con soporte hasta 11/2028
# mb: lo que se baja; disk: lo que ocupa después
EXTRA = {
    "go": {"label": "Go", "mb": 68, "disk": 250, "test": "bin/go version", "files": {
        "x86_64": [(_GO.format("amd64"), "174b28eaedab04ef98bf14ee72d24122d14f66fcde618c76028b61d9f88fff91")],
        "aarch64": [(_GO.format("arm64"), "6646f0fca41f88090aef3ebbfc2b93a80b33c329f16f8a140302809eea0ebbdb")]}},
    "rust": {"label": "Rust", "mb": 122, "disk": 500, "test": "bin/rustc --version && bin/cargo --version", "files": {
        "x86_64": [(_RUST.format("rustc", "x86_64"), "e4b015cbd2cc8abd44ab79e97f813e9f6053069ef1cb3093829d2f25e1a6baed"),
                   (_RUST.format("cargo", "x86_64"), "3e345d27736d3fd84da125f6d9023c493bceaa3a8a6d5007cb3988a28fbca20e"),
                   (_RUST.format("rust-std", "x86_64"), "6114df92459b012144a6cdefd7779549344a115cb145d55541a51cba7719b3b4")],
        "aarch64": [(_RUST.format("rustc", "aarch64"), "accc191a7172350b5e14938f3469e56eabd61be07633546dbd7d8191d226a16a"),
                    (_RUST.format("cargo", "aarch64"), "4fcfeadf7d1bf075a53fc34f2aa9bbecb8e31eb67b94703238b7c74ce6583dd8"),
                    (_RUST.format("rust-std", "aarch64"), "dab6c2ead08407a4c2ab2b28939811caa30d52d5119ef514f38cbef621748926")]}},
    "java": {"label": "Java", "mb": 135, "disk": 330, "test": "bin/java -version && bin/javac -version", "files": {
        "x86_64": [(_JAVA.format("x64"), "760f91b22c3efc9bd1b64ff950598231be82928cc807e30691a0e7a2995a62c0")],
        "aarch64": [(_JAVA.format("aarch64"), "c37879e0d08eeb1baa69fcbb7758cd455b7b1c0ceab1e2a136ccb1713c530984")]}},
    "csharp": {"label": "C# (.NET)", "mb": 232, "disk": 630, "test": "./dotnet --version", "files": {
        "x86_64": [(_NET.format("x64"), "503f51433c556f1e9c7dacfd2f30d0c77fa4a4d0d9fb0d80859255a15f7fd56f")],
        "aarch64": [(_NET.format("arm64"), "3b0d8c79e3d1344218bc998a5e6bef2024a6d033826d246911a23d810097af69")]}},
}
NAMES = {**BUILT_IN, **{k: v["label"] for k, v in EXTRA.items()}}
ALIASES = {"c++": "cpp", "cxx": "cpp", "py": "python", "python3": "python", "javascript": "node", "js": "node", "nodejs": "node", "ts": "typescript", "sh": "bash", "shell": "bash",
           "golang": "go", "rs": "rust", "rb": "ruby", "c#": "csharp", "cs": "csharp", ".net": "csharp", "dotnet": "csharp", "net": "csharp"}
MOUNT = "/opt/lang"                   # el PATH de la imagen ya incluye sus bin/
TIMEOUT = 1800

_locks = {k: threading.Lock() for k in EXTRA}
busy: dict[str, dict] = {}            # lo que se está instalando: {"pct"}
on_change = None                     # app.py: que todos vean cuánto falta, lo haya pedido una persona o una tarea


def _tell(lang: str, **state) -> None:
    if on_change:
        try:
            on_change({"type": "lang_state", "id": lang, "label": NAMES[lang], **state})
        except Exception:  # noqa: BLE001 — es solo el aviso
            log.debug("lenguajes: no pude avisar", exc_info=True)


class LanguageError(RuntimeError):
    pass


def clean(name) -> str:
    n = str(name or "").strip().lower()
    n = ALIASES.get(n, n)
    return n if n in NAMES else ""


def _home() -> Path:
    from . import sandbox
    return sandbox._state("cache", "langs")


def installed(lang: str) -> bool:
    return lang in BUILT_IN or (lang in EXTRA and (_home() / lang / ".ok").is_file())


def missing(lang: str) -> dict | None:
    """Lo que hay que saber para ofrecer instalarlo, o None si ya está (o no se sabe qué es)."""
    if lang not in EXTRA or installed(lang):
        return None
    return {"id": lang, "label": EXTRA[lang]["label"], "mb": EXTRA[lang]["mb"], "disk": EXTRA[lang]["disk"], **({"pct": busy[lang]["pct"]} if lang in busy else {})}


def listing() -> list[dict]:
    return [{"id": k, "label": v} if installed(k) else {"id": k, "label": v, "mb": EXTRA[k]["mb"]} for k, v in NAMES.items()]


def mounts() -> list[str]:
    """Para los contenedores de trabajo: los instalados y sus cachés de paquetes (como los de npm y pip)."""
    from . import sandbox
    out, home = [], Path.home()
    for k in EXTRA:
        if installed(k):
            out += ["-v", f"{_home() / k}:{MOUNT}/{k}:ro"]
            if k != "java":
                out += ["-v", f"{sandbox._state('cache', k)}:{home}/.cache/{k}"]
    return out


_SCRIPT = r"""set -eu
cd "$1"; shift; out="$1"; shift
i=0
while [ $# -gt 0 ]; do
  i=$((i+1))
  curl -fsSL --proto =https --retry 3 -o "bajado-$i" "$1"
  echo "$2  bajado-$i" | sha256sum -c --quiet -
  mkdir "abierto-$i"
  tar -xf "bajado-$i" -C "abierto-$i" --strip-components=1 --no-same-owner
  if [ -x "abierto-$i/install.sh" ]; then "abierto-$i/install.sh" --prefix="$out" --disable-ldconfig --without=rust-docs >/dev/null
  else cp -a "abierto-$i/." "$out/"; fi
  rm -rf "bajado-$i" "abierto-$i"
  shift 2
done
"""


def ensure(lang: str) -> None:
    """Lo instala si hace falta y espera a que esté. Si otro ya lo está instalando, espera a ese."""
    if installed(lang) or lang not in EXTRA:
        return
    with _locks[lang]:
        if installed(lang):
            return
        _tell(lang, pct=0)
        try:
            _install(lang)
        except LanguageError as e:
            _tell(lang, error=str(e))
            raise
        except Exception as e:  # noqa: BLE001 — sin Docker, sin permiso para escribir…
            log.exception("lenguajes: %s no se instaló", lang)
            why = T("no se pudo instalar {0}: {1}", NAMES[lang], str(e)[:200] or type(e).__name__)
            _tell(lang, error=why)
            raise LanguageError(why) from e
        _tell(lang, done=True)


def _install(lang: str) -> None:
    from . import sandbox
    if not sandbox.enabled():
        raise LanguageError(T("{0} no está instalado en esta computadora", NAMES[lang]))
    spec = EXTRA[lang]
    files = spec["files"].get({"arm64": "aarch64", "amd64": "x86_64"}.get(platform.machine(), platform.machine()))
    if not files:
        raise LanguageError(T("{0} no tiene versión para este procesador", spec["label"]))
    home = _home()
    if shutil.disk_usage(home).free < (spec["disk"] * 2 + 500) * 1_000_000:
        raise LanguageError(T("no hay lugar en el disco para instalar {0}: hacen falta {1} MB", spec["label"], spec["disk"] * 2 + 500))
    busy[lang] = {"pct": 0}
    work = home / f".{lang}-{int(time.time())}"
    shutil.rmtree(home / lang, ignore_errors=True)
    try:
        for old in home.glob(f".{lang}-*"):
            shutil.rmtree(old, ignore_errors=True)
        (work / "listo").mkdir(parents=True)
        sandbox.check()
        log.info("lenguajes: instalando %s", lang)
        name = f"hmi-lang-{lang}"
        sandbox.kill(name)
        args = [sandbox._docker(), "run", "--rm", "--init", "--network", sandbox.settings.sandbox_network, "--cap-drop", "ALL",
                "--security-opt", "no-new-privileges", "--memory", "2g", "--cpus", "2", "--pids-limit", "256", "--label", sandbox.LABEL,
                "-v", f"{work}:{work}", "-w", str(work), "--name", name, sandbox.settings.sandbox_image,
                "bash", "-c", _SCRIPT + f'cd "$out"; {{ {spec["test"]}; }} >&2', "hmi", str(work), str(work / "listo"), *[x for f in files for x in f]]
        done = threading.Event()
        watcher = threading.Thread(target=_watch, args=(lang, work, spec, done), daemon=True)
        watcher.start()
        try:
            r = subprocess.run(args, capture_output=True, text=True, timeout=TIMEOUT, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            sandbox.kill(name)
            raise LanguageError(T("la descarga de {0} tardó demasiado", spec["label"])) from None
        finally:
            done.set()
            watcher.join(5)                       # que ningún «va por el 90 %» llegue después del final
        if r.returncode != 0:
            why = (re.sub(r"\s+", " ", (r.stderr or r.stdout).strip().splitlines()[-1]) if (r.stderr or r.stdout).strip() else "?")[:200]
            log.warning("lenguajes: %s no se instaló: %s", lang, why)
            raise LanguageError(T("no se pudo instalar {0}: {1}", spec["label"], why))
        (work / "listo" / ".ok").write_text(time.strftime("%Y-%m-%d"))
        (work / "listo").rename(home / lang)
        log.info("lenguajes: %s listo", lang)
    finally:
        busy.pop(lang, None)
        shutil.rmtree(work, ignore_errors=True)


def _watch(lang: str, work: Path, spec: dict, done: threading.Event) -> None:
    """Cuánto va, por lo que ya se bajó. Lo último (abrirlo) no se puede medir: queda en 90."""
    top, before = 0, 0
    while not done.wait(1):
        now = sum(f.stat().st_size for f in work.glob("bajado-*") if f.is_file())
        if now < top:                             # terminó ese archivo y lo borró
            before, top = before + top, 0
        top = max(top, now)
        if lang in busy:
            busy[lang]["pct"] = min(90, int((before + top) / (spec["mb"] * 1_050_000) * 90))
            _tell(lang, pct=busy[lang]["pct"])
