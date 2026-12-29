#!/usr/bin/env python3
"""casa-reenvio PUERTO_AFUERA PUERTO_APP: la aplicación escucha solo en 127.0.0.1 y la puerta la ve por acá."""
import asyncio
import sys


async def pipe(r, w):
    try:
        while data := await r.read(65536):
            w.write(data)
            await w.drain()
    except (ConnectionError, asyncio.CancelledError):
        pass
    finally:
        w.close()


async def handle(cr, cw, port):
    try:
        ar, aw = await asyncio.open_connection("127.0.0.1", port)
    except OSError:
        cw.close()
        return
    await asyncio.gather(pipe(cr, aw), pipe(ar, cw))


async def main(outer, inner):
    srv = await asyncio.start_server(lambda r, w: handle(r, w, inner), "0.0.0.0", outer)
    async with srv:
        await srv.serve_forever()


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1]), int(sys.argv[2])))
