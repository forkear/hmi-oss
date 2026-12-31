"""Qué modelo poner en esta máquina: la lista recomendada, uno cualquiera de Hugging Face, si entra en la placa y con qué opciones.

Un modelo (`info`) es siempre lo mismo, venga de la lista (modelos.json) o de un enlace:
  {repo, rev, name, arch, context, kv, moe, vision, tools, license, variants: [{version, files: [{name, size, sha256}], disk}], eyes: {…} | null}
`kv` = lo que ocupa en memoria cada token de la charla; `disk` = la parte de los archivos que se lee del disco y no ocupa memoria.

De acá sale un plan (archivos y parámetros de llama.cpp), que baja y pone a andar model_fetch.py. Solo la librería de Python: también
corre en el contenedor de model_fetch.

    python -m hmi.model_shop lista        rehace modelos.json con lo que hay hoy en Hugging Face
"""

from __future__ import annotations

import json
import re
import shlex
import struct
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent
LIST = HERE / "modelos.json"
HF = "https://huggingface.co"
MIN_CONTEXT = 64_000             # main_model.MIN_CONTEXT: con menos, Hermes no arranca una charla
RAM_KEEP = 9e9                   # lo que se deja para el sistema, HMI y las aplicaciones
WORK = 0.9e9                     # lo que llama.cpp usa además del modelo y la charla
SHARD = re.compile(r"-(\d{5})-of-(\d{5})$")
QUANT = re.compile(r"(?i)[-._]((?:UD-)?(?:I?Q\d[A-Z0-9_]*|BF16|F16|F32))$")
REPO = re.compile(r"[A-Za-z0-9][\w.-]{0,95}/[A-Za-z0-9][\w.-]{0,95}")


class ShopError(ValueError):
    """`code` y datos: la frase, en el idioma de cada uno, la pone local_model.py."""

    def __init__(self, code: str, *data):
        super().__init__(code)
        self.code, self.data = code, data


# ---------------------------------------------------------------- leer uno de Hugging Face

def _get(url: str, first: int = 0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "hmi", **({"Range": f"bytes=0-{first - 1}"} if first else {})})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.read(first or 8_000_000)
    except urllib.error.HTTPError as e:
        raise ShopError("no_esta" if e.code in (401, 404) else "privado" if e.code == 403 else "sitio", e.code) from None
    except (OSError, ValueError):
        raise ShopError("internet") from None


def split(text: str) -> tuple[str, str]:
    """(repositorio, archivo o versión) de lo que se pegó: la dirección de la página, la de un archivo, o autor/nombre:versión."""
    t = text.strip().removeprefix("hf.co/").removeprefix("huggingface.co/")
    if "://" in t:
        u = urllib.parse.urlsplit(t)
        if u.scheme != "https" or u.hostname not in ("huggingface.co", "www.huggingface.co", "hf.co"):
            raise ShopError("enlace")
        t = u.path.strip("/")
    t, _, want = urllib.parse.unquote(t.split("?")[0].split("#")[0]).partition(":")
    parts = t.strip("/").split("/")
    repo = "/".join(parts[:2])
    if not REPO.fullmatch(repo) or parts[0] in ("datasets", "spaces", "models", "collections"):
        raise ShopError("enlace")
    if len(parts) > 4 and parts[2] in ("blob", "resolve", "tree"):
        want = parts[-1]
    return repo, want


_T = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "f", 7: "?", 10: "Q", 11: "q", 12: "d"}


