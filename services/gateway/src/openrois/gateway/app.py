"""The gateway process: one Engine behind one WsServer, with signal handling."""

from __future__ import annotations

import asyncio
import logging
import signal

from openrois.engine import Engine, WsServer
from openrois.engine.auth import AuthFile

from openrois.gateway.config import GatewayConfig, is_loopback

logger = logging.getLogger(__name__)

#: How to turn authentication on and put TLS in front of the gateway.
SECURING_GUIDE = "https://github.com/openrois/openrois/blob/dev/docs/securing-a-gateway.md"

#: The signals that stop the gateway gracefully.
STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT)


def describe(auth: AuthFile) -> str:
    """What an auth file admits, for the log: ``2 clients, 1 adapter, trusted header``."""

    def count(n: int, noun: str) -> str:
        return f"{n} {noun}" + ("" if n == 1 else "s")

    parts = [count(len(auth.clients), "client"), count(len(auth.adapters), "adapter")]
    if auth.trusted_header is not None:
        parts.append("trusted header")
    return ", ".join(parts)


class Gateway:
    """The main HRI Engine of an OpenRoIS deployment, on a WebSocket port.

    Adapters and lower gateways connect as child engines on ``/adapter``, and
    service applications connect as clients on any other path. The engine holds
    the bindings of its clients for the whole hierarchy below it.
    """

    def __init__(self, config: GatewayConfig) -> None:
        self.config = config
        self.engine = Engine(config.engine_id)
        self.auth = AuthFile.load(config.auth_file) if config.auth_file else None
        authenticator = self.auth.authenticator() if self.auth else None
        self.server = WsServer(
            self.engine,
            child_timeout=config.child_timeout,
            authenticator=authenticator,
            allowed_origins=config.allowed_origins,
        )

    @property
    def port(self) -> int:
        """The bound port, also when the config asked for port 0."""
        return self.server.port

    async def start(self) -> None:
        """Start listening. Returns once the gateway accepts connections."""
        await self.engine.start()
        await self.server.start(self.config.host, self.config.port)
        beyond = not is_loopback(self.config.host)
        if "*" in self.config.allowed_origins:
            logger.warning(
                "Allowed origins include *: any web page a browser on this network opens "
                "can connect to this gateway through that browser. See %s",
                SECURING_GUIDE,
            )
        if self.auth is not None:
            logger.info("Authentication on: %s", describe(self.auth))
            if beyond:
                logger.warning(
                    "Listening on %s, beyond this machine, with no TLS. Put a reverse proxy "
                    "that terminates TLS in front of it. See %s",
                    self.config.host,
                    SECURING_GUIDE,
                )
        elif beyond:
            logger.warning(
                "Listening on %s with no authentication and no TLS: anyone on the network "
                "can see and command every robot behind this gateway. To turn "
                "authentication on, run 'openrois-gateway auth add NAME' for each client "
                "and adapter, and start with --auth-file auth.yaml. See %s",
                self.config.host,
                SECURING_GUIDE,
            )
        else:
            logger.info(
                "Authentication is off: every process on this machine may see and command "
                "every component. See %s",
                SECURING_GUIDE,
            )

    async def stop(self) -> None:
        """Close every connection, stop listening, and stop the engine."""
        await self.server.stop()
        await self.engine.stop()

    async def run(self, stop: asyncio.Event | None = None) -> None:
        """Serve until SIGTERM or SIGINT arrives, or until ``stop`` is set.

        Args:
            stop: An event that stops the gateway when set, for callers that
                run it inside a larger program. The signals stop it as well.
        """
        stop = stop or asyncio.Event()
        await self.start()

        loop = asyncio.get_running_loop()
        installed = []
        for sig in STOP_SIGNALS:
            try:
                loop.add_signal_handler(sig, stop.set)
                installed.append(sig)
            except (NotImplementedError, RuntimeError):
                # Windows event loops and non-main threads cannot install
                # signal handlers. There, Ctrl+C raises KeyboardInterrupt,
                # which the command-line entry point handles.
                pass

        try:
            await stop.wait()
            logger.info("Stopping")
        finally:
            for sig in installed:
                loop.remove_signal_handler(sig)
            await self.stop()
            logger.info("Stopped")
