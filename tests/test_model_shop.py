"""Elegir el modelo de esta máquina: qué entra, qué opciones se aceptan, y volver al que andaba si el nuevo no arranca."""

import dataclasses
import json
import re
import struct
from pathlib import Path

import pytest

from hmi import local_model as L, main_model as M, model_fetch as F, model_shop as S

GB = 2**30
SHA = "a" * 64


def test_the_list_is_whole_and_known():
    items = S.shelf()
    assert len(items) == len(S._LIST) and {i["arch"] for i in items} <= S.archs()
    assert S.MIN_CONTEXT == M.MIN_CONTEXT
    assert all(i["tools"] and i["context"] >= S.MIN_CONTEXT for i in items)          # todos sirven para el equipo
    versions = dict(ln.split("=", 1) for ln in (Path(S.HERE).parent / "deploy" / "versions").read_text().splitlines() if re.match(r"\w+=", ln))
    assert versions["LLAMACPP"] in (S.HERE / "llama_archs.txt").read_text().splitlines()[0]      # al cambiar llama.cpp, rehacer la lista
    for i in items:
        for step in i.get("recommend") or []:
            assert step["version"] in [v["version"] for v in i["variants"]]


def test_a_24_gb_card_gets_two_chats_of_the_big_one():
    i, version = S.recommend(24 * GB, 32 * GB)
    o = S.suggest(i, next(v for v in i["variants"] if v["version"] == version), 24 * GB, 32 * GB)
    assert (i["name"], version, o["sessions"], o["context"]) == ("Qwen4-35B-A3B", "UD-IQ4_XS", 2, 65536)
    assert S.rate(i, 24 * GB, 32 * GB)["best"] == version
    assert S.recommend(4 * GB, 64 * GB) is None


def test_what_does_not_fit_is_said():
    big, small = S.shelf()[0], S.shelf()[1]
    fits = lambda i, g, r: {v["version"]: v["fits"] for v in S.rate(i, g * GB, r * GB)["variants"]}         # noqa: E731
    assert fits(big, 24, 32)["UD-IQ4_XS"] == "bien" and fits(big, 16, 32)["UD-IQ4_XS"] == "mezcla" and fits(big, 8, 8)["UD-Q6_K"] == "no"
    assert fits(small, 6, 32)["UD-Q6_K_XL"] == "lento"                               # uno denso sufre lo que no entra


@pytest.mark.parametrize("text,out", [
    ("https://huggingface.co/unsloth/Qwen3.5-9B-GGUF", ("unsloth/Qwen3.5-9B-GGUF", "")),
    ("https://huggingface.co/a/b/blob/main/sub/c-Q4_K_M.gguf?x=1", ("a/b", "c-Q4_K_M.gguf")),
    ("hf.co/a/b:Q4_K_M", ("a/b", "Q4_K_M")), (" a/b ", ("a/b", ""))])
def test_reads_what_was_pasted(text, out):
    assert S.split(text) == out


@pytest.mark.parametrize("text", ["https://example.com/a/b", "http://huggingface.co/a/b", "https://huggingface.co.evil.com/a/b", "../../etc/passwd", "a", "", "https://huggingface.co/datasets/a/b"])
def test_nothing_else_is_opened(text):
    with pytest.raises(S.ShopError):
        S.split(text)


def gguf(**kv):
    def one(v):
        if isinstance(v, str):
            return struct.pack("<IQ", 8, len(v)) + v.encode()
        if isinstance(v, list):
            return struct.pack("<IIQ", 9, 7, len(v)) + bytes(v)
        return struct.pack("<II", 4, v)
    out = b"GGUF" + struct.pack("<IQQ", 3, 0, len(kv))
    for k, v in kv.items():
        k = k.replace("__", ".")
        out += struct.pack("<Q", len(k)) + k.encode() + one(v)
    return out


def test_memory_of_a_chat():
    base = dict(general__architecture="x", x__block_count=8, x__attention__head_count=4, x__attention__head_count_kv=2, x__embedding_length=1024)
    assert S.kv_per_token(S.header(gguf(**base))) == 8 * 512 * 2 * 2
    assert S.kv_per_token(S.header(gguf(**base, x__attention__recurrent_layers=[1, 1, 1, 0, 1, 1, 1, 0]))) == 2 * 512 * 2 * 2
    assert S.header(gguf(**base)[:-20])["x.block_count"] == 8                        # llega solo el principio
    for bad in (b"", b"<html>", b"GGUF" + b"\xff" * 400):
        with pytest.raises(S.ShopError):
            S.header(bad)


