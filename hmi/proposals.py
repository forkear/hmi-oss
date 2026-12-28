"""Equilibrio de las propuestas de las reuniones: de qué tipo es cada una, si es una revisión o auditoría, si se
parece a otra (o a una tarea reciente) y cuántas revisiones caben.

Por qué: con dos agentes que revisan (seguridad, calidad) y uno que programa, las reuniones proponían sobre todo
auditar, y cada auditoría traía arreglos y re-auditorías. En un proyecto de prueba, de 26 tareas solo un tercio fue
producto. Reglas:
  - Como máximo UNA propuesta de revisión o auditoría por reunión (dos si el rumbo lo pide en sus prioridades), y
    ninguna si desde la reunión anterior no hubo código nuevo que revisar.
  - Cada propuesta dice su tipo (funcionalidad, calidad o seguridad) y a qué prioridad del rumbo sirve.
  - Las parecidas a otra propuesta de la misma reunión o a una tarea reciente quedan marcadas.
"""

from __future__ import annotations

import re
import time
import unicodedata

KINDS = {"feature": "Funcionalidad", "quality": "Calidad", "security": "Seguridad"}
_LLM_KINDS = {"funcionalidad": "feature", "feature": "feature", "functionality": "feature", "producto": "feature", "calidad": "quality",
              "quality": "quality", "seguridad": "security", "security": "security"}

_SECURITY = re.compile(r"segur|auditor|ssrf|xss|csrf|inyecci|vulnerab|cve|cwe|secreto|sanitiz|\bsri\b|integridad|"
                       r"permis|autentic|token|cifr|encript|hardening|endurec|"
                       r"secur|\bsecrets?\b|injection|permission|authenti|encrypt|integrity|sanitis", re.I)
_QUALITY = re.compile(r"\btests?\b|\bsuite\b|prueba|refactor|higiene|lint|regresi|cobertura|calidad|contrato|"
                      r"testing|regression|coverage|\bquality\b", re.I)
# calidad por cómo empieza: documentar, actualizar notas, ordenar, limpiar…
_QUALITY_START = re.compile(r"\s*(?:document|actualizar (?:notas|readme|la documentaci)|ordenar|limpiar|depurar|"
                            r"refrescar|verificar|cerrar hallazgos|update (?:notas|the notes|readme|the readme|the doc)|"
                            r"tidy|clean ?up|debug|refresh the|verify|close (?:the )?findings)", re.I)
# una propuesta de revisión o auditoría (leer y opinar, no construir): por cómo empieza el título
_REVIEW = re.compile(r"\s*(?:re-?)?(?:revis|audit|anali|análisis|inventari|evalu|diagnostic|inspecci|relev|"
                     r"verificar (?:que|el|la|los|las)|confirmar|"
                     r"review(?:ing)?\b(?! (?:page|form|section|list|component|card|system))|analy[sz]e|assess|inspect|"
                     r"verify (?:that|the)|confirm (?:that|the))", re.I)
_REVIEW_ASKED = re.compile(r"segur|auditor|revis|calidad|secur|audit|review|quality", re.I)


def classify(title: str, body: str = "", hint: str = "") -> str:
    """feature · quality · security. Las palabras del título y el pedido mandan; lo que dijo el agente desempata
    (los modelos tienden a llamar "funcionalidad" a una auditoría)."""
    title = title or ""
    text = f"{title} {body[:400]}"
    if _QUALITY_START.match(title) and not _SECURITY.search(re.sub(r"auditor\w*", "", title)):
        return "quality"                                   # "Actualizar NOTAS.md … de la auditoría": es de calidad
    if _SECURITY.search(title) or (_REVIEW.match(title) and _SECURITY.search(text)):
        return "security"
    if _REVIEW.match(title) or _QUALITY.search(title):
        return "quality"                                   # revisar / auditar algo que no es de seguridad
    return _LLM_KINDS.get((hint or "").strip().lower(), "feature")


