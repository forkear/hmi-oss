"""Con qué ve la HMI las fotos: solo, elegido en la app, y qué pasa cuando no responde."""

import dataclasses

import pytest

from hmi import eyes, nodes as N, system
from hmi.vision import Vision, VisionError, image_mime

MAIN, EYES = "http://gpu:8080/v1", "http://ojos:1235/v1"


@pytest.fixture
def servers(tmp_path, monkeypatch):
    s = dataclasses.replace(eyes.settings, data_dir=tmp_path, vision={"url": "", "model": "", "key": ""})
    monkeypatch.setattr(eyes, "settings", s)
    gpu = N.Node(id="a", url=MAIN, name="Casa", ok=True, models=["qwen"], vision=["qwen"], key="clave-gpu")
    other = N.Node(id="b", url=EYES, name="Ojos", ok=True, models=["qwen-vl", "texto"], vision=["qwen-vl"])
    monkeypatch.setattr(N, "listing", lambda refresh=False: [other, gpu])
    monkeypatch.setattr(system, "models", lambda: {"main": {"url": MAIN, "model": "qwen", "key": ""}})
    seen = []

    async def describe(self, image, question=""):
        seen.append((self.url, self.model, image_mime(image), self.client.headers.get("authorization")))
        if self.model == "texto":
            raise VisionError("no ve")
        return "Un círculo rojo y un cuadrado azul."

    monkeypatch.setattr(Vision, "describe", describe)
    return gpu, other, seen


def test_the_main_model_sees_if_it_can(servers):
    gpu, other, _ = servers
    assert eyes.resolve()["model"] == "qwen" and "vision" not in system.all_models()      # el mismo: no se repite
    gpu.vision = []
    assert eyes.resolve()["model"] == "qwen-vl" and system.all_models()["vision"]["model"] == "qwen-vl"
    other.vision = []
    assert eyes.resolve() is None and eyes.public()["auto"] is None


@pytest.mark.asyncio
async def test_choose_test_and_go_back(servers):
    gpu, other, seen = servers
    r = await eyes.use(EYES, "qwen-vl")
    assert "círculo" in r["seen"] and seen[-1][:3] == (EYES, "qwen-vl", "image/png")
    assert eyes.resolve()["model"] == "qwen-vl" and not eyes.public()["down"]
    with pytest.raises(VisionError):                                # no pasó la prueba: queda el de antes
        await eyes.use(EYES, "texto")
    with pytest.raises(VisionError):
        await eyes.use("http://otro:1/v1", "qwen-vl")                # solo servidores de la lista
    assert eyes.public()["chosen"] == {"url": EYES, "model": "qwen-vl"}
    other.ok = False                                                # se apagó: mira el principal, y avisa
    assert eyes.resolve()["model"] == "qwen" and eyes.public()["down"]
    await eyes.describe(b"\x89PNG\r\n\x1a\n")
    assert seen[-1][0] == MAIN and seen[-1][3] == "Bearer clave-gpu"
    assert "clave" not in str(eyes.public()) and "clave" not in (eyes.settings.data_dir / "vision.json").read_text()
    await eyes.use()
    assert eyes.public()["chosen"] is None


@pytest.mark.asyncio
async def test_without_any_model_it_says_what_to_do(servers):
    for n in servers[:2]:
        n.vision = []
    with pytest.raises(VisionError, match="Más → Servidores"):
        await eyes.describe(b"x")


def test_only_the_owner_changes_it():
    from hmi import users
    assert users.required("vision_save") == users.required("vision_test") == "dueno"
