"""Actualizar OpenCode con vuelta atrás, y la prueba previa de Hermes."""

import asyncio
import base64
import hashlib
import io
import sqlite3
import tarfile

import pytest

from hmi import hermes_check, sandbox, versions as V
from hmi.config import settings


@pytest.fixture
def env(tmp_path, monkeypatch):
    for k, v in {"data_dir": tmp_path / "data", "sandbox_state": tmp_path / "sandbox", "stack": True}.items():
        monkeypatch.setitem(settings.__dict__, k, v) if not hasattr(type(settings), "__slots__") else object.__setattr__(settings, k, v)
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(V, "image_version", lambda: V._load().get("image_version", ""))
    monkeypatch.setattr(V, "running", lambda: 0)
    V._save(image="sha256:a", image_version="1.19.6")
    return tmp_path


def put_bin(v):
    V.bin_of(v).parent.mkdir(parents=True, exist_ok=True)
    V.bin_of(v).write_text("x")


def db(path, extra=""):
    path.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(path)
    c.execute(f"CREATE TABLE session (id TEXT{extra})")
    c.execute("INSERT INTO session (id) VALUES ('vieja')")
    c.commit()
    c.close()


def tgz(name="package/bin/opencode", data=b"binario"):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for n, d in (("package/package.json", b"{}"), (name, data)):
            i = tarfile.TarInfo(n)
            i.size = len(d)
            t.addfile(i, io.BytesIO(d))
    return buf.getvalue()


def test_uses_the_image_until_another_is_chosen(env):
    assert V.active_bin() is None and V.current_opencode() == "1.19.6"
    put_bin("1.20.0")
    V.activate("1.20.0")
    assert V.active_bin() == V.bin_of("1.20.0")
    assert f"{V.bin_of('1.20.0')}:/usr/local/bin/opencode:ro" in sandbox.opencode_mounts()


def test_a_newer_image_wins_but_an_older_one_does_not(env):
    put_bin("1.20.0")
    V.activate("1.20.0")
    V._save(image_version="1.19.9")
    assert V.active_bin()
    V._save(image_version="1.21.0")
    assert V.active_bin() is None


def test_back_keeps_the_history_when_the_format_is_the_same(env):
    db(V._db())
    put_bin("1.20.0")
    V.activate("1.20.0")
    c = sqlite3.connect(V._db())
    c.execute("INSERT INTO session (id) VALUES ('nueva')")
    c.commit()
    c.close()
    assert V.go_back() == ("1.19.6", False)
    assert sqlite3.connect(V._db()).execute("SELECT COUNT(*) FROM session").fetchone()[0] == 2
    assert V.active_bin() is None and not V.bin_of("1.20.0").exists()
    with pytest.raises(V.VersionError):
        V.go_back()


def test_back_restores_the_copy_when_the_format_changed(env):
    db(V._db())
    put_bin("1.20.0")
    V.activate("1.20.0")
    c = sqlite3.connect(V._db())
    c.execute("ALTER TABLE session ADD COLUMN nuevo TEXT")
    c.commit()
    c.close()
    assert V.go_back() == ("1.19.6", True)
    assert V.schema(V._db()) == [("session", [("id", "TEXT")])]


def test_nothing_changes_while_agents_work(env, monkeypatch):
    put_bin("1.20.0")
    monkeypatch.setattr(V, "running", lambda: 1)
    with pytest.raises(V.VersionError):
        V.activate("1.20.0")
    assert V.active_bin() is None


def test_download_is_verified_and_only_the_binary_is_kept(env):
    data = tgz()
    sri = "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode()
    V.verify(data, sri)
    for bad in ("", "sha1-abc", "sha512-abc"):
        with pytest.raises(V.VersionError):
            V.verify(data, bad)
    dest = V.bin_of("1.20.0")
    V.unpack(data, dest)
    assert dest.read_bytes() == b"binario" and dest.stat().st_mode & 0o111 and len(list(dest.parent.iterdir())) == 1
    with pytest.raises(V.VersionError):
        V.unpack(tgz("package/../../otro"), V.bin_of("9.9.9"))


def test_a_version_that_fails_the_trial_is_discarded(env, monkeypatch):
    async def latest(force=False):
        return {"opencode_latest": "1.20.0"}

    async def download(v):
        put_bin(v)
        return V.bin_of(v)

    async def quiet(_t):
        pass

    def fail(*_a):
        raise V.VersionError("no arranca")
    monkeypatch.setattr(V, "_latest", latest)
    monkeypatch.setattr(V, "_download", download)
    monkeypatch.setattr(V, "try_out", fail)
    with pytest.raises(V.VersionError, match="seguís con 1.19.6"):
        asyncio.run(V.update_opencode(quiet))
    assert V.active_bin() is None and not V.bin_of("1.20.0").exists() and V.busy == ""
    monkeypatch.setattr(V, "try_out", lambda *_a: "m")
    assert "1.20.0" in asyncio.run(V.update_opencode(quiet))
    assert V.current_opencode() == "1.20.0"


def test_only_the_owner_changes_versions():
    from hmi.users import allowed
    assert allowed("observador", "versions") and not allowed("lider", "opencode_update") and allowed("dueno", "opencode_revert")


def test_hermes_copy_and_what_hmi_reads(tmp_path):
    src = tmp_path / "hermes"
    (src / "installs").mkdir(parents=True)
    (src / "installs" / "x").write_text("no se copia")
    (src / "config.yaml").write_text("a: 1")
    c = sqlite3.connect(src / "kanban.db")
    for t, cols in hermes_check.READS["kanban.db"].items():
        c.execute(f"CREATE TABLE {t} ({cols})")
    c.commit()
    hermes_check.copy(src, tmp_path / "copia")
    assert (tmp_path / "copia" / "config.yaml").exists() and not (tmp_path / "copia" / "installs").exists()
    assert hermes_check.missing_columns(tmp_path / "copia") == []
    d = sqlite3.connect(tmp_path / "copia" / "kanban.db")
    d.execute("ALTER TABLE tasks DROP COLUMN assignee")
    d.commit()
    assert hermes_check.missing_columns(tmp_path / "copia") == ["kanban.db: tasks.assignee"]