def header(b: bytes) -> dict:
    """Lo que un GGUF dice de sí mismo. Alcanza con el principio del archivo: lo que quede cortado no se devuelve."""
    if b[:4] != b"GGUF":
        raise ShopError("no_gguf")
    p, out = 8, {}

    def rd(f: str):
        nonlocal p
        v = struct.unpack_from("<" + f, b, p)[0]
        p += struct.calcsize("<" + f)
        return v

    def text() -> str:
        nonlocal p
        n = rd("Q")
        if p + n > len(b):
            raise struct.error
        p += n
        return b[p - n:p].decode(errors="replace")

    def value(t: int, deep: int = 0):
        if t == 8:
            return text()
        if t == 9 and deep < 3:
            k, n = rd("I"), rd("Q")
            if n > len(b):
                raise struct.error
            return [value(k, deep + 1) for _ in range(n)]
        return rd(_T[t])
    try:
        rd("Q")
        for _ in range(min(rd("Q"), 5000)):
            k = text()
            out[k] = value(rd("I"))
    except (struct.error, KeyError):
        pass
    if not isinstance(out.get("general.architecture"), str):
        raise ShopError("no_gguf")
    return out


def kv_per_token(m: dict) -> int:
    """Bytes de memoria por token de charla, a 16 bits. Las capas recurrentes y las de ventana corta no crecen con la charla."""
    a = m["general.architecture"]
    get = lambda k, d=0: m.get(f"{a}.{k}", d)                                     # noqa: E731
    layers = int(get("block_count") or 0)
    heads, kvh = get("attention.head_count") or 1, get("attention.head_count_kv")
    per = lambda v, i, d: (v[i] if i < len(v) else 0) if isinstance(v, list) else (d if v is None else v)   # noqa: E731
    size = int(get("embedding_length") or 0) // max(1, max(heads) if isinstance(heads, list) else heads)
    width = int(get("attention.key_length") or size) + int(get("attention.value_length") or size)
    rec, every = get("attention.recurrent_layers", None), int(get("full_attention_interval") or 0)
    swa = get("attention.sliding_window_pattern", None)
    own = layers - int(get("attention.shared_kv_layers") or 0)
    total = 0
    for i in range(max(0, own)):
        if isinstance(rec, list) and i < len(rec) and rec[i]:
            continue
        if rec is None and every and (i + 1) % every:
            continue
        if isinstance(swa, list) and i < len(swa) and swa[i]:
            continue
        total += width * int(per(kvh, i, per(heads, i, 1))) * 2
    return total


def archs() -> set[str]:
    return {x for x in (HERE / "llama_archs.txt").read_text().splitlines() if x and x[0] != "#"}


def look(text: str) -> dict:
    """Un modelo de Hugging Face, sin bajarlo: qué versiones tiene, cuánto pesa cada una y qué sabe hacer."""
    repo, want = split(text)
    raw = _get(f"{HF}/api/models/{urllib.parse.quote(repo)}?blobs=true")
    try:
        d = json.loads(raw)
        rev, repo = d["sha"], d["id"]
    except (ValueError, KeyError, TypeError):
        raise ShopError("sitio", 0) from None
    if d.get("gated"):
        raise ShopError("privado", 0)
    if not re.fullmatch(r"[0-9a-f]{40}", rev) or not REPO.fullmatch(repo):
        raise ShopError("sitio", 0)
    groups: dict[str, list] = {}
    eyes = []
    for f in d.get("siblings") or []:
        name, sha, size = str(f.get("rfilename") or ""), (f.get("lfs") or {}).get("sha256") or "", f.get("size") or 0
        if not name.lower().endswith(".gguf") or not re.fullmatch(r"[\w./+-]{1,250}", name) or ".." in name or not re.fullmatch(r"[0-9a-f]{64}", sha) or not size:
            continue
        one, base = {"name": name, "size": int(size), "sha256": sha}, name.rsplit("/", 1)[-1][:-5]
        if base.lower().startswith("mmproj") or "-mmproj" in base.lower():
            eyes.append(one)
        elif "imatrix" not in base.lower() and not re.match(r"(?i)(mtp|dflash|dspark|eagle3?|draft)[-_.]", base):      # lo demás no son modelos: ayudan a otro
            groups.setdefault(SHARD.sub("", base), []).append(one)
    variants = []
    for base, files in groups.items():
        files.sort(key=lambda f: f["name"])
        n = SHARD.search(files[0]["name"][:-5])
        if n and len(files) != int(n[2]):
            continue                                                               # le falta una parte
        q = QUANT.search(base)
        variants.append({"version": q[1] if q else base[-40:], "files": files, "disk": 0})
    if not variants:
        raise ShopError("no_gguf")
    variants.sort(key=lambda v: sum(f["size"] for f in v["files"]))
    smallest = variants[0]["files"][0]
    m = header(_get(f"{HF}/{repo}/resolve/{rev}/{urllib.parse.quote(smallest['name'])}", 400_000))
    arch = m["general.architecture"]
    if arch == "qwen4exp":                 # una parte es una tabla que se lee del disco: suele venir aparte, al final. Si no, lo que mide la más chica
        for v in variants:
            v["disk"] = v["files"][-1]["size"] if len(v["files"]) == 2 else 11_520_000_000
    g = d.get("gguf") or {}
    lic = next((t[8:] for t in d.get("tags") or [] if str(t).startswith("license:")), "")
    eyes.sort(key=lambda f: ("BF16" not in f["name"].upper(), "F16" not in f["name"].upper(), f["size"]))
    out = {"repo": repo, "rev": rev, "name": re.sub(r"(?i)[-_.]gguf$", "", repo.split("/")[1]), "arch": arch, "context": int(m.get(f"{arch}.context_length") or 0),
           "kv": kv_per_token(m), "moe": bool(m.get(f"{arch}.expert_count")), "vision": bool(eyes), "tools": "tools" in str(g.get("chat_template") or ""),
           "license": lic, "variants": variants, "eyes": eyes[0] if eyes else None}
    if want:
        w = want.removesuffix(".gguf")
        out["want"] = next((v["version"] for v in variants if v["version"].lower() == w.lower() or any(w == f["name"].rsplit("/", 1)[-1][:-5] for f in v["files"])), "")
    return out


