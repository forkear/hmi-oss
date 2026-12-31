"""Programas de consola: cómo se ejecutan, cómo se comprueban, y las terminales."""
import json
import subprocess
from types import SimpleNamespace

import pytest

from hmi import console, languages, project_draft, projects, proposals, terminal


def put(base, **files):
    for name, text in files.items():
        f = base / name.replace("__", ".").replace("_slash_", "/")
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
    return base


MAIN = "int main(void) { return 0; }"


def test_detecta_como_se_ejecuta(tmp_path):
    def run(name, **files):
        return console.detect(put(tmp_path / name, **files))
    (tmp_path / "vacia").mkdir()
    assert console.detect(tmp_path / "vacia") is None
    assert run("web", index__html="<p>", main__py="x") is None                                   # una web no es un programa de consola
    assert run("react", src_slash_index__js="x", public_slash_index__html="<p>") is None
    c = run("c", main__c=MAIN)
    assert c["lang"] == "c" and "main.c" in c["build"] and c["run"] == "/tmp/programa"
    mk = run("mk", main__c=MAIN, Makefile="CC = gcc\nTARGET = hola_mundo\n\nall: $(TARGET)\n\n$(TARGET): main.c\n\t$(CC) -o $@ $<\n")
    assert (mk["build"], mk["run"]) == ("make", "./hola_mundo")
    assert run("mk2", suma__c=MAIN, Makefile=".PHONY: clean\nsuma: suma.c\n\tgcc -o suma suma.c\n")["run"] == "./suma"
    assert run("dos", a__c=MAIN, b__c=MAIN) is None                                              # dos programas: que lo diga el agente
    assert run("py", main__py="print(1)", test_main__py="x")["run"] == "python3 main.py"
    assert run("sh", clima__sh="curl x")["run"] == "bash clima.sh"
    d = run("cs", Agenda__csproj="<Project/>", Program__cs="Console.WriteLine(1);")
    assert (d["lang"], d["build"][:12], d["run"]) == ("csharp", "dotnet build", "dotnet run --no-build --")
    assert run("cs1", Program__cs="Console.WriteLine(1);")["run"] == "dotnet run Program.cs --"
    assert run("rs", Cargo__toml="[package]", src_slash_main__rs="fn main(){}")["lang"] == "rust"
    assert run("go", go__mod="module x", main__go="package main")["run"] == "go run ."


def test_hmi_run_json(tmp_path):
    put(tmp_path, main__c=MAIN)
    (tmp_path / console.FILE).write_text(json.dumps({"build": "make\nrm -rf x", "run": "./s", "examples": [
        {"name": "a", "command": "./s 1\n2", "input": "2\n3\n", "exit": True}, {"command": ""}, "x"]}))
    c = console.config(tmp_path)
    assert c["build"] == "make rm -rf x"                       # un salto de línea sería otro comando en la terminal
    assert [(x["command"], x["input"], x["exit"]) for x in c["examples"]] == [("./s 1 2", "2\n3\n", 0)]
    (tmp_path / console.FILE).write_text("{roto")
    assert console.check(tmp_path, [])[0][0] is False


@pytest.fixture
def box(monkeypatch):
    """El entorno aislado, sin contenedores: contesta lo que le digan."""
    from hmi import sandbox
    said = []

    def run(cmd, base, timeout=0, **k):
        said.append(cmd)
        out, code, late = run.answer(cmd)
        return SimpleNamespace(stdout=out, stderr="", returncode=code, timed_out=late)
    run.answer = lambda cmd: ("Suma: 5\n", 0, False)
    monkeypatch.setattr(sandbox, "run", run)
    run.said = said
    return run


def test_comprueba_los_ejemplos(tmp_path, box):
    put(tmp_path, suma__c=MAIN)
    (tmp_path / console.FILE).write_text(json.dumps({"build": "make", "run": "./suma", "examples": [{"command": "./suma 2 3", "expect": "suma:  5"}, {"command": "./suma", "input": "2\n", "expect": "9"}]}))
    r = console.check(tmp_path, [])
    assert [ok for ok, _ in r] == [True, True, False]
    assert "Suma: 5" in r[2][1]                                # el agente ve qué mostró
    assert box.said[2][-1] == "2\n"                            # las respuestas van como datos, no adentro del comando
    box.answer = lambda cmd: ("", 0, "suma" in cmd[2])
    assert "input" in console.check(tmp_path, [])[1][1]        # se quedó esperando: le dice cómo contestarle
    box.answer = lambda cmd: ("error: x", 2, False)
    r = console.check(tmp_path, [])
    assert len(r) == 1 and "error: x" in r[0][1]               # si no compila, no sigue


def test_sin_ejemplos_no_pasa(tmp_path, box):
    put(tmp_path, main__py="print('hola')")
    assert [ok for ok, _ in console.check(tmp_path, [])] == [False]
    (tmp_path / console.FILE).write_text(json.dumps({"run": "python3 main.py", "screen": True}))
    assert all(ok for ok, _ in console.check(tmp_path, []))


