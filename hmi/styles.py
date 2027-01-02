"""Estilos de las aplicaciones: el aspecto que les dan los agentes a las web que hacen.

Un estilo es una lista de valores (colores, medidas, letra) y unas normas cortas: nunca código. Con eso y las piezas, que son
iguales para todos (estilos/piezas.css), se arma la hoja que va al proyecto. HMI trae uno; los demás se bajan de su página y
quedan en data/estilos/. Cada proyecto tiene su copia: quitar un estilo, o quedarse sin internet, no le cambia nada.

Lo que se baja no se cree: cada valor tiene su formato y su tope, los colores tienen que poder leerse y las normas son texto
corto sin enlaces ni código, porque las leen los agentes.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from pathlib import Path

from .i18n import LANGS, T, current

log = logging.getLogger("hmi.styles")

FORMAT = 1
HERE = Path(__file__).with_name("estilos")
BUILTIN = "sereno"
AUTO, NONE = "auto", "none"                       # el de siempre: que lo proponga HMI, o ninguno
MAX_LIST = 2_000_000
MAX_INSTALLED = 60
WEB = ("static", "app", "django", "flask", "fastapi")          # los tipos de proyecto que tienen pantallas web
ID = re.compile(r"[a-z][a-z0-9-]{1,30}")
HEX = re.compile(r"#[0-9a-f]{6}(?:[0-9a-f]{2})?")
FONTS = {"system": 'system-ui,-apple-system,"Segoe UI",Roboto,sans-serif',
         "rounded": 'ui-rounded,"SF Pro Rounded",Nunito,"Arial Rounded MT Bold",system-ui,sans-serif',
         "mono": 'ui-monospace,"SF Mono",Menlo,Consolas,"Roboto Mono",monospace',
         "serif": 'ui-serif,Georgia,Cambria,"Noto Serif",serif'}
# medida: (mínimo, máximo)
SIZES = {"title_weight": (400, 900), "title_size": (20, 44), "title_space": (-40, 80), "size": (15, 20), "tap": (44, 64), "row": (44, 88),
         "pad": (10, 28), "gap": (8, 32), "bar": (3, 20), "r_card": (0, 36), "r_ctl": (0, 32), "r_ico": (0, 50), "glass": (0, 30)}
OPTIONS = {"shape": ("soft", "cut"), "back": ("plain", "grid"), "hero": ("plain", "full"), "list": ("rows", "table"), "icons": ("solid", "soft")}
SOLID = ("bg", "ink", "muted", "accent", "act", "act2", "on_act", "ok", "bad", "edge", "c1", "c2", "c3", "ico_ink", "panel_solid")
CLEAR = ("panel", "pop", "lift", "input", "line", "soft", "shade", "glow", "lit")      # estos pueden ser traslúcidos


class StyleError(Exception):
    pass


# ------------------------------------------------------------ revisar un estilo

def _words(v, most: int, what: str) -> dict[str, str]:
    """Un texto en cada idioma, sin nada que parezca un enlace, una orden o código."""
    if not isinstance(v, dict) or not isinstance(v.get("es"), str):
        raise StyleError(T("a este estilo le falta {0}", what))
    out = {}
    for lang in LANGS:
        text = re.sub(r"\s+", " ", str(v.get(lang) or v["es"])).strip()
        if not text or len(text) > most or re.search(r"[<>{}\[\]`$\\|#*_@]|/|https?:|www\.", text) or not text.isprintable():
            raise StyleError(T("este estilo tiene un texto que no corresponde ({0})", what))
        out[lang] = text
    return out


def clean(raw) -> dict:
    """El estilo con solo lo que se conoce, o StyleError."""
    if not isinstance(raw, dict):
        raise StyleError(T("esto no es un estilo"))
    if raw.get("format") != FORMAT:
        raise StyleError(T("este estilo necesita una versión más nueva de HMI"))
    if not isinstance(raw.get("id"), str) or not ID.fullmatch(raw["id"]) or raw["id"] in (AUTO, NONE, "ninguno"):
        raise StyleError(T("esto no es un estilo"))
    version = raw.get("version")
    if type(version) is not int or not 0 < version < 100_000:
        raise StyleError(T("a este estilo le falta {0}", "version"))
    out = {"format": FORMAT, "id": raw["id"], "version": version, "name": _words(raw.get("name"), 30, "name"), "about": _words(raw.get("about"), 240, "about")}
    rules = raw.get("rules")
    if not isinstance(rules, list) or not 1 <= len(rules) <= 6:
        raise StyleError(T("a este estilo le falta {0}", "rules"))
    out["rules"] = [_words(r, 160, "rules") for r in rules]
    for k in ("font", "title_font"):
        if raw.get(k) not in FONTS:
            raise StyleError(T("a este estilo le falta {0}", k))
        out[k] = raw[k]
    for k, (low, high) in SIZES.items():
        v = raw.get(k, 0 if k in ("title_space", "glass") else None)
        if type(v) not in (int, float) or not low <= v <= high:
            raise StyleError(T("en este estilo no sirve la medida «{0}»", k))
        out[k] = v
    for k, values in OPTIONS.items():
        out[k] = raw.get(k, values[0])
        if out[k] not in values:
            raise StyleError(T("en este estilo no sirve la medida «{0}»", k))
    for mode in ("light", "dark"):
        if raw.get(mode) is not None:
            out[mode] = _colors(raw[mode], mode)
    if "light" not in out and "dark" not in out:
        raise StyleError(T("a este estilo le falta {0}", "light"))
    if bad := weak(out):
        raise StyleError(T("en este estilo hay textos que no se leen bien ({0})", ", ".join(bad[:4])))
    return out


def _colors(raw, mode: str) -> dict:
    if not isinstance(raw, dict):
        raise StyleError(T("a este estilo le falta {0}", mode))
    c = {"panel_solid": str(raw.get("panel") or "")[:7], "pop": raw.get("panel"), "lift": raw.get("panel"), "input": raw.get("panel"), "act2": raw.get("act"),
         "ico_ink": "#ffffff", "shade": "#00000000", "glow": "#00000000", "lit": "#00000000", **raw}
    out = {}
    for k in (*SOLID, *CLEAR):
        v = c.get(k)
        if not isinstance(v, str) or not HEX.fullmatch(v) or (k in SOLID and len(v) != 7):
            raise StyleError(T("en este estilo no sirve el color «{0}»", f"{mode}.{k}"))
        out[k] = v
    wash = raw.get("wash")
    if not isinstance(wash, list) or len(wash) != 3 or not all(isinstance(x, str) and HEX.fullmatch(x) and len(x) == 7 for x in wash):
        raise StyleError(T("en este estilo no sirve el color «{0}»", f"{mode}.wash"))
    return {**out, "wash": wash}


def _rgba(h: str) -> tuple[float, float, float, float]:
    return (*(int(h[i:i + 2], 16) for i in (1, 3, 5)), int(h[7:9] or "ff", 16) / 255)


def _over(top: str, base: str) -> str:
    """El color que se ve al poner uno traslúcido sobre otro."""
    *t, a = _rgba(top)
    return "#" + "".join(f"{round(x * a + y * (1 - a)):02x}" for x, y in zip(t, _rgba(base)[:3]))


def _mix(color: str, part: float, base: str) -> str:
    return _over(color + f"{round(part * 255):02x}", base)


def contrast(a: str, b: str) -> float:
    def light(h: str) -> float:
        r, g, b_ = (x / 12.92 if x <= .04045 else ((x + .055) / 1.055) ** 2.4 for x in (v / 255 for v in _rgba(h)[:3]))
        return .2126 * r + .7152 * g + .0722 * b_
    hi, lo = sorted((light(a), light(b)), reverse=True)
    return (hi + .05) / (lo + .05)


def weak(style: dict) -> list[str]:
    """Lo que no se leería bien, sobre cualquier parte del fondo (pautas de accesibilidad: 4,5 para textos, 3 para formas)."""
    bad = {}
    for mode in ("light", "dark"):
        if not (c := style.get(mode)):
            continue
        for base in (c["bg"], *c["wash"]):
            panel = _over(c["panel"], base)
            soft = _over(c["soft"], panel)
            pairs = [(k, c[k], on, 4.5) for k in ("ink", "muted") for on in (base, panel, soft, _over(c["pop"], panel))]
            pairs += [(k, c[k], on, 4.5) for k in ("accent", "bad") for on in (panel, _over(c["pop"], panel))]
            pairs += [("accent", c["accent"], on, 4.5) for on in (soft, _over(c["lift"], soft), base)]
            pairs += [("ink", c["ink"], _over(c["input"], panel), 4.5), ("muted", c["muted"], _over(c["input"], panel), 4.5)]
            pairs += [("on_act", c["on_act"], on, 4.5) for on in (c["act"], c["act2"])] + [("bg", c["bg"], c["ink"], 4.5)]
            pairs += [("edge", c["edge"], panel, 3), ("act", c["act"], panel, 1.2)]
            for k in ("c1", "c2", "c3"):
                pairs.append((k, c["ico_ink"], c[k], 3) if style["icons"] == "solid" else (k, c[k], _mix(c[k], .16, panel), 3))
            for k, a, b, need in pairs:
                if contrast(a, b) < need:
                    bad[f"{mode}.{k} {contrast(a, b):.1f}"] = 1
    return list(bad)


# ------------------------------------------------------------ armar la hoja

def _veil(at: str, size: str, c: str) -> str:
    """Una luz del fondo que se apaga de a poco, sin borde a la vista."""
    return f"radial-gradient({size} at {at},{c},{c}9e 35%,{c}38 68%,{c}00)"


def variables(style: dict, mode: str) -> dict[str, str]:
    """Las variables de CSS de un modo (si el estilo no lo tiene, las del otro)."""
    c = style.get(mode) or style["dark" if mode == "light" else "light"]
    a, b, d = c["wash"]
    cut = style["shape"] == "cut"
    out = {k.replace("_", "-"): c[k] for k in (*SOLID, *CLEAR) if k not in ("shade", "glow", "lit", "ico_ink")}
    out |= {"wash": ",".join((_veil("5% -5%", "95% 80%", a), _veil("105% 25%", "85% 75%", b), _veil("35% 110%", "100% 75%", d))),
            "shadow": f"0 1px 2px {_half(c['shade'])},0 12px 34px {c['shade']}", "lit": f"inset 0 1px 0 {c['lit']}",
            "glow": "0 0 0 transparent" if cut else f"0 8px 22px {c['glow']}",
            "blur": f"blur({style['glass']}px) saturate(1.5)" if style["glass"] else "none",
            "ico-mix": "100%" if style["icons"] == "solid" else "16%", "ico-ink": c["ico_ink"] if style["icons"] == "solid" else "initial"}
    return out


def _half(c: str) -> str:
    return f"{c[:7]}{int(c[7:9] or 'ff', 16) // 2:02x}"


def measures(style: dict) -> dict[str, str]:
    px = {k.replace("_", "-"): f"{style[k]}px" for k in ("title_size", "size", "tap", "row", "pad", "gap", "bar", "r_card", "r_ctl", "r_ico")}
    return {"font": FONTS[style["font"]], "title-font": FONTS[style["title_font"]], "title-weight": str(style["title_weight"]), "title-space": f"{style['title_space'] / 1000:g}em", **px}


def _block(selector: str, values: dict[str, str], scheme: str) -> str:
    return f"{selector}{{color-scheme:{scheme};" + ";".join(f"--{k}:{v}" for k, v in values.items()) + "}\n"


def css(style: dict, demo: bool = False) -> str:
    """La hoja completa. Sigue el modo claro u oscuro del aparato; con data-mode="light" o "dark" en <html> queda fijo.
    `demo`: para la muestra de la galería, que vive adentro de otra página."""
    pieces = (HERE / "piezas.css").read_text()
    pieces = re.sub(r"/\*@(\w+):(\w+)\*/\n(.*?)/\*@fin\*/\n", lambda m: m[3] if style[m[1]] == m[2] else "", pieces, flags=re.S)
    light, dark = style.get("light"), style.get("dark")
    first = "light" if light else "dark"
    out = (f"/* Estilo «{style['name']['es']}» {style['version']}. Lo escribe HMI: no lo cambies, lo propio de la aplicación va en otra hoja. */\n"
           + _block(":root,:host", measures(style) | variables(style, first), first))
    if light and dark:
        night = variables(style, "dark")
        out += "@media(prefers-color-scheme:dark){" + _block(':root:not([data-mode=light]),:host(:not([data-mode=light]))', night, "dark").rstrip() + "}\n"
        out += _block(":root[data-mode=dark],:host([data-mode=dark])", night, "dark")
    if style["glass"]:             # quien pidió menos transparencias en su aparato
        out += "@media(prefers-reduced-transparency:reduce){:root,:host{--panel:var(--panel-solid)!important;--pop:var(--panel-solid)!important;--blur:none!important}}\n"
    out += pieces
    if demo:
        out = out.replace("@media(min-width:721px)", "@container muestra (min-width:621px)")
    return out


def icon_names() -> list[str]:
    return re.findall(r'<symbol id="([\w-]+)"', (HERE / "iconos.svg").read_text())


# ------------------------------------------------------------ los que hay en esta HMI

def _dir() -> Path:
    from .config import settings
    return settings.data_dir / "estilos"


def _read(path: Path) -> dict | None:
    try:
        return clean(json.loads(path.read_text()))
    except (OSError, ValueError, StyleError) as e:
        log.warning("estilos: no sirve %s: %s", path.name, e)
        return None


def installed() -> dict[str, dict]:
    """Los instalados, el que trae HMI primero."""
    out = {}
    for f in [HERE / f"{BUILTIN}.json", *(sorted(_dir().glob("*.json")) if _dir().is_dir() else [])]:
        s = _read(f)
        if s and s["id"] == f.stem and (s["id"] not in out or s["version"] > out[s["id"]]["version"]):
            out[s["id"]] = s
    return out


def get(style_id: str) -> dict:
    s = installed().get(style_id)
    if not s:
        raise StyleError(T("ese estilo no está instalado"))
    return s


def _set_file() -> Path:
    from .config import settings
    return settings.data_dir / "estilo-de-siempre"


def default() -> str:
    """Con qué arranca un proyecto si nadie dijo nada: un estilo, AUTO (lo propone HMI) o NONE."""
    try:
        v = _set_file().read_text().strip()
    except OSError:
        return AUTO
    return v if v in (AUTO, NONE) or v in installed() else AUTO


def set_default(value: str) -> None:
    if value not in (AUTO, NONE) and value not in installed():
        raise StyleError(T("ese estilo no está instalado"))
    _write(_set_file(), value + "\n")


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text)
    tmp.replace(path)


def resolve(asked: str = "") -> str:
    """El pedido de una persona o un agente («Cálido», «ninguno», nada) → el id de un estilo instalado o NONE."""
    asked = re.sub(r"\s+", " ", asked or "").strip().lower()
    if asked in (NONE, "ninguno", "ninguna", "sin estilo", "no"):
        return NONE
    have = installed()
    if asked and asked != AUTO:
        for s in have.values():
            if asked == s["id"] or asked in (x.lower() for x in s["name"].values()):
                return s["id"]
        raise StyleError(T("no está instalado el estilo «{0}». Están: {1}", asked[:40], ", ".join(name(s) for s in have.values())))
    d = default()
    return BUILTIN if d == AUTO else d


def name(style: dict, lang: str = "") -> str:
    return style["name"][lang or current()]


def label(style_id: str) -> str:
    """Cómo se llama el estilo de un proyecto, aunque ya no esté instalado."""
    s = installed().get(style_id)
    return name(s) if s else style_id


# ------------------------------------------------------------ los de la página

_web: dict = {"at": 0.0, "styles": {}, "newer": 0}
_lock = threading.Lock()


def catalogue(fresh: bool = False) -> dict[str, dict]:
    """Los estilos publicados en la página de HMI. Se pide solo al abrir la pantalla, y no se manda ningún dato."""
    import httpx

    from .config import settings
    with _lock:
        if not fresh and _web["styles"] and time.time() - _web["at"] < 600:
            return _web["styles"]
        try:
            data = b""
            with httpx.stream("GET", settings.styles_url, timeout=12, headers={"User-Agent": "hmi"}) as r:
                r.raise_for_status()
                for part in r.iter_bytes():
                    data += part
                    if len(data) > MAX_LIST:
                        raise StyleError(T("la lista de estilos es demasiado grande"))
            raw = json.loads(data)
            items = raw["styles"]
            if not isinstance(items, list):
                raise ValueError("styles")
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
            log.info("estilos: no pude traer la lista: %s", e)
            raise StyleError(T("no pude traer los estilos de la página de HMI: fijate si hay internet")) from None
        out = {}
        for x in items[:500]:
            try:
                s = clean(x)
                out[s["id"]] = s
            except StyleError as e:
                log.info("estilos: salteo uno de la lista: %s", e)
        _web.update(at=time.time(), styles=out)
        return out


def install(style_id: str) -> dict:
    s = catalogue().get(style_id) or catalogue(fresh=True).get(style_id)
    if not s:
        raise StyleError(T("ese estilo ya no está en la página"))
    if len(installed()) >= MAX_INSTALLED and style_id not in installed():
        raise StyleError(T("ya hay {0} estilos instalados: quitá alguno", MAX_INSTALLED))
    _write(_dir() / f"{s['id']}.json", json.dumps(s, ensure_ascii=False, indent=1) + "\n")
    log.info("estilos: %s %s instalado", s["id"], s["version"])
    return s


def remove(style_id: str) -> None:
    if style_id == BUILTIN:
        raise StyleError(T("ese estilo viene con HMI: no se puede quitar"))
    get(style_id)
    (_dir() / f"{style_id}.json").unlink(missing_ok=True)
    log.info("estilos: %s quitado", style_id)


def find(style_id: str) -> dict:
    """Instalado o de la página (ya traída), para la muestra."""
    s = installed().get(style_id) or _web["styles"].get(style_id)
    if not s:
        raise StyleError(T("ese estilo no está instalado"))
    return s


def card(s: dict) -> dict:
    """Lo que necesita la pantalla para dibujarlo y contarlo."""
    lang = current()
    return {"id": s["id"], "version": s["version"], "name": s["name"][lang], "about": s["about"][lang], "rules": [r[lang] for r in s["rules"]], "builtin": s["id"] == BUILTIN,
            "modes": [m for m in ("light", "dark") if s.get(m)], "shape": s["shape"], "vars": {m: measures(s) | variables(s, m) for m in ("light", "dark")}}


def listing() -> dict:
    return {"items": [card(s) for s in installed().values()], "default": default(), "kinds": list(WEB)}


# ------------------------------------------------------------ en un proyecto

GUIDE, CSS, ICONS = "ESTILO.md", "estilo.css", "estilo.svg"
PUBLIC = {"static": ("", ""), "app": ("public/", ""), "django": ("static/", "/static/"), "flask": ("static/", "/static/"), "fastapi": ("static/", "/static/")}
SECTION = re.compile(r"^## Estilo\n.*?(?=^## |\Z)", re.M | re.S)
NO_STYLE = """## Estilo
La persona eligió que esta aplicación no use un estilo de HMI: el aspecto lo dicen sus pedidos. Si no dicen nada, hacé algo sobrio y parejo: pocos colores, buen contraste, letra y botones cómodos en el teléfono.
"""


def files(style: dict, kind: str) -> dict[str, str]:
    """Lo que va al proyecto: la hoja, los íconos y la guía con las piezas y las normas."""
    folder, url = PUBLIC[kind]
    guide = (HERE / "guia.md").read_text()
    for k, v in {"name": style["name"]["es"], "about": style["about"]["es"], "css": folder + CSS, "href": url + CSS, "icons": url + ICONS,
                 "rules": "\n".join(f"- {r['es']}" for r in style["rules"]), "icon_names": ", ".join(f"`{n}`" for n in icon_names())}.items():
        guide = guide.replace("{%s}" % k, v)
    return {folder + CSS: css(style), folder + ICONS: (HERE / "iconos.svg").read_text(), GUIDE: guide}


def section(style: dict | None, kind: str) -> str:
    """Lo que dice el AGENTS.md del proyecto."""
    if style is None:
        return NO_STYLE
    folder, url = PUBLIC[kind]
    served = {"django": " `static/` va en `STATICFILES_DIRS`.", "fastapi": ' Montá `static/` en `/static` con `StaticFiles`.'}.get(kind, "")
    return (f"## Estilo\nLa persona eligió para esta aplicación el estilo «{style['name']['es']}». Antes de tocar una pantalla leé `{GUIDE}`: tiene las piezas listas para copiar y las normas.\n"
            f"- Enlazá `{url + CSS}` (está en `{folder + CSS}`) primero en todas las páginas y armalas con sus piezas.{served}\n"
            f"- No cambies `{folder + CSS}`, `{folder + ICONS}` ni `{GUIDE}`: lo propio va en otra hoja, enlazada después, con las mismas variables.\n"
            "- Si la persona pide otro aspecto para algo, vale lo que pide la persona.\n")


def in_guide(text: str, new: str) -> str:
    """El AGENTS.md con su sección «Estilo» cambiada, agregada o (con "") quitada."""
    text = SECTION.sub("", text).rstrip() + "\n"
    return text + ("\n" + new if new else "")


def reminder(folder: Path) -> str:
    """Una línea para el pedido de cada tarea: que lo tenga presente cualquier modelo, lea o no lea el AGENTS.md."""
    if not (folder / GUIDE).is_file():
        return ""
    return (f"Estilo de la aplicación: si tocás una pantalla, leé antes `{GUIDE}` y usá sus piezas y su hoja `{CSS}`; no inventes otros colores, letras ni botones. "
            "Si este pedido dice cómo tiene que verse algo, vale el pedido.")


def unused(folder: Path, changed: list[str]) -> str:
    """Qué reclamar si una tarea dejó pantallas que no usan el estilo del proyecto ("" si está bien)."""
    if not (folder / GUIDE).is_file():
        return ""
    pages = [f for f in changed if f.endswith((".html", ".jinja", ".jinja2", ".j2")) and (folder / f).is_file()]
    if not pages:
        return ""

    def text(p: Path) -> str:
        try:
            return p.read_text(errors="replace")[:200_000]
        except OSError:
            return ""
    # una plantilla puede heredar el enlace de otra: alcanza con que alguna página del proyecto lo tenga
    full = [f for f in pages if re.search(r"<head[\s>]", text(folder / f), re.I)]
    missing = [f for f in full if CSS not in text(folder / f)]
    return T("{0} no usa el estilo del proyecto: enlazá la hoja {1} y armá la pantalla con las piezas de {2}, salvo que el pedido diga otro aspecto", ", ".join(missing[:4]), CSS, GUIDE) if missing else ""
