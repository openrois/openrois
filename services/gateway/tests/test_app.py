"""The Gateway class: start, stop, and serving clients and child engines."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import pytest
from openrois.engine import Engine, WsClient
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import InvalidStatus

from openrois.gateway import Gateway, GatewayConfig, auth_cli
from openrois.gateway.app import SECURING_GUIDE


@pytest.mark.parametrize(
    ("host", "warned"),
    [("127.0.0.1", False), ("localhost", False), ("::1", False), ("0.0.0.0", True)],
)
async def test_a_bind_beyond_loopback_without_auth_logs_one_warning(
    host: str, warned: bool, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="openrois.gateway"):
        gateway = Gateway(GatewayConfig(host=host, port=0))
        await gateway.start()
        await gateway.stop()
    warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    if warned:
        [warning] = warnings
        assert "no authentication" in warning and "anyone on the network" in warning
        assert "openrois-gateway auth add" in warning and SECURING_GUIDE in warning
    else:
        assert warnings == []
        assert "Authentication is off" in caplog.text


async def test_an_auth_file_is_logged_by_its_counts_without_tokens(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    auth = tmp_path / "auth.yaml"
    assert auth_cli.main(["add", "app", "--file", str(auth)]) == 0
    assert auth_cli.main(["add", "robot", "--adapter", "--file", str(auth)]) == 0
    with caplog.at_level(logging.INFO, logger="openrois.gateway"):
        gateway = Gateway(GatewayConfig(host="0.0.0.0", port=0, auth_file=auth))
        await gateway.start()
        await gateway.stop()
    assert "Authentication on: 1 client, 1 adapter" in caplog.text
    assert "Authentication is off" not in caplog.text


async def wait_until(condition: Callable[[], bool], timeout: float = 2.0) -> None:
    """Poll a condition until it holds, failing the test after ``timeout`` seconds."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not condition():
        if loop.time() > deadline:
            raise AssertionError("Condition not met in time.")
        await asyncio.sleep(0.01)


async def call(connection: ClientConnection, method: str) -> dict[str, Any]:
    """Send one request and return its result, skipping notifications."""
    await connection.send(json.dumps({"jsonrpc": "2.0", "id": 1, "method": method}))
    while True:
        message: dict[str, Any] = json.loads(await connection.recv())
        if message.get("id") == 1:
            result: dict[str, Any] = message["result"]
            return result


async def connected(connection: ClientConnection) -> ClientConnection:
    """A client connection that has completed rois.system.connect."""
    assert (await call(connection, "rois.system.connect"))["return_code"] == "OK"
    return connection


@pytest.fixture
async def gateway() -> AsyncIterator[Gateway]:
    running = Gateway(GatewayConfig(port=0, engine_id="lab", child_timeout=0.5))
    await running.start()
    try:
        yield running
    finally:
        await running.stop()


async def test_a_client_reads_the_profile_of_the_configured_engine(gateway: Gateway) -> None:
    async with connect(f"ws://127.0.0.1:{gateway.port}") as client:
        profile = (await call(await connected(client), "rois.system.get_profile"))["profile"]
    assert profile["identifier"]["code"] == "lab"


async def test_an_adapter_registers_with_the_gateway(gateway: Gateway) -> None:
    adapter = asyncio.create_task(
        WsClient(Engine("robot"), f"ws://127.0.0.1:{gateway.port}").run_async()
    )
    try:
        await wait_until(lambda: gateway.engine.child_engine_ids() == ["robot"])
        async with connect(f"ws://127.0.0.1:{gateway.port}") as client:
            profile = (await call(await connected(client), "rois.system.get_profile"))["profile"]
        assert [p["identifier"]["code"] for p in profile["sub_profiles"]] == ["robot"]
    finally:
        adapter.cancel()
        await asyncio.gather(adapter, return_exceptions=True)


async def test_run_serves_until_the_stop_event_is_set() -> None:
    gateway = Gateway(GatewayConfig(port=0))
    stop = asyncio.Event()
    task = asyncio.create_task(gateway.run(stop))

    def listening() -> bool:
        try:
            return gateway.port > 0
        except RuntimeError:
            return False

    await wait_until(listening)
    async with connect(f"ws://127.0.0.1:{gateway.port}") as client:
        stop.set()
        await asyncio.wait_for(task, timeout=2.0)
        await asyncio.wait_for(client.wait_closed(), timeout=2.0)
        assert client.close_code == 1001


async def test_allowing_every_origin_logs_a_warning(caplog: pytest.LogCaptureFixture) -> None:
    gateway = Gateway(GatewayConfig(port=0, allowed_origins=["*"]))
    await gateway.start()
    await gateway.stop()
    assert "Allowed origins include *" in caplog.text


async def test_the_gateway_refuses_a_page_of_another_origin() -> None:
    gateway = Gateway(GatewayConfig(port=0))
    await gateway.start()
    try:
        url = f"ws://127.0.0.1:{gateway.port}"
        ok = await connect(url, additional_headers={"Origin": "http://localhost:8080"})
        await ok.close()
        with pytest.raises(InvalidStatus) as caught:
            await connect(url, additional_headers={"Origin": "https://evil.example"})
        assert caught.value.response.status_code == 403
    finally:
        await gateway.stop()