@pytest.mark.parametrize("text,kind", [("Un programa que muestre Hola Mundo en C", "console"), ("quiero un script en bash que lea el clima", "console"), ("mi propio grep en Rust", "console"),
                                       ("a command line tool to rename files", "console"), ("ordenamiento por burbuja en c", "console"), ("algoritmo de búsqueda", "console"),
                                       ("una página web en PHP para el club", "static"), ("una web en C++ con wasm", "static"), ("lista de compras para la casa", "static"), ("una app en Flask", "flask"),
                                       ("un juego en canvas", "static"), ("una agenda en C#", "console"), ("calculadora en .NET", "console"), ("una web en .NET", "static"), ("turnos en consultorio", "static")])
def test_tipo_por_lo_que_se_cuenta(text, kind):
    assert projects.guess_kind(text) == kind


def test_nace_y_se_reconoce(monkeypatch, tmp_path):
    monkeypatch.setattr(projects, "root", lambda: tmp_path)
    p = projects.create("Mi grep", "un grep propio", "console", "Rust")
    base = projects.path_of(p["slug"])
    assert projects.lang_of(p["slug"]) == "rust" and "Lenguaje: Rust" in (base / "AGENTS.md").read_text()
    assert not projects.has_work(p["slug"])
    q = projects.create("Hola mundo", "en C", "static")          # nació como web: al cerrar la tarea pasa a consola
    base = projects.path_of(q["slug"])
    put(base, main__c=MAIN)
    assert projects.update_kind(q["slug"]) == "console"
    assert "hmi-run.json" in (base / "AGENTS.md").read_text()
    from hmi import preview
    d = preview.describe(q["slug"])
    assert d["kind"] == "console" and d["run"] and d["lang"] == "c"


def test_el_borrador_dice_el_lenguaje():
    team = [{"id": "nova", "class": "dev"}]
    raw = json.dumps({"name": "Suma", "kind": "console", "lang": "C++", "objetivo": "suma", "team": ["nova"]})
    d = project_draft.parse(raw, "suma en C++", team)
    assert (d["kind"], d["lang"]) == ("console", "cpp")


def test_lenguajes():
    assert languages.clean("Golang") == "go" and languages.clean("cobol") == "" and languages.clean("C#") == languages.clean(".NET") == "csharp"
    assert languages.installed("c") and languages.missing("python") is None
    for spec in languages.EXTRA.values():
        for files in spec["files"].values():
            assert all(u.startswith("https://") and len(sha) == 64 for u, sha in files)


def test_no_se_instala_lo_que_no_coincide(monkeypatch, tmp_path):
    from hmi import sandbox
    monkeypatch.setattr(languages, "_home", lambda: tmp_path)
    monkeypatch.setattr(sandbox, "enabled", lambda: True)
    monkeypatch.setattr(sandbox, "check", lambda: None)
    monkeypatch.setattr(sandbox, "kill", lambda n: None)
    monkeypatch.setattr(sandbox, "_docker", lambda: "docker")
    monkeypatch.setattr(languages.shutil, "disk_usage", lambda p: SimpleNamespace(free=10**12))
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=1, stdout="", stderr="bajado-1: FAILED"))
    with pytest.raises(languages.LanguageError):
        languages.ensure("go")
    assert not languages.installed("go") and list(tmp_path.iterdir()) == []


def test_el_agente_espera_al_lenguaje(monkeypatch):
    import threading
    from hmi import sandbox, worker
    told, gate = [], threading.Event()
    job = SimpleNamespace(task="t_1", folder="/tmp", workspace="/tmp", stop=threading.Event(), said=[], say=lambda t: job.said.append(t))
    monkeypatch.setattr(projects, "lang_of", lambda s: "rust")
    monkeypatch.setattr(sandbox, "enabled", lambda: True)
    monkeypatch.setattr(languages, "missing", lambda x: {"label": "Rust"})
    monkeypatch.setattr(languages, "installed", lambda x: False)
    monkeypatch.setattr(languages, "on_change", told.append)
    monkeypatch.setattr(languages, "_install", lambda x: gate.wait(5))
    threading.Timer(0.3, gate.set).start()
    assert worker._ready_lang(job, "x") == "" and gate.is_set()
    assert told[0]["pct"] == 0 and told[-1]["done"] and "Rust" in job.said[0]

    def broken(x):
        raise OSError("sin red")
    monkeypatch.setattr(languages, "_install", broken)
    assert "sin red" in worker._ready_lang(job, "x") and "sin red" in told[-1]["error"]      # no empieza sin el lenguaje
    gate.clear()
    monkeypatch.setattr(languages, "_install", lambda x: gate.wait(5))
    job.stop.set()
    assert worker._ready_lang(job, "x") == "detenida"
    gate.set()


