"""WebSocket client that connects an engine to its parent, for an adapter.

The WsClient connects an engine to a gateway on ``ws://host:port/adapter``, where the
gateway reads its profile with ``rois.system.get_profile``. The adapter sends no
registration message. The gateway is the parent engine: it checked the bindings of
every request it forwards, so the adapter serves it through a trusted session.

The lifecycle is:

1. ``engine.start()`` opens the resources and connects the local components to their
   backends, once.
2. The client connects and answers the requests of the gateway, each in its own task,
   until the connection closes. It then reconnects with a growing delay.
3. On cancellation, ``engine.stop()`` cancels the running commands, disconnects the
   components and closes the resources.

ROS 2 nodes are spun by a resource, ``RclpyExecutor`` in openrois-components-core, so the
client knows nothing of ROS 2.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from functools import partial

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake

from openrois.engine.auth import redact_credentials_in_logs
from openrois.engine.engine import Engine
from openrois.engine.jsonrpc import Outbox, send_text, serve_session

logger = logging.getLogger(__name__)

#: The request path the gateway expects child engines on.
ADAPTER_PATH = "/adapter"

#: The environment variable an adapter's token comes from when none is given.
TOKEN_ENV = "OPENROIS_ADAPTER_GATEWAY_TOKEN"

# Reconnection backoff, in seconds. A connection that lasted at least
# _STABLE_CONNECTION_SECONDS resets the delay.
_RECONNECT_INITIAL_DELAY = 1.0
_RECONNECT_MAX_DELAY = 30.0
_STABLE_CONNECTION_SECONDS = 10.0


class WsClient:
    """WebSocket client that serves an engine to its parent engine."""

    def __init__(self, engine: Engine, gateway_url: str, *, token: str | None = None) -> None:
        """Initialize the WsClient.

        Args:
            engine: The engine, with its components added.
            gateway_url: The WebSocket URL of the gateway. ``/adapter`` is appended
                when the URL does not end with it.
            token: The adapter's bearer token, for a gateway that authenticates
                (OpenRoIS extension). Defaults to ``OPENROIS_ADAPTER_GATEWAY_TOKEN``, so
                adapters released before authentication existed can use it unchanged.
        """
        redact_credentials_in_logs()
        self._engine = engine
        token = token if token is not None else os.environ.get(TOKEN_ENV)
        self._headers = {"Authorization": f"Bearer {token}"} if token else None
        url = gateway_url.rstrip("/")
        self._url = url if url.endswith(ADAPTER_PATH) else url + ADAPTER_PATH

    def run(self) -> None:
        """Serve the gateway until Ctrl+C, reconnecting whenever the connection drops."""
        with contextlib.suppress(KeyboardInterrupt):
            asyncio.run(self.run_async())

    async def run_async(self) -> None:
        """Serve the gateway until the task is cancelled.

        The coroutine form of :meth:`run`, for callers that already run an event loop,
        such as tests or a process that hosts other tasks.
        """
        loop = asyncio.get_running_loop()
        await self._engine.start()
        delay = _RECONNECT_INITIAL_DELAY
        try:
            while True:
                connection = await self._connect()
                connected_at = loop.time()
                try:
                    await self._serve(connection)
                except Exception:
                    logger.exception("The connection to the gateway failed")
                # A gateway that refuses the adapter, for example for a duplicate
                # engine id, accepts the connection first, so without this pause the
                # adapter would reconnect in a tight loop. The delay grows while
                # connections stay short-lived.
                if loop.time() - connected_at >= _STABLE_CONNECTION_SECONDS:
                    delay = _RECONNECT_INITIAL_DELAY
                logger.info("Reconnecting in %.1fs", delay)
                await asyncio.sleep(delay)
                delay = min(delay * 1.5, _RECONNECT_MAX_DELAY)
        finally:
            await self._engine.stop()
            logger.info("WsClient stopped")

    async def _connect(self) -> ClientConnection:
        """Connect to the gateway, retrying with a growing delay until it answers."""
        delay = _RECONNECT_INITIAL_DELAY
        while True:
            try:
                logger.info("Connecting to %s", self._url)
                return await connect(self._url, additional_headers=self._headers)
            except (OSError, TimeoutError, InvalidHandshake) as exc:
                logger.warning("Cannot connect to %s: %s. Retrying in %.1fs", self._url, exc, delay)
                await asyncio.sleep(delay)
                delay = min(delay * 1.5, _RECONNECT_MAX_DELAY)

    async def _serve(self, connection: ClientConnection) -> None:
        """Answer the requests of the gateway until the connection closes."""
        logger.info("Connected to the gateway at %s", self._url)
        outbox = Outbox(partial(send_text, connection))
        session = self._engine.open_session(outbox.notify, trusted=True)
        try:
            await serve_session(self._engine, session, outbox, connection)
        finally:
            with contextlib.suppress(ConnectionClosed):
                await connection.close()
            logger.info(
                "Disconnected from the gateway (code %s, reason %r)",
                connection.close_code,
                connection.close_reason,
            )
