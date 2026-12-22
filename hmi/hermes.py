"""Cliente del API server de Hermes Agent (streaming, historial, aprobaciones)."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx

from . import i18n, identity
from .i18n import T
from .vision import split_photo

log = logging.getLogger("hmi.hermes")

# Cómo se presenta este canal al agente principal. La personalidad y la memoria las pone Hermes.
CHANNEL_PROMPT = (
    "Este mensaje llega por la HMI: la app web donde tenés un cuerpo, un avatar "
    "animado (androide de porcelana blanca con la mecánica a la vista y núcleos de luz que cambian de color con tu ánimo). Tu respuesta se muestra en pantalla y "
    "se lee en voz alta con Piper, así que hablá natural y breve, como cara a cara: sin markdown, "
    "listas, tablas ni emojis, salvo que te pidan algo que lo necesite (código, datos).\n"
    "Tu avatar se mueve con etiquetas entre corchetes que escribís dentro del texto; no se "
    "muestran ni se leen y se ejecutan justo cuando decís esa parte.\n"
    "- Ánimo (empezá SIEMPRE con uno y cambialo si tu emoción cambia): [neutral] [alegria] "
    "[cariño] [tristeza] [cansancio] [enojo] [sorpresa]\n"
    "- Gestos (opcionales, 0 a 3 por respuesta, solo cuando salgan naturales): [saltar] [girar] "
    "[saludar] [asentir] [negar] [reverencia] [bailar] [espada] [timidez] [festejar] "
    "[temblar] [suspirar] [guiñar] [beso] [pelo]\n"
    "Tenés un monitor al lado tuyo en la pantalla: lo que hacés con tus herramientas (terminal, "
    "búsquedas, navegador, archivos) aparece ahí solo, así que no hace falta que leas en voz alta "
    "comandos ni salidas largas: resumí lo importante. Para MOSTRAR algo (el clima, una "
    "tabla, una lista, una imagen, links), escribilo en un bloque ```monitor con markdown (títulos, "
    "listas, tablas, imágenes ![](https://...), links) y decile en voz algo como 'mirá, te lo dejo "
    "en el monitor'. Ese bloque no se lee en voz alta. Podés acompañarlo con el gesto [mostrar].\n"
    "Si el mensaje empieza con un bloque [Foto de la cámara: …] … [/Foto], es la descripción de lo "
    "que te muestran con la cámara del teléfono (la foto no se guarda: solo queda esa "
    "descripción). Respondé como si lo estuvieran viendo juntos y relacionalo con las fotos "
    "anteriores de la charla si viene al caso. Si te pregunta un detalle que la descripción no "
    "tiene, decíselo con naturalidad en vez de inventarlo.\n"
    "Memoria de proyectos: lo que hace tu equipo (proyectos creados, tareas terminadas, archivados) queda "
    "guardado solo en tu memoria, categoría proyectos. Cuando el usuario arranque un proyecto o pida algo de "
    "diseño o tecnología, buscá antes con lancedb_recall sus gustos y proyectos parecidos, y proponé lo que ya "
    "sabés que le gusta (colores, estilo, arquitectura, tecnologías) antes de encargar el trabajo. Cuando diga "
    "una preferencia de ese tipo, guardala con lancedb_remember (categoría preference). Si quiere que el equipo "
    "trabaje solo (revisar lo que se termina, corregir y reintentar), configurá el flujo del proyecto con "
    "`equipo flujo SLUG --revisor AGENTE --corregir --reintentar`.\n"
    "Ejemplo de formato (no de contenido): [alegria] [saludar] ¡Hola! Qué bueno verte. "
    "[sorpresa] ¿Ya lo terminaste? [festejar] ¡Bien ahí!"
)


# Para un subagente del equipo (perfil de Hermes) que habla directo con el usuario desde la HMI.
SUBAGENT_PROMPT = (
    "Este mensaje llega por la HMI: el usuario te habla directo a vos (no es una tarea del kanban). "
    "Tu respuesta se muestra en pantalla y se lee en voz alta con Piper: respondé en castellano, natural y "
    "breve, como cara a cara, sin markdown, listas ni emojis salvo que haga falta (código, datos). "
    "Respondé directamente: no escribas tu razonamiento ni notas para vos.\n"
    "Empezá la respuesta con una etiqueta de ánimo entre corchetes (no se muestra ni se lee): [neutral] "
    "[alegria] [sorpresa] [tristeza] [cansancio] [enojo]. Opcional: [asentir] o [negar].\n"
    "Lo que hacés con tus herramientas se ve solo en el monitor de la pantalla: no leas comandos ni salidas "
    "largas, resumí lo importante.\n"
    "Si el usuario te pide trabajo sobre un proyecto del equipo, trabajá en su carpeta "
    "(~/equipo/proyectos/<proyecto>/): leé AGENTS.md y NOTAS.md, trabajá sobre los archivos existentes, "
    "actualizá NOTAS.md al terminar y no modifiques AGENTS.md."
)


# Nota que Hermes agrega al texto del usuario cuando el mensaje traía una imagen.
_IMAGE_NOTE = re.compile(r"\n*\[Image attached at: [^\]\n]*\](?:\n\[screenshot\])?")


def split_image_note(text: str) -> tuple[str, bool]:
    """Texto del usuario sin la nota de imagen de Hermes, y si el mensaje traía una."""
    if not _IMAGE_NOTE.search(text):
        return text, False
    return _IMAGE_NOTE.sub("", text).strip(), True


@dataclass
class Event:
    kind: str  # id | text | reasoning | tool | approval | usage | done
    data: Any = None


class Hermes:
    """Cliente de la API de Hermes. Habla con el agente elegido (`use_agent`): el agente principal en la raíz o un
    subagente en /p/<nombre>/. Todo lo demás (sesiones, turnos, aprobaciones) va al agente actual."""

    def __init__(self, base_url: str, api_key: str):
        self.base_url = base_url
        self.agent = "default"
        self._clients: dict[str, httpx.AsyncClient] = {"default": self._make(base_url, api_key)}

    @staticmethod
    def _make(base_url: str, api_key: str) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=base_url,
            headers={"Authorization": f"Bearer {api_key}"},
            # Hermes manda keepalive cada 10 s; un turno con herramientas puede ser largo.
            timeout=httpx.Timeout(connect=10, read=120, write=30, pool=10),
        )

    @property
    def client(self) -> httpx.AsyncClient:
        return self._clients.get(self.agent) or self._clients["default"]

    @client.setter
    def client(self, value: httpx.AsyncClient) -> None:      # tests: inyectar un transporte falso
        self._clients[self.agent] = value

    def use_agent(self, name: str, base_url: str = "", api_key: str = "") -> None:
        """Desde ahora todo va a ese agente. Los subagentes necesitan su URL y su clave."""
        if name != "default":
            old = self._clients.get(name)
            if old is None or str(old.base_url).rstrip("/") != base_url.rstrip("/") \
                    or old.headers.get("Authorization") != f"Bearer {api_key}":
                self._clients[name] = self._make(base_url, api_key)
        self.agent = name

    async def close(self) -> None:
        for c in self._clients.values():
            await c.aclose()

    async def health(self) -> bool:
        """El gateway (siempre el principal: los subagentes viven en el mismo proceso)."""
        try:
            r = await self._clients["default"].get("/health", timeout=3)
            return r.status_code == 200
        except httpx.HTTPError:
            return False

    async def ensure_session(self, session_id: str) -> bool:
        """Hermes (>= 0.23) solo continúa sesiones que ya existen: crearla si hace falta.
        False si Hermes la borró (su id queda retirado y no se puede reusar)."""
        try:
            r = await self.client.post("/api/sessions", json={"id": session_id, "source": "api_server"},
                                       timeout=10)
        except httpx.HTTPError as e:
            raise HermesError(0, T("sin conexión: {0}", repr(e))) from e
        if r.status_code in (200, 201):
            log.info("sesión creada en Hermes: %s", session_id)
            return True
        code = ""
        try:
            code = (r.json().get("error") or {}).get("code") or ""
        except ValueError:
            pass
        if r.status_code == 409 and code != "session_deleted":
            return True          # ya existe
        if r.status_code in (401, 403):
            raise HermesError(r.status_code, r.text[:300])
        log.warning("Hermes no acepta la sesión %s: %s %s", session_id, r.status_code, r.text[:200])
        return False

    async def stream_chat(self, session_id: str, text: str) -> AsyncIterator[Event]:
        # Solo texto: las fotos llegan ya descritas (vision.py) y Hermes nunca recibe imágenes.
        content = text
        payload = {
            "model": "hermes-agent",
            "stream": True,
            "messages": [
                {"role": "system", "content": i18n.prompt(
                    identity.prompt_note() + CHANNEL_PROMPT if self.agent == "default" else SUBAGENT_PROMPT, i18n.current())},
                {"role": "user", "content": content},
            ],
        }
        headers = {"X-Hermes-Session-Id": session_id}
        async with self.client.stream("POST", "/v1/chat/completions", json=payload,
                                      headers=headers) as resp:
            if resp.status_code != 200:
                body = (await resp.aread()).decode(errors="replace")[:300]
                raise HermesError(resp.status_code, body)
            event_name = None
            run_id_sent = False
            async for line in resp.aiter_lines():
                if not line:
                    event_name = None
                    continue
                if line.startswith(":"):  # keepalive
                    continue
                if line.startswith("event:"):
                    event_name = line[6:].strip()
                    continue
                if not line.startswith("data:"):
                    continue
                raw = line[5:].strip()
                if raw == "[DONE]":
                    yield Event("done")
                    return
                try:
                    data = json.loads(raw)
                except ValueError:
                    continue
                if event_name == "hermes.tool.progress":
                    yield Event("tool", data)
                    continue
                if event_name == "approval.request":
                    yield Event("approval", data)
                    continue
                if event_name == "error" or (isinstance(data, dict) and data.get("error")):
                    err = data.get("error") if isinstance(data, dict) else None
                    msg = (err.get("message") if isinstance(err, dict) else err) or raw
                    raise HermesStreamError(str(msg)[:300])
                if event_name:
                    continue
                if not run_id_sent and data.get("id"):
                    run_id_sent = True
                    yield Event("id", data["id"])
                if data.get("usage"):
                    yield Event("usage", data["usage"])
                for choice in data.get("choices") or []:
                    delta = choice.get("delta") or {}
                    if delta.get("content"):
                        yield Event("text", delta["content"])
                    if delta.get("reasoning_content"):
                        yield Event("reasoning", delta["reasoning_content"])
        yield Event("done")

    async def history(self, session_id: str, limit: int = 80) -> list[dict]:
        try:
            r = await self.client.get(f"/api/sessions/{session_id}/messages", timeout=10)
        except httpx.HTTPError as e:
            log.warning("historial no disponible: %s", e)
            return []
        if r.status_code != 200:
            return []
        out = []
        for m in r.json().get("data", []):
            if m.get("role") not in ("user", "assistant"):
                continue
            content, image = m.get("content"), False
            if isinstance(content, list):          # mensaje con imagen (partes de visión)
                image = any(isinstance(p, dict) and p.get("type") in ("image_url", "input_image") for p in content)
                content = "\n".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
            photo = None
            if isinstance(content, str) and not image:   # así guarda Hermes las imágenes
                content, image = split_image_note(content)
                if m.get("role") == "user":
                    content, photo = split_photo(content)
            if not isinstance(content, str) or not (content.strip() or image or photo):
                continue
            item = {"role": m["role"], "text": content, "ts": m.get("timestamp")}
            if image or photo:
                item["image"] = True
            if photo:
                item["photo"] = photo
            out.append(item)
        return out[-limit:]

    async def raw_messages(self, session_id: str) -> list[dict]:
        """Todos los mensajes de la sesión, incluidas las llamadas a herramientas y sus resultados."""
        try:
            r = await self.client.get(f"/api/sessions/{session_id}/messages", timeout=10)
        except httpx.HTTPError:
            return []
        return r.json().get("data", []) if r.status_code == 200 else []

    async def list_sessions(self, limit: int = 200) -> list[dict]:
        try:
            r = await self.client.get("/api/sessions", params={"limit": limit}, timeout=10)
        except httpx.HTTPError as e:
            log.warning("sesiones no disponibles: %s", e)
            return []
        return r.json().get("data", []) if r.status_code == 200 else []

    async def get_session(self, session_id: str) -> dict | None:
        try:
            r = await self.client.get(f"/api/sessions/{session_id}", timeout=10)
        except httpx.HTTPError:
            return None
        if r.status_code != 200:
            return None
        data = r.json()
        return data.get("session", data)

    async def rename_session(self, session_id: str, title: str) -> bool:
        try:
            r = await self.client.patch(f"/api/sessions/{session_id}", json={"title": title}, timeout=10)
            return r.status_code == 200
        except httpx.HTTPError:
            return False

    async def delete_session(self, session_id: str) -> bool:
        try:
            r = await self.client.delete(f"/api/sessions/{session_id}", timeout=15)
            return r.status_code == 200
        except httpx.HTTPError:
            return False

    async def approve(self, run_id: str, choice: str) -> tuple[bool, str]:
        """Responder un pedido de permiso. Con la "session authority" de Hermes (≥ 0.24) la respuesta
        tiene que nombrar el pedido exacto: {choice, request_id, execution_generation}. Esos datos
        salen de GET /v1/runs/{id} (pending_controls). Sin authority alcanza con {choice}.
        Devuelve (ok, motivo si falló)."""
        body: dict = {"choice": choice}
        try:
            r = await self.client.get(f"/v1/runs/{run_id}", timeout=5)
            if r.status_code == 200:
                run = r.json()
                gen = run.get("execution_generation")
                prompt = next((p for p in run.get("pending_controls") or []
                               if isinstance(p, dict) and p.get("kind") == "approval" and p.get("prompt_id")), None)
                if prompt and isinstance(gen, int):
                    body = {"choice": choice, "request_id": prompt["prompt_id"], "execution_generation": gen}
                elif isinstance(gen, int):
                    return False, T("Hermes ya no tiene ese pedido pendiente (venció o se canceló)")
        except (httpx.HTTPError, ValueError) as e:
            log.info("no pude consultar el run %s antes de aprobar: %s", run_id, e)
        try:
            r = await self.client.post(f"/v1/runs/{run_id}/approval", json=body)
        except httpx.HTTPError as e:
            return False, T("sin conexión con Hermes ({0})", type(e).__name__)
        if r.status_code == 200:
            return True, ""
        try:
            err = r.json().get("error") or {}
            reason = err.get("message") or err.get("code") or r.text
        except (ValueError, AttributeError):
            reason = r.text
        log.warning("Hermes rechazó la aprobación de %s (%s): %s", run_id, r.status_code, str(reason)[:300])
        return False, T("Hermes respondió {0}: {1}", r.status_code, str(reason)[:160])

    async def stop(self, run_id: str) -> None:
        try:
            await self.client.post(f"/v1/runs/{run_id}/stop", timeout=5)
        except httpx.HTTPError:
            pass


class HermesError(Exception):
    def __init__(self, status: int, body: str):
        super().__init__(f"Hermes {status}: {body}")
        self.status = status
        self.body = body


class HermesStreamError(HermesError):
    """Hermes aceptó el pedido pero el turno falló (lo informa dentro del stream)."""

    def __init__(self, message: str):
        super().__init__(200, message)
        self.message = message