# ---------------------------------------------------------------- ¿entra?

DEFAULTS = {"context": 65536, "sessions": 1, "photos": True, "kv": "f16", "temp": None, "top_p": None, "top_k": None, "min_p": None,
            "gpu_layers": None, "cpu_moe": None, "batch": None, "ubatch": None, "threads": None, "extra": ""}
KV = {"f16": 1.0, "q8_0": 0.53, "q4_0": 0.28}


def need(info: dict, v: dict, o: dict) -> dict:
    """Cuánta memoria pide, en bytes: el modelo, las fotos, la charla y lo de trabajo."""
    model = sum(f["size"] for f in v["files"]) - v.get("disk", 0)
    eyes = info["eyes"]["size"] if info.get("eyes") and o["photos"] else 0
    chat = int(info["kv"] * o["context"] * o["sessions"] * KV[o["kv"]])
    return {"model": model + eyes, "chat": chat, "work": int(WORK), "total": int(model + eyes + chat + WORK)}


def verdict(info: dict, total: int, gpu: float, ram: float) -> str:
    """bien = entra en la placa · mezcla = usa también la memoria de la computadora · lento = lo mismo, y se nota mucho · no"""
    if total <= gpu:
        return "bien"
    if total <= gpu + max(0.0, ram - RAM_KEEP):
        return "mezcla" if info["moe"] else "lento"
    return "no"


def suggest(info: dict, v: dict, gpu: float, ram: float) -> dict:
    """Las opciones con las que conviene arrancarlo: la charla que pide Hermes, y más solo si sobra lugar."""
    o = {**DEFAULTS, "context": min(65536, info["context"] or 65536), "photos": bool(info.get("eyes")), **(info.get("options") or {})}
    fits = lambda **k: need(info, v, {**o, **k})["total"] <= gpu                   # noqa: E731
    if not fits() and fits(kv="q8_0"):
        o["kv"] = "q8_0"
    if fits(sessions=2):
        o["sessions"] = 2
        if (info["context"] or 0) >= 131072 and fits(sessions=2, context=131072):
            o["context"] = 131072
    return o


