"""Lo que entra y sale de un proyecto: fotos que suben las personas y el ZIP para guardarlo."""

import base64
import os
import struct
import zipfile
import zlib
from pathlib import Path

import pytest

from hmi import photo, projects

chunk = lambda k, b: struct.pack(">I", len(b)) + k + b + struct.pack(">I", zlib.crc32(k + b))      # noqa: E731
END = chunk(b"IEND", b"")


def png(w=2, h=2, extra=b"") -> bytes:
    return photo.PNG + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + extra \
        + chunk(b"IDAT", zlib.compress(b"\0" * (h * (w * 3 + 1)) if w < 100 else b"")) + END


seg = lambda m, b: bytes([0xFF, m]) + struct.pack(">H", len(b) + 2) + b      # noqa: E731


def jpg(w=8, h=8, extra=b"") -> bytes:
    return b"\xff\xd8" + seg(0xE0, b"JFIF\0" + b"\0" * 9) + extra + seg(0xDB, b"\0" * 65) + seg(0xC0, struct.pack(">BHHB", 8, h, w, 1) + b"\1\x11\0") \
        + seg(0xC4, b"\0" * 20) + seg(0xDA, b"\1\1\0\0\x3f\0") + b"\x12\xff\x00\x34\xff\xd0\x56" + b"\xff\xd9"


def test_only_the_picture_is_kept():
    hidden = b"PK\x03\x04<script>alert(1)</script>"
    assert photo.clean(png() + hidden) == ("png", png())
    assert photo.clean(png(extra=chunk(b"tEXt", b"Comment\0" + hidden))) == ("png", png())
    assert photo.clean(jpg() + hidden) == ("jpg", jpg())
    assert photo.clean(jpg(extra=seg(0xE1, b"Exif\0\0GPS -34.6") + seg(0xFE, hidden))) == ("jpg", jpg())      # ni la ubicación


@pytest.mark.parametrize("bad", [
    b"", b"hola", b"GIF89a", b"<svg onload=alert(1)>", b"\xff\xd8\xff", b"\xff\xd8\xff\xe0<?php system($_GET[0]);", photo.PNG, photo.PNG + b"x" * 50,
    png()[:-14], png().replace(b"IDAT", b"IDAX"), photo.PNG + END, jpg()[:-2], jpg()[:60], b"\xff\xd8" + b"\xff" * 40,
    png(20000, 10), png(11000, 11000), jpg(0, 8), jpg(60000, 60000)])
def test_what_is_not_a_whole_photo_is_refused(bad):
    with pytest.raises(photo.BadPhoto):
        photo.clean(bad)


def test_real_photos_still_open(tmp_path):
    Image = pytest.importorskip("PIL.Image")
    import io
    src = Image.effect_noise((300, 200), 60).convert("RGB")
    for fmt, opts in (("JPEG", {}), ("JPEG", {"progressive": True}), ("PNG", {})):
        b = io.BytesIO()
        src.save(b, fmt, **opts)
        ext, out = photo.clean(b.getvalue())
        assert list(Image.open(io.BytesIO(out)).getdata()) == list(Image.open(io.BytesIO(b.getvalue())).getdata())


@pytest.fixture
def base(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    projects.create("Mía", "", "flask")
    return projects.path_of("mia")


def test_a_photo_of_a_project_is_saved_clean(base):
    rel = projects.add_photo("mia", base64.b64encode(jpg() + b"PK\x03\x04").decode())
    assert (base / rel).read_bytes() == jpg()
    with pytest.raises(projects.ProjectError):
        projects.add_photo("mia", base64.b64encode(b"\xff\xd8\xff\xe0 no es una foto").decode())


def test_the_zip_has_the_work_and_nothing_else(base, tmp_path):
    outside = tmp_path / "ajeno"
    outside.mkdir()
    (outside / "users.json").write_text("privado")
    for name, text in {"app.py": "print(1)", "sub/ñandú.txt": "sí", ".env": "CLAVE=1", ".env.example": "CLAVE=", "server.key": "k", "db.sqlite3": "datos",
                       ".venv/x.py": "dep", "node_modules/a.js": "dep"}.items():
        (base / name).parent.mkdir(parents=True, exist_ok=True)
        (base / name).write_text(text)
    (base / "enlace.txt").symlink_to(outside / "users.json")
    (base / "carpeta").symlink_to(outside)
    os.mkfifo(base / "cola")
    left = projects.zip_to("mia", tmp_path / "x.zip")
    z = zipfile.ZipFile(tmp_path / "x.zip")
    names = {n.removeprefix("mia/") for n in z.namelist()}
    assert z.testzip() is None and {"app.py", "sub/ñandú.txt", ".env.example", "AGENTS.md", "NO-INCLUIDO.txt"} <= names
    assert not names & {".env", "server.key", "db.sqlite3", ".venv/x.py", "node_modules/a.js", "enlace.txt", "carpeta", "carpeta/users.json", "cola"}
    assert not any(n.startswith(".git/") for n in names) and b"privado" not in b"".join(z.read(n) for n in z.namelist())
    assert left == ["server.key"] and "server.key" in z.read("mia/NO-INCLUIDO.txt").decode()


def test_a_folder_swapped_for_a_link_does_not_leak(base, tmp_path):
    outside = tmp_path / "ajeno"
    outside.mkdir()
    (outside / "a.txt").write_text("privado")
    (base / "d").mkdir()
    (base / "d" / "a.txt").write_text("mío")
    projects._git(base, "add", "-A")
    projects._git(base, "commit", "-q", "-m", "x")
    (base / "d" / "a.txt").unlink()
    (base / "d").rmdir()
    (base / "d").symlink_to(outside)                   # git todavía dice d/a.txt
    projects.zip_to("mia", tmp_path / "x.zip")
    assert "mia/d/a.txt" not in zipfile.ZipFile(tmp_path / "x.zip").namelist()


def test_too_big_is_said(base, tmp_path, monkeypatch):
    monkeypatch.setattr(projects, "MAX_ZIP", 10)
    with pytest.raises(projects.ProjectError):
        projects.zip_to("mia", tmp_path / "x.zip")


def test_downloading_needs_a_session_that_can_see_files(base, monkeypatch):
    from starlette.testclient import TestClient
    from hmi import app as A
    c = TestClient(A.app, base_url="https://hmi.lan")
    assert c.get("/api/project/mia/zip").status_code == 401
    monkeypatch.setattr(A, "_no_files", lambda request: None)
    made = []
    real = projects.zip_to
    monkeypatch.setattr(projects, "zip_to", lambda slug, dest: (made.append(dest), real(slug, dest))[1])
    r = c.get("/api/project/mia/zip")
    assert r.status_code == 200 and r.content[:2] == b"PK" and "mia.zip" in r.headers["content-disposition"]
    assert c.get("/api/project/nada/zip").status_code == 422
    assert len(made) == 2 and not any(p.exists() for p in made)       # el temporal no queda
