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
    for f in (ROOT / "hmi").glob("*.py"):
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
    from hmi import effort, help as guides, team, usage, users, voices
    labels = [*users.ROLES.values(), *effort.LABELS.values(), *usage.KINDS.values(), *voices.LANGS.values(), *voices.QUALITY.values(),
              *voices.SPEAKER_NAMES.values(), *(x for g in guides.DOCS for x in g[1:3]),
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
