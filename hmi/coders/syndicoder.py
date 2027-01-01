"""Syndicoder (MIT, de S4MPL3BI4S): un programador liviano para modelos que corren en computadoras comunes.
https://github.com/SampleBias/Syndicoder

El programa es `syn-coder` y viene en la imagen de trabajo. Usa los servidores de modelos que ya conoce la HMI: se le pasa la
dirección por el entorno. De cada corrida deja un diario (events.jsonl) en una carpeta nuestra, una por carpeta de trabajo: de ahí
sale el avance en vivo. No habla con las herramientas de la HMI, así que no mira imágenes ni planos.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
import uuid
from pathlib import Path

from ..i18n import T
from . import Coder, Run

CONTEXT = 16_384                 # si no se sabe cuánto da el servidor
LONGEST = 15_000                 # bytes de un pedido: el programa no acepta más de 16 KB
BIG = 32_000                     # desde este contexto, valores para modelos grandes
ANSWER = 4_096 + 512             # lo que se guarda para la respuesta
STEPS = 300                      # de fábrica corta a las 32 vueltas
_lock = threading.Lock()
KEEP = 12                        # corridas que se guardan por carpeta
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_NOTE = re.compile(r"\n+(?:Syndicoder|SYN-Coder) verification:.*\Z", re.S)
# como las llama OpenCode: así las reconocen la pantalla y el control de vueltas
NAMES = {"edit_file": "edit", "create_file": "write", "create_multiple_files": "write", "read_file": "read", "read_multiple_files": "read",
         "list_directory": "list", "search_code": "grep", "execute_bash_command": "bash"}
WITHOUT = ("\n\n## Con qué contás\nTenés los archivos de la carpeta y la terminal. No tenés las herramientas de la HMI (mirar, captura, base de "
           "datos, revisar_casa): si estas instrucciones las nombran, seguí sin ellas y decilo en tu resumen. "
           "Si en la carpeta hay un AGENTS.md, leelo antes de empezar: son las reglas del proyecto.")
SKILLS = "\nEn `{0}` hay guías aprobadas para este proyecto, una por carpeta: si alguna va con la tarea, leé su SKILL.md antes de empezar."


def _config() -> dict:
    from ..team import opencode_path
    try:
        return json.loads(opencode_path().read_text())
    except (OSError, ValueError):
        return {}


def endpoint(model: str) -> dict | None:
    """Dónde atiende ese modelo: {"url", "key", "name"}. None si no es de un servidor anotado (los de internet van con OpenCode)."""
    pid, _, name = (model or "").partition("/")
    prov = (_config().get("provider") or {}).get(pid)
    if not isinstance(prov, dict) or name not in (prov.get("models") or {}):
        return None
    opts = prov.get("options") or {}
    url = str(opts.get("baseURL") or "")
    return {"url": url.rstrip("/"), "key": str(opts.get("apiKey") or "local"), "name": name} if url.startswith("http") else None


BY_HAND = 3600                                       # segundos por pedido en el chat


def window(model: str) -> int:
    from .. import context_limits
    row = next((m for m in context_limits.opencode_models() if m["model"] == model), None) or {}
    return int(row.get("value") or row.get("original") or row.get("server") or CONTEXT)


def env_for(model: str, timeout: float = 0) -> dict:
    """Lo que necesita `syn-coder` para usar ese modelo; vacío si no puede."""
    at = endpoint(model)
    if not at:
        return {}
    out = {"SYN_CODER_BASE_URL": at["url"], "SYN_CODER_API_KEY": at["key"], "SYN_CODER_MODEL": at["name"],
           "SYN_CODER_CTX": str(window(model))}
    v = tuning(model)["now"]
    # En una tarea del equipo, el tiempo lo cuida el trabajador; a mano, la persona lo frena cuando quiere.
    return out | {"SYN_CODER_TASK_TIMEOUT_SECS": str(int(timeout or BY_HAND)), "SYN_CODER_TASK_TOKENS": "400000",
                  "SYN_CODER_TOOL_ROUNDS": str(v["steps"]), "SYN_CODER_TOOL_RESULT_BYTES": str(v["read"]),
                  "SYN_CODER_HISTORY_TOKENS": str(v["remember"]), "SYN_CODER_THINKING": "on" if v["think"] else "off"}


# ---------------------------------------------------------------- cuánto lee, cuánto recuerda, cuántos pasos y si piensa

def automatic(context: int) -> dict:
    """Los valores para un modelo con ese contexto. De fábrica está pensado para modelos chicos: lee de a pedacitos, recuerda 32 mil
    tokens y no piensa. Con uno grande eso no le alcanza ni para recorrer un proyecto chico: relee lo mismo y no llega a contestar."""
    if context < BIG:
        return {"read": 1_600, "remember": 32_768, "steps": STEPS, "think": False}
    return {"read": context // 4, "remember": context - ANSWER, "steps": STEPS, "think": True}


def _limits(context: int) -> dict:
    return {"read": (1_000, max(16_000, context * 2)), "remember": (4_096, max(32_768, context)), "steps": (10, 2_000)}


def _tuning_path() -> Path:
    from ..config import settings
    return settings.data_dir / "syndicoder.json"


def _tuned() -> dict:
    """{modelo: {lo que eligió la persona}}: lo demás es automático."""
    try:
        d = json.loads(_tuning_path().read_text())
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in d.items() if isinstance(v, dict)} if isinstance(d, dict) else {}


def _valid(chosen: dict, context: int) -> dict:
    """Lo elegido, dentro de lo que admite el contexto de ahora (el modelo pudo cambiar)."""
    out = {}
    for key, (low, high) in _limits(context).items():
        v = chosen.get(key)
        if isinstance(v, int) and not isinstance(v, bool):
            out[key] = min(high, max(low, v))
    if isinstance(chosen.get("think"), bool):
        out["think"] = chosen["think"]
    return out


def tuning(model: str) -> dict:
    """Con qué valores trabaja con ese modelo: {"now", "auto", "chosen", "limits", "context"}."""
    ctx = window(model)
    auto, chosen = automatic(ctx), _valid(_tuned().get(model) or {}, ctx)
    return {"now": auto | chosen, "auto": auto, "chosen": chosen, "limits": _limits(ctx), "context": ctx}


def tunings() -> dict:
    from .. import context_limits
    return {m["model"]: tuning(m["model"]) for m in context_limits.opencode_models() if endpoint(m["model"])}


def tune(model: str, values: dict | None) -> str:
    """Guarda lo elegido para ese modelo. Lo que no viene, o viene vacío, queda automático."""
    from ..auth import _write_private
    if not endpoint(model):
        raise ValueError(T("Syndicoder usa los modelos de tus servidores; ese es de internet"))
    values = values if isinstance(values, dict) else {}
    ctx, chosen = window(model), {}
    for key, (low, high) in _limits(ctx).items():
        if values.get(key) in (None, ""):
            continue
        try:
            v = int(values[key])
        except (TypeError, ValueError, OverflowError):
            raise ValueError(T("tiene que ser un número")) from None
        if not low <= v <= high:
            raise ValueError(T("tiene que estar entre {0} y {1}", low, high))
        chosen[key] = v
    if isinstance(values.get("think"), bool):
        chosen["think"] = values["think"]
    with _lock:
        d = _tuned()
        d.pop(model, None)
        if chosen:
            d[model] = chosen
        _write_private(_tuning_path(), d)
    return T("Listo. Vale desde la próxima tarea o el próximo chat.")


def for_person(secrets: bool = True) -> dict:
    """Para usarlo a mano: el modelo del equipo o, si ese no puede, el primero de un servidor que atienda. Vacío: no hay con cuál.
    Sin `secrets`, solo servidores sin clave: en la terminal se puede leer."""
    from .. import model_down
    cfg = _config()
    every = [f"{pid}/{mid}" for pid, p in (cfg.get("provider") or {}).items() if isinstance(p, dict) for mid in p.get("models") or {}]
    for model in dict.fromkeys([str(cfg.get("model") or ""), *every]):
        at = endpoint(model)
        if at and (secrets or at["key"] == "local") and not model_down.down(model):
            return env_for(model)
    return {}


def folder(workdir: str | Path) -> Path:
    """Los diarios de esa carpeta de trabajo."""
    from ..config import settings
    return settings.sandbox_state / "syndicoder" / hashlib.sha256(str(workdir).encode()).hexdigest()[:20]


def _journals(workdir: str | Path) -> list[Path]:
    try:
        found = [p for p in folder(workdir).glob("*/events.jsonl") if not p.parent.is_symlink() and not p.is_symlink()]
        return sorted(found, key=lambda p: p.stat().st_mtime)
    except OSError:
        return []


def _events(path: Path) -> list[dict]:
    out = []
    try:
        with path.open(encoding="utf-8", errors="replace") as f:
            for ln in f:
                try:
                    e = json.loads(ln)
                except ValueError:                   # el último renglón, a medio escribir
                    continue
                if isinstance(e, dict) and isinstance(e.get("data"), dict):
                    out.append(e)
    except OSError:
        pass
    return out


def _done(outcome) -> tuple[str, str]:
    """(estado, lo que devolvió) de una herramienta."""
    o = outcome if isinstance(outcome, dict) else {}
    data = o.get("data")
    if isinstance(data, dict):
        text = "\n".join(str(data[k]) for k in ("stdout", "stderr", "content") if data.get(k))
    else:
        text = data if isinstance(data, str) else ""
    return "completed" if o.get("status") in ("success", "partial") else "error", text or str(o.get("summary") or "")


def _fit(message: str, r: Run, at: Path) -> str:
    """Un pedido largo va entero en un archivo y se le dice que lo lea. Sin permiso para leer afuera de la carpeta, se acorta."""
    raw = message.encode()
    if len(raw) <= LONGEST:
        return message
    cut = lambda b: b.decode(errors="ignore")                     # noqa: E731
    if r.read_only:
        return cut(raw[:LONGEST - 4100]) + "\n\n[… acá se cortó una parte del pedido por larga …]\n\n" + cut(raw[-4000:])
    full = at / f"pedido-{hashlib.sha256(raw).hexdigest()[:12]}.md"
    full.write_text(message, encoding="utf-8")
    return (f"El pedido completo está en `{full}`. Leelo entero antes de empezar, por partes si hace falta: es lo que tenés que hacer. "
            "Así empieza:\n\n" + cut(raw[:3000]))


def _trim(at: Path) -> None:
    import shutil
    try:
        for f in at.glob("pedido-*.md"):
            if time.time() - f.stat().st_mtime > 86400:
                f.unlink()
        old = sorted((p for p in at.iterdir() if p.is_dir() and not p.is_symlink()), key=lambda p: p.stat().st_mtime)[:-KEEP]
    except OSError:
        return
    for p in old:
        shutil.rmtree(p, ignore_errors=True)


class Syndicoder(Coder):
    id, label, url = "syndicoder", "Syndicoder", "https://github.com/SampleBias/Syndicoder"
    command = "syn-coder"
    can = frozenset({"skills", "plan"})

    def available(self) -> bool:
        from .. import sandbox
        return sandbox.enabled() and bool(sandbox.image_label("hmi.syndicoder"))

    def usable(self, model):
        return "" if endpoint(model) else T("Syndicoder usa los modelos de tus servidores; ese es de internet")

    def run(self, r: Run) -> dict:
        from .. import i18n, sandbox
        from ..opencode_bridge import BridgeError
        at = folder(r.workdir)
        at.mkdir(parents=True, exist_ok=True)
        _trim(at)
        old = at / r.session if re.fullmatch(r"[0-9a-f]{32}", r.session or "") else None
        again = bool(old and (old / "checkpoint.json").is_file())
        session = r.session if again else uuid.uuid4().hex
        message = r.message if again else r.message + WITHOUT + (SKILLS.format(r.read) if r.read else "")
        t0 = time.time()
        cmd = ["syn-coder", "run", "--workspace", r.workdir, "--permission", "read-only" if r.read_only else "trusted",
               "--resume" if again else "--session-dir", str(at / session), "--prompt", _fit(i18n.prompt(message), r, at)]
        try:
            res = sandbox.run(cmd, r.workdir, timeout=r.timeout, env={**r.env, **env_for(r.model, r.timeout)}, read=r.read,
                              mounts=["-v", f"{at}:{at}"], name=r.name or f"hmi-syn-{sandbox.safe_name(Path(r.workdir).name)}-{os.getpid()}")
        except sandbox.SandboxError as e:
            raise BridgeError(str(e)) from None
        return self.read(res, at / session, t0)

    def read(self, res, session: Path, t0: float) -> dict:
        out = {"session": session.name, "text": [], "tools": [], "finish": "", "errors": [], "code": res.returncode,
               "timed_out": res.timed_out, "seconds": int(time.time() - t0), "stderr": _ANSI.sub("", res.stderr or "").strip()[-600:]}
        for e in _events(session / "events.jsonl"):
            if e.get("kind") == "tool_finished" and (e.get("time_ms") or 0) >= t0 * 1000 - 1000:
                name = str(e["data"].get("name") or "?")
                out["tools"].append((NAMES.get(name, name), _done(e["data"].get("outcome"))[0]))
        try:
            said = json.loads((res.stdout or "").strip().splitlines()[-1])
        except (ValueError, IndexError):
            said = {}
        if not isinstance(said, dict) or not said:         # lo cortaron, o no llegó a arrancar
            return out
        if said.get("ok"):
            if answer := _NOTE.sub("", str(said.get("answer") or "")).strip():
                out["text"].append(answer)
            return out
        why = _ANSI.sub("", str(said.get("error") or T("no terminó la tarea")))[:400]
        if "remains truncated" in why:
            out["finish"] = "length"
        elif "time budget exhausted" in why:
            out["timed_out"] = True
        else:                                              # con las palabras que reconoce model_down: es del servidor, no del trabajo
            if re.search(r"failed to reach the local model server|SSE idle timeout", why):
                why = f"connection error: {why}"
            elif "rejected the prompt as too large" in why:
                why = f"maximum context length: {why}"
            out["errors"].append(why)
        return out

    def steps(self, workspace, since, after):
        from .. import live
        if not workspace or not since:
            return [], after
        items: dict[str, dict] = {}
        last, args, whole = after, {}, {}
        for path in _journals(workspace):
            try:
                if path.stat().st_mtime < since - 5:
                    continue
            except OSError:
                continue
            for e in _events(path):
                ms, d = int(e.get("time_ms") or 0), e["data"]
                if ms < since * 1000 - 5000:
                    continue
                last = max(last, ms)
                kind, key = e.get("kind"), f"s{path.parent.name[:8]}{d.get('id')}"
                name = str(d.get("name") or "?")
                if kind == "tool_started":
                    args[key] = live._short(live._args(d.get("arguments"))[0], workspace)
                    whole[key] = live.same(name, d.get("arguments"))
                    row = {"status": "running", "text": ""}
                elif kind == "tool_finished":
                    status, text = _done(d.get("outcome"))
                    row = {"status": status, "text": live._clip(text)}
                else:
                    continue
                if ms > after:
                    items[key] = {"id": key, "kind": "call", "tool": NAMES.get(name, name), "args": args.get(key, ""), "same": whole.get(key, ""), **row, "ts": ms / 1000}
        return list(items.values())[-live.MAX_ITEMS:], last

    def last(self, workspace):
        try:
            return _journals(workspace)[-1].stat().st_mtime if workspace else 0.0
        except (OSError, IndexError):
            return 0.0


def try_out(image: str) -> str:
    """Prueba el Syndicoder de otra imagen con una tarea de verdad, chiquita. Devuelve por qué no sirve, o vacío."""
    from .. import sandbox
    from ..versions import TEST_PROMPT
    env = for_person()
    if not env:
        return T("no hay un modelo de tus servidores que conteste para probarlo")
    why = ""
    for _ in range(2):                                 # un modelo chico se puede equivocar una vez
        r = sandbox.run_tool(["sh", "-c", 'syn-coder run --workspace "$1" --permission trusted --session-dir /tmp/prueba --prompt "$2"; c=$?; echo; '
                              '[ -f "$1/prueba.txt" ] && echo HMI-ARCHIVO; grep -q tool_finished /tmp/prueba/events.jsonl && echo HMI-DIARIO; exit $c',
                              "sh", "{dir}", TEST_PROMPT], timeout=300, env=env, image=image)
        said = next((d for ln in r.stdout.splitlines() if (d := _json(ln)) is not None and "ok" in d), {})
        if r.timed_out:
            why = T("la tarea de prueba no terminó en 5 minutos")
        elif r.returncode or not said.get("ok"):
            why = T("la tarea de prueba falló: {0}", _ANSI.sub("", str(said.get("error") or r.stderr or "")).strip()[-160:] or T("sin motivo"))
        elif "HMI-ARCHIVO" not in r.stdout:
            why = T("terminó la tarea de prueba sin crear el archivo pedido")
        elif "HMI-DIARIO" not in r.stdout:
            why = T("la HMI no entiende su salida (cambió el formato)")
        else:
            return ""
    return why


def _json(line: str) -> dict | None:
    try:
        d = json.loads(line)
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


if __name__ == "__main__":
    import sys
    if sys.argv[1:2] == ["probar"]:                   # deploy/syndicoder.sh, antes de poner una versión nueva
        sys.exit(try_out(sys.argv[2]) or 0)
    # deploy/syn-coder: lo necesario para usarlo desde la computadora
    for k, v in for_person().items():
        print(f"{k}={v}")
