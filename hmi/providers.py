"""Los servicios de modelos en internet que HMI conoce: con elegir el nombre y pegar la clave alcanza.

La clave se guarda una sola vez, donde la lee OpenCode (team.add_account). Con ella el servicio sirve para programar y
también para el agente principal. Nunca se usa solo: lo que va a internet lo elige una persona (nodes.online aparte de
nodes.listing).

Se les habla con el formato de OpenAI, que todos aceptan, pero cada uno tiene sus vueltas: `ask` arma el pedido. Con Claude,
el agente principal (Hermes) usa su formato propio, que guarda en caché lo repetido y sale más barato.
"""

from __future__ import annotations

import re

import httpx

# url: dónde se le pregunta · keys: la página donde se crea la clave · check: si la lista de modelos es pública, dónde se prueba la clave
KNOWN: dict[str, dict] = {
    "anthropic": {"name": "Anthropic (Claude)", "url": "https://api.anthropic.com/v1", "keys": "https://platform.claude.com/keys/api-keys"},
    "openai": {"name": "OpenAI (GPT)", "url": "https://api.openai.com/v1", "keys": "https://platform.openai.com/api-keys"},
    "google": {"name": "Google (Gemini)", "url": "https://generativelanguage.googleapis.com/v1beta/openai", "keys": "https://aistudio.google.com/apikey"},
    "openrouter": {"name": "OpenRouter", "url": "https://openrouter.ai/api/v1", "keys": "https://openrouter.ai/keys", "check": "https://openrouter.ai/api/v1/key"},
    "deepseek": {"name": "DeepSeek", "url": "https://api.deepseek.com/v1", "keys": "https://platform.deepseek.com/api_keys"},
    "mistral": {"name": "Mistral", "url": "https://api.mistral.ai/v1", "keys": "https://console.mistral.ai/api-keys"},
    "groq": {"name": "Groq", "url": "https://api.groq.com/openai/v1", "keys": "https://console.groq.com/keys"},
    "xai": {"name": "xAI (Grok)", "url": "https://api.x.ai/v1", "keys": "https://console.x.ai"},
    "opencode": {"name": "OpenCode Zen", "url": "https://opencode.ai/zen/v1", "keys": "https://opencode.ai/zen", "code_only": True},
}
_BY_URL = {p["url"]: pid for pid, p in KNOWN.items()}
ROOM = 4000                     # casi todos piensan antes de contestar, y eso sale del mismo tope
# lo que no conversa por escrito: imágenes, audio, video, buscadores, moderación y modelos viejos de completar
_NOT_TEXT = re.compile(r"embed|rerank|whisper|tts|image|audio|realtime|transcri|moderation|dall-e|sora|veo|imagen|lyria|live|translate|ocr|guard|"
                       r"computer-use|deep-research|babbage|davinci|instruct|customtools|robotics|aqa|search-api", re.I)


def of(url: str) -> str:
    """Qué servicio es esa dirección ("" = ninguno de estos)."""
    return _BY_URL.get((url or "").strip().rstrip("/"), "")


def headers(url: str, key: str) -> dict[str, str]:
    """Para pedirle la lista de modelos. Anthropic la da solo con su propio encabezado."""
    if not key:
        return {}
    return {"x-api-key": key, "anthropic-version": "2023-06-01"} if of(url) == "anthropic" else {"Authorization": f"Bearer {key}"}


def ask(url: str, body: dict) -> dict:
    """El mismo pedido, como lo acepta ese servicio. Los modelos nuevos rechazan la temperatura, y ninguno conoce los ajustes
    de un servidor de la casa."""
    pid = of(url)
    if not pid:
        return body
    out = {k: v for k, v in body.items() if k not in ("temperature", "top_p", "chat_template_kwargs")}
    if "max_tokens" in out:
        out["max_completion_tokens" if pid == "openai" else "max_tokens"] = max(int(out.pop("max_tokens")), ROOM)
    return out


def check(pid: str, key: str) -> tuple[str, list[str], dict]:
    """Prueba la clave de verdad: (qué pasó, modelos, lo que se sabe de cada uno). "" = sirve; "clave" = no la acepta; "red" = no contestó."""
    p = KNOWN[pid]
    try:
        with httpx.Client(timeout=httpx.Timeout(15, connect=6), headers=headers(p["url"], key)) as c:
            if p.get("check") and (r := c.get(p["check"])).status_code in (401, 403):
                return "clave", [], {}
            r = c.get(f"{p['url']}/models", params={"limit": 1000} if pid == "anthropic" else {})
        if r.status_code in (401, 403) or (pid == "google" and r.status_code == 400):
            return "clave", [], {}
        if r.status_code != 200:
            return "red", [], {}
        return "", *models(pid, r.json())
    except (httpx.HTTPError, ValueError, AttributeError):
        return "red", [], {}


def closest(want: str, have: list[str]) -> str:
    """Ese modelo, o si OpenCode todavía no lo conoce (salió hace poco), el más nuevo de su misma familia."""
    if want in have:
        return want
    family = re.split(r"-\d", want)[0]
    version = lambda m: [int(n) for n in re.findall(r"\d+", m[len(family):]) if len(n) < 4]          # noqa: E731 — sin las fechas
    same = [m for m in have if re.fullmatch(re.escape(family) + r"(-[\d.]+)+", m)]
    return max(same, key=version, default="")


def models(pid: str, payload: dict) -> tuple[list[str], dict[str, dict]]:
    """Los que conversan, del más nuevo al más viejo, y lo que el servicio dice de cada uno."""
    out, info = [], {}
    rows = [m for m in payload.get("data") or [] if isinstance(m, dict) and m.get("id")]
    if pid != "anthropic":                                    # Anthropic ya los manda en ese orden
        rows.sort(key=lambda m: -(m.get("created") or 0) if isinstance(m.get("created"), (int, float)) else 0)
    for m in rows:
        mid = str(m["id"]).removeprefix("models/")
        can = m.get("capabilities") if isinstance(m.get("capabilities"), dict) else {}
        i: dict = {"chat": True}
        if pid == "anthropic":
            i.update(label=str(m.get("display_name") or ""), context=m.get("max_input_tokens") or None, tools=True,
                     vision=bool((can.get("image_input") or {}).get("supported")))
        elif pid == "openrouter":
            takes = m.get("supported_parameters")
            if isinstance(takes, list) and "tools" not in takes:
                continue
            i.update(label=str(m.get("name") or ""), context=m.get("context_length") or None, tools=True if takes else None,
                     vision="image" in ((m.get("architecture") or {}).get("input_modalities") or []))
        elif pid == "mistral" and can:
            if can.get("completion_chat") is False:
                continue
            i.update(tools=can.get("function_calling"), vision=bool(can.get("vision")), context=m.get("max_context_length") or None)
        elif pid in ("openai", "google", "xai"):
            i["vision"] = not re.search(r"gpt-3|o1-mini|o3-mini|code", mid)
        if _NOT_TEXT.search(mid) or mid in info:
            continue
        info[mid] = i
        out.append(mid)
    return out[:400], info
