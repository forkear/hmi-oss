"""Panel "Sistema": estado de Hermes, tareas programadas, configuración (solo lectura),
reinicio del gateway y velocidad de los modelos."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time

import httpx

from .i18n import T
from .config import _hermes_env, settings

log = logging.getLogger("hmi.system")

HERMES_DIR = settings.hermes_home
_SECRET_KEY = re.compile(r"(key|token|secret|passw|credential|auth)", re.I)
SPEED_PROMPT = ("Contá en unas 120 palabras, en español, cómo funciona un faro. "
                "Texto corrido, sin listas.")


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=settings.hermes_url, timeout=10,
                             headers={"Authorization": f"Bearer {settings.hermes_key}"})


def _load_config() -> dict:
    import yaml
    try:
        return yaml.safe_load((HERMES_DIR / "config.yaml").read_text()) or {}
    except (OSError, yaml.YAMLError) as e:
        log.warning("no pude leer la configuración de Hermes: %s", e)
        return {}


def _resolve(value: str) -> str:
    if isinstance(value, str) and value.startswith("${") and value.endswith("}"):
        return os.environ.get(value[2:-1]) or _hermes_env().get(value[2:-1], "")
    return value or ""


def redact(obj, key: str = ""):
    """Copia de la configuración sin secretos (las referencias ${VAR} se muestran tal cual)."""
    if isinstance(obj, dict):
        return {k: redact(v, str(k)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact(v, key) for v in obj]
    if obj and _SECRET_KEY.search(key) and not (isinstance(obj, (bool, int, float))):
        text = str(obj)
        return text if text.startswith("${") else "•••"
    return obj


def config_text() -> str:
    import yaml
    cfg = redact(_load_config())
    return yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False, width=100)


def models() -> dict[str, dict]:
    """El modelo principal, el de Hermes."""
    cfg = _load_config()
    m = cfg.get("model") or {}
    out = {}
    if m.get("base_url") and m.get("default"):
        out["main"] = {"label": "Principal", "url": str(m["base_url"]).rstrip("/"), "model": str(m["default"]),
                       "key": _resolve(str(m.get("api_key") or ""))}
    return out


def all_models() -> dict[str, dict]:
    """Los que se pueden medir: el principal y, si es otro, el que mira las fotos. Consulta los servidores: en un hilo."""
    from . import eyes
    from .nodes import norm_url
    out, v = models(), eyes.resolve()
    main = out.get("main")
    if v and not (main and main["model"] == v["model"] and norm_url(main["url"]) == norm_url(v["url"])):
        out["vision"] = {"label": T("Visión"), **v}
    return out


async def status() -> dict:
    """Estado de Hermes + tareas programadas, resumido para la app."""
    from . import machine
    out: dict = {"ok": False, "machine": machine.status()}
    async with _client() as c:
        try:
            r = await c.get("/health/detailed")
            d = r.json() if r.status_code == 200 else {}
        except (httpx.HTTPError, ValueError) as e:
            out["error"] = T("Hermes no responde ({0})", type(e).__name__)
            return out
        try:
            jr = await c.get("/api/jobs")
            jobs_raw = jr.json() if jr.status_code == 200 else []
        except (httpx.HTTPError, ValueError):
            jobs_raw = []
    checks = (d.get("readiness") or {}).get("checks") or {}
    disk = checks.get("disk") or {}
    out.update(
        ok=d.get("status") == "ok",
        version=d.get("version"),
        gateway=d.get("gateway_state"),
        platforms={k: v.get("state") for k, v in (d.get("platforms") or {}).items()},
        disk={"used": disk.get("used_percent"), "free_gb": round((disk.get("free_bytes") or 0) / 1e9, 1)},
        checks={k: v.get("status") for k, v in checks.items()},
        model=(_load_config().get("model") or {}).get("default"),
        jobs=[_job(j) for j in (jobs_raw if isinstance(jobs_raw, list)
                                else jobs_raw.get("jobs") or jobs_raw.get("data") or [])],
    )
    return out


def _job(j: dict) -> dict:
    sched = j.get("schedule")
    return {"id": j.get("id"), "name": j.get("name") or j.get("id"),
            "schedule": sched.get("display") if isinstance(sched, dict) else sched,
            "enabled": bool(j.get("enabled", True)), "state": j.get("state"),
            "next": j.get("next_run_at"), "last": j.get("last_run_at"),
            "deliver": j.get("deliver"), "last_status": j.get("last_status")}


async def job_action(job_id: str, action: str) -> bool:
    if action not in ("run", "pause", "resume") or not re.fullmatch(r"[\w.:-]{1,120}", job_id or ""):
        return False
    async with _client() as c:
        try:
            r = await c.post(f"/api/jobs/{job_id}/{action}", timeout=20)
        except httpx.HTTPError as e:
            log.warning("tarea %s %s: %s", job_id, action, e)
            return False
    log.info("tarea %s: %s → %s", job_id, action, r.status_code)
    return r.status_code in (200, 201, 202)


async def restart_gateway() -> tuple[bool, str]:
    import shlex
    proc = await asyncio.create_subprocess_exec(
        *shlex.split(settings.hermes_restart), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    out, _ = await proc.communicate()
    msg = out.decode(errors="replace").strip()
    log.warning("reinicio del gateway de Hermes pedido desde la app: código %s %s", proc.returncode, msg)
    return proc.returncode == 0, msg[:300]


async def speed_test(target: str) -> dict:
    """Mide un modelo directo (sin Hermes): tiempo hasta el primer token y tokens por segundo."""
    m = (await asyncio.to_thread(all_models)).get(target)
    if not m:
        return {"target": target, "error": T("modelo desconocido")}
    headers = {"Authorization": f"Bearer {m['key']}"} if m["key"] else {}
    body = {"model": m["model"], "stream": True, "max_tokens": 300, "temperature": 0.3,
            "stream_options": {"include_usage": True},
            "messages": [{"role": "user", "content": SPEED_PROMPT}]}
    try:
        return await _measure(target, m, headers, body)
    except _Retry:   # hay servidores (LM Studio) que no aceptan stream_options
        body.pop("stream_options")
        return await _measure(target, m, headers, body)


class _Retry(Exception):
    pass


async def _measure(target: str, m: dict, headers: dict, body: dict) -> dict:
    t0 = time.monotonic()
    first = None
    chunks = 0
    usage = None
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(connect=5, read=120, write=10, pool=5)) as c:
            async with c.stream("POST", f"{m['url']}/chat/completions", json=body, headers=headers) as r:
                if r.status_code == 400 and "stream_options" in body:
                    raise _Retry
                if r.status_code != 200:
                    raw = (await r.aread()).decode(errors="replace")
                    try:
                        detail = (json.loads(raw).get("error") or {}).get("message") or raw
                    except (ValueError, AttributeError):
                        detail = raw
                    return {"target": target, "label": m["label"], "error": f"HTTP {r.status_code}: {detail[:160]}"}
                async for line in r.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    raw = line[5:].strip()
                    if raw == "[DONE]":
                        break
                    try:
                        d = json.loads(raw)
                    except ValueError:
                        continue
                    if d.get("usage"):
                        usage = d["usage"]
                    for ch in d.get("choices") or []:
                        delta = ch.get("delta") or {}
                        if delta.get("content") or delta.get("reasoning_content") or delta.get("reasoning"):
                            chunks += 1
                            if first is None:
                                first = time.monotonic()
    except httpx.HTTPError as e:
        return {"target": target, "label": m["label"], "error": T("sin conexión ({0})", type(e).__name__)}
    end = time.monotonic()
    tokens = (usage or {}).get("completion_tokens") or chunks
    gen = end - (first or end)
    return {"target": target, "label": m["label"], "model": m["model"],
            "ttft": round((first or end) - t0, 2), "tokens": tokens,
            "tps": round(tokens / gen, 1) if gen > 0.05 else None,
            "total": round(end - t0, 2), "estimated": not usage}
