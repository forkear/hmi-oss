"""Usar lo que se hizo, antes de decir que está listo.

Las pruebas del agente dicen que su código hace lo que él entendió. Acá otro lo usa como lo usaría la persona: del pedido salen unos
ejemplos concretos (qué quiere lograr, con qué datos y qué tiene que verse), y el modelo principal los hace en un navegador de verdad, con fotos,
micrófono y la inteligencia artificial de HMI si hacen falta. Lo que no da vuelve al agente con el ejemplo exacto.

Nada de esto sabe de un tipo de aplicación: los ejemplos salen de cada pedido. NO agregar acá reglas de un rubro.
Se usa una copia, dentro del contenedor y con su propia base vacía: no toca los datos cargados. Es una ayuda: si no se puede probar, el trabajo sigue."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import queue
import re
import shlex
import subprocess
import threading
import time
import wave
from pathlib import Path

from .i18n import T

log = logging.getLogger("hmi.tryout")

EXAMPLES = 4                # por tarea
STEPS = 16                  # acciones por ejemplo
LONGEST = 10 * 60           # todo junto, sin contar la preparación
PORT = 8998
DRIVER = Path(__file__).with_name("tryout_driver.mjs")
loop: asyncio.AbstractEventLoop | None = None       # el de la app: la voz se usa desde ahí


_EXAMPLES = """Una persona pidió algo y un programador ya lo hizo. Antes de entregárselo, alguien lo va a usar como lo usaría ella. Escribí los \
ejemplos con los que va a comprobar que anda. Vos no viste la aplicación: no nombres botones ni pantallas.
- Cada ejemplo es una cosa que la persona quiere lograr, hecha de punta a punta, con datos concretos, y lo que tiene que verse al final.
- Lo que tiene que verse se deduce sin ninguna duda del pedido y de los datos: un valor exacto, no «se muestra bien».
- No inventes cómo está hecha: ni el texto de sus mensajes, ni lo que ya tiene cargado, ni algo que la persona no pidió. Si un dato puede resolverse de varias formas, no lo pongas en `espero`.
- Empezá por lo más importante del pedido. Cada ejemplo prueba UNA cosa distinta y es corto: lo que una persona hace en un minuto. \
Se usan uno atrás del otro en la misma aplicación y lo cargado queda: que cada uno tenga otros nombres, otros días y otros valores, y no dependa de los demás.
- Los datos, como los escribe, los dice o los tiene en un papel la gente de ese lugar en su vida diaria, y distintos entre sí: no los más cómodos para un programa.
- La aplicación empieza sin nada cargado: lo que haga falta antes, el ejemplo lo carga primero.
- Solo lo que le toca a ESTA tarea. Lo que es de otra tarea, o no se ve usando la aplicación (código, base de datos, pruebas), no va.
- Si la aplicación recibe fotos, en `fotos` van los renglones que se leen en el papel. Si recibe voz, en `audio` va la frase que dice la persona.
Respondé solo un JSON, hasta {most} ejemplos; si la tarea no tiene nada que una persona pueda usar, []:
[{{"quiero": "qué hace la persona, con sus datos", "espero": ["una cosa que se tiene que ver al final, exacta", "otra"], "fotos": [["renglón", "renglón"]], "audio": ""}}]"""

_VET = """Otro escribió ejemplos para comprobar una aplicación. Cada cosa esperada tiene un número. Decidí cuáles se deducen SIN NINGUNA DUDA de lo que \
pidió la persona y de los datos del ejemplo:
- SI: es un dato que está tal cual en el ejemplo, o una cuenta o una regla que la persona dijo y que da justo eso.
- NO: es un dato que el ejemplo no trae, una forma de clasificarlo o de nombrarlo que la aplicación puede elegir distinto, el texto de un mensaje, \
algo que la persona no pidió, o una cuenta mal hecha.
Respondé un renglón por número, en orden: el número, un motivo de hasta 10 palabras, y al final SI o NO."""

_USE = """Usás una aplicación como la persona que la pidió, para comprobar un ejemplo. Ves la pantalla en texto; lo que se puede usar tiene un número.
Contestá solo un JSON con una acción, o una lista de acciones para llenar un formulario de una vez: [los escribir de cada campo, y al final el tocar del botón].
{{"accion": "tocar", "n": 3}}
{{"accion": "escribir", "n": 4, "texto": "tal cual lo escribe la persona"}}   (en una lista, la opción; una fecha, AAAA-MM-DD)
{{"accion": "enter"}}
{{"accion": "esperar"}}   (está trabajando: espera a que cambie la pantalla){extra}
{{"accion": "fin", "resultado": "anduvo" | "fallo" | "no_se", "vi": "qué se vio, con los valores exactos"}}
- Un campo no se toca: se le pone el valor con escribir, también a las listas y las fechas. Fijate que no quede ninguno sin llenar antes de tocar el botón.
- Escribí los datos tal cual están en el ejemplo: no los acomodes para que ande.
- Hacé lo que pide el ejemplo de la forma que dice (si es con una foto o hablando, no lo cargues a mano).
- «anduvo»: hiciste TODO lo que pide el ejemplo y se ve lo esperado. Un valor distinto al esperado es «fallo», aunque después se pueda corregir a mano.
- «fallo»: la aplicación dio otra cosa, un error, o no hay forma de hacerlo. «no_se»: el ejemplo no está claro o no se puede ver desde acá.
- Si tocás un botón y no cambia nada, fijate si falta llenar algo; si no falta nada y sigue igual es «fallo»: contá qué tocaste y qué contestó el servidor.
- Terminá apenas lo sepas."""

_JUDGE = """Alguien usó una aplicación para comprobar un ejemplo y dice que falló. A veces el que se equivoca es él. Con el ejemplo y lo que pasó, decidí:
- ERROR REAL: la aplicación mostró un valor distinto del que correspondía, dio un error, no reaccionó con los datos bien puestos, o no deja hacer lo que la persona quiere.
- FALSA ALARMA: lo que se ve está bien aunque esté escrito de otra forma; lo esperado estaba mal calculado o nadie lo pidió; \
o no hizo los pasos bien, o no llegó a terminarlos; \
o el dato que puso es justo el que la aplicación tiene que rechazar.
Mirá cada valor por separado: con que uno solo esté mal de verdad es ERROR REAL, aunque otra parte de lo esperado no corresponda.
Respondé un motivo de hasta 30 palabras y en el último renglón, solo, ERROR REAL o FALSA ALARMA."""


_DONE = """Alguien usó una aplicación para comprobar un ejemplo y dice que anduvo. Mirá los pasos que hizo y la pantalla final: ¿hizo todo lo que pide el \
ejemplo, y se vio todo lo que tenía que verse? Respondé SI, o NO: y en una línea qué falta hacer o qué no se vio."""


def _json(raw: str, start: str):
    i = (raw or "").find(start)
    if i < 0:
        return None
    try:
        return json.JSONDecoder(strict=False).raw_decode(raw[i:])[0]
    except ValueError:
        return None


async def _ask(system: str, text: str, most: int = 400) -> str:
    from . import llm
    return await llm.complete([{"role": "system", "content": system}, {"role": "user", "content": text}], most, temperature=0.2, read_timeout=90)


def calendar() -> str:
    """Hoy y los días que siguen: un modelo no sabe qué día cae una fecha."""
    days = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
    now = time.time()
    near = [time.localtime(now + 86400 * i) for i in range(10)]
    return f"Ahora son las {time.strftime('%H:%M')} del {days[near[0].tm_wday]} {time.strftime('%Y-%m-%d')}. Los días que siguen: " + ", ".join(
        f"{days[d.tm_wday]} {time.strftime('%Y-%m-%d', d)}" for d in near[1:]) + "."


def _wants(x: dict) -> list[str]:
    w = x.get("espero")
    return [str(y).strip()[:200] for y in (w if isinstance(w, list) else [w] if w else []) if str(y).strip()][:5]


async def vet(request: str, found: list[dict]) -> list[dict]:
    """Saca de cada ejemplo lo esperado que nadie pidió: si no, una aplicación que anda bien parecería rota."""
    out, n, lines = [], 0, []
    for x in found:
        lines.append("EJEMPLO: " + x["want"] + (f" Dice: «{x['say']}»" if x["say"] else "") + "".join(f" En la foto se lee: {' / '.join(p)}" for p in x["photos"]))
        for w in x["expect"]:
            n += 1
            lines.append(f"  {n}. {w}")
    raw = await _ask(_VET, f"LO QUE PIDIÓ:\n{request[:6000]}\n\n{calendar()}\n\n" + "\n".join(lines), 900)
    good = {int(m[1]) for m in re.finditer(r"^\W*(\d+)\b.*\bS[IÍ]\W*$", raw or "", re.M)}
    n = 0
    for x in found:
        keep = [w for i, w in enumerate(x["expect"], n + 1) if i in good]
        n += len(x["expect"])
        if keep:
            out.append({**x, "expect": keep})
    log.info("prueba de uso: quedan %d de %d cosas para mirar en %d ejemplos", sum(len(x["expect"]) for x in out), n, len(out))
    return out


def clean(raw) -> list[dict]:
    out = []
    for x in raw if isinstance(raw, list) else []:
        if not isinstance(x, dict) or not str(x.get("quiero") or "").strip() or not _wants(x):
            continue
        photos = x.get("fotos") if isinstance(x.get("fotos"), list) else []
        if photos and all(isinstance(p, str) for p in photos):       # una sola, sin la lista de afuera
            photos = [photos]
        out.append({"want": str(x["quiero"]).strip()[:600], "expect": _wants(x), "say": str(x.get("audio") or "").strip()[:400],
                    "photos": [[str(ln)[:80] for ln in p][:30] for p in photos if isinstance(p, list) and p][:2]})
    return out[:EXAMPLES]


async def examples(request: str, goal: str) -> list[dict]:
    text = (f"EL PROYECTO:\n{goal[:1500]}\n\n" if goal else "") + f"LA TAREA:\n{request[:6000]}\n\n{calendar()}"
    for _ in range(2):
        found = _json(await _ask(_EXAMPLES.format(most=EXAMPLES), text, 2400), "[")
        if isinstance(found, list):
            return await vet(text, clean(found)) if found else []
        log.info("prueba de uso: los ejemplos no se entendieron")
    return []


def _spoken(text: str) -> bytes:
    """La frase dicha por una voz de la casa, en wav. b"" si no hay."""
    from . import voices
    from .runtime import tts
    path = voices.installed().get(voices.backup()["key"]) or next(iter(voices.installed().values()), None)
    if not path or not loop:
        return b""
    try:
        out = asyncio.run_coroutine_threadsafe(tts.synth(text, path), loop).result(60) or b""
    except Exception as e:  # noqa: BLE001 — sin voz, ese ejemplo no se prueba
        log.info("prueba de uso: sin voz: %r", e)
        return b""
    return out if out[:4] == b"RIFF" else b""


def _length(wav: bytes) -> float:
    with wave.open(io.BytesIO(wav)) as w:
        return w.getnframes() / w.getframerate()


class Browser:
    """La aplicación andando y el navegador, en un contenedor. Un pedido y una respuesta por vez."""

    def __init__(self, args: list[str], name: str, ready: float):
        self.name, self.lines = name, queue.Queue()
        self.p = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
        threading.Thread(target=self._read, daemon=True).start()
        first = self._next(ready)
        if not first.get("ready"):
            self.close()
            raise RuntimeError(T("la aplicación no arrancó: {0}", first.get("why") or "?"))

    def _read(self) -> None:
        for ln in self.p.stdout:
            if ln.startswith("{"):
                self.lines.put(ln)
        self.lines.put("")

    def _next(self, timeout: float) -> dict:
        try:
            return json.loads(self.lines.get(timeout=timeout) or "{}")
        except (queue.Empty, ValueError):
            return {}

    def do(self, order: dict, timeout: float = 130) -> dict:
        try:
            self.p.stdin.write(json.dumps(order) + "\n")
            self.p.stdin.flush()
        except OSError:
            raise RuntimeError(T("se cerró el navegador")) from None
        out = self._next(timeout)
        if not out:
            raise RuntimeError(T("el navegador no contestó"))
        return out

    def close(self) -> None:
        from . import sandbox
        try:
            self.p.stdin.close()
        except OSError:
            pass
        sandbox.kill(self.name)
        try:
            self.p.wait(15)
        except subprocess.TimeoutExpired:
            self.p.kill()


def script(base: Path, cfg: dict, root: Path | None) -> str:
    """Copia el proyecto, lo arranca y deja el navegador esperando órdenes."""
    q = shlex.quote
    lines = ["set -e", "trap 'tail -qn 8 /tmp/preparacion.log /tmp/app.log 2>/dev/null | jq -cRs \"{why: .}\"' EXIT", "mkdir -p /tmp/uso", f"tar -C {q(str(base))} --exclude=./.git --exclude=./.env --exclude=./.capturas -cf - . | tar -C /tmp/uso -xf -", "cd /tmp/uso"]
    if cfg.get("command"):
        if cfg.get("setup"):
            lines.append(f"( {cfg['setup']} ) > /tmp/preparacion.log 2>&1")
        cmd = cfg["command"] if isinstance(cfg["command"], str) else " ".join(q(str(x)) for x in cfg["command"])
        for v in ("${PORT}", "$PORT", "{port}"):
            cmd = cmd.replace(v, str(PORT))
        lines.append(f"( {cmd} ) > /tmp/app.log 2>&1 < /dev/null &")
    else:
        lines.append(f"python3 -m http.server {PORT} --bind 127.0.0.1 --directory {q('/tmp/uso/' + str(root.relative_to(base)))} > /tmp/app.log 2>&1 < /dev/null &")
    up = f"curl -s -o /dev/null --noproxy '*' http://127.0.0.1:{PORT}/"
    lines += [f"for i in $(seq 1 {int(cfg.get('ready_timeout') or 60)}); do {up} && break; sleep 1; done", up, 'exec node --input-type=module -e "$0"']
    return "\n".join(lines)


def _start(base: Path, slug: str, name: str) -> Browser | None:
    from . import preview, sandbox
    cfg = preview.config(slug, base)
    root = None if cfg.get("command") else preview.static_root(base, cfg)
    if not cfg.get("command") and not root:
        return None
    sandbox.check()
    env = {"PORT": str(PORT), "HOST": "127.0.0.1", "FLASK_RUN_PORT": str(PORT), "FLASK_RUN_HOST": "127.0.0.1", "PYTHONUNBUFFERED": "1",
           **sandbox.env_file_vars(base, sandbox.PROJECT_VARS)}
    if env.get("DATABASE_URL"):
        env["DATABASE_URL"] = sandbox.spare_database(slug, env["DATABASE_URL"])
    args = [f"{x}:ro" if x == f"{base}:{base}" else x for x in sandbox.run_args(base, name=name, env=env)]       # el proyecto, solo para leer
    args.insert(args.index("run") + 1, "-i")
    return Browser([*args, "sh", "-c", script(base, cfg, root), DRIVER.read_text()], name, float(cfg.get("setup_timeout") or 900) + 90)


def _try(b: Browser, x: dict, goal: str, over, past: str = "") -> dict:
    """Un ejemplo, de punta a punta. {"result": ok · failed · unknown, "saw"}. past: lo que dejaron cargado los anteriores."""
    extra, mic, ms = "", "", 0
    names = [f"foto{i}.jpg" for i in range(1, len(x["photos"]) + 1)]
    for n, lines in zip(names, x["photos"]):
        b.do({"draw": n, "lines": lines})
    if names:
        extra += '\n{"accion": "archivo", "nombre": "' + names[0] + '"}   (la foto del ejemplo: ' + ", ".join(names) + "; primero tocá el botón que la pide, o sumá el número del campo)"
    if x["say"]:
        wav = _spoken(x["say"])
        if not wav:
            return {"result": "unknown", "saw": T("no hay una voz para probarlo")}
        mic, ms = "voz.wav", int(_length(wav) * 1000) + 900
        b.do({"file": mic, "data": base64.b64encode(wav).decode()})
        extra += ('\n{"accion": "archivo", "nombre": "voz.wav"}   (solo si la aplicación pide un archivo de audio)'
                  "\nPara hablar, tocá el botón del micrófono: la frase se dice sola, entera, apenas la aplicación escucha.")
    r = b.do({"open": f"http://127.0.0.1:{PORT}/", "mic": mic, "ms": ms})
    given = not (names or mic)                  # hasta usar la foto o la voz no se escribe nada: sería hacerlo a mano
    system = _USE.replace("{{", "{").replace("}}", "}").replace("{extra}", extra)
    head = (f"LA APLICACIÓN: {goal[:500]}\n\n" if goal else "") + f"EJEMPLO\nQuiero: {x['want']}\nTiene que verse: {'; '.join(x['expect'])}" + (f"\nLa frase que se dice: «{x['say']}»" if x["say"] else "") + "".join(
        f"\nEn {n} se lee bien claro: {' / '.join(p)}" for n, p in zip(names, x["photos"]))
    head += f"\n\n{calendar()}"
    if past:
        head += f"\n\nYA ESTABA CARGADO, de ejemplos anteriores (que choque con esto no es un error de la aplicación; si te estorba, usá otro día, hora o nombre):\n{past}"
    done: list[str] = []
    net: list[str] = list(r.get("net") or [])
    doubts = 0
    dead: dict[str, int] = {}                   # lo que se tocó sin que cambiara nada

    def verdict(saw: str, text: str) -> dict:
        """Falló, según quien la usó: lo mira otro antes de darlo por cierto."""
        why = asyncio.run(_ask(_JUDGE, f"{text}\n\nLO QUE VIAJÓ AL SERVIDOR:\n{_last(net)}\n\nDICE QUE FALLÓ: {saw}", 160))
        log.info("prueba de uso: «%s» → %s", saw[:150], why.replace("\n", " ")[-200:])
        return {"result": "failed" if re.search(r"ERROR REAL\W*$", why) else "unknown", "saw": saw, "steps": done, "net": net}

    text = ""
    for _ in range(STEPS):
        if over():
            return {"result": "unknown", "saw": T("no alcanzó el tiempo")}
        news = "".join(f"\n({e})" for e in (r.get("events") or [])[:5]) + (f"\n(No se pudo: {r['error']})" if r.get("error") else "")
        text = f"{head}\n\nLO QUE YA HICISTE:\n" + ("\n".join(done) or "nada todavía") + f"\n\nLA PANTALLA AHORA:{news}\n{r.get('screen') or '(vacía)'}"
        a = _actions(asyncio.run(_ask(system, text, 700)))
        if a.get("accion") == "fin":
            saw = str(a.get("vi") or "")[:500]
            if a.get("resultado") == "fallo":
                return verdict(saw, text)
            if a.get("resultado") == "anduvo" and doubts < 2:
                left = asyncio.run(_ask(_DONE, text, 120)).strip()
                if re.match(r"\W*NO\b", left):             # lo dio por bueno a mitad de camino
                    doubts += 1
                    done.append(f"{len(done) + 1}. dijo que estaba, pero falta: {left[2:].strip(' :.,-')[:160]}")
                    continue
            return {"result": "ok" if a.get("resultado") == "anduvo" else "unknown", "saw": saw, "steps": done, "net": net}
        every = a.get("varias") or [a]
        if not given and any(x.get("accion") == "escribir" for x in every):
            r = {**r, "events": [], "error": T("este ejemplo es con la foto o hablando: usá eso primero")}
            done.append(f"{len(done) + 1}. quiso escribirlo a mano: no va")
            continue
        for x in every:
            if x.get("accion") == "archivo" and x.get("nombre") not in (*names, mic):
                x["nombre"] = names[0] if names else mic
        screen = text.partition("LA PANTALLA AHORA:")[2]
        label = lambda x: m[1] if x.get("n") and (m := re.search(rf"^\[{x['n']} (.*?)\]$", screen, re.M)) else ""  # noqa: E731, B023
        what = [str(x.get("accion")) + (f" {label(x)[:80]}" if label(x) else "") + (f": {str(x.get('texto'))[:120]}" if x.get("texto") is not None else "") for x in every]
        r = b.do(a)
        net += r.get("net") or []
        given = given or any(x.get("accion") == "archivo" for x in every) or any("micrófono" in e for e in r.get("events") or [])
        done.append(f"{len(done) + 1}. {', '.join(what)}" + "".join(f" → {e}" for e in (r.get("events") or [])[:3]) + (f" → no se pudo: {r['error'][:160]}" if r.get("error") else ""))
        pressed = label(every[-1])
        if r.get("same") and pressed.startswith("botón"):           # un campo no cambia al tocarlo; un botón tiene que hacer algo
            dead[pressed] = dead.get(pressed, 0) + 1
            if dead[pressed] >= 3:
                return verdict(T("se tocó «{0}» {1} veces y la pantalla no cambió", pressed[:80], 3), f"{head}\n\nLO QUE YA HICISTE:\n" + "\n".join(done) + f"\n\nLA PANTALLA AHORA:\n{r.get('screen')}")
    return verdict(T("no llegó a terminarlo en {0} pasos", STEPS), text)


def _actions(raw: str) -> dict:
    """Lo que decidió hacer: una acción o, para llenar un formulario, varias seguidas ({"varias": [...]})."""
    at = re.search(r"[\[{]", raw or "")
    got = _json(raw, at[0]) if at else None
    some = [x for x in (got if isinstance(got, list) else [got]) if isinstance(x, dict) and x.get("accion")][:20]
    if not some:
        return {"accion": "esperar"}
    if len(some) == 1 or some[0]["accion"] == "fin":
        return some[0]
    steps = []
    for x in some:
        if x["accion"] == "fin":
            break
        steps.append(x)
        if x["accion"] != "escribir":                # después de tocar algo la pantalla es otra: los números ya no valen
            break
    return {"varias": steps} if len(steps) > 1 else steps[0]


def _last(net: list[str], most: int = 1800) -> str:
    """Lo que viajó, sin repetir y quedándose con lo último y con lo que cambia datos o dio error."""
    seen = list(dict.fromkeys(reversed(net)))
    seen.sort(key=lambda x: x.startswith("GET ") and " → 2" in x)         # las consultas que anduvieron, al final
    out = ""
    for x in seen:
        if len(out) + len(x) < most:
            out += f"{x}\n"
    return out.strip() or "(nada)"


def run(task: dict, slug: str, goal: str = "", known: list[dict] | None = None, stop=lambda: False, name: str = "") -> dict | None:
    """Prueba una tarea terminada (bloqueante: va en un hilo). `known`: los ejemplos de la vuelta anterior, para repetir los mismos.
    {"examples", "ok": [...], "failed": [...], "unknown": [...]}, o None si no hay nada que usar."""
    base, b = Path(task["workspace"]).resolve(), None
    try:
        todo = known or asyncio.run(examples(f"{task.get('title')}\n{task.get('body') or ''}", goal))
        if not todo or stop():
            return None
        b = _start(base, slug, name or f"hmi-uso-{int(time.time() * 1000) % 10**9}")
        if not b:
            return None
        began, out = time.time(), {"examples": todo, "ok": [], "failed": [], "unknown": []}
        past: list[str] = []
        for x in todo:
            over = lambda: stop() or time.time() - began > LONGEST  # noqa: E731, B023
            got = _try(b, x, goal, over, "\n".join(past)[-1200:]) if not over() else {"result": "unknown", "saw": T("no alcanzó el tiempo")}
            past += [ln[:220] for ln in dict.fromkeys(got.get("net") or []) if not ln.startswith("GET ") and " → 2" in ln]
            out[got["result"]].append({**x, "saw": got["saw"], "steps": got.get("steps") or [], "net": got.get("net") or []})
            log.info("prueba de uso de %s: %s: «%s» → %s", slug, got["result"], x["want"][:120], got["saw"][:200])
        return out
    except Exception as e:  # noqa: BLE001 — es un control de más: nunca frena el trabajo
        log.warning("no pude usar %s para probarlo: %r", slug, e)
        return None
    finally:
        if b:
            b.close()
        from . import sandbox
        sandbox.drop_spare(slug)


def complaint(x: dict) -> str:
    """Un ejemplo que no dio, para quien lo tiene que arreglar."""
    return (f"- Se quiso: {x['want']}\n" + "".join(f"  En la foto se leía: {' / '.join(p)}\n" for p in x["photos"]) + (f"  Se dijo en voz alta: «{x['say']}»\n" if x["say"] else "")
            + f"  Tenía que verse: {'; '.join(x['expect'])}\n  Se vio: {x['saw']}\n" + (f"  Pasos: {' '.join(x['steps'])[:700]}\n" if x["steps"] else "")
            + ("  Lo que viajó entre la pantalla y el servidor:\n" + "".join(f"    {ln}\n" for ln in _last(x["net"]).splitlines()) if x.get("net") else ""))