def test_juntas_no_se_pisan():
    ps = [{"title": "Programa", "by": "nova", "status": "approved", "task": "t_1", "at": 1}, {"title": "Makefile", "by": "nova", "status": "pending"}, {"title": "Otra", "status": "discarded"}]
    before, note = proposals.together(ps, ps[1], True)
    assert before == "t_1" and "Programa" in note and "Otra" not in note
    assert proposals.together(ps, ps[1], False)[0] == ""
    assert proposals.together([ps[1]], ps[1], True) == ("", "")


def test_orden_de_la_reunion():
    from hmi import meeting
    ps = [{"n": 0, "votes": [{"score": 9}]}, {"n": 1, "votes": [{"score": 5}]}]
    meeting.set_order(ps, '{"orden": [1]}')
    assert [p["n"] for p in meeting.rank(ps)] == [0, 1]          # incompleto: queda el de los votos
    meeting.set_order(ps, 'Va: {"orden": [1, 0]}')
    assert [p["n"] for p in meeting.rank(ps)] == [1, 0]


@pytest.mark.asyncio
async def test_avisos_de_la_terminal():
    s = terminal.Session("p", "ana")
    got = []

    class V:
        async def send(self, m):
            got.append(m)
    s.viewers.add(V())
    await s._show("hola\x1b]777;hmi;id")                          # un aviso cortado al medio no se muestra
    await s._show(s.pending + "le;0\x07$ \x1b]777;hmi;run\x07sale\x1b]777;hmi;idle;3\x07$ ")
    assert "".join(m["data"] for m in got if m["type"] == "term_out") == "hola$ sale$ "
    states = [m for m in got if m["type"] == "term_state"]
    assert [x["running"] for x in states] == [True, False] and states[-1]["code"] == 3


def test_permisos():
    from hmi.users import allowed
    assert not allowed("observador", "term_open") and allowed("dev", "term_run") and not allowed("dev", "lang_install") and allowed("lider", "lang_install")


def test_quien_escribe_comandos(monkeypatch, tmp_path):
    import asyncio
    import dataclasses
    monkeypatch.setattr(terminal, "settings", dataclasses.replace(terminal.settings, data_dir=tmp_path))
    assert terminal.who() == "dev" and terminal.free("dev") and not terminal.free("observador")
    asyncio.run(terminal.set_who("lider", {}))
    assert not terminal.free("dev") and terminal.free("lider")
    asyncio.run(terminal.set_who("off", {}))
    assert not terminal.free("dueno")
    with pytest.raises(terminal.TerminalError):
        asyncio.run(terminal.set_who("todos", {}))
    (tmp_path / "terminal.json").write_text("{roto")
    assert terminal.who() == "dueno"
    from hmi.users import allowed
    assert not allowed("lider", "term_who")


def test_sin_terminal_solo_los_comandos_del_proyecto(tmp_path):
    put(tmp_path, main__c=MAIN)
    (tmp_path / console.FILE).write_text(json.dumps({"build": "make", "run": "./s", "examples": [{"command": "./s 1 2"}]}))
    assert terminal.declared(tmp_path, "make && ./s") == "make && ./s" and terminal.declared(tmp_path, "make && ./s 1 2")
    assert terminal.declared(tmp_path, "make && ./s 3 'a b'") == "make && ./s 3 'a b'"
    assert terminal.declared(tmp_path, "make && ./s 1; bash") == "make && ./s '1;' bash"            # va como dato, no abre otro comando
    assert "'$(id)'" in terminal.declared(tmp_path, "make && ./s $(id)")
    for bad in ("bash", "./s", "make && ./sh", "make && ./s '"):
        with pytest.raises(terminal.TerminalError):
            terminal.declared(tmp_path, bad)


@pytest.mark.asyncio
async def test_volver_a_la_carpeta_no_cuenta_como_ejecutar():
    s = terminal.Session("p", "ana")
    got = []

    class V:
        async def send(self, m):
            got.append(m)
    s.viewers.add(V())
    await s._show("\x1b]777;hmi;idle;0;1\x07")
    assert s.away
    got.clear()
    s.moving = True
    await s._show("cd x\x1b]777;hmi;run\x07\x1b]777;hmi;idle;0;0\x07$ ")
    assert not s.away and [m["type"] for m in got] == ["term_out", "term_out"]


def test_typescript_lo_ejecuta_node(tmp_path):
    assert languages.clean("TypeScript") == languages.clean("ts") == "typescript" and languages.installed("typescript")
    (tmp_path / "main.ts").write_text("const a: number = 2;\nconsole.log(a);\n")
    (tmp_path / "tipos.d.ts").write_text("export {};\n")
    (tmp_path / "main.test.ts").write_text("")
    d = console.detect(tmp_path)
    assert (d["lang"], d["run"]) == ("typescript", "node main.ts")
