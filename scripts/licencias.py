#!/usr/bin/env python3
"""Genera la información de licencias de todo lo que usa la HMI.

    .venv/bin/python scripts/licencias.py

Escribe:
  - THIRD-PARTY-LICENSES.md   resumen + texto completo de cada licencia (para el repositorio)
  - public/licencias.html     lo mismo, como página de la app (Más → Licencias)

Toma los paquetes de Python de requirements.txt y todas sus dependencias, tal como están instalados (versión y
archivos de licencia de cada uno), más los componentes que no son de Python (licenses/ y COMPONENTS, abajo).
Volver a correrlo cuando cambien las dependencias.
"""

from __future__ import annotations

import html
import re
import sys
from datetime import date
from importlib import metadata as md
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Lo que no es un paquete de Python: (nombre, licencia, para qué, sitio, texto en licenses/ o None)
COMPONENTS = [
    ("Hermes Agent", "MIT", "el agente: conversaciones, perfiles, memoria, tablero de tareas",
     "https://github.com/NousResearch/hermes-agent", "hermes-agent.txt"),
    ("OpenCode", "MIT", "los subagentes programan y revisan código con él", "https://github.com/sst/opencode", "opencode.txt"),
    ("Syndicoder", "MIT", "un programador liviano para modelos locales, de S4MPL3BI4S: se elige en cada agente y como chat en la terminal",
     "https://github.com/SampleBias/Syndicoder", "syndicoder.txt"),
    ("xterm.js", "MIT", "la terminal de los programas de consola", "https://xtermjs.org", "xterm.js.txt"),
    ("jsQR", "Apache-2.0", "leer el QR de Infra con la cámara", "https://github.com/cozmo/jsQR", "jsqr.txt"),
    ("three.js", "MIT", "el robot en 3D y las piezas para imprimir", "https://threejs.org", "three.js.txt"),
    ("Cinzel (tipografía)", "SIL Open Font License 1.1", "títulos de la app", "https://github.com/NDISCOVER/Cinzel",
     "cinzel-ofl.txt"),
    ("squid", "GPL-2.0-or-later", "proxy de salida del entorno aislado (corre en su propio contenedor, como programa "
     "aparte; se instala desde los paquetes de la distribución, con su licencia y su código fuente disponibles)",
     "https://www.squid-cache.org", None),
    ("Chromium", "BSD-3-Clause y otras", "capturas de pantalla y PDF, dentro de la imagen de trabajo", "https://www.chromium.org", None),
    ("OpenSCAD", "GPL-2.0-or-later", "piezas y maquetas 3D (corre en la imagen de trabajo, como programa aparte; se instala desde "
     "los paquetes de la distribución)", "https://openscad.org", None),
    ("Poppler", "GPL-2.0-or-later", "las hojas de un PDF como imagen (corre en la imagen de trabajo, como programa aparte; se instala "
     "desde los paquetes de la distribución)", "https://poppler.freedesktop.org", None),
    ("PostgreSQL", "PostgreSQL License", "base de datos para los proyectos que la pidan, en su propio contenedor", "https://www.postgresql.org", None),
    ("Node.js", "MIT y otras", "dentro de la imagen de trabajo de los agentes", "https://nodejs.org", None),
    ("Imágenes base de Docker (Debian, Python)", "varias", "base de los contenedores; cada paquete de la distribución "
     "trae su licencia en /usr/share/doc/<paquete>/copyright dentro de la imagen", "https://www.debian.org/legal/licenses/", None),
    ("Voces de Piper", "una por voz", "cada voz que se descarga tiene su propia licencia (algunas no permiten uso "
     "comercial); la HMI no incluye voces: se eligen y se descargan desde el catálogo",
     "https://huggingface.co/rhasspy/piper-voices", None),
    ("Modelos de Whisper", "MIT", "reconocimiento de voz local con faster-whisper (el modelo se descarga al usarlo)",
     "https://github.com/openai/whisper", None),
]

