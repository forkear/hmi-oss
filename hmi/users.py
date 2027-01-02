"""Usuarios, roles y permisos. Los permisos los controla el sistema (cada mensaje de la app se revisa acá antes de
hacer nada), no el agente: a un modelo se lo puede convencer, a esta tabla no.

    Dueño        todo: ajustes, servidores de modelos, altas y bajas de agentes y de usuarios, el sistema
    Líder        rumbo de los proyectos, reuniones, aprobar o rechazar trabajo, asignar y ordenar tareas
    Desarrollador  hablar con el agente principal, pedir tareas, comentar, ver los proyectos y sus vistas previas
    Observador   solo mirar

Todos le hablan al mismo agente principal (una sola memoria: el "CEO" del equipo), cada uno en su propia charla.
Usuarios en `data/users.json` (contraseñas con scrypt, como auth.py; el doble factor, en twofactor.py).
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import re
import secrets
import threading
import time
from pathlib import Path

from .i18n import T
from .auth import _SCRYPT, _write_private
from . import twofactor

ROLES = {"dueno": "Dueño", "lider": "Líder", "dev": "Desarrollador", "observador": "Observador"}
RANK = {"observador": 0, "dev": 1, "lider": 2, "dueno": 3}
NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{1,30}$")

# Lo mínimo que hace falta para cada mensaje de la app. Lo que no está acá es solo del Dueño.
VIEW = {
    "hello", "ping", "sessions", "open_session", "team", "team_watch", "team_queue",
    "team_project_detail", "team_task_detail", "team_context", "nodes", "node_check", "opencode", "services", "usage", "team_stats", "model_log", "agent_effort",
    "voices", "skills", "skill_view", "styles", "styles_web", "help", "settings", "system", "versions", "pulse_watch", "project_tree", "project_file", "project_diff",
    "preview_open", "preview_logs", "memory_graph", "memory_search", "memory_traces", "memory_start",
    "tfa_begin", "tfa_on", "tfa_off", "meeting_get", "meeting_listen", "meeting_quiet", "meeting_minutes", "meeting_view", "meeting_say", "users", "ui_lang", "me_password", "me_start", "me_note_forget", "mcp_key_new", "mcp_key_revoke", "push_key", "push_subscribe", "push_unsubscribe",
    "casa", "casa_open", "project_ai",
}
DEV = {
    "chat", "audio", "speak", "stop", "voice", "new_session", "rename_session", "delete_session", "resume_session",
    "summarize_session", "clear_session", "delete_inactive", "task_draft", "team_task", "know", "know_find", "know_state", "timed", "timed_set",
    "voice_demo", "speech_lang", "approve", "approved", "retry", "preview_start", "preview_stop", "project_photo", "opencode_test", "opencode_probe", "team_notify",
    "model_test", "term_open", "term_in", "term_run", "term_stop", "term_size", "term_leave", "term_reset", "term_list",
}
LEAD = {
    "know_set",
    "skill_project", "skill_analyze",
    "team_project", "import_options", "import_clone", "import_key", "import_check", "project_draft", "team_request", "project_rumbo_set", "rumbo_draft", "team_project_action", "team_assign", "review", "fix", "no_verdict",
    "meeting_start", "meeting_stop", "meeting_close", "meeting_proposal", "meeting_decide", "meeting_voice", "meeting_schedule",
    "lang_install", "guideline", "guideline_set", "guideline_draft", "meeting_schedule_draft", "meeting_schedule_set", "meeting_forget", "agent_voice", "agent_opencode", "agent_coder", "agent_effort_set",
    "casa_do", "casa_share",
}


# Mensajes cuyo permiso depende de la acción: comentar o pedir cambios a una tarea es de cualquier Desarrollador;
# aprobar, pausar, detener o eliminar, de un Líder.
ACTIONS = {"team_task": ({"comment", "followup"}, "dev", "lider")}


def required(kind: str, action: str = "") -> str:
    if kind in ACTIONS:
        light, low, high = ACTIONS[kind]
        return low if not action or action in light else high
    if kind in VIEW:
        return "observador"
    if kind in DEV:
        return "dev"
    if kind in LEAD:
        return "lider"
    return "dueno"


def allowed(role: str, kind: str, action: str = "") -> bool:
    return RANK.get(role, -1) >= RANK[required(kind, action)]


def table() -> dict:
    """Lo que la app necesita para ocultar lo que el rol no puede (el servidor igual lo frena)."""
    from . import terminal
    return {"terminal": terminal.who(), "rank": RANK, "view": sorted(VIEW), "dev": sorted(DEV), "lead": sorted(LEAD),
            "actions": {k: {"light": sorted(v[0]), "low": v[1], "high": v[2]} for k, v in ACTIONS.items()}}


class UserError(Exception):
    pass


class UserStore:
    def __init__(self, path: Path):
        self.path = path

    _cache: tuple[tuple, dict] = ((), {})
    _threads = threading.RLock()

    @property
    @contextlib.contextmanager
    def _lock(self):
        """Altas y cambios de a uno (cada uno lee, cambia y guarda el archivo), también con los de `./hmictl doble-factor`."""
        with self._threads:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path.with_suffix(".lock"), "w") as f:
                fcntl.flock(f, fcntl.LOCK_EX)
                yield

    def _load(self) -> dict:
        try:
            st = self.path.stat()
        except OSError:
            return {}
        mtime = (st.st_mtime_ns, st.st_size, st.st_ino)
        if self._cache[0] != mtime:
            try:
                data = json.loads(self.path.read_text())
                if not isinstance(data, dict):
                    raise ValueError(T("no es un objeto"))
            except (OSError, ValueError) as e:
                # nunca tomarlo como "no hay cuentas": se guardaría encima y se perderían todas
                raise UserError(T("el archivo de cuentas está dañado ({0}); hay una copia en {1}.bak", e, self.path.name)) from None
            self._cache = (mtime, data)
        return json.loads(json.dumps(self._cache[1]))          # copia: quien la cambia no toca la memoria

    def _save(self, data: dict) -> None:
        if self.path.exists():                                  # copia de lo anterior, por las dudas
            _write_private(self.path.with_suffix(".json.bak"), json.loads(self.path.read_text()))
        _write_private(self.path, data)
        self._cache = ((), {})

    def any(self) -> bool:
        try:
            return bool(self._load())
        except UserError:
            return True                     # dañado: hay cuentas (no volver al modo de una sola contraseña)

    def get(self, username: str) -> dict | None:
        try:
            u = self._load().get(username)
        except UserError:
            return None
        return {"username": username, "name": u.get("name") or username, "role": u.get("role", "observador"),
                "lang": u.get("lang") or "", "ui_lang": u.get("ui_lang") or "",
                **({"temporary": True} if u.get("temporary") else {})} if u else None

    def listing(self) -> list[dict]:
        return [{"username": k, "name": v.get("name") or k, "role": v.get("role"), "role_label": ROLES.get(v.get("role"), "?"),
                 "two_factor": "on" if v.get("tfa") else "ask" if v.get("tfa_ask") else "", "created": v.get("created")} for k, v in sorted(self._load().items())]

    @staticmethod
    def _hash(password: str) -> dict:
        if len(password) < 8:
            raise UserError(T("la contraseña tiene que tener al menos 8 caracteres"))
        salt = secrets.token_bytes(16)
        digest = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
        return {"salt": salt.hex(), "hash": digest.hex(), **{k: v for k, v in _SCRYPT.items() if k != "maxmem"}}

    def add(self, *args, **kw) -> dict:
        with self._lock:
            return self._add(*args, **kw)

    def _add(self, username: str, password: str, role: str, name: str = "") -> dict:
        username = (username or "").strip().lower()
        if not NAME.match(username):
            raise UserError(T("usuario: 2 a 31 letras minúsculas, números, punto, guion"))
        if role not in ROLES:
            raise UserError(T("rol desconocido"))
        data = self._load()
        if username in data:
            raise UserError(T("ya existe «{0}»", username))
        data[username] = {"name": (name or username).strip()[:40], "role": role, "created": int(time.time()),
                          **self._hash(password)}
        self._save(data)
        return self.get(username)

    def set_password(self, *args, **kw) -> None:
        with self._lock:
            return self._set_password(*args, **kw)

    def _set_password(self, username: str, password: str) -> None:
        data = self._load()
        if username not in data:
            raise UserError(T("no existe ese usuario"))
        data[username].update(self._hash(password))
        data[username].pop("temporary", None)
        self._save(data)

    def start(self, username: str, name: str, password: str) -> None:
        """La primera vez: cómo se llama y su contraseña. Solo si todavía tiene la que puso el instalador: con esa ya entró."""
        with self._lock:
            data = self._load()
            if not data.get(username, {}).get("temporary"):
                raise UserError(T("esta cuenta ya tiene su contraseña: se cambia desde Más → Personas"))
            data[username].update(self._hash(password), name=" ".join(name.split())[:40] or data[username].get("name") or username)
            data[username].pop("temporary", None)
            self._save(data)

    def mark_temporary(self, username: str) -> None:
        """La puso el instalador y se vio en la pantalla de la máquina: la app pide cambiarla."""
        with self._lock:
            data = self._load()
            data[username]["temporary"] = True
            self._save(data)

    def set_lang(self, username: str, lang: str, key: str = "lang") -> None:
        """En qué idioma habla ("" = el de la instalación, "auto" = detectarlo); con key="ui_lang", en cuál ve la app."""
        with self._lock:
            data = self._load()
            if username not in data:
                raise UserError(T("no existe ese usuario"))
            data[username][key] = lang
            self._save(data)

    def set_role(self, *args, **kw) -> None:
        with self._lock:
            return self._set_role(*args, **kw)

    def _set_role(self, username: str, role: str) -> None:
        data = self._load()
        if username not in data or role not in ROLES:
            raise UserError(T("usuario o rol inválido"))
        if data[username]["role"] == "dueno" and role != "dueno" and self._owners(data) == 1:
            raise UserError(T("tiene que quedar al menos un Dueño"))
        data[username]["role"] = role
        self._save(data)

    def remove(self, *args, **kw) -> None:
        with self._lock:
            return self._remove(*args, **kw)

    def _remove(self, username: str) -> None:
        data = self._load()
        if username not in data:
            raise UserError(T("no existe ese usuario"))
        if data[username]["role"] == "dueno" and self._owners(data) == 1:
            raise UserError(T("tiene que quedar al menos un Dueño"))
        del data[username]
        self._save(data)

    # ------------------------------------------------------------ doble factor

    def two_factor(self, username: str) -> dict:
        """{"on", "ask" (la próxima vez que entre tiene que asociar su teléfono), "since", "left" (códigos de respaldo)}"""
        u = self._load().get(username) or {}
        t = u.get("tfa") or {}
        return {"on": bool(t), "ask": bool(u.get("tfa_ask")) and not t, "since": t.get("since") or 0, "left": len(t.get("backups") or [])}

    def tfa_on(self, username: str, secret: str, code: str) -> list[str]:
        """Lo activa si el código es bueno. Devuelve los códigos de respaldo: se ven esta única vez."""
        step = twofactor.matches(secret, twofactor.clean(code)) if secret else 0
        if not secret:
            raise UserError(T("esa clave venció: empezá de nuevo"))
        if not step:
            raise UserError(T("ese código no es: fijate que sea el de ahora y que el teléfono tenga bien la hora"))
        backups = twofactor.new_backups()
        with self._lock:
            data = self._load()
            if username not in data:
                raise UserError(T("no existe ese usuario"))
            if data[username].get("tfa"):
                raise UserError(T("tu cuenta ya tiene doble factor"))
            data[username]["tfa"] = {"secret": secret, "last": step, "since": int(time.time()), "backups": [twofactor.digest(b) for b in backups]}
            data[username].pop("tfa_ask", None)
            self._save(data)
        return backups

    def tfa_check(self, username: str, code: str) -> bool:
        """El código de la app, o uno de respaldo. Cada uno sirve una sola vez."""
        code = twofactor.clean(code)
        with self._lock:
            data = self._load()
            t = (data.get(username) or {}).get("tfa")
            if not t or not code:
                return False
            if step := twofactor.matches(t["secret"], code, int(t.get("last") or 0)):
                t["last"] = step
            elif (d := twofactor.digest(code)) in (t.get("backups") or []):
                t["backups"].remove(d)
            else:
                return False
            self._save(data)
        return True

    def tfa_off(self, username: str, ask: bool = False, close: bool = False) -> None:
        """`ask`: se lo pide de nuevo la próxima vez que entre. `close`: cierra lo que tenga abierto (perdió el teléfono)."""
        with self._lock:
            data = self._load()
            if username not in data:
                raise UserError(T("no existe ese usuario"))
            data[username].pop("tfa", None)
            data[username].pop("tfa_ask", None)
            if ask:
                data[username]["tfa_ask"] = True
            if close:
                data[username]["cut"] = time.time()
            self._save(data)

    def cut(self, username: str) -> float:
        """Las sesiones abiertas antes de esto ya no valen."""
        try:
            return float((self._load().get(username) or {}).get("cut") or 0)
        except UserError:
            return 0.0

    @staticmethod
    def _owners(data: dict) -> int:
        return sum(1 for v in data.values() if v.get("role") == "dueno")

    def verify(self, username: str, password: str) -> dict | None:
        try:
            u = self._load().get((username or "").strip().lower())
        except UserError:
            u = None
        if not u:
            hashlib.scrypt(password.encode(), salt=b"0" * 16, **_SCRYPT)       # mismo tiempo exista o no
            return None
        try:
            expected = bytes.fromhex(u["hash"])
            digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(u["salt"]), n=u["n"], r=u["r"], p=u["p"],
                                    maxmem=_SCRYPT["maxmem"], dklen=len(expected))
        except (KeyError, ValueError):
            return None
        return self.get(username.strip().lower()) if secrets.compare_digest(digest, expected) else None
