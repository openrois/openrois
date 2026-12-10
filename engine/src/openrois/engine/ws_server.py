"""WebSocket server that puts an engine on the network, for a gateway.

The WsServer accepts two kinds of connections on one port and tells them apart by the
request path:

- ``/adapter``: a child engine (an adapter or a lower gateway). The server reads its
  profile with ``rois.system.get_profile`` and adds it to the engine as a
  :class:`~openrois.engine.child.ChildEngine`. A child whose profile is refused, for
  example for an engine id already in the tree, is closed with code 1008, at discovery
  or when its profile changes.
- Any other path: a client (a service application). The server opens a session for it
  and answers its JSON-RPC requests through the engine.

With an :class:`~openrois.engine.auth.Authenticator`, every upgrade request must
authenticate first (OpenRoIS extension): one that does not gets HTTP 401, and an
identity on the wrong path (a client on ``/adapter``, an adapter elsewhere) gets 403.
A client's session carries the allow list of its identity.

Each request runs in its own task, so a slow request does not hold up the others on
the same connection. Replies go out as they finish, matched to their requests by id, as
JSON-RPC 2.0 allows. Every message of a connection goes through one
:class:`~openrois.engine.jsonrpc.Outbox`, which keeps a reply ahead of the
notifications it causes.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Iterable, Sequence
from functools import partial
from http import HTTPStatus
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.exceptions import ConnectionClosed
from websockets.frames import CloseCode
from websockets.http11 import Request as HttpRequest
from websockets.http11 import Response

from openrois.engine.auth import (
    Authenticator,
    Identity,
    Request,
    origin_allowed,
    redact_credentials_in_logs,
)
from openrois.engine.child import ChildEngine
from openrois.engine.engine import Engine
from openrois.engine.jsonrpc import Outbox, send_text, serve_session

logger = logging.getLogger(__name__)

#: The request path child engines connect on.
ADAPTER_PATH = "/adapter"

# RFC 6455 limits a close frame's payload to 125 bytes, two of them for the code.
_MAX_CLOSE_REASON_BYTES = 123


class WsServer:
    """WebSocket server for the clients and the child engines of an engine."""

    def __init__(
        self,
        engine: Engine,
        *,
        child_timeout: float = 10.0,
        authenticator: Authenticator | None = None,
        allowed_origins: Sequence[str] | None = None,
    ) -> None:
        """Initialize the WsServer.

        Args:
            engine: The engine that answers the requests and holds the child engines.
            child_timeout: Seconds to wait for a child engine's reply to a request,
                including the discovery of its profile, before giving up.
            authenticator: Checks every upgrade request. None accepts every peer with
                every permission, as RoIS 2.0 does.
            allowed_origins: The origins whose pages may connect, as patterns for
                :func:`~openrois.engine.auth.origin_allowed`. A browser sends the
                Origin of the page that opens a WebSocket, and applies no same-origin
                rule to it, so without this check any web page could drive the server
                through a browser on the same network. A request without an Origin,
                from a program rather than a page, passes. None checks nothing.
        """
        redact_credentials_in_logs()
        self._engine = engine
        self._child_timeout = child_timeout
        self._authenticator = authenticator
        self._allowed_origins = None if allowed_origins is None else tuple(allowed_origins)
        # The identity of each connection, from the upgrade until its handler starts. A
        # handshake that fails after authentication never reaches the handler, so
        # _check_response drops its entry.
        self._identities: dict[ServerConnection, Identity] = {}
        self._server: Server | None = None

    @property
    def authenticates(self) -> bool:
        """Whether the server checks the peers that connect."""
        return self._authenticator is not None

    @property
    def port(self) -> int:
        """The bound TCP port, also when the server was started on port 0.

        Raises:
            RuntimeError: If the server is not running.
        """
        if self._server is None:
            raise RuntimeError("The server is not running.")
        port: int = self._server.sockets[0].getsockname()[1]
        return port

    async def start(self, host: str = "127.0.0.1", port: int = 8765) -> None:
        """Start listening. Returns once the server accepts connections.

        Args:
            host: Interface to bind. The default is loopback only, because a server
                without an authenticator accepts every peer.
            port: Port to listen on. Use 0 for an ephemeral port, then read
                :attr:`port`.
        """
        self._server = await serve(
            self._handle_connection,
            host,
            port,
            process_request=self._check_request,
            process_response=self._check_response,
        )
        logger.info("Listening on ws://%s:%d", host, self.port)

    async def stop(self) -> None:
        """Stop the server and close every connection with code 1001.

        Returns once every connection handler has finished, so child engines are
        removed and the sessions of clients closed by then.
        """
        if self._server is None:
            return
        self._server.close()
        await self._server.wait_closed()
        self._server = None

    def _check_request(
        self, connection: ServerConnection, request: HttpRequest
    ) -> Response | None:
        """Check the origin of an upgrade request and authenticate it, or answer 401 or 403."""
        remote = connection.remote_address
        origin = request.headers.get("Origin")
        if (
            origin is not None
            and self._allowed_origins is not None
            and not origin_allowed(origin, self._allowed_origins)
        ):
            logger.warning("Refused a connection from origin %r at %s", origin[:200], remote)
            return connection.respond(HTTPStatus.FORBIDDEN, "Origin not allowed.\n")
        if self._authenticator is None:
            return None
        url = urlsplit(request.path)
        identity = self._authenticator.authenticate(
            Request(
                path=url.path,
                headers=_folded(request.headers.raw_items()),
                remote_address=remote[0] if remote else None,
                query=dict(parse_qsl(url.query)),
            )
        )
        if identity is None:
            logger.warning("Refused an unauthenticated connection from %s", remote)
            return connection.respond(HTTPStatus.UNAUTHORIZED, "Authentication required.\n")
        wants_adapter = url.path == ADAPTER_PATH
        if wants_adapter != (identity.kind == "adapter"):
            logger.warning("Refused %s %s on %s", identity.kind, identity.name, url.path)
            return connection.respond(HTTPStatus.FORBIDDEN, "Wrong credentials for this path.\n")
        self._identities[connection] = identity
        return None

    def _check_response(
        self, connection: ServerConnection, request: HttpRequest, response: Response
    ) -> None:
        """Forget the identity of an upgrade that the handshake did not accept."""
        if response.status_code != HTTPStatus.SWITCHING_PROTOCOLS:
            self._identities.pop(connection, None)

    async def _handle_connection(self, connection: ServerConnection) -> None:
        identity = self._identities.pop(connection, None)
        path = urlsplit(connection.request.path).path if connection.request else ""
        if path == ADAPTER_PATH:
            if identity is not None:
                logger.info("Adapter %s authenticated", identity.name)
            await self._handle_child(connection, identity)
        else:
            if identity is not None:
                logger.info(
                    "Client %s authenticated from %s", identity.name, connection.remote_address
                )
            await self._handle_client(connection, identity)

    # -- Child engines -------------------------------------------------------------------

    async def _handle_child(
        self, connection: ServerConnection, identity: Identity | None = None
    ) -> None:
        """Discover and add one child engine, and serve it until it disconnects.

        With an identity, every engine id of the child, at discovery and after each
        profile change, must be one the identity may serve.
        """
        async def refuse(reason: str) -> None:
            await connection.close(CloseCode.POLICY_VIOLATION, _close_reason(reason))

        def check_engine_ids(child: ChildEngine, engine_ids: frozenset[str]) -> None:
            if identity is not None:
                for engine_id in sorted(engine_ids):
                    if not identity.may_serve(engine_id):
                        raise ValueError(
                            f"Adapter {identity.name} may not serve engine id {engine_id}."
                        )
            self._engine.check_engine_ids(child, engine_ids)

        child = ChildEngine(
            partial(send_text, connection),
            request_timeout=self._child_timeout,
            check_engine_ids=check_engine_ids,
            on_profile_changed=self._engine.profile_changed,
            on_refused=refuse,
        )
        # The reader runs before discovery: the reply to get_profile arrives on this
        # connection, and nothing else reads it.
        reader = asyncio.create_task(_read_child(connection, child))
        added = False
        try:
            try:
                await child.discover()
                self._engine.add_child(child)
            except ValueError as exc:
                logger.warning("Refused a child engine: %s", exc)
                await refuse(str(exc))
                return
            added = True
            logger.info(
                "Child engine %s connected with %d components",
                child.engine_id,
                len(child.profiles()),
            )
            await reader
        finally:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)
            child.detach()
            if added:
                self._engine.remove_child(child)
                logger.info("Child engine %s disconnected", child.engine_id)

    # -- Clients -------------------------------------------------------------------------

    async def _handle_client(
        self, connection: ServerConnection, identity: Identity | None = None
    ) -> None:
        """Serve one client until it disconnects, then close its session."""
        outbox = Outbox(partial(send_text, connection))
        if identity is None:
            session = self._engine.open_session(outbox.notify)
        else:
            session = self._engine.open_session(
                outbox.notify, identity=identity.name, allow=identity.allow
            )
        await serve_session(self._engine, session, outbox, connection)


async def _read_child(connection: ServerConnection, child: ChildEngine) -> None:
    """Pass every message from a child engine to its proxy, in order."""
    try:
        async for raw in connection:
            message = _decode(raw)
            if message is None:
                logger.warning("Child engine %s sent a message that is not a JSON object.",
                               child.engine_id)
                continue
            try:
                child.handle(message)
            except Exception:
                logger.exception("Could not handle a message from child engine %s",
                                 child.engine_id)
    except ConnectionClosed:
        pass
    finally:
        # Fail what still waits on the child, discovery included.
        child.detach()


def _close_reason(reason: str) -> str:
    """Shorten a close reason to what fits in a close frame."""
    encoded = reason.encode()
    if len(encoded) <= _MAX_CLOSE_REASON_BYTES:
        return reason
    return encoded[: _MAX_CLOSE_REASON_BYTES - 3].decode(errors="ignore") + "..."


def _decode(raw: str | bytes) -> dict[str, Any] | None:
    """Parse a message from a child engine, or None if it is not a JSON object."""
    try:
        payload = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        return None
    return payload if isinstance(payload, dict) else None


def _folded(items: Iterable[tuple[str, str]]) -> dict[str, str]:
    """Headers by lower-case name, with repeated ones joined by commas as HTTP does."""
    headers: dict[str, str] = {}
    for name, value in items:
        key = name.lower()
        headers[key] = f"{headers[key]}, {value}" if key in headers else value
    return headers
