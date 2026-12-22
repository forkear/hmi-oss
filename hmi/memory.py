"""Memoria de Hermes como grafo 3D, para verla en la HMI (solo lectura).

Dos fuentes:
  núcleo    MEMORY.md / USER.md de Hermes: entradas separadas por "§", siempre cargadas.
  LanceDB   recuerdos ("fact") del plugin de memoria larga, cada uno con su vector.

Las entradas del núcleo no tienen vector: se calculan con el mismo servicio de embeddings que usa
LanceDB, así todo queda en el mismo espacio. Las posiciones salen de reducir los vectores a 3D (PCA)
y las aristas unen cada recuerdo con sus vecinos más parecidos. Nada sale de la máquina.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime
from pathlib import Path

import httpx
import numpy as np

from .i18n import T
from .config import settings
from .forget import core_id, parse_entries
from .monitor import redact

log = logging.getLogger("hmi.memory")

CORE_FILES = (("memory", "MEMORY.md"), ("user", "USER.md"))
TABLE = "memories"
MAX_FACTS = 2000          # tope de nodos: con más, el grafo deja de leerse en un teléfono
MAX_TEXT = 1500
NEIGHBORS = 3             # aristas por nodo, como máximo, hacia sus vecinos más parecidos
# Con este modelo hasta textos sin relación dan ~0.4 de coseno: los umbrales son relativos a cada grafo.
LINK_PERCENTILE = 85      # una arista extra solo si está en el 15% de pares más parecidos
MIN_LINK = 0.45           # piso absoluto; el vecino más parecido de cada nodo siempre se une si lo supera
HIT_FLOOR = 0.45          # una búsqueda ilumina nodos con coseno ≥ max(piso, 85% del mejor)
HIT_RATIO = 0.85
TRACE_SIM = 0.72          # un fragmento de charla "habla de" un recuerdo desde este coseno


class MemoryUnavailable(Exception):
    """Algo que el usuario tiene que saber (sin LanceDB, sin servicio de embeddings…)."""


# ---------------------------------------------------------------- lectura

def core_entries(home: Path | None = None) -> list[dict]:
    """Entradas de MEMORY.md y USER.md, separadas exactamente como las separa Hermes."""
    home = home or settings.hermes_home
    out = []
    for group, name in CORE_FILES:
        try:
            text = (home / "memories" / name).read_text(encoding="utf-8")
        except OSError:
            continue
        for i, part in enumerate(parse_entries(text)):
            out.append({"id": core_id(group, part), "kind": "core", "group": group, "text": part, "order": i})
    return out


def _lance_table(home: Path):
    try:
        import lancedb
    except ImportError as e:
        raise MemoryUnavailable(T("falta la librería lancedb en el entorno de la HMI")) from e
    path = home / "lancedb"
    if not (path / f"{TABLE}.lance").exists():
        return None
    return lancedb.connect(str(path)).open_table(TABLE)


def _rows(table, cols: list[str]) -> list[dict]:
    """Filas con esas columnas; las que la tabla no tenga (otra versión del plugin) quedan en None."""
    data = table.to_arrow()
    have = [c for c in cols if c in data.schema.names]
    return [{c: r.get(c) for c in cols} for r in data.select(have).to_pylist()]


def lance_facts(home: Path | None = None) -> tuple[list[dict], dict]:
    """Recuerdos de LanceDB (con su vector) y un resumen de la tabla."""
    table = _lance_table(home or settings.hermes_home)
    if table is None:
        return [], {"version": 0, "turns": 0}
    cols = ["id", "kind", "content", "vector", "category", "tags", "session_id", "platform",
            "source", "created_at", "agent_workspace", "provenance_turn_ids"]
    data = _rows(table, cols)
    facts = [r for r in data if r["kind"] == "fact" and r.get("agent_workspace") in ("hermes", "", None)]
    facts.sort(key=lambda r: r.get("created_at") or datetime.min, reverse=True)
    meta = {"version": table.version, "turns": sum(r["kind"] == "turn" for r in data),
            "truncated": max(0, len(facts) - MAX_FACTS)}
    return facts[:MAX_FACTS], meta


def lance_turns(home: Path | None = None) -> list[dict]:
    """Fragmentos de charlas ("turn") de LanceDB, con su vector."""
    table = _lance_table(home or settings.hermes_home)
    if table is None:
        return []
    cols = ["id", "kind", "content", "vector", "role", "session_id", "created_at", "agent_workspace"]
    return [r for r in _rows(table, cols)
            if r["kind"] == "turn" and r.get("agent_workspace") in ("hermes", "", None)]


def signature(home: Path | None = None) -> tuple:
    """Cambia cuando cambia algo de la memoria: sirve para no recalcular el grafo de gusto."""
    home = home or settings.hermes_home
    parts = []
    for _, name in CORE_FILES:
        try:
            parts.append((home / "memories" / name).stat().st_mtime_ns)
        except OSError:
            parts.append(0)
    try:
        table = _lance_table(home)
        parts.append(table.version if table is not None else 0)
    except MemoryUnavailable:
        parts.append(-1)
    return tuple(parts)


# ---------------------------------------------------------------- embeddings

class Embedder:
    """Cliente del servicio local de embeddings (API OpenAI), con caché por texto."""

    def __init__(self) -> None:
        self._client = httpx.AsyncClient(timeout=30)
        self._cache: dict[str, list[float]] = {}

    async def embed(self, texts: list[str]) -> list[list[float]]:
        missing = [t for t in dict.fromkeys(texts) if t not in self._cache]
        for start in range(0, len(missing), 64):
            batch = missing[start:start + 64]
            try:
                r = await self._client.post(
                    f"{settings.embeddings['url']}/embeddings",
                    headers={"Authorization": f"Bearer {settings.embeddings['key'] or 'local'}"},
                    json={"model": settings.embeddings["model"], "input": batch})
                r.raise_for_status()
                vectors = [d["embedding"] for d in sorted(r.json()["data"], key=lambda d: d["index"])]
            except (httpx.HTTPError, KeyError, ValueError) as e:
                raise MemoryUnavailable(T("el servicio de embeddings no responde")) from e
            self._cache.update(zip(batch, vectors))
        return [self._cache[t] for t in texts]

    async def close(self) -> None:
        await self._client.aclose()


# ---------------------------------------------------------------- grafo

def _unit(m: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(m, axis=1, keepdims=True)
    return m / np.where(norms == 0, 1, norms)


def layout(vectors: np.ndarray) -> np.ndarray:
    """Posiciones 3D: PCA de los vectores, escalada a radio ~1 y sin nodos encimados."""
    n = len(vectors)
    if n == 0:
        return np.zeros((0, 3))
    if n == 1:
        return np.zeros((1, 3))
    x = _unit(vectors.astype(np.float64))
    x = x - x.mean(axis=0)
    _, s, vt = np.linalg.svd(x, full_matrices=False)
    k = min(3, len(s))
    pos = np.zeros((n, 3))
    pos[:, :k] = x @ vt[:k].T
    # Si hay muy pocos puntos alguna dimensión queda plana: un poco de profundidad fija (determinista).
    rng = np.random.default_rng(7)
    pos += rng.normal(0, 1e-3, pos.shape)
    pos /= max(np.abs(pos).max(), 1e-9)
    # Separar los que quedaron casi en el mismo lugar (repulsión corta, pocas pasadas).
    min_d = 0.9 / max(n, 2) ** (1 / 3)
    for _ in range(60):
        d = pos[:, None, :] - pos[None, :, :]
        dist = np.linalg.norm(d, axis=2) + np.eye(n)
        push = np.clip(min_d - dist, 0, None) / dist
        np.fill_diagonal(push, 0)
        if not push.any():
            break
        pos += 0.5 * (d * push[:, :, None]).sum(axis=1)
    return pos / max(np.linalg.norm(pos, axis=1).max(), 1e-9)


def links(vectors: np.ndarray, k: int = NEIGHBORS) -> list[tuple[int, int, float]]:
    """Aristas sin repetir: cada nodo con su vecino más parecido, y hasta k si son muy parecidos."""
    n = len(vectors)
    if n < 2:
        return []
    u = _unit(vectors.astype(np.float64))
    sim = u @ u.T
    np.fill_diagonal(sim, -1)
    strong = max(MIN_LINK, float(np.percentile(sim[~np.eye(n, dtype=bool)], LINK_PERCENTILE)))
    out: dict[tuple[int, int], float] = {}
    for i in range(n):
        for rank, j in enumerate(np.argsort(-sim[i])[:k]):
            if sim[i, j] >= (MIN_LINK if rank == 0 else strong):
                out[(min(i, int(j)), max(i, int(j)))] = round(float(sim[i, j]), 3)
    return [(a, b, w) for (a, b), w in sorted(out.items())]


def distinctive_terms(text: str, corpus: list[str]) -> list[str]:
    """Palabras que identifican un recuerdo: nombres propios, números, direcciones, palabras largas.
    Se descartan las que aparecen en buena parte de las charlas (p. ej. el nombre de quien habla)."""
    words = re.findall(r"[\w][\w.\-/]{3,}", text)
    cand = []
    for w in words:
        w = w.strip(".-/")
        if len(w) < 4:
            continue
        technical = any(c.isdigit() for c in w) or any(c in w for c in "._-/")
        if technical or w[0].isupper():       # nombres propios, direcciones, números (no palabras comunes)
            cand.append(w.lower())
    cand = list(dict.fromkeys(cand))
    if not corpus:
        return cand
    low = [c.lower() for c in corpus]
    limit = max(1, int(0.25 * len(low)))
    return [w for w in cand if sum(w in c for c in low) <= limit]


def _label(text: str, n: int = 48) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def _iso(value) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else (str(value) if value else None)


class MemoryGraph:
    """Arma el grafo (con caché) y responde búsquedas por significado."""

    def __init__(self, home: Path | None = None) -> None:
        self.home = home or settings.hermes_home
        self.embedder = Embedder()
        self._sig: tuple | None = None
        self._graph: dict | None = None
        self._ids: list[str] = []
        self._vectors = np.zeros((0, 0))
        self._lock = asyncio.Lock()

    async def graph(self) -> dict:
        async with self._lock:
            sig = await asyncio.to_thread(signature, self.home)
            if self._graph is not None and sig == self._sig:
                return self._graph
            self._graph = await self._build()
            self._sig = sig
            return self._graph

    async def _build(self) -> dict:
        core = await asyncio.to_thread(core_entries, self.home)
        facts, meta = await asyncio.to_thread(lance_facts, self.home)
        notice = None
        try:
            core_vecs = await self.embedder.embed([c["text"] for c in core]) if core else []
        except MemoryUnavailable as e:
            notice = T("Sin posiciones para el núcleo: {0}.", e)
            core_vecs = None
        nodes: list[dict] = []
        vectors: list = []
        for c, v in zip(core, core_vecs or [None] * len(core)):
            nodes.append({"id": c["id"], "kind": "core", "group": c["group"],
                          "label": _label(c["text"]), "text": redact(c["text"])[:MAX_TEXT]})
            vectors.append(v)
        for f in facts:
            nodes.append({"id": f["id"], "kind": "fact", "group": f.get("category") or "general",
                          "label": _label(f["content"]), "text": redact(f["content"])[:MAX_TEXT],
                          "tags": f.get("tags") or [], "created": _iso(f.get("created_at")),
                          "source": f.get("source") or "", "platform": f.get("platform") or ""})
            vectors.append(f["vector"])
        placed = [i for i, v in enumerate(vectors) if v is not None]
        mat = np.array([vectors[i] for i in placed], dtype=np.float32) if placed else np.zeros((0, 0))
        pos = await asyncio.to_thread(layout, mat)
        edges = await asyncio.to_thread(links, mat)
        for row, i in enumerate(placed):
            nodes[i]["pos"] = [round(float(c), 4) for c in pos[row]]
        for i, node in enumerate(nodes):            # sin vector: en un anillo alrededor
            if "pos" not in node:
                a = 2 * np.pi * i / max(len(nodes), 1)
                node["pos"] = [round(1.15 * float(np.cos(a)), 4), 0.0, round(1.15 * float(np.sin(a)), 4)]
        self._ids = [nodes[i]["id"] for i in placed]
        self._vectors = mat
        groups = sorted({n["group"] for n in nodes if n["kind"] == "fact"})
        return {"nodes": nodes, "edges": [[placed[a], placed[b], w] for a, b, w in edges],
                "groups": groups, "turns": meta["turns"], "truncated": meta.get("truncated", 0),
                "core": len(core), "facts": len(facts), "notice": notice,
                "updated": datetime.now().astimezone().isoformat(timespec="seconds")}

    async def search(self, query: str, limit: int = 12) -> list[dict]:
        """Los nodos más parecidos a `query`, como los encontraría el agente principal."""
        query = query.strip()[:500]
        if not query:
            return []
        await self.graph()
        if not len(self._ids):
            return []
        q = np.array((await self.embedder.embed([query]))[0], dtype=np.float64)
        sims = _unit(self._vectors.astype(np.float64)) @ (q / (np.linalg.norm(q) or 1))
        order = np.argsort(-sims)[:limit]
        cut = max(HIT_FLOOR, HIT_RATIO * float(sims[order[0]]))
        return [{"id": self._ids[i], "score": round(float(sims[i]), 3)} for i in order if sims[i] >= cut]

    async def node(self, node_id: str) -> tuple[dict, list[dict]] | None:
        """Un nodo del grafo y sus relacionados (los más parecidos primero), o None si no existe."""
        graph = await self.graph()
        nodes = graph["nodes"]
        index = next((i for i, n in enumerate(nodes) if n["id"] == node_id), None)
        if index is None:
            return None
        near = sorted(((b if a == index else a, w) for a, b, w in graph["edges"] if index in (a, b)),
                      key=lambda x: -x[1])
        return nodes[index], [nodes[j] for j, _ in near[:3]]

    async def traces(self, node_id: str, limit: int = 20) -> list[dict]:
        """Fragmentos de charlas guardados en LanceDB ("turn") donde aparece ese recuerdo: los que lo
        originaron (procedencia) y los de significado muy parecido. Para ofrecer borrarlos al olvidar."""
        await self.graph()
        if node_id not in self._ids:
            return []
        vec = self._vectors[self._ids.index(node_id)].astype(np.float64)
        prov = set()
        for f in (await asyncio.to_thread(lance_facts, self.home))[0]:
            if f["id"] == node_id:
                prov = set(f.get("provenance_turn_ids") or [])
        turns = await asyncio.to_thread(lance_turns, self.home)
        if not turns:
            return []
        mat = _unit(np.array([t["vector"] for t in turns], dtype=np.float64))
        sims = mat @ (vec / (np.linalg.norm(vec) or 1))
        node = next(n for n in self._graph["nodes"] if n["id"] == node_id)
        terms = distinctive_terms(node["text"], [t["content"] for t in turns])
        out = []
        for t, s in zip(turns, sims):
            low = t["content"].lower()
            hits = [w for w in terms if w in low]
            strong = any(len(w) >= 12 or (any(c.isdigit() for c in w) and len(w) >= 6) for w in hits)
            if t["id"] in prov or s >= TRACE_SIM or len(hits) >= 2 or strong:
                out.append({"id": t["id"], "role": t.get("role") or "", "score": round(float(s), 3),
                            "text": _label(redact(t["content"]), 160), "created": _iso(t.get("created_at")),
                            "origin": t["id"] in prov, "terms": hits[:5]})
        out.sort(key=lambda x: (not x["origin"], -len(x["terms"]), -x["score"]))
        return out[:limit]

    async def close(self) -> None:
        await self.embedder.close()


def _origin(node: dict) -> str:
    if node["kind"] == "core":
        return "lo que siempre tenés presente sobre el usuario" if node["group"] == "user" else "tu memoria de siempre"
    return f"tu memoria larga (categoría {node['group']})"


def start_context(node: dict, related: list[dict]) -> str:
    """Contexto oculto para empezar una conversación a partir de un recuerdo elegido en el panel."""
    lines = [f"[Contexto para vos, no lo repitas: el usuario abrió tu memoria en la HMI y eligió este "
             f"recuerdo para empezar una conversación nueva sobre eso. Es de {_origin(node)}:",
             f"«{node['text']}»"]
    if related:
        lines.append("Recuerdos relacionados, por si sirven:")
        lines += [f"- {r['text'][:400]}" for r in related]
    lines.append("Respondé a lo que te escriba teniendo esto en cuenta; si es un saludo o algo breve, "
                 "llevá la charla hacia ese tema con naturalidad.]")
    return "\n".join(lines)


def recalled_ids(result) -> list[str]:
    """IDs de los recuerdos que devolvió una llamada a lancedb_recall (para iluminarlos en vivo)."""
    try:
        data = result if isinstance(result, dict) else json.loads(result)
    except (TypeError, ValueError):
        return []
    items = data.get("results") if isinstance(data, dict) else None
    return [str(r["id"]) for r in items or [] if isinstance(r, dict) and r.get("id")]
