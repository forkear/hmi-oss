"""Detalle de lo que hace el agente principal con sus herramientas, para mostrarlo en el monitor.

Hermes avisa por streaming cuándo empieza y termina cada herramienta, pero no manda el resultado.
Al terminar, el comando y la salida ya están guardados en la sesión: los leemos de ahí.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

MAX_TEXT = 4000

# Enmascarar secretos antes de mostrar salidas (un `cat .env` no debería verse en pantalla).
_SECRETS = [
    (re.compile(r"(?i)\b([A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD|PWD|AUTH)[A-Z0-9_]*\s*[=:]\s*)(\"?)[^\s\"']{4,}"), r"\1\2••••••"),
    (re.compile(r"(?i)(bearer\s+)[a-z0-9._\-]{12,}"), r"\1••••••"),
    (re.compile(r"\b(sk|pk|ghp|gho|xox[baprs]|hf)[-_][A-Za-z0-9_\-]{12,}"), "••••••"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S), "-----PRIVATE KEY (oculta)-----"),
]


def redact(text: str) -> str:
    for rx, repl in _SECRETS:
        text = rx.sub(repl, text)
    return text


def _clip(text: str, n: int = MAX_TEXT) -> str:
    text = redact(str(text or ""))
    return text if len(text) <= n else text[: n - 1] + "…"


def _json(raw):
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return None


def _output_text(result) -> str:
    data = _json(result)
    if isinstance(data, dict):
        for key in ("output", "stdout", "diff", "content", "text", "result", "message", "error"):
            if data.get(key):
                return str(data[key])
        return json.dumps(data, ensure_ascii=False, indent=1)
    return str(result or "")


def describe(tool: str, args: dict, result, screenshots_dir: Path) -> dict:
    """Arma la vista del monitor según el tipo de herramienta."""
    data = _json(result)
    out: dict = {"tool": tool}
    if tool in ("terminal", "process_manage"):
        out.update(kind="terminal", command=_clip(args.get("command") or args.get("action") or "", 600),
                   output=_clip(_output_text(result)),
                   exit_code=(data or {}).get("exit_code") if isinstance(data, dict) else None)
    elif tool == "execute_code":
        out.update(kind="terminal", command=_clip(args.get("code") or "", 1500), language=args.get("language") or "python",
                   output=_clip(_output_text(result)))
    elif tool == "web_search":
        hits = []
        if isinstance(data, dict):
            for h in ((data.get("data") or {}).get("web") or data.get("results") or [])[:6]:
                if isinstance(h, dict):
                    hits.append({"title": _clip(h.get("title"), 160), "url": str(h.get("url") or "")[:500],
                                 "description": _clip(h.get("description") or h.get("snippet"), 300)})
        out.update(kind="search", query=_clip(args.get("query") or "", 300), results=hits,
                   text="" if hits else _clip(_output_text(result), 1500))
    elif tool == "web_extract":
        urls = args.get("urls") or []
        first = ((data or {}).get("results") or [{}])[0] if isinstance(data, dict) else {}
        out.update(kind="web", url=str((urls or [""])[0])[:500], title=_clip(first.get("title"), 200),
                   text=_clip(first.get("content") or first.get("text") or _output_text(result), 3000))
    elif tool.startswith("browser_"):
        shot = None
        if isinstance(data, dict) and data.get("screenshot_path"):
            name = Path(str(data["screenshot_path"])).name
            if (screenshots_dir / name).is_file():
                shot = f"/api/shot/{name}"
        info = data if isinstance(data, dict) else {}
        out.update(kind="web", action=tool.removeprefix("browser_"), url=str(args.get("url") or info.get("url") or "")[:500],
                   title=_clip(info.get("title") or "", 200),
                   screenshot=shot, text=_clip(_output_text(result), 2500))
    elif tool in ("read_file", "write_file", "patch", "search_files"):
        out.update(kind="file", path=_clip(args.get("path") or args.get("file_path") or args.get("pattern") or "", 400),
                   text=_clip(args.get("content") if tool == "write_file" else _output_text(result), 3500))
    elif tool == "image_generate":
        img = (data or {}).get("image") if isinstance(data, dict) else None
        out.update(kind="image", prompt=_clip(args.get("prompt") or "", 400),
                   image=img if isinstance(img, str) and img.startswith("https://") else None)
    elif tool == "vision_analyze":
        url = str(args.get("image_url") or "")
        out.update(kind="image", prompt=_clip(args.get("question") or "", 300),
                   image=url if url.startswith("https://") else None, text=_clip(_output_text(result), 1500))
    else:
        brief = ", ".join(f"{k}: {v}" for k, v in list(args.items())[:3] if isinstance(v, (str, int, float)))
        out.update(kind="generic", args=_clip(brief, 300), text=_clip(_output_text(result), 2000))
    return out


def find_call(messages: list[dict], call_id: str) -> tuple[str, dict, object] | None:
    """(herramienta, argumentos, resultado) de la llamada `call_id` dentro de la sesión."""
    tool, args, result = None, {}, None
    for m in reversed(messages):
        if result is None and m.get("role") == "tool" and m.get("tool_call_id") == call_id:
            result = m.get("content")
        for call in m.get("tool_calls") or []:
            if call.get("id") == call_id or call.get("call_id") == call_id:
                fn = call.get("function") or {}
                tool = fn.get("name") or m.get("tool_name")
                args = _json(fn.get("arguments")) or {}
        if tool:
            break
    return (tool, args if isinstance(args, dict) else {}, result) if tool else None
