"""Etiquetas que el agente principal escribe en su respuesta para mover el avatar.

  [alegria] → cambia el ánimo     [saltar] → hace un gesto

Pueden aparecer en cualquier parte del texto; nunca se muestran ni se leen en voz alta.
"""

from __future__ import annotations

import re
import unicodedata

MOODS = {
    "neutral": "neutral",
    "alegria": "joy",
    "carino": "love",
    "tristeza": "sad",
    "cansancio": "tired",
    "enojo": "angry",
    "sorpresa": "surprised",
}
# si el modelo las traduce, valen igual
MOODS |= {"joy": "joy", "happy": "joy", "love": "love", "affection": "love", "sad": "sad", "sadness": "sad", "tired": "tired",
          "angry": "angry", "anger": "angry", "surprise": "surprised", "surprised": "surprised"}

ACTIONS = {
    "saltar": "jump",
    "girar": "spin",
    "saludar": "wave",
    "asentir": "nod",
    "negar": "shake",
    "reverencia": "bow",
    "bailar": "dance",
    "sable": "saber",
    "espada": "saber",          # así se llamaba antes: las charlas viejas lo siguen usando
    "timidez": "shy",
    "festejar": "celebrate",
    "temblar": "shiver",
    "suspirar": "sigh",
    "guinar": "wink",
    "beso": "kiss",
    "antena": "antenna",
    "pelo": "antenna",          # así se llamaba antes: las charlas viejas lo siguen usando
    "mostrar": "present",
}
ACTIONS |= {v: v for v in ACTIONS.values()}

_TAG = re.compile(r"\[\s*([^\[\]\n]{1,16}?)\s*\]")


def _norm(name: str) -> str:
    name = unicodedata.normalize("NFKD", name.strip().lower())
    return "".join(c for c in name if not unicodedata.combining(c))


def classify(name: str) -> tuple[str, str] | None:
    key = _norm(name)
    if key in MOODS:
        return "mood", MOODS[key]
    if key in ACTIONS:
        return "action", ACTIONS[key]
    return None


def strip_tags(text: str) -> str:
    out = _TAG.sub(lambda m: "" if classify(m.group(1)) else m.group(0), text)
    return re.sub(r"[ \t]{2,}", " ", out)


def last_mood(text: str) -> str | None:
    moods = [c[1] for m in _TAG.finditer(text) if (c := classify(m.group(1))) and c[0] == "mood"]
    return moods[-1] if moods else None


class TagParser:
    """Separa texto y etiquetas en un stream, aunque una etiqueta llegue partida."""

    MAX_TAG = 18

    def __init__(self):
        self.buf = ""
        self.last = ""          # último carácter de texto emitido
        self.after_tag = False  # "Hola [saltar] mundo" → "Hola mundo", sin doble espacio

    def _text(self, out: list, text: str) -> None:
        if self.after_tag and text.startswith(" ") and self.last in ("", " ", "\n"):
            text = text[1:]
        if not text:
            return
        self.after_tag = False
        self.last = text[-1]
        if out and out[-1][0] == "text":
            out[-1] = ("text", out[-1][1] + text)
        else:
            out.append(("text", text))

    def feed(self, chunk: str) -> list[tuple[str, str]]:
        self.buf += chunk
        out: list[tuple[str, str]] = []
        while self.buf:
            i = self.buf.find("[")
            if i == -1:
                self._text(out, self.buf)
                self.buf = ""
                break
            if i > 0:
                self._text(out, self.buf[:i])
                self.buf = self.buf[i:]
            j = self.buf.find("]")
            if j == -1:
                if len(self.buf) > self.MAX_TAG or "\n" in self.buf:
                    self._text(out, self.buf[0])
                    self.buf = self.buf[1:]
                    continue
                break  # puede ser una etiqueta que todavía está llegando
            tag = classify(self.buf[1:j]) if j <= self.MAX_TAG else None
            if tag:
                out.append(tag)
                self.after_tag = True
                self.buf = self.buf[j + 1:]
            else:
                self._text(out, self.buf[0])
                self.buf = self.buf[1:]
        return out

    def finish(self) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        if self.buf:
            self._text(out, self.buf)
            self.buf = ""
        return out
