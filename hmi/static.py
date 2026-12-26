"""Los archivos de la app web, comprimidos: por la VPN o con datos del teléfono, abrir baja cuatro veces menos."""

from __future__ import annotations

import gzip

import anyio
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

TEXT = (".js", ".css", ".svg", ".webmanifest", ".json", ".html")
_ready: dict[str, tuple[tuple, bytes]] = {}          # archivo → (fecha y tamaño, comprimido)


def _zip(path: str, mark: tuple) -> bytes:
    hit = _ready.get(path)
    if not hit or hit[0] != mark:
        with open(path, "rb") as f:
            hit = _ready[path] = (mark, gzip.compress(f.read(), 6, mtime=0))
    return hit[1]


class PublicFiles(StaticFiles):
    """Solo archivos públicos e iguales para todos: comprimir respuestas con datos privados daría pistas de lo que dicen."""

    def file_response(self, full_path, stat_result, scope, status_code=200) -> Response:
        r = super().file_response(full_path, stat_result, scope, status_code)
        if str(full_path).endswith(TEXT):
            r.headers["Vary"] = "Accept-Encoding"
        return r

    async def get_response(self, path: str, scope) -> Response:
        r = await super().get_response(path, scope)
        ask = {k: v for k, v in scope["headers"] if k in (b"accept-encoding", b"range")}
        if not isinstance(r, FileResponse) or r.status_code != 200 or not str(r.path).endswith(TEXT) \
                or b"gzip" not in ask.get(b"accept-encoding", b"") or b"range" in ask or scope["method"] != "GET":
            return r
        st = r.stat_result
        body = await anyio.to_thread.run_sync(_zip, str(r.path), (st.st_mtime_ns, st.st_size))
        keep = {k: v for k, v in r.headers.items() if k in ("last-modified", "vary")}
        return Response(body, media_type=r.media_type, headers={**keep, "etag": f"W/{r.headers['etag']}", "content-encoding": "gzip"})