def test_looks_one_up(monkeypatch):
    f = lambda n, s=5 * 10**9: {"rfilename": n, "size": s, "lfs": {"sha256": SHA}}   # noqa: E731
    page = {"id": "a/B-GGUF", "sha": "b" * 40, "gated": False, "tags": ["license:mit"], "gguf": {"chat_template": "{% if tools %}"}, "siblings": [
        f("B-Q4_K_M.gguf"), f("B-Q8_0-00001-of-00002.gguf"), f("B-Q8_0-00002-of-00002.gguf"), f("B-Q6_K-00001-of-00002.gguf"), f("mmproj-F16.gguf", 10**9),
        f("B-imatrix.gguf", 10), f("../x-Q2_K.gguf"), f("LEEME.md")]}
    monkeypatch.setattr(S, "_get", lambda u, first=0: gguf(general__architecture="llama", llama__context_length=32768, llama__block_count=2) if first else json.dumps(page).encode())
    i = S.look("a/B-GGUF:q8_0")
    assert [v["version"] for v in i["variants"]] == ["Q4_K_M", "Q8_0"] and i["want"] == "Q8_0" and i["vision"] and i["tools"] and i["name"] == "B"
    assert S.rate(i, 24 * GB, 32 * GB)["short"]
    page["gated"] = "manual"
    with pytest.raises(S.ShopError, match="privado"):
        S.look("a/B-GGUF")


def test_options_become_parameters():
    i = S.shelf()[0]
    o = S.clean({"context": "65536", "sessions": 2, "photos": False, "kv": "q8_0", "temp": "0.6", "top_k": "", "extra": "--cache-reuse 256 # nota\n--flash-attn on"}, i)
    a = S.plan(i, "UD-IQ4_XS", o)["args"]
    pair = lambda k: a[a.index(k) + 1]                                              # noqa: E731
    assert pair("-c") == "131072" and pair("-np") == "2" and pair("-ctk") == "q8_0" and pair("--temp") == "0.6"
    assert "--mmproj" not in a and "--top-k" not in a and a[-4:] == ["--cache-reuse", "256", "--flash-attn", "on"]
    for bad in ({"context": 10}, {"context": 65536, "sessions": 99}, {"context": 65536, "temp": "x"}, {"context": 65536, "temp": "nan"}, {"context": ""}):
        with pytest.raises(S.ShopError):
            S.clean({"sessions": 1, **bad}, i)


@pytest.mark.parametrize("text", ["--host 0.0.0.0", "--port=1", "-m /etc/passwd", "--tools all", "--api-key x", "-hf a/b", "-np 4", "--ui-mcp-proxy", "hola", "--x 'sin cerrar", "--slot-save-path /modelo"])
def test_what_hmi_handles_is_not_written_by_hand(text):
    with pytest.raises(S.ShopError):
        S.extra(text)
    assert S.extra("--temp -1 --samplers 'top_k;temp'") == ["--temp", "-1", "--samplers", "top_k;temp"]


def test_a_list_from_the_internet_is_checked():
    good = {"modelos": S.shelf()}
    assert len(S.valid(good)) == len(S._LIST)
    for k, v in (("repo", "../x"), ("rev", "main"), ("name", "a b"), ("variants", []), ("kv", "9"), ("options", {"extra": "--host 1"}), ("about", {"es": 1, "en": ""})):
        assert S.valid({"modelos": [{**good["modelos"][0], k: v}]}) == [], k
    assert S.valid([]) == S.valid({}) == []


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "settings", dataclasses.replace(L.settings, hermes_home=tmp_path / "hermes", stack=True))
    d = tmp_path / "modelo"
    (d / "registro").mkdir(parents=True)
    monkeypatch.setattr(F, "DIR", d)
    monkeypatch.setattr(L, "machine", lambda: {"gpu": "RTX", "memory": 24 * GB, "ram": 32 * GB, "disk": 10**12})
    monkeypatch.setattr(L, "items", S.shelf)
    (d / "estado").write_text("situacion=disponible\n")
    return d


def test_the_order_from_the_app(home):
    i = S.shelf()[1]
    assert L.order(i["repo"], "UD-Q4_K_XL", None) is True                            # la primera vez, la máquina prepara el servidor
    p = json.loads((home / "pedido.json").read_text())
    assert p["model"] == "Qwen3.5-9B" and all(f["url"].startswith("https://huggingface.co/unsloth/") for f in p["files"])
    (home / "estado").write_text("situacion=listo\n")
    assert L.order(i["repo"], "UD-Q4_K_XL", {"context": 65536, "sessions": 1}) is False
    for repo, version in (("otro/cosa", "Q4"), (i["repo"], "nada")):
        with pytest.raises(L.LocalError):
            L.order(repo, version, None)
    (home / "estado").write_text("situacion=no\n")
    with pytest.raises(L.LocalError):
        L.order(i["repo"], "UD-Q4_K_XL", None)


