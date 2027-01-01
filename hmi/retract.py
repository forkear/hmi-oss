"""Cuando el agente principal dice que hizo algo y no usó ninguna herramienta, esa respuesta se saca de la charla que él lee.

Si queda, la copia: después de una respuesta fingida las siguientes también lo son, aunque se le avise. Se saca igual que lo hace Hermes
(`deactivate_message`: active = 0, la fila no se borra) y Hermes relee la charla en cada mensaje. Lo que pidió la persona queda todo.
"""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

from .mood import stages

log = logging.getLogger("hmi")


def pretended(db: Path, session_id: str, sure: bool = False) -> int:
    """Saca las respuestas fingidas de esta charla. Devuelve cuántas. `sure`: solo las que fingieron una acción entre corchetes, de cuando
    se le pedían etiquetas (antes de cada mensaje: «ya creé el proyecto» a secas puede ser cierto, de un rato antes)."""
    from .conversations import clean_user_text
    from .turn import _FAKED, acts, empty_promise
    if not db.is_file():
        return 0
    try:
        c = sqlite3.connect(db, timeout=5)
    except sqlite3.Error:
        return 0
    try:
        rows = c.execute("SELECT id, role, content, tool_calls, tool_name FROM messages WHERE session_id = ? AND active = 1 ORDER BY id",
                         (session_id,)).fetchall()
        out, asked, tools, said = [], "", False, []

        def close() -> None:
            text = "\n".join(t for _, t in said)
            fake = stages(text)
            if said and not (sure and not any(_FAKED.search(f) for f in fake)) and empty_promise(asked, text, tools, fake):
                out.extend(i for i, _ in said)
        for i, role, content, calls, tool in rows:
            content = content if isinstance(content, str) else ""
            if role == "user":
                close()
                asked, tools, said = clean_user_text(content), False, []
            elif role == "tool":
                tools = tools or acts(tool or "", asked)
            elif role == "assistant" and not calls and content:
                said.append((i, content))
        close()
        with c:
            c.executemany("UPDATE messages SET active = 0 WHERE id = ? AND session_id = ?", [(i, session_id) for i in out])
        return len(out)
    except sqlite3.Error as e:                      # otra versión de Hermes: se le pide igual, con la charla como está
        log.warning("no pude sacar las respuestas fingidas: %s", e)
        return 0
    finally:
        c.close()
