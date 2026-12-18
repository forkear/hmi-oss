#!/usr/bin/env python3
"""sandbox-forward PUERTO_AFUERA PUERTO_APP: deja ver desde la máquina (vista previa) una app que dentro del
contenedor escucha solo en 127.0.0.1. Escucha en 0.0.0.0:PUERTO_AFUERA y pasa todo a 127.0.0.1:PUERTO_APP."""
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
