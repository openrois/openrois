"""Tests of the timeline: its records, its tool and its page."""

from __future__ import annotations

import json
from typing import Any

from mcp import Client
from starlette.testclient import TestClient

from openrois.mcp.config import Settings
from openrois.mcp.server import build_server
from openrois.mcp.session import Session
from openrois.mcp.timeline import Timeline, build_app, command_records
from tests.fakes import Engine, factory_for


def test_a_command_waits_for_the_one_before_it_in_its_branch() -> None:
    steps: list[dict[str, Any]] = [
        {"component_ref": "a/x", "command_type": "start"},
        {
            "branch_list": [
                [
                    {
                        "component_ref": "a/y",
                        "command_type": "set_parameter",
                        "arguments": {"k": 1},
                    },
                    {"component_ref": "a/y", "command_type": "start"},
                ],
                {"command_list": [{"component_ref": "b/z", "command_type": "start"}]},
            ]
        },
        {"component_ref": "a/x", "command_type": "stop"},
    ]
    records = command_records(steps, ["c1", "c2", "c3", "c4", "c5"])
    assert [record["after"] for record in records] == [[], ["c1"], ["c2"], ["c1"], ["c3", "c4"]]
    assert records[1]["arguments"] == {"k": 1}
    assert records[4]["command_id"] == "c5"


def test_reset_starts_over_and_streams_follow() -> None:
    timeline = Timeline()
    timeline.record("step", title="one")
    with timeline.stream() as queue:
        timeline.reset("scenario")
        assert queue.get_nowait()["kind"] == "reset"
    assert [record["kind"] for record in timeline.records()] == ["reset"]
    assert timeline.records()[0]["seq"] == 2


def test_the_page_and_the_records_are_served() -> None:
    timeline = Timeline()
    timeline.record("step", title="one", start_when="")
    with TestClient(build_app(timeline)) as client:
        assert "OpenRoIS Timeline" in client.get("/").text
        assert client.get("/records").json()[0]["title"] == "one"
        assert client.get("/static/logo.svg").status_code == 200


async def test_no_timeline_tool_without_a_port() -> None:
    server = build_server(Settings(allow_actions=True), factory_for(Engine()))
    async with Client(server) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
    assert "timeline_step" not in names


async def test_the_session_records_steps_commands_and_waits() -> None:
    settings = Settings(allow_actions=True, timeline_port=0)
    session = Session(settings, factory_for(Engine()))
    session.timeline = Timeline()
    server = build_server(settings, session=session)
    async with Client(server) as client:
        await client.call_tool("timeline_step", {"title": "Go", "scenario": "Test"})
        await client.call_tool("bind", {"ref": "robot/navigation"})
        result = await client.call_tool(
            "run_commands",
            {"steps": [{"component_ref": "robot/navigation", "command_type": "start"}]},
        )
        assert not result.is_error
        command_id = json.loads(result.content[0].text)["command_ids"][0]  # type: ignore[union-attr]
        await client.call_tool("wait_for_event", {"timeout": 0.01})
    records = session.timeline.records()
    kinds = [record["kind"] for record in records]
    assert kinds[:3] == ["reset", "step", "command"]
    assert {"completed", "wait", "wait_end"} <= set(kinds)
    command = next(record for record in records if record["kind"] == "command")
    assert command["command_id"] == command_id
    assert command["component_ref"] == "robot/navigation"
