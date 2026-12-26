"""Una foto que sube una persona, desarmada y vuelta a armar solo con la imagen: lo que venga pegado atrás o adentro (otro
archivo, la ubicación donde se sacó, comentarios) no se guarda, y una que no cierra se rechaza. Sin decodificarla."""

from __future__ import annotations

import struct
import zlib

from .i18n import T

MAX_SIDE, MAX_PIXELS = 12000, 50_000_000        # una foto chiquita puede pedir gigas de memoria al abrirse
PNG = b"\x89PNG\r\n\x1a\n"
_PNG_KEEP = {b"IHDR", b"PLTE", b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"IDAT", b"IEND"}
_SOF = {0xC0, 0xC1, 0xC2}


class BadPhoto(ValueError):
    pass


def clean(raw: bytes) -> tuple[str, bytes]:
    """("jpg" | "png", la imagen limpia). BadPhoto si no es una foto entera."""
    try:
        if raw.startswith(PNG):
            return "png", _png(raw)
        if raw.startswith(b"\xff\xd8\xff"):
            return "jpg", _jpeg(raw)
    except (struct.error, IndexError):
        raise BadPhoto(T("la foto está dañada")) from None
    raise BadPhoto(T("tiene que ser una foto JPG o PNG"))


def _size(w: int, h: int) -> None:
    if not w or not h:
        raise BadPhoto(T("la foto está dañada"))
    if w > MAX_SIDE or h > MAX_SIDE or w * h > MAX_PIXELS:
        raise BadPhoto(T("la foto es demasiado grande: {0} × {1}", w, h))


def _png(raw: bytes) -> bytes:
    out, at, data = [PNG], len(PNG), False
    while True:
        n, kind = struct.unpack(">I4s", raw[at:at + 8])
        body, end = raw[at + 8:at + 8 + n], at + 12 + n
        if len(body) != n or struct.unpack(">I", raw[end - 4:end])[0] != zlib.crc32(kind + body):
            raise BadPhoto(T("la foto está dañada"))
        if (len(out) == 1) != (kind == b"IHDR"):
            raise BadPhoto(T("la foto está dañada"))
        if kind == b"IHDR":
            _size(*struct.unpack(">II", body[:8]))
        data = data or kind == b"IDAT"
        if kind in _PNG_KEEP:
            out.append(raw[at:end])
        if kind == b"IEND":
            if n or not data:
                raise BadPhoto(T("la foto está dañada"))
            return b"".join(out)
        at = end


def _jpeg(raw: bytes) -> bytes:
    out, at, sized, scans = [b"\xff\xd8"], 2, False, 0
    while True:
        if raw[at] != 0xFF:
            raise BadPhoto(T("la foto está dañada"))
        while raw[at + 1] == 0xFF:                   # relleno
            at += 1
        mark = raw[at + 1]
        if mark == 0xD9:
            if not (sized and scans):
                raise BadPhoto(T("la foto está dañada"))
            return b"".join(out) + b"\xff\xd9"
        if mark < 0xC0 or 0xD0 <= mark <= 0xD8:
            raise BadPhoto(T("la foto está dañada"))
        n = struct.unpack(">H", raw[at + 2:at + 4])[0]
        end = at + 2 + n
        if n < 2 or end > len(raw):
            raise BadPhoto(T("la foto está dañada"))
        if mark in _SOF:
            h, w = struct.unpack(">HH", raw[at + 5:at + 9])
            _size(w, h)
            sized = True
        elif 0xC3 <= mark <= 0xCF and mark not in (0xC4, 0xC8, 0xCC):
            raise BadPhoto(T("la foto está dañada"))
        if mark == 0xDA:                             # la imagen en sí: hasta la próxima marca de verdad
            scans += 1
            while True:
                end = raw.find(b"\xff", end)
                if end < 0:
                    raise BadPhoto(T("la foto está dañada"))
                if raw[end + 1] == 0 or 0xD0 <= raw[end + 1] <= 0xD7:
                    end += 2
                    continue
                break
        # de los datos aparte quedan los que hacen falta para verla bien: JFIF, perfil de color y Adobe
        seg = raw[at:end]
        if not (0xE0 <= mark <= 0xEF or mark == 0xFE) or mark in (0xE0, 0xEE) or (mark == 0xE2 and seg[4:15] == b"ICC_PROFILE"):
            out.append(seg)
        at = end
