"""Nodos de modelos: cada tipo de servidor se reconoce y se le saca lo que sabe (contexto, sesiones, tokens)."""

import json

import httpx
import pytest
import yaml

from hmi import nodes as N


def _server(routes: dict):
    """Un servidor falso: {"GET /v1/models": respuesta, "POST /api/show": respuesta, …}; lo demás, 404."""
    def handler(req: httpx.Request) -> httpx.Response:
        key = f"{req.method} {req.url.path}"
        if key not in routes:
            return httpx.Response(404, json={"error": "no"})
        body = routes[key]
        return httpx.Response(200, json=body(req) if callable(body) else body)
    return httpx.MockTransport(handler)


@pytest.fixture
def fake(monkeypatch, tmp_path):
    transports = {}

    def client(key=""):
        return httpx.Client(transport=transports["t"], headers={"Authorization": f"Bearer {key}"} if key else {})

    monkeypatch.setattr(N, "_client", client)
    monkeypatch.setattr(N, "_path", lambda: tmp_path / "nodes.json")
    monkeypatch.setattr(N, "_discovered", lambda: [])
    N._cache.clear()

    def use(routes):
        transports["t"] = _server(routes)
    return use


MODELS = {"GET /v1/models": {"data": [{"id": "qwen", "owned_by": "x"}]}}


def test_llamacpp(fake):
    fake({**MODELS, "GET /props": {"default_generation_settings": {"n_ctx": 81920}, "total_slots": 2},
          "GET /slots": [{"id": 0, "is_processing": True}, {"id": 1, "is_processing": False}],
          "POST /tokenize": lambda req: {"tokens": list(range(len(json.loads(req.content)["content"].split())))}})
    n = N.probe(N.Node(id="a", url=N.norm_url("http://gpu:8080")))
    assert (n.ok, n.kind, n.context, n.sessions, n.busy, n.tokenize) == (True, "llamacpp", 81920, 2, 1, True)
    N.add("http://gpu:8080")


def test_ollama_reads_num_ctx(fake):
    fake({**MODELS, "GET /api/tags": {"models": [{"name": "qwen"}]},
          "POST /api/show": {"parameters": "num_ctx 32768\ntemperature 0.6", "model_info": {"qwen.context_length": 131072}}})
    n = N.probe(N.Node(id="a", url=N.norm_url("http://mac:11434")))
    assert (n.kind, n.context, n.sessions, n.tokenize) == ("ollama", 32768, None, False)


def test_ollama_falls_back_to_model_max(fake):
    fake({**MODELS, "GET /api/tags": {"models": []},
          "POST /api/show": {"parameters": "", "model_info": {"llama.context_length": 131072}}})
    assert N.probe(N.Node(id="a", url=N.norm_url("http://mac:11434"))).context == 131072


def test_lmstudio_uses_the_loaded_context(fake):
    fake({**MODELS, "GET /api/v0/models": {"data": [
        {"id": "a", "state": "not-loaded", "max_context_length": 131072},
        {"id": "qwen", "state": "loaded", "loaded_context_length": 40960, "max_context_length": 131072}]}})
    n = N.probe(N.Node(id="a", url=N.norm_url("http://pc:1234")))
    assert (n.kind, n.context) == ("lmstudio", 40960)


def test_mlx_and_generic_need_declared_values(fake):
    fake({"GET /v1/models": {"data": [{"id": "qwen-mlx", "owned_by": "mlx-community"}]}})
    n = N.probe(N.Node(id="a", url=N.norm_url("http://mac:8080"), declared={"context": 65536, "sessions": 2}))
    assert (n.kind, n.context, n.sessions) == ("mlx", 65536, 2)
    fake({"GET /v1/models": {"data": [{"id": "gpt", "owned_by": "openai"}]}})
    n = N.probe(N.Node(id="b", url=N.norm_url("https://api.example.com/v1")))
    assert (n.kind, n.context, n.ok) == ("openai", None, True)


def test_down_node(fake):
    fake({})
    n = N.probe(N.Node(id="a", url=N.norm_url("http://nadie:1")))
    assert not n.ok and "no responde" in n.error
    with pytest.raises(N.NodeError):
        N.add("http://nadie:1")


def test_add_declare_remove(fake):
    fake({"GET /v1/models": {"data": [{"id": "m"}]}})
    N.add("http://mac:8080", name="MacBook", declared={"context": 32768})
    n = N.find("http://mac:8080")
    assert n.name == "MacBook" and n.context == 32768
    N.declare("http://mac:8080", sessions=2)
    assert N.find("http://mac:8080").sessions == 2
    with pytest.raises(N.NodeError):
        N.declare("http://mac:8080", context=100)                          # fuera de rango
    N.remove("http://mac:8080")
    assert N.find("http://mac:8080") is None


