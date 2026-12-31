"""Los idiomas: que no falte traducir nada, que los datos calcen, y que cada cuenta vea la app en el suyo."""

import ast
import json
import re
from pathlib import Path

import pytest

from hmi import i18n
from hmi.users import UserStore, allowed

ROOT = Path(__file__).parent.parent
JS = ROOT / "public" / "js"


def js_keys() -> set[str]:
    """Los textos marcados con T en el JS. En T`…${x}…` cada dato es {0}, {1}… (cuenta llaves: puede haber otra T adentro)."""
    out = set()
    for f in JS.glob("*.js"):
        s = f.read_text()
        if f.name == "i18n.js":
            continue
        out |= {json.loads(f'"{m}"') for m in re.findall(r'(?<![\w$.])T\("((?:[^"\\]|\\.)*)"\)', s)}
        for m in re.finditer(r"(?<![\w$.])T`", s):
            i, key, n = m.end(), "", 0
            while s[i] != "`":
                if s.startswith("${", i):
                    depth, i = 1, i + 2
                    while depth:
                        depth += {"{": 1, "}": -1}.get(s[i], 0)
                        i += 1
                    key, n = key + "{%d}" % n, n + 1
                else:
                    step = 2 if s[i] == "\\" else 1
                    key, i = key + (json.loads(f'"{s[i:i + 2]}"') if step == 2 else s[i]), i + step
            out.add(key)
    return out


def py_keys() -> set[str]:
    out = set()
    for f in (ROOT / "hmi").rglob("*.py"):
        for n in ast.walk(ast.parse(f.read_text())):
            if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "T" and n.args and isinstance(n.args[0], ast.Constant):
                out.add(n.args[0].value)
    return out


def js_dict(lang: str) -> dict:
    s = (JS / "lang" / f"{lang}.js").read_text()
    return json.loads(s[s.index("{"):s.rindex("}") + 1])


OTHERS = [x for x in i18n.LANGS if x != "es"]


@pytest.mark.parametrize("lang", OTHERS)
def test_no_falta_traducir_nada(lang):
    d = js_dict(lang)
    assert len(js_keys()) > 1500
    assert sorted(k for k in js_keys() if not d.get(k)) == []
    assert sorted(k for k in py_keys() if not i18n.catalog(lang).get(k)) == []


@pytest.mark.parametrize("lang", OTHERS)
def test_la_traduccion_no_pide_datos_que_no_hay(lang):
    slots = lambda s: set(re.findall(r"\{\d+[^}]*\}|\$\d", s))
    for d in (js_dict(lang), i18n.catalog(lang)):
        assert [k for k, v in d.items() if slots(v) - slots(k)] == []


@pytest.mark.parametrize("lang", OTHERS)
def test_las_etiquetas_que_manda_el_servidor_estan_traducidas(lang):
    from hmi import effort, help as guides, pulse, team, team_actions, usage, users, voices
    labels = [*users.ROLES.values(), *effort.LABELS.values(), *usage.KINDS.values(), *voices.LANGS.values(), *voices.QUALITY.values(),
              *voices.SPEAKER_NAMES.values(), *(x for g in guides.DOCS for x in g[1:3]),
              *pulse.EVENT_KINDS.values(),
              *(r[k] for r in team_actions.ROLES.values() for k in ("label", "description") if r[k]),
              *(h for _, h in team.ACCOUNT_PROVIDERS.values() if " " in h)]
    d = js_dict(lang)
    assert [x for x in labels if x not in d] == []


def test_los_idiomas_son_los_mismos_en_la_app_y_en_el_servidor():
    s = (JS / "i18n.js").read_text()
    assert dict(re.findall(r'(\w+): "([^"]+)"', s.split("LANGS = {")[1].split("}")[0])) == i18n.LANGS


def test_t_usa_el_idioma_y_si_falta_deja_el_castellano():
    i18n.use("en")
    try:
        assert i18n.T("vence en {0:.0f} días", 3.2) == "expires in 3 days"
        assert i18n.T("algo sin traducir") == "algo sin traducir"
    finally:
        i18n.use("")
    assert i18n.norm("EN_us") == "en" and i18n.norm("xx") == "es"


def test_cada_cuenta_elige_su_idioma(tmp_path):
    u = UserStore(tmp_path / "users.json")
    u.add("ana", "clave-larga-1", "observador")
    assert u.get("ana")["ui_lang"] == ""
    u.set_lang("ana", "en", "ui_lang")
    assert u.get("ana")["ui_lang"] == "en" and u.get("ana")["lang"] == ""      # el de hablar es otro
    assert allowed("observador", "ui_lang")


