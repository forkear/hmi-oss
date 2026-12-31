"""La primera vez: entrar con el QR, elegir la contraseña sin escribir la provisoria, y no hablarle a nadie si no hay modelo."""

import asyncio
import dataclasses
import sqlite3
import time

import pytest

from hmi import conversations, first_entry as F, to_https, turn, unblock
from hmi.users import UserError, UserStore


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(F, "settings", dataclasses.replace(F.settings, data_dir=tmp_path))
    u = UserStore(tmp_path / "users.json")
    u.add("hmi", "abcd-efgh", "dueno", "HMI")
    u.mark_temporary("hmi")
    return u


def test_the_code_works_once(store):
    code = F.token(store)
    assert code and F.token(store) == code                       # el mismo mientras no se use: la pantalla no cambia sola
    assert F.use(store, "otro") == "" and F.use(store, "") == ""
    assert F.use(store, code) == "hmi"
    assert F.use(store, code) == "" and F.token(store) != code
    assert (F._path().stat().st_mode & 0o777) == 0o600


def test_the_code_expires(store, monkeypatch):
    code, now = F.token(store), time.time()
    monkeypatch.setattr(F.time, "time", lambda: now + F.LASTS + 1)
    assert F.use(store, code) == ""


def test_the_code_dies_with_the_installer_password(store):
    code = F.token(store)
    store.start("hmi", "  Pablo  Pérez ", "una-clave-mia")
    assert F.use(store, code) == "" and F.token(store) == "" and not F._path().exists()
    u = store.get("hmi")
    assert u["name"] == "Pablo Pérez" and "temporary" not in u and store.verify("hmi", "una-clave-mia") and not store.verify("hmi", "abcd-efgh")


def test_two_factor_is_never_skipped(store):
    code = F.token(store)
    store.tfa_off("hmi", ask=True)
    assert F.use(store, code) == ""


def test_only_the_first_time_is_without_the_old_password(store):
    with pytest.raises(UserError):
        store.start("hmi", "", "corta")
    store.start("hmi", "", "una-clave-mia")
    assert store.get("hmi")["name"] == "HMI"
    with pytest.raises(UserError):
        store.start("hmi", "", "otra-clave-9")
    with pytest.raises(UserError):
        store.start("nadie", "", "otra-clave-9")


def test_without_a_model_nothing_is_sent(monkeypatch):
    said = []

    class C:
        async def send(self, m):
            said.append(m)
    monkeypatch.setattr(turn, "settings", dataclasses.replace(turn.settings, stack=True))
    monkeypatch.setattr("hmi.main_model.missing", lambda: True)
    monkeypatch.setattr(turn, "ensure_current_session", lambda: pytest.fail("no había a quién hablarle"))
    asyncio.run(turn.start_turn(C(), "Hola", "text"))
    asyncio.run(turn.start_turn(C(), "novedad", "notice"))
    assert said == [{"type": "need_model", "text": "Hola"}]


def test_the_title_never_shows_what_the_agent_is_told():
    s = {"id": "hmi", "source": "api_server", "title": "[Habla HMI (hmi) · Dueño]", "preview": "[Habla HMI (hmi) · Dueño]\nHola"}
    assert conversations.session_summary(s)["title"] == "Hola"
    assert conversations.session_summary({**s, "title": "[Habla HMI (hmi) · Due…"})["title"] == "Hola"
    assert conversations.session_summary({**s, "title": "Idea #2"})["title"] == "Idea #2"


def test_finds_the_chats_a_cut_left_stuck(tmp_path):
    db = tmp_path / "state.db"
    assert unblock.stuck(db) == []
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE session_admissions (target_session_id TEXT, status TEXT)")
    c.executemany("INSERT INTO session_admissions VALUES (?, ?)", [("hmi", "unknown"), ("hmi", "unknown"), ("otra", "terminal")])
    c.commit()
    assert unblock.stuck(db) == ["hmi"]


def test_the_mark_of_who_was_cut_goes_away(tmp_path):
    db = tmp_path / "state.db"
    assert unblock.drop_leases(db) == 0 and not db.exists()
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE session_turn_leases (conversation_id TEXT, holder TEXT)")
    c.executemany("INSERT INTO session_turn_leases VALUES (?, ?)", [("hmi", "pid=7:turn=a:platform=api_server"), ("x", "pid=9:turn=b:platform=telegram")])
    c.commit()
    assert unblock.drop_leases(db) == 1 and [r[0] for r in c.execute("SELECT conversation_id FROM session_turn_leases")] == ["x"]


@pytest.mark.parametrize("ask,port,where", [
    (b"GET / HTTP/1.1\r\nHost: 192.168.1.5\r\n\r\n", 443, b"https://192.168.1.5/"),
    (b"GET /ca.html HTTP/1.1\r\nhost: hmi.local:80\r\n\r\n", 8443, b"https://hmi.local:8443/ca.html"),
    (b"GET /a\rb HTTP/1.1\r\nHost: hmi\r\n\r\n", 443, b"https://hmi/"),
])
def test_port_80_points_to_the_real_one(ask, port, where):
    assert b"\r\nLocation: " + where + b"\r\n" in to_https.answer(ask, port)


@pytest.mark.parametrize("ask", [b"GET / HTTP/1.0\r\n\r\n", b"GET / HTTP/1.1\r\nHost: a/b\r\n\r\n", b"GET / HTTP/1.1\r\nHost: x@y\r\n\r\n"])
def test_port_80_does_not_send_anyone_elsewhere(ask):
    assert to_https.answer(ask, 443).startswith(b"HTTP/1.1 400")