def test_keys_do_not_leak_to_the_ui(fake):
    fake({"GET /v1/models": {"data": [{"id": "m"}]}})
    n = N.add("http://nube:8080", key="sk-secreto")
    assert "key" not in n.public() and n.public()["has_key"] is True


def test_discovers_hermes_and_opencode_servers(monkeypatch, tmp_path):
    home = tmp_path / "hermes"
    (home / "profiles" / "dev").mkdir(parents=True)
    (home / "config.yaml").write_text(yaml.safe_dump({"model": {"base_url": "http://gpu1:8080/v1", "default": "q"}}))
    (home / "profiles" / "dev" / "config.yaml").write_text(yaml.safe_dump({"model": {"base_url": "http://gpu2:8080", "default": "q"}}))
    import dataclasses
    monkeypatch.setattr(N, "settings", dataclasses.replace(N.settings, hermes_home=home))
    from hmi import team
    oc = tmp_path / "opencode.json"          # el archivo de verdad (antes se leía mal: nunca encontraba ninguno)
    oc.write_text('{"provider": {"mac": {"name": "MacBook", "options": {"baseURL": "http://mac:1234/v1"}}}}')
    monkeypatch.setattr(team, "opencode_path", lambda: oc)
    found = {(n.url, n.source) for n in N._discovered()}
    assert found == {("http://gpu1:8080/v1", "hermes"), ("http://gpu2:8080/v1", "hermes"), ("http://mac:1234/v1", "opencode")}


def test_key_for_separates_nodes():
    assert N.key_for("http://gpu1:8080/v1", "qwen") != N.key_for("http://gpu2:8080/v1", "qwen")
    assert N.short_model("/models/Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf") == "Qwen4-35B-A3B-UD-IQ4_XS"


@pytest.fixture
def team(fake, monkeypatch, tmp_path):
    """Hermes de la HMI con el principal en gpu1 y dos subagentes; gpu1 (2 sesiones) y gpu2 (1 sesión)."""
    import dataclasses
    from hmi import team_actions as A
    home = tmp_path / "hermes"
    for name in ("dev", "maria"):
        (home / "profiles" / name).mkdir(parents=True)
        (home / "profiles" / name / "config.yaml").write_text(yaml.safe_dump(
            {"model": {"default": "qwen", "base_url": "http://gpu1:8080/v1", "context_length": 65536}}))
    (home / "config.yaml").write_text(yaml.safe_dump({"model": {"base_url": "http://gpu1:8080/v1", "default": "qwen"}, "kanban": {"max_in_progress": 1}}))
    monkeypatch.setattr(N, "settings", dataclasses.replace(N.settings, hermes_home=home))
    monkeypatch.setattr("hmi.system.HERMES_DIR", home)
    monkeypatch.setattr("hmi.team.profiles", lambda: [{"id": "dev"}, {"id": "maria"}])
    monkeypatch.setattr("hmi.team.role_of", lambda p: {"dev": "dev", "maria": "docs"}[p["id"]])
    monkeypatch.setattr(A, "profile_dir", lambda name: home / "profiles" / name)
    monkeypatch.setattr(A, "existing_profiles", lambda: {"dev", "maria"})
    where = {"dev": "gpu1/qwen", "maria": "gpu1/qwen"}          # «Programa con» de cada uno
    monkeypatch.setattr("hmi.worker.model_for", lambda name, body="": where[name])
    monkeypatch.setattr("hmi.team.provider_urls", lambda: {g: f"http://{g}:8080/v1" for g in ("gpu1", "gpu2")})
    monkeypatch.setattr(N, "_test_where", where, raising=False)

    def slots(n):
        return [{"id": i, "is_processing": False} for i in range(n)]
    def handler(req):
        host, path = req.url.host, req.url.path
        if path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "qwen"}, {"id": "otro"}]})
        if path == "/props":
            return httpx.Response(200, json={"default_generation_settings": {"n_ctx": 65536}})
        if path == "/slots":
            return httpx.Response(200, json=slots(2 if host == "gpu1" else 1))
        return httpx.Response(404)
    fake({})
    import hmi.nodes as mod
    monkeypatch.setattr(mod, "_client", lambda key="": httpx.Client(transport=httpx.MockTransport(handler)))
    N.add("http://gpu1:8080")
    N.add("http://gpu2:8080")
    return home


