"""Textos a vectores, en el procesador: para buscar por lo que algo significa y no solo por sus palabras.

El modelo (Bekko A25M, licencia MIT, 384 números por texto, español e inglés) viene en la imagen: no usa la placa de
video ni internet. Se carga al usarlo (medio segundo) y se suelta a los pocos minutos: cargado ocupa unos 400 MB.
"""

from __future__ import annotations

import gc
import os
import threading
import time
from pathlib import Path

import numpy as np

DIR = Path(os.environ.get("HMI_VECTORS") or "/opt/hmi-vectores")
SIZE = 384
MAX_TOKENS = 512
IDLE = 300
_lock = threading.Lock()
_loaded: tuple | None = None
_used = 0.0


def available() -> bool:
    return (DIR / "model.onnx").is_file() and (DIR / "tokenizer.json").is_file()


def _load():
    global _loaded
    if _loaded is None:
        import onnxruntime as ort
        from tokenizers import Tokenizer
        tk = Tokenizer.from_file(str(DIR / "tokenizer.json"))
        tk.enable_truncation(MAX_TOKENS)
        tk.no_padding()
        so = ort.SessionOptions()
        so.intra_op_num_threads = max(1, min(4, (os.cpu_count() or 2) // 2))      # lo demás de la máquina sigue andando
        so.enable_cpu_mem_arena = False                                              # devuelve la memoria al terminar cada texto
        ses = ort.InferenceSession(str(DIR / "model.onnx"), so, providers=["CPUExecutionProvider"])
        _loaded = (tk, ses, {i.name for i in ses.get_inputs()})
    return _loaded


def of(texts: list[str]) -> np.ndarray:
    """Un vector de largo 1 por texto. De a uno: juntar textos de distinto largo no acelera en el procesador."""
    global _used
    out = np.zeros((len(texts), SIZE), dtype=np.float32)
    for n, text in enumerate(texts):
        with _lock:                                     # entre un texto y otro puede entrar una pregunta
            tk, ses, names = _load()
            ids = np.array([tk.encode(text or " ").ids], dtype=np.int64)
            feed = {"input_ids": ids, "attention_mask": np.ones_like(ids), "token_type_ids": np.zeros_like(ids)}
            h = ses.run(None, {k: v for k, v in feed.items() if k in names})[0]
            _used = time.monotonic()
        v = h[0] if h.ndim == 2 else h[0].mean(0)
        out[n] = v / max(float(np.linalg.norm(v)), 1e-9)
    return out


def rest() -> bool:
    """Lo suelta si hace rato que nadie lo usa."""
    global _loaded
    with _lock:
        if _loaded is None or time.monotonic() - _used < IDLE:
            return False
        _loaded = None
    gc.collect()
    return True
