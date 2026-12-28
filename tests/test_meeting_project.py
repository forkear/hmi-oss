"""Las reuniones son de un proyecto: sin uno, no empieza ninguna."""

import asyncio

import pytest

from hmi import mcp_server, meeting_live, projects


class FakeClient:
    user = "ana"

    def __init__(self):
        self.sent = []

    async def send(self, m):
        self.sent.append(m)


def test_a_meeting_needs_a_project(monkeypatch):
    monkeypatch.setattr(meeting_live, "current", None)
    c = FakeClient()
    asyncio.run(meeting_live.start(c, ""))
    assert [m["type"] for m in c.sent] == ["meeting_error"] and "proyecto" in c.sent[0]["message"]
    assert meeting_live.current is None


def test_the_main_agent_is_told_to_ask_which_project(monkeypatch):
    monkeypatch.setattr(projects, "exists", lambda slug: slug == "tienda")
    with pytest.raises(mcp_server.ToolError, match="de un proyecto"):
        asyncio.run(mcp_server.t_reunion({}))
    tool = mcp_server.BY_NAME["reunion_empezar"]
    assert tool.schema["required"] == ["proyecto"]