def rate(info: dict, gpu: float, ram: float) -> dict:
    """El modelo con cada versión calificada para esta máquina, y cuál conviene: la mejor que entra."""
    out = {**info, "variants": []}
    for v in info["variants"]:
        o = suggest(info, v, gpu, ram)
        n = need(info, v, o)
        out["variants"].append({**v, "size": sum(f["size"] for f in v["files"]) + (info["eyes"]["size"] if info.get("eyes") else 0), "need": n["total"],
                                "fits": verdict(info, n["total"], gpu, ram), "options": o})
    good = [v for v in out["variants"] if v["fits"] == "bien" and not re.search(r"(?i)IQ1|BF16|F16|F32", v["version"])]
    # más de 8 bits no se nota; y entre las que entran, la más grande que no obligue a achicar la charla
    roomy = [v for v in good if v["options"]["kv"] == "f16" and sum(f["size"] for f in v["files"]) - v.get("disk", 0) <= gpu * 0.86] or good
    rest = [v for v in out["variants"] if v["fits"] == "mezcla"] or [v for v in out["variants"] if v["fits"] == "lento"]
    out["best"] = (roomy[-1] if roomy else rest[0] if rest else out["variants"][0])["version"]
    if mine := recommend(gpu, ram, [info]):                                       # los de la lista ya dicen cuál conviene
        out["best"] = mine[1]
    out["known"] = info["arch"] in archs()
    out["short"] = bool(info["context"]) and info["context"] < MIN_CONTEXT
    return out


# ---------------------------------------------------------------- opciones y parámetros

_INT = {"context": (2048, 1_048_576), "sessions": (1, 8), "top_k": (0, 1000), "gpu_layers": (0, 999), "cpu_moe": (0, 999), "batch": (32, 16384),
        "ubatch": (32, 16384), "threads": (1, 256)}
_FLOAT = {"temp": (0, 2), "top_p": (0, 1), "min_p": (0, 1)}
# Los pone HMI, abren algo hacia afuera o hacia los archivos, o cambian para qué sirve el servidor
_OURS = {"-m", "--model", "-mu", "--model-url", "-a", "--alias", "-mm", "--mmproj", "-mmu", "--mmproj-url", "--host", "--port", "-c", "--ctx-size", "-np", "--parallel",
         "--rpc", "--path", "--tools", "--tools-runtime", "--log-file", "--slot-save-path", "-cdisk", "--cache-disk", "--kv-offload-dir", "--reuse-port",
         "--embedding", "--embeddings", "--rerank", "--reranking", "--help", "-h", "--usage", "--version", "--list-devices", "--lora", "--lora-scaled", "--control-vector"}
_OURS_START = ("-hf", "--hf", "--spec-draft-hf", "--api-", "--ssl-", "--models-", "--media-", "--ui", "--webui", "--cors", "--chat-template-file", "--completion-", "--docker", "-dr")


def clean(raw: dict, info: dict) -> dict:
    """Lo que llegó de la pantalla, revisado. ShopError con el nombre del campo si algo no va."""
    o = dict(DEFAULTS)
    for k, (lo, hi) in {**_INT, **_FLOAT}.items():
        v = raw.get(k, o[k])
        if v is None or v == "":
            if k in ("context", "sessions"):
                raise ShopError("opcion", k)
            continue
        try:
            v = float(v) if k in _FLOAT else int(v)
        except (TypeError, ValueError, OverflowError):
            raise ShopError("opcion", k) from None
        if not lo <= v <= hi:
            raise ShopError("rango", k, lo, hi)
        o[k] = v
    if info["context"] and o["context"] > info["context"]:
        raise ShopError("rango", "context", 2048, info["context"])
    o["photos"] = bool(raw.get("photos")) and bool(info.get("eyes"))
    o["kv"] = raw.get("kv") if raw.get("kv") in KV else "f16"
    o["extra"] = str(raw.get("extra") or "").strip()[:4000]
    extra(o["extra"])
    return o


