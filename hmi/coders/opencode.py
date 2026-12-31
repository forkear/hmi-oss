"""OpenCode, el programador de siempre. Cómo se lo llama y se lee su respuesta está en opencode_bridge.py; sus pasos, en live.py."""

from __future__ import annotations

import json
from pathlib import Path

from . import Coder, Run


class OpenCode(Coder):
    id, label, url = "opencode", "OpenCode", "https://opencode.ai"
    command = "opencode"
    can = frozenset({"tools", "skills", "plan", "effort", "online"})

    def available(self) -> bool:
        from ..team import opencode_available
        return opencode_available()

    def setup(self, workdir, key, *, thinks=None, skilled=None):
        from .. import sandbox
        from ..worker import run_config
        extra = {**(thinks or {}), **(skilled or {})}
        if sandbox.enabled():
            return run_config(workdir, key, extra)[0]
        return {"OPENCODE_CONFIG_CONTENT": json.dumps(extra)}

    def run(self, r: Run) -> dict:
        from .. import opencode_bridge
        return opencode_bridge.run_opencode(r.workdir, r.model, r.message, session=r.session, title=r.title, timeout=r.timeout,
                                            agent="plan" if r.read_only else "", name=r.name, extra_env=r.env, variant=r.variant,
                                            give_up=r.give_up, read=r.read)

    def steps(self, workspace, since, after):
        from .. import live
        return live.opencode_steps(workspace, since, after)

    def last(self, workspace):
        from .. import pulse
        return pulse._opencode_last(workspace)


def for_person(user: str, secrets: bool) -> tuple[list[str], dict]:
    """Para usarlo a mano en la terminal: (lo que se monta, el entorno). Sus charlas van aparte de las de los agentes. Sin `secrets`,
    solo los servidores sin clave y los modelos gratis: en la terminal se puede leer todo lo que hay adentro."""
    import json
    from .. import sandbox
    from ..auth import _write_private
    from ..context_limits import team_opencode_config
    from ..team import opencode_auth_path
    data = sandbox._state("opencode-chat", sandbox.safe_name(user))
    src = team_opencode_config()
    try:
        cfg = json.loads(src.read_text()) if src else {}
    except (OSError, ValueError):
        cfg = {}
    if not secrets:
        cfg = {"provider": {pid: p for pid, p in (cfg.get("provider") or {}).items()
                            if isinstance(p, dict) and set(p.get("options") or {}) <= {"baseURL"}},
               **({"model": cfg["model"]} if cfg.get("model") else {})}
        if (cfg.get("model") or "").split("/")[0] not in {"opencode", *cfg["provider"]}:
            cfg.pop("model", None)
    mine = data.parent / f"{data.name}.json"
    _write_private(mine, cfg)
    mounts = sandbox.opencode_mounts(own=(data, mine))
    auth = opencode_auth_path()
    if secrets and auth.is_file():
        mounts += ["-v", f"{auth}:{Path.home()}/.local/share/opencode/auth.json:ro"]
    return mounts, {"OPENCODE_DISABLE_AUTOUPDATE": "1"}


if __name__ == "__main__":                            # deploy/opencode: lo que se monta y el entorno, para usarlo desde la computadora
    mounts_, env_ = for_person("esta-computadora", True)
    for m in mounts_[1::2]:
        print(f"VER={m}")
    for k, v in env_.items():
        print(f"ENTORNO={k}={v}")