def together(proposals: list[dict], p: dict, fresh: bool) -> tuple[str, str]:
    """(tarea que va antes, aviso para el pedido) de una propuesta que se aprueba junto con otras de su reunión. Sin esto, en un
    proyecto vacío cada agente empezaba de cero: uno sumaba el Makefile y, como no había programa, también lo escribía."""
    others = [x for x in proposals if x is not p and x.get("status") != "discarded"]
    mine = [x for x in others if x.get("task") and x.get("status") == "approved"]
    before = mine[-1]["task"] if fresh and mine else ""
    if fresh and mine and all(x.get("at") for x in mine):
        before = max(mine, key=lambda x: x["at"])["task"]
    if not others:
        return before, ""
    lines = "\n".join(f"- «{x['title']}» ({'la hace ' + str(x.get('agent') or x.get('by')) if x.get('task') else 'todavía sin aprobar'})" for x in others[:8])
    return before, ("\n\nEn la misma reunión se propuso también:\n" + lines + "\nEso va aparte: no lo hagas en esta tarea, y si ya está hecho, trabajá sobre eso. "
                    "Si lo tuyo necesita algo de la lista que todavía no existe, hacé solo lo mínimo para que lo tuyo funcione y decilo en tu resumen.")


def is_review(title: str) -> bool:
    return bool(_REVIEW.match(title or ""))


def review_quota(rumbo: dict | None) -> int:
    """Revisiones o auditorías que caben en una reunión: 1, o 2 si el rumbo las pide en sus prioridades."""
    return 2 if _REVIEW_ASKED.search(str((rumbo or {}).get("prioridades") or "")) else 1


def has_priorities(rumbo: dict | None) -> bool:
    return bool(str((rumbo or {}).get("prioridades") or "").strip())


# ---------------------------------------------------------------- parecidas

_STOP = set("a al con de del el en la las lo los para por que se sin su sus un una y o e u al the of to and in on for "
            "agregar crear hacer mejorar nuevo nueva nuevos nuevas implementar usar "
            "add create make improve new implement use with from by".split())


def _words(text: str) -> set[str]:
    t = unicodedata.normalize("NFKD", (text or "").lower()).encode("ascii", "ignore").decode()
    return {w[:6] for w in re.findall(r"[a-z0-9]+", t) if len(w) > 2 and w not in _STOP}


def likeness(a: str, b: str) -> float:
    """Parecido entre dos títulos (0 a 1): palabras en común sobre las del más corto (con raíz de 6 letras)."""
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return 0.0
    return len(wa & wb) / min(len(wa), len(wb))


SIMILAR = 0.6


def similar_to(title: str, candidates: list[dict]) -> dict | None:
    """La más parecida entre candidates ({"title", "where", "id"?}) si pasa el umbral, con su parecido."""
    best = None
    for c in candidates:
        s = likeness(title, c.get("title") or "")
        if s >= SIMILAR and (best is None or s > best["score"]):
            best = {**c, "score": round(s, 2)}
    return best


SAME = 0.8


def same_task(title: str, tasks: list[dict], days: int = 7) -> dict | None:
    """La tarea del proyecto que ya hace (o hizo hace poco) eso mismo. Más estricto que similar_to: no solo avisa, evita
    crear otra. Los números tienen que coincidir: «Nivel 2» no es «Nivel 3»."""
    words, numbers = _words(title), re.findall(r"\d+", title or "")
    for t in tasks:
        other = _words(t.get("title") or "")
        if t.get("status") == "archived" or not words or not other or re.findall(r"\d+", t.get("title") or "") != numbers:
            continue
        if t.get("status") == "done" and (t.get("completed") or 0) < time.time() - days * 86400:
            continue
        if len(words & other) / len(words | other) >= SAME:
            return t
    return None


def new_code_since(history: list[dict], since: float, analysis_title=None) -> bool:
    """¿Hubo código nuevo para revisar? Commits del proyecto posteriores a la reunión anterior que no vengan de una
    tarea de revisión. Sin reunión anterior, sí."""
    if not since:
        return True
    check = analysis_title or is_review
    for c in history or []:
        if (c.get("ts") or 0) <= since:
            continue
        subject = re.sub(r"^t_[0-9a-f]+:\s*", "", c.get("subject") or "")
        if not check(subject):
            return True
    return False