def extra(text: str) -> list[str]:
    """Los parámetros escritos a mano, como en la terminal."""
    try:
        words = shlex.split(text, comments=True)
    except ValueError:
        raise ShopError("comillas") from None
    if words and not words[0].startswith("-"):
        raise ShopError("parametro", words[0][:60])
    for w in words:
        k = w.split("=", 1)[0]
        if "\n" in w or "\0" in w:
            raise ShopError("parametro", k[:60])
        if re.match(r"--?[A-Za-z]", k) and (k in _OURS or k.startswith(_OURS_START)):
            raise ShopError("reservado", k[:60])
    return words


def folder(repo: str) -> str:
    return repo.replace("/", "--")


def _path(repo: str, name: str) -> str:
    return f"{folder(repo)}/{name.rsplit('/', 1)[-1]}"


def plan(info: dict, version: str, o: dict) -> dict:
    v = next((v for v in info["variants"] if v["version"] == version), None)
    if not v:
        raise ShopError("version")
    files = [*v["files"], *([info["eyes"]] if info.get("eyes") else [])]
    a = ["-m", "/modelo/" + _path(info["repo"], v["files"][0]["name"]), "--alias", info["name"], "-c", str(o["context"] * o["sessions"]), "-np", str(o["sessions"])]
    if info.get("eyes"):
        a += ["--mmproj", "/modelo/" + _path(info["repo"], info["eyes"]["name"])] if o["photos"] else []
    # sin -ngl ni -ot, llama.cpp se acomoda solo a la memoria que haya
    if v.get("disk"):
        a += ["--load-mode", "mmap", "--lazy-mode", "on"]
    if o["kv"] != "f16":
        a += ["-ctk", o["kv"], "-ctv", o["kv"]]
    for k, flag in (("temp", "--temp"), ("top_p", "--top-p"), ("top_k", "--top-k"), ("min_p", "--min-p"), ("gpu_layers", "-ngl"), ("cpu_moe", "-ncmoe"), ("batch", "-b"),
                    ("ubatch", "-ub"), ("threads", "-t")):
        if o[k] is not None:
            a += [flag, str(o[k])]
    keep = {k: info.get(k) for k in ("repo", "rev", "name", "arch", "context", "kv", "moe", "vision", "tools", "license", "eyes", "options")}
    return {"model": info["name"], "version": version, "info": {**keep, "variants": [{k: v[k] for k in ("version", "files", "disk")}]}, "options": o,
            "files": [{"name": _path(info["repo"], f["name"]), "url": f"{HF}/{info['repo']}/resolve/{info['rev']}/{urllib.parse.quote(f['name'])}",
                       "size": f["size"], "sha256": f["sha256"]} for f in files], "args": a + extra(o["extra"])}


# ---------------------------------------------------------------- la lista

def valid(d) -> list[dict]:
    """La lista, si tiene la forma esperada: también puede venir de internet."""
    out = []
    try:
        for i in d["modelos"]:
            fs = [f for v in i["variants"] for f in v["files"]] + ([i["eyes"]] if i["eyes"] else [])
            assert REPO.fullmatch(i["repo"]) and re.fullmatch(r"[0-9a-f]{40}", i["rev"]) and re.fullmatch(r"[\w.+-]{1,100}", i["name"]) and i["variants"]
            assert all(re.fullmatch(r"[\w./+-]{1,250}", f["name"]) and ".." not in f["name"] and re.fullmatch(r"[0-9a-f]{64}", f["sha256"]) and int(f["size"]) > 0 for f in fs)
            assert isinstance(i["kv"], int) and isinstance(i["context"], int) and isinstance(i["arch"], str) and all(isinstance(i["about"][x], str) for x in ("es", "en"))
            clean({**DEFAULTS, "context": 2048, **(i.get("options") or {})}, i)
            out.append(i)
    except (AssertionError, KeyError, TypeError, ValueError):
        return []
    return out


def shelf() -> list[dict]:
    return valid(json.loads(LIST.read_text()))