def test_capacity_keeps_one_session_for_the_chat(team):
    cap = N.capacity()
    # gpu1: 2 sesiones, una queda para la charla con las personas → 1 subagente a la vez
    assert cap["total"] == 1 and cap["by_node"][0]["reserved"] == 1


def test_agents_on_two_servers_raise_capacity(team):
    N._test_where["maria"] = "gpu2/otro"
    assert N.agent_node("maria") == {"url": "http://gpu2:8080/v1", "model": "otro"}
    assert N.agent_node("dev")["url"] == "http://gpu1:8080/v1"
    assert N.capacity()["total"] == 2                        # uno en cada servidor


def test_vision_models_are_detected(fake):
    fake({"GET /v1/models": {"data": [{"id": "qwen3-vl-8b-instruct"}, {"id": "nomic-embed"}]},
          "GET /api/v0/models": {"data": [{"id": "qwen3-vl-8b-instruct", "type": "vlm", "state": "loaded", "loaded_context_length": 8192},
                                          {"id": "nomic-embed", "type": "embeddings"}]}})
    n = N.probe(N.Node(id="a", url=N.norm_url("http://pc:1234")))
    assert n.vision == ["qwen3-vl-8b-instruct"]


def test_vision_by_name_when_the_server_does_not_say(fake):
    fake({"GET /v1/models": {"data": [{"id": "llava-1.6"}, {"id": "qwen"}, {"id": "gemma-3-12b"}]}})
    assert N.probe(N.Node(id="a", url=N.norm_url("http://x:9000"))).vision == ["gemma-3-12b", "llava-1.6"]


def test_eyes_are_set_and_removed(team):
    N.assign_eyes("maria", "http://gpu2:8080", "otro")
    cfg = yaml.safe_load((team / "profiles" / "maria" / "config.yaml").read_text())
    assert cfg["auxiliary"]["vision"]["base_url"] == "http://gpu2:8080/v1"
    assert cfg["auxiliary"]["vision"]["model"] == "otro" and cfg["auxiliary"]["vision"]["provider"] == "custom"
    assert cfg["model"]["default"] == "qwen"                     # sigue pensando con su modelo
    assert N.agent_eyes("maria")["model"] == "otro"
    N.assign_eyes("maria", "")
    assert "auxiliary" not in yaml.safe_load((team / "profiles" / "maria" / "config.yaml").read_text())


def test_spread_moves_an_agent_to_the_free_server(team):
    p = N.spread()
    assert (p["now"], p["best"]) == (1, 2)
    assert [(m["agent"], m["model"], m["node"]) for m in p["moves"]] == [("maria", "gpu2/qwen", N.find("http://gpu2:8080").name)]  # el dev se queda
    N._test_where["maria"] = "gpu2/qwen"
    assert N.spread()["moves"] == [] and N.spread()["now"] == 2           # ya repartidos: nada que hacer


def test_spread_says_why_a_server_does_not_count(team, monkeypatch):
    monkeypatch.setenv("HMI_MODEL_HOSTS", "gpu1:8080")
    p = N.spread()
    assert p["moves"] == [] and p["best"] == p["now"] == 1
    assert len(p["cant"]) == 1 and "hmictl actualizar" in p["cant"][0]["why"]


def test_abilities_come_from_the_server(fake):
    fake({"GET /v1/models": {"data": [{"id": "/m/qwen.gguf", "meta": {"n_params": 56_000_000_000, "n_ctx_train": 1048576, "size": 32_000_000_000}}]},
          "GET /props": {"default_generation_settings": {"n_ctx": 65536}, "modalities": {"vision": True, "audio": False},
                         "chat_template": "{% if enable_thinking %}", "chat_template_caps": {"supports_tools": True}}})
    n = N.probe(N.Node(id="a", url=N.norm_url("http://gpu:8080")))
    i = n.info["/m/qwen.gguf"]
    assert (i["vision"], i["audio"], i["tools"], i["thinking"], i["chat"]) == (True, False, True, True, True)
    assert (i["context"], i["max_context"], i["params"], i["size_gb"]) == (65536, 1048576, "56B", 32.0)


def test_small_or_silent_models_cannot_code(fake):
    fake({"GET /v1/models": {"data": [{"id": "chico"}, {"id": "nomic-embed"}]},
          "GET /api/v0/models": {"data": [{"id": "chico", "type": "llm", "state": "loaded", "loaded_context_length": 8192, "capabilities": ["tool_use"]},
                                          {"id": "nomic-embed", "type": "embeddings"}]}})
    n = N.probe(N.Node(id="a", url=N.norm_url("http://pc:1234")))
    assert "8K" in N.cannot_code(n, "chico") and "no conversa" in N.cannot_code(n, "nomic-embed")