# Para qué está cada uno, en inglés (la página y el archivo salen en los dos idiomas)
WHAT_EN = {
    "Hermes Agent": "the agent: conversations, profiles, memory, task board",
    "OpenCode": "the subagents program and review code with it",
    "Syndicoder": "a lightweight coding tool for local models, by S4MPL3BI4S: chosen per agent, and as a chat in the terminal",
    "xterm.js": "the terminal for console programs",
    "jsQR": "reading Infra's QR code with the camera",
    "three.js": "the 3D robot and the printable parts",
    "Cinzel (tipografía)": "titles of the app (typeface)",
    "squid": "outgoing proxy of the isolated environment (it runs in its own container, as a separate program; it's installed "
             "from the distribution's packages, with its license and source code available)",
    "Chromium": "screenshots and PDF, inside the work image",
    "OpenSCAD": "3D parts and models (it runs in the work image, as a separate program; it's installed from the distribution's packages)",
    "Poppler": "PDF pages as pictures (it runs in the work image, as a separate program; it's installed from the distribution's packages)",
    "PostgreSQL": "database for the projects that ask for one, in its own container",
    "Node.js": "inside the agents' work image",
    "Imágenes base de Docker (Debian, Python)": "base images of the containers; each distribution package carries its license in "
                                                "/usr/share/doc/<package>/copyright inside the image",
    "Voces de Piper": "Piper voices: each one you download has its own license (some don't allow commercial use); the HMI "
                      "doesn't include voices: they're chosen and downloaded from the catalog",
    "Modelos de Whisper": "local speech recognition with faster-whisper (the model is downloaded when used)",
}

_LICENSE_FILE = re.compile(r"(^|/)(LICEN[CS]E|COPYING|NOTICE)([^/]*)$", re.I)


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _req_name(line: str) -> str:
    return re.split(r"[<>=\[ ;#(!~]", line.strip())[0]


def _applies(req: str) -> bool:
    """¿La dependencia aplica en esta instalación? (sin extras opcionales; con las condiciones de versión de Python)."""
    try:
        from packaging.requirements import Requirement
        r = Requirement(req)
        return r.marker is None or r.marker.evaluate({"extra": ""})
    except Exception:  # noqa: BLE001 — sin packaging: la regla simple
        return "extra ==" not in req


def python_packages() -> list[dict]:
    roots = [_req_name(line) for line in (ROOT / "requirements.txt").read_text().splitlines()
             if line.strip() and not line.lstrip().startswith("#")]
    seen: dict[str, dict] = {}

    def walk(name: str, root: str) -> None:
        key = _norm(name)
        if key in seen:
            return
        try:
            dist = md.distribution(name)
        except md.PackageNotFoundError:
            print(f"aviso: {name} no está instalado (se omite)", file=sys.stderr)
            return
        meta = dist.metadata
        lic = meta.get("License-Expression") or ""
        if not lic:
            classifiers = [c.split("::")[-1].strip() for c in meta.get_all("Classifier") or [] if c.startswith("License ::")]
            raw = (meta.get("License") or "").strip()
            lic = ", ".join(classifiers) or (raw.splitlines()[0][:80] if raw and len(raw) < 200 else "") or "ver el proyecto"
        url = meta.get("Home-page") or ""
        if not url:
            for item in meta.get_all("Project-URL") or []:
                label, _, link = item.partition(",")
                if label.strip().lower() in ("homepage", "home", "source", "repository", "source code"):
                    url = link.strip()
                    break
        texts, seen_texts = [], set()
        for f in dist.files or []:
            if _LICENSE_FILE.search(str(f)):
                try:
                    text = Path(dist.locate_file(f)).read_text(errors="replace")
                except OSError:
                    continue
                if text.strip() and text.strip() not in seen_texts:          # el mismo texto, una sola vez
                    seen_texts.add(text.strip())
                    texts.append((str(f).split("/")[-1], text))
        seen[key] = {"name": meta.get("Name") or name, "version": dist.version, "license": lic, "url": url,
                     "via": root, "texts": texts[:4]}
        for req in dist.requires or []:
            if _applies(req):
                walk(_req_name(req), root)

    for r in roots:
        walk(r, r)
    return sorted(seen.values(), key=lambda p: p["name"].lower())


def components() -> list[dict]:
    out = []
    for name, lic, what, url, file in COMPONENTS:
        texts = []
        if file and (ROOT / "licenses" / file).is_file():
            texts.append((file, (ROOT / "licenses" / file).read_text()))
        out.append({"name": name, "license": lic, "what": what, "what_en": WHAT_EN[name], "url": url, "texts": texts})
    return out


INTRO = ("La HMI se distribuye con licencia MIT (ver LICENSE). Usa software de terceros, cada uno con su licencia. "
         "Casi todo tiene licencias permisivas (MIT, BSD, Apache, MPL, PSF). La excepción es **Piper** (la voz), "
         "GPL-3.0-or-later: se instala como dependencia y su código fuente está en su repositorio. El código de la HMI sigue siendo MIT, "
         "pero si repartís una copia ya armada con Piper adentro (una imagen de Docker, por ejemplo), esa copia se rige por la GPL. Esta lista se "
         "genera con `scripts/licencias.py` a partir de lo instalado.")