def recommend(gpu: float, ram: float, items: list[dict] | None = None) -> tuple[dict, str] | None:
    """(modelo, versión) para esta máquina. El primero de la lista que entre bien; el grande también puede pedirle memoria a la computadora."""
    for i in items or shelf():
        if not i.get("recommend"):
            continue
        for step in i["recommend"]:                       # de mejor a peor: {version, gpu: GB de placa} o {version, room: GB de placa y memoria}
            if gpu >= step.get("gpu", 0) * 1e9 and gpu + max(0.0, ram - RAM_KEEP) >= step.get("room", 0) * 1e9 and gpu >= i.get("min_gpu", 0) * 1e9:
                return i, step["version"]
    return None


_BIG = [{"version": "UD-Q6_K", "gpu": 46}, {"version": "UD-Q4_K_XL", "gpu": 33}, {"version": "UD-IQ4_XS", "room": 25}, {"version": "UD-IQ3_XXS", "room": 21.5}, {"version": "UD-IQ2_S", "room": 18}]
_LIST = [
    ("unsloth/Qwen4-35B-A3B-GGUF", r"UD-(IQ2_S|IQ3_XXS|IQ4_XS|Q4_K_XL|Q6_K)", {"recommend": _BIG, "min_gpu": 7.5, "options": {"temp": 1.0, "top_p": 0.95, "top_k": 20, "min_p": 0.0},
     "about": {"es": "El más capaz de la lista: conversa, programa y entiende fotos.", "en": "The most capable on the list: it chats, programs and understands photos."}}),
    ("unsloth/Qwen3.5-9B-GGUF", r"UD-(Q4_K_XL|Q5_K_XL|Q6_K_XL)", {"recommend": [{"version": "UD-Q4_K_XL", "gpu": 10.5}],
     "about": {"es": "Mediano: conversa bien y entiende fotos. Para programar cosas grandes se queda corto.", "en": "Medium: chats well and understands photos. Falls short for programming big things."}}),
    ("unsloth/Qwen3.5-4B-GGUF", r"UD-(Q4_K_XL|Q6_K_XL|Q8_K_XL)", {"recommend": [{"version": "UD-Q4_K_XL", "gpu": 6}],
     "about": {"es": "Chico y liviano: para conversar y tareas simples. Programa cosas sencillas.", "en": "Small and light: for chatting and simple tasks. Programs simple things."}}),
    ("S4MPL3BI4S/CogniCore-Qwen3.5-4B-GGUF", r"Q4_K_M|Q8_0", {"about": {"es": "CogniCore, del autor de Syndicoder. Chico, entiende fotos.", "en": "CogniCore, by Syndicoder's author. Small, understands photos."}}),
    ("S4MPL3BI4S/CogniCore-Gemma-4-E4B-GGUF", r"Q4_K_M|Q8_0", {"about": {"es": "CogniCore, del autor de Syndicoder. Sobre Gemma 4, entiende fotos.", "en": "CogniCore, by Syndicoder's author. Based on Gemma 4, understands photos."}}),
    ("S4MPL3BI4S/CogniCore-Phi-4-Mini-3.8B-GGUF", r"Q4_K_M|Q8_0", {"about": {"es": "CogniCore, del autor de Syndicoder. Sobre Phi 4, solo texto.", "en": "CogniCore, by Syndicoder's author. Based on Phi 4, text only."}}),
    ("S4MPL3BI4S/CogniCore-Llama-3.2-3B-GGUF", r"Q4_K_M|Q8_0", {"about": {"es": "CogniCore, del autor de Syndicoder. Sobre Llama 3.2, solo texto.", "en": "CogniCore, by Syndicoder's author. Based on Llama 3.2, text only."}}),
]


def main(argv: list[str]) -> int:
    if argv == ["lista"]:
        out = []
        for repo, keep, more in _LIST:
            i = look(repo)
            i["variants"] = [v for v in i["variants"] if re.fullmatch(keep, v["version"])]
            out.append({**i, **more})
            print(i["name"], i["arch"], i["context"], f"{i['kv'] / 1024:.0f} KB/token", [v["version"] for v in i["variants"]])
        d = {"modelos": out}
        assert len(valid(d)) == len(out)
        LIST.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n")
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
