"""El paso por Infra de los pedidos de IA (casa/puerta.py ↔ hmi/app_ai.py), por la red y con el certificado de verdad."""

import asyncio
import contextlib
import hashlib
import json
import time

import httpx
import pytest
import uvicorn

from casa import encargado, puerta
from hmi import app_ai

ONE, TWO = encargado.clave_ia("uno"), encargado.clave_ia("dos")


def _server(app, **kw):
    s = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error", lifespan="off", **kw))
    s.capture_signals = contextlib.nullcontext
    return s


@pytest.fixture
def casa(tmp_path, monkeypatch):
    p = tmp_path / "puerta"
    p.mkdir()
    (tmp_path / "publico").mkdir()
    h = lambda k: hashlib.sha256(k.encode()).hexdigest()      # noqa: E731
    (tmp_path / "publico" / "apps.json").write_text(json.dumps({"apps": [{"slug": "a", "ia": h(ONE)}, {"slug": "b", "ia": h(TWO)}, {"slug": "sitio", "ia": ""}]}))
    for k, v in {"HOME": tmp_path, "CERT": p / "server.crt", "KEY": p / "server.key", "CONECTADA": p / "conectada", "apps": puerta.Apps(), "_ia_visto": -1e9,
                 "_ia_hay": asyncio.Event(), "_ia": {}, "_ia_nuevos": [], "IA_MAX": 300_000, "IA_TOMA": 1}.items():
        monkeypatch.setattr(puerta, k, v)
    puerta.certificado()
    puerta.clave()

    async def serve(slug, method, path, mime, data):
        if "lento" in path:
            await asyncio.sleep(0.6)
        if "poco" in path:
            async def flow():
                for i in range(4):
                    yield b"data: %d\n\n" % i
                    await asyncio.sleep(0.1)
            return 200, "text/event-stream", flow()
        return 200, "application/json", json.dumps([slug, len(data), mime, path]).encode()
    monkeypatch.setattr(app_ai, "serve", serve)


def test_from_the_application_to_hmi_and_back(casa):
    async def go():
        api = _server(puerta.app, ssl_certfile=str(puerta.CERT), ssl_keyfile=str(puerta.KEY))
        ia = _server(puerta.ia)
        tasks = [asyncio.create_task(s.serve()) for s in (api, ia)]
        while not (api.started and ia.started):
            await asyncio.sleep(0.02)
        puerta.API = port = api.servers[0].sockets[0].getsockname()[1]
        url = f"http://127.0.0.1:{ia.servers[0].sockets[0].getsockname()[1]}/v1/"
        async with httpx.AsyncClient(timeout=20) as c, httpx.AsyncClient(verify=False) as other:
            me = {"Authorization": f"Bearer {ONE}"}
            r = await c.post(url + "x", headers=me)
            assert r.status_code == 503 and r.json()["error"]["code"] == "sin_hmi"          # HMI apagada: contesta enseguida
            for bad in ("ia_x", "x"):
                assert (await c.post(url + "x", headers={"Authorization": f"Bearer {bad}"})).status_code == 401
            assert (await c.post(url + "x")).status_code == 401
            assert (await other.get(f"https://127.0.0.1:{port}/api/ia")).status_code == 401  # solo HMI atiende
            link = asyncio.create_task(app_ai._attend({"id": "casa", "url": f"https://127.0.0.1:{port}", "key": puerta.clave(), "cert": puerta.CERT.read_text()}))
            while puerta._ia_visto < 0:
                await asyncio.sleep(0.02)
            r = await c.post(url + "chat/completions", headers={**me, "Content-Type": "application/json"}, content=b"x" * 200_000)
            assert r.json() == ["a", 200_000, "application/json", "/v1/chat/completions"]
            assert (await c.get(url + "models", headers={"Authorization": f"Bearer {TWO}"})).json()[0] == "b"
            t = time.monotonic()
            many = await asyncio.gather(*[c.post(url + "lento", headers=me) for _ in range(6)])
            assert sorted(r.status_code for r in many) == [200] * 4 + [429] * 2 and time.monotonic() - t < 2
            async with c.stream("POST", url + "poco", headers=me) as r:
                first = await anext(r.aiter_bytes())
            assert first == b"data: 0\n\n"                                                   # llega de a poco; y acá se fue sin esperar el resto
            assert (await c.post(url + "x", headers=me, content=b"x" * 300_001)).status_code == 413
            for _ in range(60):
                if not puerta._ia:
                    break
                await asyncio.sleep(0.1)
            assert not puerta._ia and not puerta._ia_nuevos                                  # nada colgado
            assert (await c.post(url + "x", headers=me)).status_code == 200
            link.cancel()                                                                    # HMI se apaga de golpe: avisa, no se queda esperando
            await asyncio.sleep(0.2)
            t = time.monotonic()
            r = await c.post(url + "x", headers=me)
            assert r.status_code == 503 and r.json()["error"]["code"] == "sin_hmi" and time.monotonic() - t < 4 and not puerta._ia
        for s in (api, ia):
            s.should_exit = s.force_exit = True
        await asyncio.wait(tasks, timeout=5)
    was = puerta.API
    try:
        asyncio.run(go())
    finally:
        puerta.API = was


def test_the_application_cannot_change_where_it_asks():
    from casa.ficha import revisar
    f = revisar({"v": 1, "slug": "a", "tipo": "web", "comando": "x", "entorno": {"AI_BASE_URL": "http://otro", "AI_API_KEY": "x", "OTRA": "1"}})
    assert f["entorno"] == {"OTRA": "1"}
