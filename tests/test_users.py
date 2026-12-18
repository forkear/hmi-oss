"""Cuentas, roles y permisos (los controla el sistema), y una charla por persona con el mismo agente."""

import asyncio

import pytest

from hmi import runtime as R
from hmi.users import UserError, UserStore, allowed, required


def test_accounts(tmp_path):
    u = UserStore(tmp_path / "users.json")
    u.add("ana", "clave-larga-1", "dueno", "Ana")
    u.add("leo", "clave-larga-2", "dev", "Leo")
    assert u.verify("ana", "clave-larga-1")["role"] == "dueno"
    assert u.verify("ANA ", "clave-larga-1")["username"] == "ana"
    assert u.verify("ana", "otra") is None and u.verify("nadie", "x" * 9) is None
    with pytest.raises(UserError):
        u.add("leo", "clave-larga-3", "dev")                       # repetido
    with pytest.raises(UserError):
        u.add("x", "corta", "dev")
    with pytest.raises(UserError):
        u.set_role("ana", "dev")                                  # queda sin Dueño
    with pytest.raises(UserError):
        u.remove("ana")
    u.set_role("leo", "lider")
    u.set_password("leo", "nueva-clave-9")
    assert u.verify("leo", "nueva-clave-9")["role"] == "lider"
    assert "hash" not in str(u.listing())


def test_permissions_are_by_role():
    assert allowed("observador", "team") and not allowed("observador", "chat")
    assert allowed("dev", "chat") and allowed("dev", "team_task") and not allowed("dev", "meeting_start")
    assert allowed("lider", "meeting_start") and allowed("lider", "project_rumbo_set") and not allowed("lider", "node_add")
    assert allowed("dueno", "node_add") and allowed("dueno", "restart_gateway") and allowed("dueno", "user_add")
    assert required("algo_nuevo_que_nadie_clasifico") == "dueno"      # lo desconocido, solo el Dueño
    for k in ("user_add", "user_role", "user_remove", "team_create", "team_delete", "team_power_set", "node_assign"):
        assert not allowed("lider", k)


def test_each_person_has_a_room_and_a_chat(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "users", UserStore(tmp_path / "users.json"))
    R.users.add("ana", "clave-larga-1", "dueno")
    R.users.add("leo", "clave-larga-2", "dev")
    st = R.State.__new__(R.State)
    st._all = {"people": {"": {"session_id": "hmi", "context": 3}}}
    monkeypatch.setattr(R.State, "path", tmp_path / "state.json")
    hub = R.Hub()
    sent = {"ana": [], "leo": []}

    class C:
        def __init__(self, who):
            self.who = who

        async def send(self, msg):
            sent[self.who].append(msg["type"])

    async def as_user(name, fn):
        R.current_user.set(name)
        return await fn()

    async def main():
        async def ana():
            hub.clients.add(C("ana"))
            assert st.session_id == "hmi"                     # el Dueño sigue con la charla de siempre
            hub.turn = "turno-ana"
            await hub.broadcast({"type": "delta"})

        async def leo():
            hub.clients.add(C("leo"))
            assert st.session_id == "hmi-leo" and hub.turn is None      # su propia charla, sin esperar a Ana
            await hub.broadcast({"type": "delta"})
        await asyncio.gather(asyncio.create_task(as_user("ana", ana)), asyncio.create_task(as_user("leo", leo)))
        await hub.broadcast_all({"type": "team"})
        assert hub.turn == "turno-ana"                                 # sin persona: cualquiera en curso
    asyncio.run(main())
    assert sent == {"ana": ["delta", "team"], "leo": ["delta", "team"]}


def test_damaged_file_is_never_overwritten(tmp_path):
    u = UserStore(tmp_path / "users.json")
    u.add("ana", "clave-larga-1", "dueno")
    (tmp_path / "users.json").write_text('{"ana": {"na')                       # escritura a medias
    with pytest.raises(UserError, match="dañado"):
        u.add("leo", "clave-larga-2", "dev")
    assert (tmp_path / "users.json").read_text() == '{"ana": {"na'             # no se pisó
    assert u.any() and u.verify("ana", "clave-larga-1") is None


def test_concurrent_adds_keep_everyone(tmp_path):
    import threading
    u = UserStore(tmp_path / "users.json")
    u.add("ana", "clave-larga-1", "dueno")
    ts = [threading.Thread(target=u.add, args=(f"u{i}", "clave-larga-x", "dev")) for i in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(u.listing()) == 9
