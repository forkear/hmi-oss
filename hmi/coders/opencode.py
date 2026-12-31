"""OpenCode, el programador de siempre. Cómo se lo llama y se lee su respuesta está en opencode_bridge.py; sus pasos, en live.py."""

from __future__ import annotations

import json

from . import Coder, Run


class OpenCode(Coder):
    id, label, url = "opencode", "OpenCode", "https://opencode.ai"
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
