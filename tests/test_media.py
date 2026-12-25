"""Adjuntos de Aurora (MEDIA:/ruta): reconocer, mostrar sin la ruta, servir solo lo permitido."""

import time
from pathlib import Path

import pytest

from hmi import media as M
from hmi.media import MediaError, MediaStore, check, kind_of, media_paths, serve_headers, strip_media
from hmi.voice import speakable

TEXT = """Listo, ahí está la captura.

MEDIA:/home/u/.config/browser-harness/tmp/p-1/shot.png
`MEDIA:~/notas/informe.pdf`
Esto dice MEDIA: en el medio de una frase y no es un adjunto."""


def test_media_paths_and_strip():
    assert media_paths(TEXT) == ["/home/u/.config/browser-harness/tmp/p-1/shot.png", "~/notas/informe.pdf"]
    shown = strip_media(TEXT)
    assert "shot.png" not in shown and "informe.pdf" not in shown
    assert shown.startswith("Listo, ahí está la captura.") and "en el medio de una frase" in shown
    assert media_paths("sin adjuntos") == [] and strip_media("") == ""


def test_voice_does_not_read_paths():
    spoken = speakable("Listo.\nMEDIA:/home/u/shot.png\nQué lindo día.")
    assert "MEDIA" not in spoken and "shot" not in spoken
    assert spoken == "Listo. Qué lindo día."


def test_kinds_and_headers(tmp_path):
    assert kind_of(Path("a.PNG")) == "image" and kind_of(Path("a.mp3")) == "audio"
    assert kind_of(Path("a.pdf")) == "pdf" and kind_of(Path("a.md")) == "text" and kind_of(Path("a.zip")) == "file"
    assert serve_headers(Path("x.html")) == ("application/octet-stream", "attachment")   # nunca se ejecuta
    assert serve_headers(Path("x.svg")) == ("application/octet-stream", "attachment")
    assert serve_headers(Path("x.py"))[0].startswith("text/plain")
    assert serve_headers(Path("x.png")) == ("image/png", "inline")


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    return tmp_path


def _file(path: Path, data=b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


@pytest.mark.parametrize("rel", [
    ".ssh/id_ed25519", ".ssh/config", ".env", "proyecto/.env.local", ".config/aurora-wallet.json",
    ".config/moltbook/credentials.json", "claves/server.key", "cert.pem", "mis-passwords.txt", "api_token.txt",
    ".git-credentials", "seed-phrase.txt",
])
def test_sensitive_files_are_refused(home, rel):
    _file(home / rel)
    with pytest.raises(MediaError):
        check(str(home / rel))


def test_allowed_and_refused_paths(home, tmp_path):
    ok = _file(home / "capturas" / "shot.png")
    assert check(str(ok)) == ok.resolve()
    assert check("~/capturas/shot.png") == ok.resolve()
    with pytest.raises(MediaError, match="no existe"):
        check(str(home / "nada.png"))
    with pytest.raises(MediaError, match="fuera"):
        check("/etc/hostname")
    (home / "capturas" / "link.png").symlink_to("/etc/hostname")
    with pytest.raises(MediaError, match="fuera"):                 # un enlace no saca de las carpetas permitidas
        check(str(home / "capturas" / "link.png"))
    big = home / "grande.mp4"
    with open(big, "wb") as f:
        f.truncate(M.MAX_BYTES + 1)
    with pytest.raises(MediaError, match="MB"):
        check(str(big))


def test_store_tokens(home, monkeypatch):
    shot = _file(home / "shot.png")
    store = MediaStore()
    a = store.register(str(shot))
    assert a["kind"] == "image" and a["mime"] == "image/png" and a["name"] == "shot.png" and a["token"]
    assert store.register(str(shot))["token"] == a["token"]           # mismo archivo, mismo token
    assert store.get(a["token"]) == shot.resolve()
    assert store.get("inventado") is None
    denied = store.register(str(_file(home / ".env")))
    assert "token" not in denied and denied["error"]
    shot.unlink()
    assert store.get(a["token"]) is None                              # se revalida al servir
    _file(shot)
    monkeypatch.setattr(time, "time", lambda: 10 ** 12)
    assert store.get(a["token"]) is None                              # vencido


def test_history_payload_carries_attachments(home):
    from hmi.conversations import history_payload
    shot = _file(home / "shot.png")
    out = history_payload([{"role": "assistant", "text": f"[alegria] Mirá.\nMEDIA:{shot}", "ts": 1},
                           {"role": "user", "text": "MEDIA:/etc/passwd", "ts": 2}])
    assert out[0]["text"] == "Mirá." and out[0]["media"][0]["name"] == "shot.png"
    assert "media" not in out[1]                                      # solo lo que adjunta Aurora


def test_with_docker_only_what_its_tools_produce(home, monkeypatch):
    """En la carpeta de Hermes están las charlas de todos: que alguien le haga adjuntar state.db no puede servir."""
    import dataclasses
    h = home / "hermes"
    monkeypatch.setattr(M, "settings", dataclasses.replace(M.settings, stack=True, hermes_home=h, data_dir=home / "data"))
    assert check(str(_file(h / "cache" / "images" / "a.png")))
    for rel in ("hermes/state.db", "hermes/memories/USER.md", "hermes/backups/config.yaml", "equipo/x.txt", "voices/a.onnx"):
        with pytest.raises(MediaError, match="fuera"):
            check(str(_file(home / rel)))
