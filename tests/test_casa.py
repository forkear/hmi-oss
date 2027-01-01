"""«Usar todos los días»: la ficha de cada proyecto, la conexión con la casa y quién puede publicar."""

import hashlib
import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from casa.ficha import FichaError, revisar
from hmi import casa, preview, projects, sandbox, stack_init, users
from hmi.config import settings


def git(d, *a):
    subprocess.run(["git", "-C", str(d), "-c", "user.name=x", "-c", "user.email=x@x", *a], check=True, capture_output=True)


@pytest.fixture
def home(tmp_path, monkeypatch):
    for k, v in {"data_dir": tmp_path / "data", "cert_file": tmp_path / "certs" / "server.crt"}.items():
        object.__setattr__(settings, k, v) if hasattr(type(settings), "__slots__") else monkeypatch.setitem(settings.__dict__, k, v)
    (tmp_path / "data").mkdir()
    (tmp_path / "certs").mkdir()
    monkeypatch.setattr(projects, "root", lambda: tmp_path / "proyectos")
    return tmp_path


def project(home, slug, files, ignore=""):
    d = home / "proyectos" / slug
    d.mkdir(parents=True)
    for n, t in {**files, ".gitignore": ignore}.items():
        (d / n).parent.mkdir(parents=True, exist_ok=True)
        (d / n).write_text(t)
    git(d, "init", "-q", "-b", "main")
    git(d, "add", "-A")
    git(d, "commit", "-qm", "t_ab12: Primera versión (nova, hecha)")
    return d


def test_una_pagina_se_publica_como_sitio(home):
    project(home, "juego", {"index.html": "<h1>hola</h1>"})
    f = casa.sheet("juego")
    assert f["tipo"] == "sitio" and f["cambio"] == "Primera versión" and f["version"]


def test_una_aplicacion_lleva_su_comando_y_lo_que_guarda(home, monkeypatch):
    d = project(home, "notas", {"app.py": "x"}, "*.db\nuploads/\n.env\nnode_modules/\n")
    for n in ("mis.db", "uploads/a/foto.jpg", "node_modules/x/cache.db", ".env"):
        (d / n).parent.mkdir(parents=True, exist_ok=True)
        (d / n).write_text("x")
    monkeypatch.setattr(preview, "config", lambda s: {"command": ["python", "app.py", "--port", "{port}"], "setup": "pip install x"})
    monkeypatch.setattr(preview, "describe", lambda s: {"kind": "server"})
    f = casa.sheet("notas")
    assert f["comando"] == "python app.py --port $PORT" and f["preparar"] == "pip install x" and not f["base"]
    assert set(f["guarda"]) == {"db.sqlite3", "media/", "mis.db", "uploads/"}
    monkeypatch.setattr(sandbox, "env_file_vars", lambda b: {"DATABASE_URL": "postgres://x"})
    assert casa.sheet("notas")["base"]


def test_django_no_queda_mirando_el_codigo(home, monkeypatch):
    project(home, "dj", {"manage.py": "x"})
    monkeypatch.setattr(preview, "config", lambda s: {"command": "python manage.py runserver 127.0.0.1:$PORT"})
    monkeypatch.setattr(preview, "describe", lambda s: {"kind": "server"})
    assert casa.sheet("dj")["comando"].endswith("--noreload")


def test_un_programa_de_terminal_no_se_publica(home, monkeypatch):
    project(home, "hola", {"main.c": "x"})
    monkeypatch.setattr(preview, "describe", lambda s: {"kind": "console"})
    with pytest.raises(casa.CasaError):
        casa.sheet("hola")


@pytest.mark.parametrize("mal", [{"slug": "../x"}, {"guarda": ["../otra"]}, {"guarda": ["/etc"]}, {"tipo": "otro"}, {"v": 9}])
def test_la_ficha_no_acepta_cualquier_cosa(mal):
    with pytest.raises(FichaError):
        revisar({"v": 1, "slug": "a", "nombre": "A", "tipo": "web", "comando": "x", **mal})


def ca(home, limits=""):
    c = home / "certs"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-keyout", str(c / "ca.key"), "-out", str(c / "ca.crt"),
                    "-subj", "/CN=x", *(["-addext", f"nameConstraints=critical,{limits}"] if limits else [])], check=True, capture_output=True)
    return c / "ca.crt"


def test_el_certificado_solo_lleva_nombres_que_la_autoridad_admite(home):
    cert = ca(home, "permitted;DNS:lan,permitted;DNS:localhost,permitted;IP:192.168.0.0/255.255.0.0,permitted;IP:127.0.0.0/255.0.0.0")
    names = stack_init.signable(["192.168.1.5", "100.64.0.9", "juegos.lan", "host.docker.internal", "malan", "x\nDNS:banco.com"], cert)
    assert names == ["IP:192.168.1.5", "DNS:juegos.lan", "IP:127.0.0.1", "DNS:localhost"]