def _lms(fits=65536):
    """Un LM Studio de mentira que recuerda qué tiene cargado."""
    st = {"loaded": {"vl": {"context_length": 8192, "flash_attention": True, "parallel": 4}}, "calls": []}

    def v1(req):
        return {"models": [{"type": "llm", "key": k, "max_context_length": 262144, "size_bytes": 6e9, "params_string": "8B",
                            "loaded_instances": [{"id": k, "config": st["loaded"][k]}] if k in st["loaded"] else []} for k in ("vl", "code")]}

    def v0(req):
        return {"data": [{"id": k, "type": "llm", "state": "loaded" if k in st["loaded"] else "not-loaded", "max_context_length": 262144,
                          "capabilities": ["tool_use"], **({"loaded_context_length": st["loaded"][k]["context_length"]} if k in st["loaded"] else {})}
                         for k in ("vl", "code")]}

    def handler(req):
        path = req.url.path
        if req.method == "GET":
            out = {"/v1/models": {"data": [{"id": "vl"}, {"id": "code"}]}, "/api/v1/models": v1(req), "/api/v0/models": v0(req)}.get(path)
            return httpx.Response(200, json=out) if out else httpx.Response(404)
        b = json.loads(req.content)
        st["calls"].append((path.rsplit("/", 1)[-1], b))
        if path.endswith("/unload"):
            del st["loaded"][b["instance_id"]]
        elif b["context_length"] > fits:
            return httpx.Response(500, json={"error": {"message": "sin memoria"}})
        else:
            st["loaded"][b["model"]] = {k: v for k, v in b.items() if k != "model"}
        return httpx.Response(200, json={"status": "loaded"})
    return st, handler


@pytest.fixture
def lms(fake, monkeypatch):
    fake({})
    st, handler = _lms()
    monkeypatch.setattr(N, "_client", lambda key="": httpx.Client(transport=httpx.MockTransport(handler)))
    N.add("http://pc:1234", "PC")
    return st


def test_lmstudio_reloads_a_model_with_more_context(lms):
    n = N.find("http://pc:1234")
    assert "8K" in N.cannot_code(n, "vl") and N.cannot_code(n, "code") == "no está cargado" and n.info["code"]["context"] is None
    n = N.load_model("http://pc:1234", "vl", 65536)
    assert n.info["vl"]["context"] == 65536 and N.cannot_code(n, "vl") == ""
    assert lms["calls"] == [("unload", {"instance_id": "vl"}), ("load", {"model": "vl", "context_length": 65536, "flash_attention": True})]
    n = N.load_model("http://pc:1234", "code", 32768)             # cambia de modelo: queda uno solo en memoria
    assert list(lms["loaded"]) == ["code"] and n.info["vl"]["loaded"] is False


def test_lmstudio_goes_back_when_it_does_not_fit(lms):
    with pytest.raises(N.NodeError, match="quedó como estaba"):
        N.load_model("http://pc:1234", "code", 131072)
    assert lms["loaded"] == {"vl": {"context_length": 8192, "flash_attention": True}} and not N._loading
    with pytest.raises(N.NodeError):
        N.load_model("http://pc:1234", "vl", 999999)               # más de lo que admite: ni lo toca
    assert list(lms["loaded"]) == ["vl"]


def test_rename_keeps_everything_else(lms):
    N.declare("http://pc:1234", sessions=2)
    n = N.rename("http://pc:1234", "  PC  de juegos ")
    assert n.name == "PC de juegos" and n.sessions == 2 and len(N.listing()) == 1
    with pytest.raises(N.NodeError):
        N.rename("http://pc:1234", "  ")