def test_los_agentes_escriben_en_el_idioma_de_la_instalacion(monkeypatch):
    monkeypatch.setenv("HMI_LANG", "es")
    assert i18n.prompt("respondé en castellano") == "respondé en castellano" and i18n.rule() == ""
    monkeypatch.setenv("HMI_LANG", "en")
    out = i18n.prompt("respondé en castellano rioplatense, de vos, con VEREDICTO: APROBADO")
    assert "castellano" not in out and "in English" in out and "VEREDICTO: APROBADO" in out
    assert i18n.prompt("hola", "es") == "hola"              # una cuenta en castellano en una instalación en inglés


def test_las_reglas_entienden_los_dos_idiomas(monkeypatch):
    from hmi import flows, mood, people, proposals
    from hmi.meeting import only_agrees
    for t in ("Revisar el login", "Review the login", "Audit dependencies", "Analyze the database queries"):
        assert proposals.is_review(t), t
    for t in ("Add a price filter", "Review page for products", "Create the inventory list", "Inventory screen"):
        assert not proposals.is_review(t), t
    assert proposals.classify("Encrypt the session secrets") == "security"
    assert proposals.classify("Increase test coverage") == "quality"
    assert proposals.classify("Add a dark mode") == "feature"
    assert flows.verdict("VEREDICTO: CAMBIOS") == flows.verdict("Verdict: CHANGES") == "changes"
    assert flows.verdict("VEREDICTO: APROBADO") == flows.verdict("VEREDICTO: APPROVED") == "ok"
    assert only_agrees("Good idea, I agree.", []) and not only_agrees("Good idea, but it's expensive.", [])
    assert people.CUE.search("From now on call me Sam") and not people.CUE.search("Create a task for the store")
    assert mood.classify("happy") == mood.classify("alegria") and mood.classify("wave") == mood.classify("saludar")


def test_las_paginas_sueltas_traen_los_dos_idiomas():
    from html.parser import HTMLParser

    class Count(HTMLParser):
        def __init__(self):
            super().__init__()
            self.n = {"es": [], "en": []}

        def handle_starttag(self, tag, attrs):
            lang = dict(attrs).get("lang")
            if lang and tag != "html":
                self.n[lang].append(tag)
    for page in ("ca.html", "licencias.html"):
        c = Count()
        c.feed((JS.parent / page).read_text())
        assert c.n["es"] and c.n["es"] == c.n["en"], page


def test_sin_la_voz_de_siempre_habla_una_en_el_idioma_de_la_instalacion(monkeypatch):
    import dataclasses

    from hmi import voices
    monkeypatch.setattr(voices, "settings", dataclasses.replace(voices.settings, lang="en"))
    monkeypatch.setattr(voices, "installed", lambda: {"es_ES-davefx-medium": 1, "en_US-amy-medium": 1})
    assert voices._first() == "en_US-amy-medium"
    monkeypatch.setattr(voices, "installed", lambda: {"es_ES-davefx-medium": 1})
    assert voices._first() == "es_ES-davefx-medium"


def test_lo_que_escribe_el_css_tambien_esta_en_ingles():
    css = (ROOT / "public" / "css" / "app.css").read_text(encoding="utf-8")
    rules = dict(re.findall(r'(?:^|\})\s*([^{}@]+?)\s*\{[^{}]*?content:\s*"([^"]*)"', css))
    words = {sel: text for sel, text in rules.items() if re.search(r"[^\W\d_]{2,}", text) and text != "ERROR //" and "lang=" not in sel}
    assert words and [sel for sel in words if f'html[lang="en"] {sel}' not in rules] == []


# ---------------------------------------------------------------- que nadie se olvide la T

SPANISH = re.compile(r"[áéíóúñ¿¡]|\b(?:el|la|los|las|del|que|con|para|una?|falta|listo|guardado|quitado|sin|ya|tareas?|agente|servidor|clave|pide|cambios)\b", re.I)
# Lo que dicen estos módulos lo leen los agentes (en castellano: ver i18n.prompt) o queda en el registro técnico, no en la pantalla
NOT_FOR_PEOPLE = {"planning.py", "team_cli.py", "mcp_server.py", "docker_guard.py", "capture.py", "hermes_py.py", "project_memory.py",
                  "skill_check.py", "deliverables.py", "asked.py"}


