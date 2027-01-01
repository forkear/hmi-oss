"""«¿Qué te gustaría hacer?»: de los intereses sale el primer equipo."""

import asyncio
import dataclasses
import re
from pathlib import Path

import pytest
import yaml

from hmi import crew, interests as I, people
from hmi import team_actions as A

ROOT = Path(__file__).parent.parent


@pytest.fixture
def home(tmp_path, monkeypatch):
    hermes = tmp_path / ".hermes"
    hermes.mkdir()
    (hermes / "config.yaml").write_text("model: {}\n")
    (tmp_path / "data").mkdir()
    s = dataclasses.replace(A.settings, data_dir=tmp_path / "data", hermes_home=hermes)
    for m in (A, crew, I, people):
        monkeypatch.setattr(m, "settings", s)
    monkeypatch.setattr(A, "team_root", lambda: tmp_path / "equipo")
    monkeypatch.setattr(A, "_lead_name", lambda: "Aurora")
    return tmp_path


def start(*a):
    return asyncio.run(I.start("ana", *a))


def test_there_is_always_someone_who_programs(home):
    assert I.offer()["dev"] == "nova"
    assert start([], {}) == [{"name": "nova", "role": "dev"}]
    assert I.offer() is None and people.notes("ana") == []


def test_one_agent_per_role_and_what_they_like_is_remembered(home):
    made = start(["games", "apps", "houses", "nada"], {"architect": "Sofía Paz"})
    assert made == [{"name": "nova", "role": "dev"}, {"name": "sofia-paz", "role": "architect"}]
    assert "juegos" in people.notes("ana")[0]["text"] and "planos" in people.notes("ana")[0]["text"]
    assert [a["role"] for a in start(["houses", "research"], {})] == ["research"]          # otra vez: solo lo que falta


def test_all_or_none(home):
    for names in ({"dev": "Ana", "architect": "ana"}, {"architect": "Aurora"}, {"dev": "9"}):
        with pytest.raises(A.TeamError):
            start(["houses"], names)
        assert not crew.names()


def test_not_now(home):
    I.later()
    assert I.offer() is None


def test_the_suggested_name_is_never_the_main_agents(home, monkeypatch):
    monkeypatch.setattr(A, "_lead_name", lambda: "Nova")
    assert I.names()["dev"] == "atlas"


def test_who_joined_without_a_model_gets_the_first_one(home):
    start([], {})
    (home / ".hermes/config.yaml").write_text("model: {provider: custom, base_url: http://gpu/v1, default: qwen}\n")
    A.model_for_new()
    f = crew.dir_of("nova") / "config.yaml"
    assert yaml.safe_load(f.read_text())["model"]["base_url"] == "http://gpu/v1" and f.stat().st_mode & 0o777 == 0o600


def test_the_screen_offers_the_same():
    js = (ROOT / "public/js/welcome.js").read_text()
    shown = re.findall(r'\["(\w+)", "(\w+)", T\("', js)
    assert dict(shown) == {k: role for k, (role, _) in I.INTERESTS.items()}
    assert {r for r, _ in I.INTERESTS.values()} == set(I.NAMES) <= set(A.ROLES)


def test_what_the_app_gets_back(home, monkeypatch):
    from hmi import app
    from hmi.users import allowed
    sent, told = [], []

    class C:
        user, role = "ana", "dueno"

        async def send(self, m):
            sent.append(m)

    async def tell():
        told.append(1)

    async def everyone(_m):
        pass
    monkeypatch.setattr(app, "tell_setup", tell)
    monkeypatch.setattr(app.hub, "broadcast_all", everyone)
    monkeypatch.setattr(app.team, "message", lambda: {})
    asyncio.run(app.start_team(C(), {"interests": ["houses"], "names": {"dev": "Aurora"}}))
    assert sent.pop()["error"] and not told
    asyncio.run(app.start_team(C(), {"interests": ["houses"], "names": "mal"}))
    assert [a["role"] for a in sent.pop()["agents"]] == ["dev", "architect"] and told
    asyncio.run(app.start_team(C(), {"later": True}))
    assert I._mark().exists()
    assert allowed("dueno", "team_start") and not allowed("dev", "team_start")