@pytest.fixture
def server(home):
    """Una casa de mentira que anota qué clave le mandaron."""
    import ssl
    k, c = home / "k", home / "c"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-keyout", str(k), "-out", str(c), "-subj", "/CN=casa"], check=True, capture_output=True)
    seen = []

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.headers.get("Authorization"))
            b = json.dumps({"ok": True, "nombres": [], "csr": "", "apps": []}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def log_message(self, *a):
            pass
    s = HTTPServer(("127.0.0.1", 0), H)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(c, k)
    s.socket = ctx.wrap_socket(s.socket, server_side=True)
    s.handle_error = lambda *a: None
    threading.Thread(target=s.serve_forever, daemon=True).start()
    pub = subprocess.run(["openssl", "x509", "-in", str(c), "-pubkey", "-noout"], check=True, capture_output=True).stdout
    der = subprocess.run(["openssl", "pkey", "-pubin", "-outform", "DER"], input=pub, check=True, capture_output=True).stdout
    yield f"127.0.0.1:{s.server_port}", hashlib.sha256(der).hexdigest()[:32], seen
    s.shutdown()


def test_la_clave_no_viaja_si_no_es_la_casa(server):
    address, _, seen = server
    with pytest.raises(casa.CasaError):
        casa.connect(address, "s" * 43 + "." + "0" * 32)
    assert not seen and not casa.houses()


def test_se_conecta_y_queda_guardada_en_privado(server):
    address, fp, seen = server
    casa.connect(address, "s" * 43 + "." + fp)
    assert seen == ["Bearer " + "s" * 43] and casa.listing() == {"connected": True, "apps": [], "lost": {},
                                                             "casas": [{"id": "casa", "name": "", "address": f"https://{address}", "local": False}]}
    assert (settings.data_dir / "casa.json").stat().st_mode & 0o777 == 0o600
    casa.connect(address, "s" * 43 + "." + fp, "La del garaje")            # la misma otra vez: no se repite
    assert [x["name"] for x in casa.listing()["casas"]] == ["La del garaje"]
    casa.rename("casa", "Garaje")
    casa.connect(address, "s" * 43 + "." + fp)
    assert casa.houses()[0]["name"] == "Garaje"
    casa.forget("casa")
    assert casa.listing() == {"connected": False, "apps": [], "casas": [], "lost": {}}


def test_la_clave_nueva_entra_sola_solo_si_es_la_misma_casa(server):
    address, fp, seen = server
    with pytest.raises(casa.CasaError):
        casa.rekey("n" * 43 + "." + fp)                  # sin ninguna conectada
    casa.connect(address, "s" * 43 + "." + fp)
    with pytest.raises(casa.CasaError):
        casa.rekey("n" * 43 + "." + "0" * 32)            # la clave de otra casa
    assert casa.houses()[0]["key"] == "s" * 43
    casa.rekey("n" * 43 + "." + fp)
    assert casa.houses()[0]["key"] == "n" * 43 and casa.houses()[0]["url"] == f"https://{address}" and seen[-1] == "Bearer " + "n" * 43


def test_eliminar_un_proyecto_en_uso_avisa_y_limpia(home, monkeypatch):
    pedidos, apps = [], [{"slug": "gastos", "versiones": [{"n": 1}]}]

    def ask(method, path, d=None, **k):
        pedidos.append((path, k.get("json")))
        if path.endswith("/quitar"):
            apps.clear()
        return {"apps": list(apps)}
    monkeypatch.setattr(casa, "_ask", ask)
    assert casa.purge("gastos", False, False) == "" and not pedidos           # sin casa conectada no hay nada que limpiar
    monkeypatch.setattr(casa, "houses", lambda: [{"id": "casa", "url": "https://x:8490"}])
    with pytest.raises(casa.CasaError, match="en uso"):
        casa.purge("gastos", False, False)                                   # sin haber visto el aviso, no
    assert apps
    assert casa.purge("gastos", True, True) == "used" and ("/api/apps/gastos/quitar", {"copias": "ultima"}) in pedidos
    assert casa.purge("otro", False, False) == ""


def test_si_la_casa_no_contesta_no_se_borra_lo_que_esta_en_uso(home, monkeypatch):
    def ask(*a, **k):
        raise casa.CasaError("apagada")
    monkeypatch.setattr(casa, "_ask", ask)
    monkeypatch.setattr(casa, "houses", lambda: [{"id": "casa", "url": "https://x:8490"}])
    casa._note("casa", {"gastos": True, "fallida": False})
    with pytest.raises(casa.CasaError, match="no se borró nada"):
        casa.purge("gastos", True, False)
    assert casa.purge("nunca-publicado", True, False) == "" and casa.purge("fallida", True, False) == ""


@pytest.mark.parametrize("a", ["http://192.168.1.5:8490", "https://u:p@x:8490", "", "https://x:99999", "ftp://x"])
def test_direcciones_que_no_van(a):
    with pytest.raises(casa.CasaError):
        casa._address(a)


def test_quien_puede():
    assert users.allowed("observador", "casa_open")
    assert not users.allowed("dev", "casa_do", "publish") and users.allowed("lider", "casa_do", "publish")
    assert not users.allowed("lider", "casa_connect") and users.allowed("dueno", "casa_connect")


def test_la_direccion_es_la_misma_con_la_que_se_entro():
    here, there = {"url": f"https://{casa.LOCAL}:8490"}, {"url": "https://10.0.0.7:8490"}
    assert casa._url({"puerto": 8471}, "192.168.1.9:8443", here) == "https://192.168.1.9:8471"
    assert casa._url({"puerto": 8471}, "hmi.lan", there) == "https://10.0.0.7:8471"
    assert casa._url({"url": "https://app-x.lan"}, "hmi.lan", here) == "https://app-x.lan"


# ---------------------------------------------------------------- más de una casa

def app(slug, n=1):
    return {"slug": slug, "nombre": slug, "estado": "bien", "versiones": [{"n": i + 1, "version": "a", "cambio": "", "cuando": 1} for i in range(n)], "respaldos": []}


@pytest.fixture
def two(home, monkeypatch):
    """Dos casas de mentira. `down`: las que no contestan. `asked`: a cuál se le pidió qué."""
    casa._save([{"id": i, "url": f"https://{i}:8490", "key": "k", "cert": "c", "fp": i} for i in ("casa", "casa-2")])

    class W:
        apps, down, asked = {"casa": [], "casa-2": []}, set(), []

    def ask(method, path, d, **k):
        if d["id"] in W.down:
            raise casa.CasaError("no responde")
        if method == "POST":
            W.asked.append((d["id"], path.removeprefix("/api/apps/")))
            if path.endswith("/quitar"):
                W.apps[d["id"]] = [a for a in W.apps[d["id"]] if a["slug"] != path.split("/")[3]]
        return {"apps": list(W.apps[d["id"]]), "pase": "p", "puerto": 1, "maquina": {"libre": 1}}
    monkeypatch.setattr(casa, "_ask", ask)
    return W


def test_cada_pedido_va_a_la_casa_donde_vive(two):
    two.apps["casa"], two.apps["casa-2"] = [app("a")], [app("b")]
    assert {a["slug"]: a["casa"] for a in casa.listing()["apps"]} == {"a": "casa", "b": "casa-2"}
    casa.act("b", "off", {})
    casa.act("a", "backup", {})
    assert casa.open_url("b", "hmi.lan").startswith("https://casa-2:1/")
    assert two.asked == [("casa-2", "b/apagar"), ("casa", "a/respaldar"), ("casa-2", "b/pase")]
    with pytest.raises(casa.CasaError):
        casa.act("nueva", "off", {})                     # no se adivina
    casa.machine_do("casa-2", "mirar")
    assert two.asked[-1][0] == "casa-2"


def test_si_una_se_apaga_la_otra_sigue(two):
    two.apps["casa"], two.apps["casa-2"] = [app("a")], [app("b")]
    casa.listing()
    two.down.add("casa-2")
    x = casa.listing()
    assert [a["slug"] for a in x["apps"]] == ["a"] and x["lost"] == {"b": "casa-2"} and [("error" in c) for c in x["casas"]] == [False, True]
    with pytest.raises(casa.CasaError, match="no se borró nada"):
        casa.purge("b", True, False)
    assert casa.purge("a", True, False) == "used"


def test_publicar_pide_elegir_y_no_la_duplica(two, home, monkeypatch):
    project(home, "web", {"index.html": "<h1>x</h1>"})
    with pytest.raises(casa.CasaError, match="Elegí"):
        casa.publish("web")
    casa.publish("web", "casa-2")
    assert two.asked == [("casa-2", "web/version")] and casa._known()["web"] == ("casa-2", False)
    two.apps["casa-2"] = [app("web")]
    casa.listing()
    casa.publish("web")                                  # la próxima ya sabe
    assert two.asked[-1] == ("casa-2", "web/version")
    with pytest.raises(casa.CasaError, match="Ya está en uso"):
        casa.publish("web", "casa")


def test_en_dos_a_la_vez_se_ve_una_y_se_limpian_las_dos(two):
    two.apps["casa-2"] = [app("a")]
    casa.listing()
    two.apps["casa"] = [app("a", 3)]
    x = casa.listing()["apps"]
    assert len(x) == 1 and x[0]["casa"] == "casa-2" and x[0]["also"] == ["casa"]
    assert casa.purge("a", True, False) == "used" and not two.apps["casa"] and not two.apps["casa-2"] and casa._known() == {}


def test_lo_guardado_cuando_habia_una_sola_sigue_valiendo(home):
    (settings.data_dir / "casa.json").write_text(json.dumps({"url": "https://x:8490", "key": "k", "cert": "c", "fp": "f"}))
    (settings.data_dir / "casa-en-uso.json").write_text('["a"]')
    assert [x["id"] for x in casa.houses()] == ["casa"] and casa._known() == {"a": ("casa", True)}