def loose(node):
    """Los textos en castellano de una expresión que no pasan por T."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        text = node.value
    elif isinstance(node, ast.JoinedStr):
        text = "".join(v.value for v in node.values if isinstance(v, ast.Constant))
    else:
        inner = {ast.IfExp: ("body", "orelse"), ast.BinOp: ("left", "right")}.get(type(node), ())
        return [x for part in inner for x in loose(getattr(node, part))]
    return [text] if SPANISH.search(text) else []


def test_lo_que_el_servidor_le_dice_a_una_persona_pasa_por_t():
    said = ("message", "error", "note")
    missing = []
    for f in sorted((ROOT / "hmi").rglob("*.py")):
        if f.name in NOT_FOR_PEOPLE:
            continue
        for n in ast.walk(ast.parse(f.read_text())):
            found = []
            if isinstance(n, ast.Raise) and isinstance(n.exc, ast.Call):
                found = n.exc.args
            elif isinstance(n, ast.Dict):
                found = [v for k, v in zip(n.keys, n.values) if isinstance(k, ast.Constant) and k.value in said]
            elif isinstance(n, ast.Assign) and any(getattr(t, "id", "") in said for t in n.targets):
                found = [n.value]
            elif isinstance(n, ast.Call) and getattr(n.func, "id", "") in ("print", "Check"):
                found = n.args
            missing += [f"{f.name}:{n.lineno} {t[:80]}" for x in found for t in loose(x)]
    fine = ("origen no permitido",                    # se rechaza antes de saber quién es: no se muestra
            "cambio en el servidor",                  # lo traduce la pantalla
            "La verificación automática encontró")    # se lo dice al agente
    assert [m for m in missing if not any(x in m for x in fine)] == []


def test_lo_que_muestra_una_pantalla_pasa_por_t():
    """Los textos con datos o en una condición son los que se escapan: `${n} listas`, x ? "tarea" : "tareas"."""
    missing = []
    for f in sorted(JS.glob("*.js")):
        if f.name == "i18n.js":
            continue
        for i, line in enumerate(f.read_text().splitlines(), 1):
            line = re.sub(r"(?<!:)//\s.*$", "", line)
            line = re.sub(r"(?<![\w$.])T\(\"(?:[^\"\\]|\\.)*\"\)", "", line)
            for m in re.finditer(r"[?:] \"([^\"\\]*)\"|(?<![T\w])`([^`]*\$\{[^`]*)`", line):
                text = m[1] if m[1] is not None else re.sub(r"\$\{[^}]*\}", "", m[2])
                if SPANISH.search(text) and " " in text.strip() and not re.search(r"[<>{}=;]|varying|uniform", text):
                    missing.append(f"{f.name}:{i} {text[:80]}")
    assert missing == []


# ---------------------------------------------------------------- la terminal

SCRIPTS = [ROOT / "hmictl", ROOT / "instalar", *sorted((ROOT / "deploy").glob("*.sh"))]


def commands() -> dict[str, str]:
    """{inglés: castellano} de hmictl."""
    body = (ROOT / "hmictl").read_text().split("en_castellano() {")[1].split("esac")[0]
    return {en: es for names, es in re.findall(r"([\w|ñ-]+)\) echo ([a-z-]+) ;;", body) for en in names.split("|")}


def test_cada_comando_anda_en_los_dos_idiomas():
    s, pairs = (ROOT / "hmictl").read_text(), commands()
    real = set(re.findall(r"^  ([a-z-]+)\)", s.split('case "$(en_castellano')[1], re.M))
    assert set(pairs.values()) | {"logs", "doctor"} == real
    shown = re.findall(r'cmd "\$\(L "([^"]+)" "([^"]+)"\)"', s)
    assert len(shown) >= 14
    for es, en in shown:                                             # la ayuda muestra nombres que existen
        assert all(w in real for w in re.findall(r"(?:^|\| )([a-z-]+)", es)) and all(w in pairs or w in real for w in re.findall(r"(?:^|\| )([a-z-]+)", en))


def test_los_mensajes_nombran_los_comandos_en_su_idioma():
    pairs = commands()
    same = {"logs", "doctor", "infra"}                               # se llaman igual en los dos
    real, spanish = set(pairs.values()) | same, set(pairs.values()) - same
    texts = [(k, v) for d in (js_dict("en"), i18n.catalog("en")) for k, v in d.items()]
    for f in SCRIPTS:
        texts += re.findall(r'L "((?:[^"\\]|\\.)*)" "((?:[^"\\]|\\.)*)"', f.read_text())
    used = lambda t: set(re.findall(r"\./hmictl ([a-z-]+)", t))  # noqa: E731
    for es, en in texts:
        assert used(es) <= real and not used(en) & spanish and used(en) <= set(pairs) | same, (es, en)
        assert "./instalar" not in en, en


def test_el_instalador_se_explica_en_los_dos_idiomas():
    import os
    import subprocess
    env = {k: v for k, v in os.environ.items() if k not in ("HMI_LANG", "HMI_SUGERIDO")}
    run = lambda *a, **e: subprocess.run(a, cwd=ROOT, env={**env, **e}, capture_output=True, text=True, timeout=20)  # noqa: E731
    es, en = run("./instalar", "--ayuda", HMI_LANG="es"), run("./install", "--help", HMI_LANG="es")
    assert es.returncode == en.returncode == 0 and "--carpeta" in es.stdout and "--folder" in en.stdout
    body = (ROOT / "instalar").read_text()
    for text in (es.stdout, en.stdout):
        assert all(f"{o})" in body or f"{o}|" in body for o in re.findall(r"--[a-z]+", text))
    bad = run("./install", "--nada")
    assert bad.returncode == 2 and "unknown" in bad.stderr
