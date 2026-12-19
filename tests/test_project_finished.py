"""Proyecto terminado: se marca tras una reunión vacía y se reabre al pedirle algo nuevo."""

import asyncio
import subprocess

import pytest

from hmi import projects


@pytest.fixture
def proj(tmp_path, monkeypatch):
    monkeypatch.setattr(projects, "root", lambda: tmp_path)
    d = tmp_path / "demo"
    d.mkdir()
    subprocess.run(["git", "init", "-q", str(d)], check=True)
    return "demo"


def test_finished_roundtrip(proj):
    assert projects.finished(proj) is None
    projects.set_finished(proj, "nada más para hacer")
    f = projects.finished(proj)
    assert f["why"] == "nada más para hacer" and f["ts"] > 0
    projects.set_finished(proj, None)
    assert projects.finished(proj) is None


def test_meeting_without_proposals_finishes(proj, monkeypatch):
    from hmi import meeting_live, team, team_requests
    from hmi.meeting import Meeting
    sent = []

    async def bc(m):
        sent.append(m)

    monkeypatch.setattr(meeting_live.hub, "broadcast", bc)
    monkeypatch.setattr(team, "tasks", lambda *a, **k: [])
    monkeypatch.setattr(team, "team", lambda: {})
    monkeypatch.setattr(team_requests, "add_news", lambda *a, **k: None)
    mt = Meeting.__new__(Meeting)
    mt.project, mt.project_name, mt.started, mt.proposals = proj, "Demo", 0, []
    assert asyncio.run(meeting_live._maybe_finished(mt)) is True
    assert projects.finished(proj)
    projects.set_finished(proj, None)
    mt.proposals = [{"status": "pending", "carried": False}]
    assert asyncio.run(meeting_live._maybe_finished(mt)) is False
    mt.proposals = []
    monkeypatch.setattr(team, "tasks", lambda *a, **k: [{"project": proj, "status": "todo"}])
    assert asyncio.run(meeting_live._maybe_finished(mt)) is False