def test_each_server_action_does_only_its_own_thing(lms, monkeypatch):
    """Cargar o cambiar el nombre no puede quitar el servidor; quitarlo, sí."""
    import asyncio
    from hmi import app, bench, eyes, main_model, team, worker
    sent, removed = [], []

    class Client:
        async def send(self, m):
            sent.append(m)

    async def nothing(*a, **k):
        return None
    monkeypatch.setattr(team, "remove_servers_at", lambda url: removed.append(url))
    monkeypatch.setattr(team, "sync_servers", lambda items: 0)
    monkeypatch.setattr(worker, "running_by_node", lambda: {})
    monkeypatch.setattr(main_model, "current", lambda: {})
    monkeypatch.setattr(bench, "results", lambda: {})
    monkeypatch.setattr(eyes, "public", lambda: {})
    monkeypatch.setattr(N, "capacity", lambda: {})
    monkeypatch.setattr(N, "spread", lambda: {})
    monkeypatch.setattr(app, "team_tuning", nothing)
    monkeypatch.setattr(app, "send_opencode", nothing)
    url = "http://pc:1234/v1"
    do = lambda kind, **m: asyncio.run(app.nodes_action(Client(), kind, {"url": url, **m}))          # noqa: E731
    do("node_rename", name="PC de juegos")
    do("node_load", model="vl", context=65536)
    assert [m.get("error") for m in sent] == [None, None] and removed == []
    assert [n["name"] for n in N._saved()] == ["PC de juegos"] and lms["loaded"]["vl"]["context_length"] == 65536
    monkeypatch.setattr(worker, "running_by_node", lambda: {url: 1})
    do("node_load", model="vl", context=32768)
    assert "trabajando" in sent[-1]["error"] and lms["loaded"]["vl"]["context_length"] == 65536
    do("node_remove")
    assert removed == [url] and N._saved() == []


# ---- por qué no responde, con conexiones de verdad

@pytest.fixture
def real(monkeypatch, tmp_path):
    monkeypatch.setattr(N, "_path", lambda: tmp_path / "nodes.json")
    monkeypatch.setattr(N, "_discovered", lambda: [])
    monkeypatch.setattr(N, "_client", lambda key="": httpx.Client(timeout=httpx.Timeout(0.6, connect=0.6), trust_env=False))
    N._cache.clear()


def _listen(answer: bytes | None):
    """Un servidor que contesta siempre eso (None: acepta y se queda callado)."""
    import socket
    import threading
    s = socket.create_server(("127.0.0.1", 0))
    kept = []

    def loop():
        while True:
            try:
                c, _ = s.accept()
            except OSError:
                return
            kept.append(c)
            if answer is not None:
                c.recv(4096)
                c.sendall(answer)
                c.close()
    threading.Thread(target=loop, daemon=True).start()
    return s, s.getsockname()[1]


def _close(s) -> None:
    """Con shutdown: si no, el que espera en accept() lo deja escuchando un pedido más."""
    import socket
    s.shutdown(socket.SHUT_RDWR)
    s.close()


def _http(status: str, body: str = "{}") -> bytes:
    return f"HTTP/1.1 {status}\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n{body}".encode()


@pytest.mark.parametrize("answer, why", [(None, "tarda"), (_http("401 No"), "clave"), (_http("503 Loading"), "cargando"), (_http("404 No"), "otro"), (_http("200 OK", "hola"), "otro")])
def test_why_it_does_not_answer(real, answer, why):
    s, port = _listen(answer)
    try:
        n = N.probe(N.Node(id="a", url=f"http://127.0.0.1:{port}/v1"))
        assert (n.ok, n.why) == (False, why) and n.tried
    finally:
        _close(s)


def test_the_program_is_closed_or_the_machine_is_not_there(real):
    import errno
    s, port = _listen(None)
    _close(s)
    assert N.probe(N.Node(id="a", url=f"http://127.0.0.1:{port}/v1")).why == "programa"
    assert N.probe(N.Node(id="a", url="http://no-existe.invalid:80/v1")).why == "nombre"
    e = httpx.ConnectError("x")
    e.__cause__ = OSError(errno.EHOSTUNREACH, "no route")
    assert N._why(e) == "apagada" and N._why(httpx.ConnectTimeout("x")) == "apagada"


def test_it_remembers_the_last_time_and_tries_only_that_one(real):
    s, port = _listen(_http("200 OK", json.dumps({"data": [{"id": "qwen-vl"}]})))
    url = f"http://127.0.0.1:{port}/v1"
    N._save([{"id": "a", "url": url, "name": "Ojos"}, {"id": "b", "url": "http://127.0.0.1:1/v1", "name": "Otro"}])
    up = N.check(url)
    assert up.ok and up.seen == up.tried and up.last == ["qwen-vl"]
    _close(s)
    before = N._cache["http://127.0.0.1:1/v1"]
    N._cache[url] = (0, up)
    down = N.check(url)
    assert (down.ok, down.why, down.seen, down.last, down.models) == (False, "programa", up.seen, ["qwen-vl"], [])
    assert N._cache["http://127.0.0.1:1/v1"] is before
    assert next(n for n in N.listing() if n.url == url).public()["why"] == "programa"
    with pytest.raises(N.NodeError):
        N.check("http://127.0.0.1:2/v1")
