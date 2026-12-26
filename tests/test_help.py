"""Ayuda dentro de la app: las guías del repositorio, en el idioma de cada cuenta; la técnica, solo para el Dueño."""

import re

import pytest

from hmi import help as H, users

LANGS = ("es", "en")


def slug(text: str) -> str:
    """El mismo que arman GitHub y headingSlug (public/js/markdown.js)."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text).lower().strip()
    return re.sub(r"[^\w -]", "", text).replace(" ", "-")


@pytest.mark.parametrize("lang", LANGS)
def test_docs_exist_and_technical_is_owner_only(lang):
    ids = {d["id"] for d in H.docs("dueno", lang)}
    assert ids == {d[0] for d in H.DOCS}
    assert all(d["text"].strip() for d in H.docs("dueno", lang))
    for role in ("lider", "dev", "observador"):
        assert "tecnico" not in {d["id"] for d in H.docs(role, lang)}
        assert "guia" in {d["id"] for d in H.docs(role, lang)}


def test_everyone_with_an_account_can_ask_for_help():
    assert users.required("help") == "observador"


def test_unknown_role_reads_nothing():
    assert H.docs("nadie") == []


def test_cada_guia_esta_en_ingles_y_con_las_mismas_secciones():
    numbers = lambda t: re.findall(r"^## (\d+)", t, re.M)
    es, en = ({d["id"]: d["text"] for d in H.docs("dueno", x)} for x in LANGS)
    for did in set(es) - {"licencias"}:                # los textos de las licencias van como son
        assert es[did] != en[did], did
        assert numbers(es[did]) == numbers(en[did]), did
    assert H.manual("es") != H.manual("en")
    assert H.manual("en").is_file()


@pytest.mark.parametrize("lang", LANGS)
def test_los_enlaces_entre_guias_llevan_a_algo(lang):
    base = H.ROOT if lang == "es" else H.ROOT / "docs" / lang
    files = [*{d[3] for d in H.DOCS} - {"THIRD-PARTY-LICENSES.md"}, "INSTALAR-CON-IA.md"]
    prose = {f: re.sub(r"^ {0,2}```.*?^ {0,2}```", "", (base / f).read_text(), flags=re.S | re.M) for f in files}
    heads = {f: {slug(h) for h in re.findall(r"^#{1,6}\s+(.*?)\s*$", t, re.M)} for f, t in prose.items()}
    bad = []
    for f, text in prose.items():
        for file, anchor in re.findall(r"\]\((?!https?:)([^)#\s]*)(?:#([^)\s]*))?\)", re.sub(r"(`+).+?\1", "", text)):
            if file and not (base / file).exists() or anchor and anchor not in heads.get(file or f, ()):
                bad.append(f"{f}: {file}#{anchor}")
    assert bad == []


@pytest.mark.parametrize("lang", LANGS)
def test_la_app_muestra_las_guias_sin_capturas(lang):
    for d in H.docs("dueno", lang):
        assert "docs/img" not in d["text"] and "../img" not in d["text"], d["id"]
        assert not re.search(r"^\|[-| ]+\n(?!\|)", d["text"], re.M), d["id"]          # ni una tabla que quedó vacía


def test_los_botones_de_ayuda_llevan_a_una_seccion_que_existe():
    js = "".join(p.read_text() for p in (H.ROOT / "public" / "js").glob("*.js"))
    texts = {d["id"]: {slug(h) for h in re.findall(r"^#{1,6}\s+(.*?)\s*$", d["text"], re.M)} for d in H.docs("dueno", "es")}      # los botones llevan el número de sección, igual en los dos idiomas
    used = re.findall(r"""[hH]elp\w*\(\s*"(\w+)"\s*,\s*"([^"]+)\"""", js)
    assert len(used) >= 4
    assert [a for a in used if a[1] not in texts[a[0]]] == []
