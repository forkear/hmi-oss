"""Quien escribe la dirección sin «https://» llega por el puerto 80: se lo manda al de verdad. No sirve nada más."""

from __future__ import annotations

import asyncio
import re

_HOST = re.compile(rb"^host:[ \t]*(\[[0-9a-f:]+\]|[a-z0-9.-]+)(?::\d+)?[ \t]*\r?$", re.I | re.M)


def answer(request: bytes, port: int) -> bytes:
    m = _HOST.search(request)
    if not m:
        return b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
    line = request.split(b"\r\n", 1)[0].split(b" ")
    path = line[1] if len(line) == 3 and re.fullmatch(rb"/[!-~]{0,1000}", line[1]) else b"/"
    where = b"https://" + m[1] + (b"" if port == 443 else b":%d" % port) + path
    return b"HTTP/1.1 307 Temporary Redirect\r\nLocation: " + where + b"\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"


async def serve(listen: int, port: int) -> asyncio.Server:
    async def one(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        try:
            w.write(answer(await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), 10), port))
            await w.drain()
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, TimeoutError, OSError):
            pass
        finally:
            w.close()
    return await asyncio.start_server(one, "0.0.0.0", listen, limit=8192)