def test_deletes_a_version_but_not_the_one_in_use(home):
    d = home / "a--B"
    d.mkdir()
    for n in ("B-Q4-00001-of-00002.gguf", "B-Q4-00002-of-00002.gguf", "B-Q8.gguf", "mmproj-F16.gguf"):
        (d / n).write_bytes(b"x" * 10)
    (home / "activo.json").write_text(json.dumps({"files": [{"name": "a--B/B-Q8.gguf"}], "args": ["x"]}))
    assert [(x["name"], x["size"], x["using"]) for x in L._saved()] == [("B-Q4", 20, False), ("B-Q8", 10, True)]
    for bad in ("a--B/B-Q8", "../x", "a--B"):
        with pytest.raises(L.LocalError):
            L.remove(bad)
    L.remove("a--B/B-Q4")
    assert sorted(f.name for f in d.iterdir()) == ["B-Q8.gguf", "mmproj-F16.gguf"]
    (home / "activo.json").unlink()
    L.remove("a--B/B-Q8")
    assert not d.exists()


def test_goes_back_to_the_one_that_worked(home, monkeypatch):
    plan = lambda n: {"model": n, "version": "Q4", "files": [{"name": f"r--x/{n}.gguf", "url": "", "size": 1, "sha256": ""}], "args": ["-m", n]}   # noqa: E731
    (home / "activo.json").write_text(json.dumps(plan("bueno")))
    (home / "plan.json").write_text(json.dumps(plan("bueno")))
    (home / "pedido.json").write_text(json.dumps(plan("malo")))
    monkeypatch.setattr(F, "download", lambda p: None)
    running = lambda: "malo" not in (home / "args").read_text()                      # noqa: E731
    monkeypatch.setattr(F, "alive", running)
    seen = []

    class Done(Exception):
        pass

    def sleep(s):                                                                    # el servidor de mentira: el malo se cae
        if not running():
            (home / "registro" / "arranque").write_text("llama_model_load: error loading model: unknown model architecture: 'raro'\n")
            (home / "registro" / "salio").write_text((home / "vuelta").read_text())
        seen.append(L.state())
        if seen[-1]["status"] == "listo" and seen[-1]["notice"]:
            raise Done
        assert len(seen) < 200
    monkeypatch.setattr(F.time, "sleep", sleep)
    with pytest.raises(Done):
        F.serve()
    st = seen[-1]
    assert st["active"] == "bueno" and "malo" in st["notice"] and "no conoce" in st["notice"] and json.loads((home / "plan.json").read_text())["model"] == "bueno"


@pytest.mark.parametrize("said,code", [("error: invalid argument: --nada", "parametro --nada"), ("ggml: failed to allocate CUDA0 buffer", "memoria"), ("raro", "arranque")])
def test_why_it_did_not_start(home, said, code):
    (home / "registro" / "arranque").write_text(said)
    (home / "registro" / "salio").write_text("7\n")
    assert F.why("7") == code and F.why("8") is None


def test_whoever_used_the_old_one_moves_to_the_new_one(tmp_path, monkeypatch):
    import asyncio

    from hmi import crew, team, team_actions
    f = tmp_path / "opencode.json"
    f.write_text(json.dumps({"model": "esta/viejo", "provider": {"esta": {"options": {"baseURL": M.LOCAL_URL}, "models": {"viejo": {"name": "viejo"}, "nuevo": {"name": "nuevo"}}},
                                                                "otra": {"options": {"baseURL": "http://10.0.0.2:8080/v1"}, "models": {"x": {}}}}}))
    monkeypatch.setattr(team, "opencode_path", lambda: f)
    uses = {"dev": "esta/viejo", "qa": "", "ui": "otra/x"}
    monkeypatch.setattr(crew, "names", lambda: list(uses))
    monkeypatch.setattr(team_actions, "agent_opencode", lambda n: uses[n])

    async def choose(name, model, *a):
        uses[name] = model

    async def models(*a):
        return ["esta/viejo", "esta/nuevo", "otra/x"]
    monkeypatch.setattr(team_actions, "set_agent_opencode", choose)
    monkeypatch.setattr(team, "opencode_models", models)
    asyncio.run(team.local_swapped(M.LOCAL_URL, "nuevo"))
    cfg = json.loads(f.read_text())
    assert cfg["model"] == "esta/nuevo" and list(cfg["provider"]["esta"]["models"]) == ["nuevo"] and cfg["provider"]["otra"]["models"] == {"x": {}}
    assert uses == {"dev": "esta/nuevo", "qa": "", "ui": "otra/x"}
