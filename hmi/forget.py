"""Olvidar recuerdos desde el panel "Memoria", con resguardos y papelera para deshacer.

Núcleo (MEMORY.md / USER.md de Hermes)
  Se escribe igual que Hermes (tools/memory_tool_store.py): lock exclusivo sobre "<archivo>.lock",
  releer del disco DENTRO del lock, cambiar, y reemplazo atómico (temporal + rename). Así nunca se
  pisa con una escritura del agente principal, y como Hermes también relee bajo el lock, no la "resucita".
  Se borra solo si la entrada está UNA vez y es idéntica a la que se vio (misma huella); si cambió,
  no se toca nada. Antes de guardar se verifica que el resultado sea el original menos esa entrada.

LanceDB (memoria larga)
  Se borran filas por id exacto: el recuerdo ("fact") y, si se pide, fragmentos de charlas ("turn")
  donde aparece. Las filas borradas se guardan completas (Arrow, con su vector) para restaurarlas.

Papelera
  data/memory-trash/: index.json + una copia por borrado (el .md entero de antes, o las filas
  Arrow). Se conserva TRASH_DAYS días.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import secrets
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from .i18n import T

ENTRY_DELIMITER = "\n§\n"            # el mismo de Hermes
CORE_FILES = {"memory": "MEMORY.md", "user": "USER.md"}
TRASH_DAYS = 30
TABLE = "memories"
_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


class ForgetError(Exception):
    """Algo que el usuario tiene que saber; no se cambió nada."""


# ---------------------------------------------------------------- núcleo (.md)

def parse_entries(raw: str) -> list[str]:
    """Igual que Hermes: separar por el delimitador completo, sin espacios, sin vacías."""
    return [e for e in (x.strip() for x in raw.split(ENTRY_DELIMITER)) if e]


def core_id(group: str, text: str) -> str:
    return f"core-{group}-{hashlib.sha1(text.encode()).hexdigest()[:12]}"


@contextmanager
def file_lock(path: Path):
    """Lock exclusivo sobre "<archivo>.lock", el mismo que usa Hermes."""
    lock = path.with_name(path.name + ".lock")
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(lock, flags, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def atomic_write(path: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".mem_", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        with_suppress_unlink(tmp)
        raise


def with_suppress_unlink(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


# ---------------------------------------------------------------- papelera

class Forgetter:
    def __init__(self, hermes_home: Path, trash_dir: Path) -> None:
        self.home = hermes_home
        self.trash = trash_dir

    # ---- índice de la papelera

    def _index(self) -> list[dict]:
        try:
            return json.loads((self.trash / "index.json").read_text())
        except (OSError, ValueError):
            return []

    def _save_index(self, items: list[dict]) -> None:
        self.trash.mkdir(mode=0o700, parents=True, exist_ok=True)
        atomic_write(self.trash / "index.json", json.dumps(items, ensure_ascii=False, indent=1))

    def _add(self, item: dict) -> dict:
        items = self._prune(self._index())
        items.insert(0, item)
        self._save_index(items)
        return item

    def _prune(self, items: list[dict]) -> list[dict]:
        cutoff = time.time() - TRASH_DAYS * 86400
        keep = []
        for it in items:
            if it.get("ts", 0) >= cutoff:
                keep.append(it)
            else:
                for name in it.get("files", []):
                    with_suppress_unlink(str(self.trash / name))
        return keep

    def listing(self) -> list[dict]:
        return [{k: it.get(k) for k in ("id", "ts", "type", "group", "label", "turns")}
                for it in self._prune(self._index()) if not it.get("restored")]

    # ---- núcleo

    def _core_path(self, group: str) -> Path:
        if group not in CORE_FILES:
            raise ForgetError(T("archivo de memoria desconocido"))
        return self.home / "memories" / CORE_FILES[group]

    def forget_core(self, group: str, node_id: str, label: str = "") -> dict:
        path = self._core_path(group)
        tid = _trash_id()
        with file_lock(path):
            try:
                raw = path.read_text(encoding="utf-8")
            except OSError as e:
                raise ForgetError(T("no pude leer {0}", path.name)) from e
            entries = parse_entries(raw)
            hits = [i for i, e in enumerate(entries) if core_id(group, e) == node_id]
            if len(hits) != 1:
                raise ForgetError(T("esa entrada cambió o ya no está: recargá la memoria y probá de nuevo"))
            i = hits[0]
            gone = entries[i]
            remaining = entries[:i] + entries[i + 1:]
            new_raw = ENTRY_DELIMITER.join(remaining)
            # Verificación: el archivo nuevo es exactamente el de antes menos esa entrada.
            if parse_entries(new_raw) != remaining or len(remaining) != len(entries) - 1:
                raise ForgetError(T("la verificación no dio: no se tocó nada"))
            backup = f"{tid}-{path.name}"
            self.trash.mkdir(mode=0o700, parents=True, exist_ok=True)
            atomic_write(self.trash / backup, raw)               # copia completa de antes
            atomic_write(path, new_raw)
        return self._add({"id": tid, "ts": time.time(), "type": "core", "group": group, "index": i,
                          "text": gone, "label": label or gone[:60], "files": [backup], "turns": 0})

    def add_core(self, text: str, limit: int = 2200) -> None:
        """Suma una nota a MEMORY.md, con el mismo lock y formato que Hermes."""
        text = " ".join(str(text or "").replace("§", " ").split())
        if len(text) < 3:
            raise ForgetError(T("escribí qué tiene que recordar"))
        path = self._core_path("memory")
        path.parent.mkdir(parents=True, exist_ok=True)
        with file_lock(path):
            entries = parse_entries(path.read_text(encoding="utf-8")) if path.exists() else []
            if text in entries:
                raise ForgetError(T("eso ya lo sabe"))
            full = ENTRY_DELIMITER.join([*entries, text])
            if len(full) > limit:
                raise ForgetError(T("su memoria está llena: olvidá algo que ya no sirva y probá de nuevo"))
            atomic_write(path, full)

    def _restore_core(self, item: dict) -> None:
        path = self._core_path(item["group"])
        with file_lock(path):
            try:
                raw = path.read_text(encoding="utf-8")
            except FileNotFoundError:
                raw = ""
            entries = parse_entries(raw)
            if item["text"] not in entries:
                entries.insert(min(int(item.get("index", len(entries))), len(entries)), item["text"])
                atomic_write(path, ENTRY_DELIMITER.join(entries))

    # ---- LanceDB

    def _table(self):
        import lancedb
        path = self.home / "lancedb"
        if not (path / f"{TABLE}.lance").exists():
            raise ForgetError(T("no hay memoria larga (LanceDB)"))
        return lancedb.connect(str(path)).open_table(TABLE)

    def forget_rows(self, fact_id: str | None, turn_ids: list[str], label: str = "") -> dict:
        """Borra el recuerdo `fact_id` (si se da) y los fragmentos `turn_ids`, guardándolos antes."""
        import pyarrow as pa
        import pyarrow.compute as pc
        import pyarrow.feather as feather
        ids = ([fact_id] if fact_id else []) + list(dict.fromkeys(turn_ids))
        if not ids:
            return {}
        if not all(_ID.match(x) for x in ids):
            raise ForgetError(T("identificador inválido"))
        table = self._table()
        data = table.to_arrow()
        rows = data.filter(pc.is_in(data["id"], value_set=pa.array(ids)))
        kinds = dict(zip(rows["id"].to_pylist(), rows["kind"].to_pylist()))
        if fact_id and kinds.get(fact_id) != "fact":
            raise ForgetError(T("ese recuerdo ya no está en la memoria larga"))
        if any(kinds.get(t) not in (None, "turn") for t in turn_ids):
            raise ForgetError(T("solo se pueden borrar fragmentos de charlas junto con un recuerdo"))
        found = [x for x in ids if x in kinds]
        if not found:
            raise ForgetError(T("no encontré nada para borrar"))
        tid = _trash_id()
        self.trash.mkdir(mode=0o700, parents=True, exist_ok=True)
        name = f"{tid}.arrow"
        feather.write_feather(rows, str(self.trash / name))
        before = table.count_rows()
        table.delete("id IN (" + ", ".join(f"'{x}'" for x in found) + ")")
        if table.count_rows() != before - len(found):
            raise ForgetError(T("LanceDB no borró lo esperado (revisá la papelera)"))
        return self._add({"id": tid, "ts": time.time(), "type": "rows", "fact": fact_id if fact_id in kinds else None,
                          "label": label, "files": [name], "turns": sum(kinds[x] == "turn" for x in found)})

    def _restore_rows(self, item: dict) -> None:
        import pyarrow as pa
        import pyarrow.compute as pc
        import pyarrow.feather as feather
        rows = feather.read_table(str(self.trash / item["files"][0]))
        table = self._table()
        existing = set(table.to_arrow().select(["id"])["id"].to_pylist())
        missing = rows.filter(pc.invert(pc.is_in(rows["id"], value_set=pa.array(sorted(existing) or [""]))))
        if missing.num_rows:
            table.add(missing.cast(table.schema))

    # ---- deshacer

    def restore(self, tid: str) -> dict:
        items = self._index()
        item = next((it for it in items if it.get("id") == tid and not it.get("restored")), None)
        if not item:
            raise ForgetError(T("eso ya no está en la papelera"))
        for it in item.get("parts", [item]):
            (self._restore_core if it["type"] == "core" else self._restore_rows)(it)
        item["restored"] = time.time()
        self._save_index(items)
        return item

    def combine(self, items: list[dict], label: str) -> dict:
        """Un solo elemento de papelera para un "olvidar" que tocó el .md y LanceDB a la vez."""
        items = [it for it in items if it]
        if len(items) == 1:
            return items[0]
        index = self._index()
        ids = {it["id"] for it in items}
        index = [it for it in index if it.get("id") not in ids]
        combo = {"id": _trash_id(), "ts": time.time(), "type": "multi", "label": label,
                 "group": items[0].get("group"), "parts": items,
                 "files": [f for it in items for f in it.get("files", [])],
                 "turns": sum(it.get("turns", 0) for it in items)}
        index.insert(0, combo)
        self._save_index(index)
        return combo


def _trash_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)
