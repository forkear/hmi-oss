"""Fotos de la cámara → descripción en texto, con el modelo de visión de la casa.

La foto vive solo en memoria durante este pedido: a Hermes le llega la descripción
y nunca la imagen, así que no queda guardada en ningún lado.
"""

from __future__ import annotations

import base64
import logging
import re

import httpx

from . import i18n, providers
from .i18n import T

log = logging.getLogger("hmi.vision")

# Bloque que precede al mensaje del usuario en Hermes. Es lo único que queda de la foto.
PHOTO_OPEN = "[Foto de la cámara: descripción automática, la imagen no se guarda]"
PHOTO_CLOSE = "[/Foto]"
_PHOTO_BLOCK = re.compile(re.escape(PHOTO_OPEN) + r"\n(.*?)\n" + re.escape(PHOTO_CLOSE) + r"\n*", re.S)
_THINK = re.compile(r"<think>.*?</think>", re.S)

PROMPT = (
    "Sos los ojos de una asistente. Describí esta foto sacada con la cámara de un teléfono, en "
    "español rioplatense y en texto plano (sin markdown, sin listas ni títulos), en 120 palabras "
    "como máximo: qué es, objetos y personas, colores, textos visibles (transcribilos tal cual), "
    "cantidades y contexto. Esta descripción es lo único que va a quedar de la foto: priorizá lo "
    "que sirva para entenderla y reconocerla después."
)


class VisionError(Exception):
    pass


def image_mime(data: bytes) -> str | None:
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def photo_message(summary: str, text: str) -> str:
    summary = summary.replace(PHOTO_CLOSE, "").strip()
    return f"{PHOTO_OPEN}\n{summary}\n{PHOTO_CLOSE}\n\n{text}"


def split_photo(text: str) -> tuple[str, str | None]:
    """(texto del usuario, descripción de la foto o None)."""
    m = _PHOTO_BLOCK.search(text)
    if not m:
        return text, None
    return (text[:m.start()] + text[m.end():]).strip(), m.group(1).strip()


class Vision:
    def __init__(self, base_url: str, model: str, api_key: str = ""):
        self.url, self.model = base_url, model
        self.available = bool(base_url and model)
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.client = httpx.AsyncClient(base_url=base_url or "http://vision.invalid", headers=headers,
                                        timeout=httpx.Timeout(connect=5, read=60, write=20, pool=5))

    async def close(self) -> None:
        await self.client.aclose()

    async def describe(self, image: bytes, question: str = "") -> str:
        if not self.available:
            raise VisionError(T("no hay modelo de visión configurado"))
        mime = image_mime(image)
        if not mime:
            raise VisionError(T("la imagen no es JPEG, PNG ni WebP"))
        prompt = PROMPT
        if question:
            prompt += (f"\nLa persona pregunta: «{question[:300]}». Incluí los detalles necesarios "
                       "para responderlo, pero no lo respondas vos.")
        prompt = i18n.prompt(prompt, i18n.current())
        url = f"data:{mime};base64," + base64.b64encode(image).decode()
        body = {"model": self.model, "max_tokens": 350, "temperature": 0.2,
                "messages": [{"role": "user", "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": url}}]}],
                "chat_template_kwargs": {"enable_thinking": False}}       # que no gaste la respuesta en razonar
        try:
            r = await self.client.post("/chat/completions", json=providers.ask(self.url, body))
            if r.status_code == 400:                                  # servidores que no aceptan chat_template_kwargs
                body.pop("chat_template_kwargs")
                r = await self.client.post("/chat/completions", json=providers.ask(self.url, body))
        except httpx.HTTPError as e:
            log.warning("visión: %r", e)
            raise VisionError(T("el modelo de visión no respondió")) from e
        if r.status_code != 200:
            raise VisionError(f"HTTP {r.status_code}: {r.text[:200]}")
        try:
            from . import usage
            usage.record(self.url, self.model, r.json().get("usage"), kind="vision")
            text = r.json()["choices"][0]["message"]["content"] or ""
        except (ValueError, KeyError, IndexError, TypeError) as e:
            raise VisionError(T("respuesta inválida")) from e
        text = _THINK.sub("", text).strip()
        if not text:
            raise VisionError(T("descripción vacía"))
        return text