INTRO_EN = ("The HMI is distributed under the MIT license (see LICENSE). It uses third-party software, each with its own license. "
            "Almost all of it has permissive licenses (MIT, BSD, Apache, MPL, PSF). The exception is **Piper** (the voice), "
            "GPL-3.0-or-later: it's installed as a dependency and its source code is in its repository. HMI's own code stays MIT, but if you "
            "hand out a ready-made copy with Piper inside (a Docker image, for example), that copy is under the GPL. This list is "
            "generated with `scripts/licencias.py` from what is installed.")


def markdown(pkgs: list[dict], comps: list[dict]) -> str:
    out = [f"# Licencias de terceros · Third-party licenses\n\n{INTRO}\n\n{INTRO_EN}\n\nGenerado el · Generated on {date.today().isoformat()}.\n",
           "## Componentes · Components\n", "| Componente · Component | Licencia · License | Para qué | What for |", "|---|---|---|---|"]
    out += [f"| [{c['name']}]({c['url']}) | {c['license']} | {c['what']} | {c['what_en']} |" for c in comps]
    out += ["\n## Paquetes de Python · Python packages\n", "| Paquete · Package | Versión · Version | Licencia · License | Lo trae · Required by |", "|---|---|---|---|"]
    out += [f"| {('[' + p['name'] + '](' + p['url'] + ')') if p['url'] else p['name']} | {p['version']} | {p['license']} "
            f"| {p['via']} |" for p in pkgs]
    out.append("\n## Textos de las licencias · License texts\n")
    for item in comps + pkgs:
        if not item["texts"]:
            continue
        title = item["name"] + (f" {item['version']}" if item.get("version") else "")
        for fname, text in item["texts"]:
            out += [f"### {title} — {fname}\n", "```", text.strip(), "```\n"]
    return "\n".join(out) + "\n"


def page(pkgs: list[dict], comps: list[dict]) -> str:
    e = html.escape

    def row(item: dict) -> str:
        name = f'<a href="{e(item["url"])}" rel="noopener">{e(item["name"])}</a>' if item.get("url") else e(item["name"])
        ver = f' <span class="ver">{e(item["version"])}</span>' if item.get("version") else ""
        what = f'<p class="what" lang="es">{e(item["what"])}</p><p class="what" lang="en">{e(item["what_en"])}</p>' if item.get("what") else ""
        texts = "".join(f'<details><summary>{e(f)}</summary><pre>{e(t.strip())}</pre></details>' for f, t in item["texts"])
        return f'<li><div class="head">{name}{ver}<span class="lic{' is-gpl' if 'GPL' in item['license'] else ''}">{e(item["license"])}</span></div>{what}{texts}</li>'

    intro, intro_en = (e(x).replace("**Piper**", "<strong>Piper</strong>").replace("`scripts/licencias.py`", "<code>scripts/licencias.py</code>")
                       for x in (INTRO, INTRO_EN))
    both = lambda es, en: f'<span lang="es">{es}</span><span lang="en">{en}</span>'      # noqa: E731
    return f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
  <meta name="theme-color" content="#000000">
  <title>HMI — licencias / licenses</title>
  <link rel="stylesheet" href="/css/page.css">
</head>
<body>
  <header class="bar"><a href="/#mas" aria-label="Volver"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 5l-7 7 7 7"/></svg></a><h1>{both('Licencias', 'Licenses')}</h1></header>
  <main>
    <p lang="es">La HMI es software libre, con <strong>licencia MIT</strong>. Estos son los programas y librerías de terceros que usa,
    con su licencia. Tocá una para ver el texto completo.</p>
    <p lang="en">The HMI is free software, under the <strong>MIT license</strong>. These are the third-party programs and libraries it
    uses, with their licenses. Tap one to see the full text.</p>
    <p class="note" lang="es">{intro}</p>
    <p class="note" lang="en">{intro_en}</p>
    <h2>{both('Componentes', 'Components')}</h2>
    <ul class="lics">{''.join(row(c) for c in comps)}</ul>
    <h2>{both('Paquetes de Python', 'Python packages')} · {len(pkgs)}</h2>
    <ul class="lics">{''.join(row(p) for p in pkgs)}</ul>
    <p class="note">{both('Generado el', 'Generated on')} {date.today().isoformat()} · scripts/licencias.py</p>
  </main>
</body>
</html>
"""


def main() -> None:
    pkgs, comps = python_packages(), components()
    (ROOT / "THIRD-PARTY-LICENSES.md").write_text(markdown(pkgs, comps))
    (ROOT / "public" / "licencias.html").write_text(page(pkgs, comps))
    print(f"listo: {len(comps)} componentes y {len(pkgs)} paquetes de Python "
          f"→ THIRD-PARTY-LICENSES.md y public/licencias.html")


if __name__ == "__main__":
    main()
