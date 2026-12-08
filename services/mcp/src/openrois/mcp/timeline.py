"""A timeline of what the session does, served to a browser while the agent works.

The server holds the only session that sees its own commands end, so it is the one place
that can show them over time. The timeline records each command, completion, wait and
event of the session, and the steps an agent names, and serves them with a page that
draws them as a waterfall. It is off unless a port is set, and it listens on loopback
only, since it has no authentication.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import socket
import time
from collections import deque
from collections.abc import AsyncIterator, Iterator, Mapping, Sequence
from importlib import resources
from typing import Any

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

logger = logging.getLogger("openrois.mcp")

#: The interface the timeline listens on. Loopback, since the page has no authentication.
HOST = "127.0.0.1"

#: How many records the timeline keeps. The oldest go first.
CAPACITY = 5000

#: The mark in the page that the server replaces with the version of the page.
PAGE_VERSION = "__PAGE_VERSION__"

#: How often an idle stream sends a comment, in seconds, so a proxy keeps it open.
KEEPALIVE = 15.0


class Timeline:
    """The records of one session, in order, and the streams that follow them."""

    def __init__(self, capacity: int = CAPACITY) -> None:
        self._records: deque[dict[str, Any]] = deque(maxlen=capacity)
        self._last = 0
        self._streams: set[asyncio.Queue[dict[str, Any]]] = set()

    def record(self, kind: str, **data: Any) -> dict[str, Any]:
        """Add a record, stamped with its number and the time, and send it to every stream."""
        self._last += 1
        entry = {"seq": self._last, "kind": kind, "t": time.time(), **data}
        self._records.append(entry)
        for stream in self._streams:
            stream.put_nowait(entry)
        return entry

    def reset(self, scenario: str = "") -> None:
        """Start over, for a new scenario. The page clears when it reads the record."""
        self._records.clear()
        self.record("reset", scenario=scenario)

    def records(self) -> list[dict[str, Any]]:
        """Every record kept, oldest first."""
        return list(self._records)

    @contextlib.contextmanager
    def stream(self) -> Iterator[asyncio.Queue[dict[str, Any]]]:
        """A queue that receives every record from now on, until the block ends."""
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._streams.add(queue)
        try:
            yield queue
        finally:
            self._streams.discard(queue)


def command_records(steps: Sequence[Mapping[str, Any]], ids: Sequence[str]) -> list[dict[str, Any]]:
    """What the timeline shows of each command of one run_commands call.

    A command of a sequence starts when the ones before it end, not when the call
    returns. So each record names the commands it waits for in ``after``: the command
    before it in its branch, or every last command of the step before.

    Args:
        steps: The steps as the agent gave them, already checked by the session.
        ids: The command ids, in the order execute returned them.
    """
    records: list[dict[str, Any]] = []
    ends: list[int] = []

    def add(command: Mapping[str, Any], after: list[int]) -> int:
        index = len(records)
        records.append(
            {
                "component_ref": command.get("component_ref"),
                "command_type": command.get("command_type"),
                "arguments": command.get("arguments") or {},
                "after": after,
            }
        )
        return index

    for step in steps:
        if "branch_list" in step:
            last: list[int] = []
            for branch in step["branch_list"]:
                commands = branch.get("command_list", []) if isinstance(branch, Mapping) else branch
                before = ends
                for command in commands:
                    before = [add(command, before)]
                last.extend(before)
            ends = last
        else:
            ends = [add(step, ends)]
    found = [dict(record) for record, _ in zip(records, ids, strict=False)]
    for record, command_id in zip(found, ids, strict=False):
        record["command_id"] = command_id
        record["after"] = [ids[index] for index in record["after"] if index < len(ids)]
    return found


def build_app(timeline: Timeline) -> Starlette:
    """The page, the records as JSON, and the records as a server-sent event stream."""

    def read_page() -> tuple[str, str]:
        html = resources.files("openrois.mcp").joinpath("timeline.html").read_text("utf-8")
        version = hashlib.sha256(html.encode()).hexdigest()[:12]
        return html.replace(PAGE_VERSION, version), version

    async def page(_request: Request) -> Response:
        # A tab stays open across restarts of the server, so the page is never cached and
        # carries its version, which the stream repeats: a page that differs reloads.
        return HTMLResponse(read_page()[0], headers={"Cache-Control": "no-store"})

    async def records(_request: Request) -> Response:
        return JSONResponse(timeline.records())

    async def events(request: Request) -> Response:
        async def body() -> AsyncIterator[str]:
            # The stream opens before the replay, so no record falls between the two. A
            # record in both is dropped by its number on the page.
            with timeline.stream() as queue:
                yield f"event: version\ndata: {read_page()[1]}\n\n"
                for entry in timeline.records():
                    yield f"data: {json.dumps(entry)}\n\n"
                while not await request.is_disconnected():
                    try:
                        entry = await asyncio.wait_for(queue.get(), KEEPALIVE)
                    except TimeoutError:
                        yield ": keepalive\n\n"
                        continue
                    yield f"data: {json.dumps(entry)}\n\n"

        return StreamingResponse(
            body(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"}
        )

    static = resources.files("openrois.mcp").joinpath("static")
    return Starlette(
        routes=[
            Route("/", page),
            Route("/records", records),
            Route("/events", events),
            # The logo and the fonts of the page, so it looks the same offline.
            Mount("/static", StaticFiles(directory=str(static))),
        ]
    )


class _Server(uvicorn.Server):
    """A uvicorn server that leaves the signal handlers to the MCP server around it."""

    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        yield


@contextlib.asynccontextmanager
async def serving(timeline: Timeline, port: int) -> AsyncIterator[bool]:
    """Serve the timeline on loopback while the block runs.

    Yields:
        Whether the page is served. A port in use is logged and not fatal, since the
        timeline is a view and the agent works without it.
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind((HOST, port))
    except OSError as exc:
        sock.close()
        logger.warning("The timeline is off: cannot listen on %s:%d (%s)", HOST, port, exc)
        yield False
        return
    config = uvicorn.Config(
        build_app(timeline),
        log_config=None,
        log_level="warning",
        access_log=False,
        timeout_graceful_shutdown=1,
    )
    server = _Server(config)
    task = asyncio.create_task(server.serve(sockets=[sock]))
    logger.info("Timeline at http://%s:%d", HOST, port)
    try:
        yield True
    finally:
        server.should_exit = True
        with contextlib.suppress(asyncio.CancelledError, TimeoutError):
            await asyncio.wait_for(task, 3)
