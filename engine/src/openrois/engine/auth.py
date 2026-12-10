"""Authentication and authorization of the peers of a WsServer. OpenRoIS extension.

RoIS 2.0 defines no access control, so everything here is an OpenRoIS extension that
sits outside the RoIS messages:

- **Authentication** happens once, at the WebSocket upgrade, before any RoIS message.
  An :class:`Authenticator` reads the upgrade request and returns an
  :class:`Identity`, or None to refuse it with HTTP 401.
- **Authorization** is an allow list on the identity: the component refs it may see
  (``search``, ``get_profile``, ``query``, ``subscribe``) and the refs it may bind
  (``bind``, ``bind_any``). The Command interface needs a bind, so ``execute``,
  ``set_parameter`` and ``get_parameter`` follow from it.

Two authenticators ship here: :class:`TokenFile`, a YAML file of hashed bearer tokens,
and :class:`TrustedHeader`, which takes the user name from a header set by a reverse
proxy that already signed the user in. :class:`AnyOf` tries several in order.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import re
import secrets
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Literal, Protocol

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

__all__ = [
    "LOCAL_ORIGINS",
    "origin_allowed",
    "REDACTED",
    "RedactCredentials",
    "redact_credentials_in_logs",
    "ALLOW_ALL",
    "AllowList",
    "AnyOf",
    "AuthFile",
    "Authenticator",
    "Identity",
    "Request",
    "TokenFile",
    "TrustedHeader",
    "hash_token",
    "new_token",
]

#: Who a connection is for: a service application or a child engine.
type Kind = Literal["client", "adapter"]


@dataclass(frozen=True)
class AllowList:
    """The component refs an identity may see and bind, as shell-style patterns.

    A pattern matches the whole ref, ``engine_id/name``, so ``kachaka/*`` allows every
    component of the engine ``kachaka``. Binding a component also needs seeing it.
    """

    see: tuple[str, ...] = ("*",)
    bind: tuple[str, ...] = ("*",)

    @property
    def sees_everything(self) -> bool:
        """Whether the list hides nothing, as with the pattern ``*``."""
        return "*" in self.see

    def can_see(self, ref: str) -> bool:
        return any(fnmatchcase(ref, pattern) for pattern in self.see)

    def can_bind(self, ref: str) -> bool:
        return self.can_see(ref) and any(fnmatchcase(ref, p) for p in self.bind)


#: The allow list of a gateway without authentication: everything.
ALLOW_ALL = AllowList()


@dataclass(frozen=True)
class Identity:
    """Who is on the other end of a connection, and what it may do."""

    name: str
    kind: Kind = "client"
    allow: AllowList = field(default=ALLOW_ALL)
    engine_ids: tuple[str, ...] = ("*",)
    """For an adapter: the engine ids it may serve, as shell-style patterns."""

    def may_serve(self, engine_id: str) -> bool:
        """Whether an adapter may register an engine under this engine id."""
        return any(fnmatchcase(engine_id, pattern) for pattern in self.engine_ids)


@dataclass(frozen=True)
class Request:
    """What an authenticator sees of a WebSocket upgrade request."""

    path: str
    headers: Mapping[str, str]
    """Header names in lower case."""
    remote_address: str | None
    query: Mapping[str, str]


class Authenticator(Protocol):
    """Turns an upgrade request into an identity, or refuses it with None."""

    def authenticate(self, request: Request) -> Identity | None: ...


# -- Tokens ------------------------------------------------------------------------------

_TOKEN_PREFIX = "ort_"


def new_token() -> str:
    """A new random bearer token, 256 bits, URL-safe."""
    return _TOKEN_PREFIX + secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """The SHA-256 of a token, as stored in the auth file.

    A plain hash is enough because the tokens are random and long; it is not meant for
    passwords chosen by people.
    """
    return hashlib.sha256(token.encode()).hexdigest()


def bearer_token(request: Request) -> str | None:
    """The token of a request: ``Authorization: Bearer``, else the ``token`` parameter.

    The query parameter exists because a browser cannot set headers on a WebSocket.
    """
    header = request.headers.get("authorization", "")
    scheme, _, value = header.partition(" ")
    if scheme.lower() == "bearer" and value.strip():
        return value.strip()
    return request.query.get("token") or None


# -- The auth file -----------------------------------------------------------------------


class _AllowModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    see: list[str] = Field(default_factory=lambda: ["*"])
    bind: list[str] = Field(default_factory=list)


class _TokenEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1)
    token_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    allow: _AllowModel = Field(default_factory=_AllowModel)


class _AdapterEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1)
    token_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    engine_ids: list[str] | None = Field(
        default=None,
        min_length=1,
        description=(
            "Engine ids the adapter may serve, as shell-style patterns. Without it, only "
            "its name. A lower gateway lists the engine ids of every engine below it."
        ),
    )


class _UserEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, description="The user name the proxy sends.")
    allow: _AllowModel = Field(default_factory=_AllowModel)


class _TrustedHeaderModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    header: str = Field(min_length=1, description="For example X-Forwarded-User.")
    proxies: list[str] = Field(
        min_length=1, description="Addresses or networks the proxy connects from."
    )
    users: list[_UserEntry] = Field(default_factory=list)
    default: _AllowModel | None = Field(
        default=None, description="Allow list of a signed-in user not listed in users."
    )

    @field_validator("proxies")
    @classmethod
    def _networks(cls, value: list[str]) -> list[str]:
        for item in value:
            ipaddress.ip_network(item, strict=False)
        return value


class AuthFile(BaseModel):
    """The auth file of a gateway, ``auth.yaml``::

        clients:
          - name: lobby-app
            token_sha256: 9f86d0...
            allow:
              see: ["reachy-mini/*"]
              bind: ["reachy-mini/SpeechSynthesis"]
        adapters:
          - name: kachaka
            token_sha256: 2c26b4...
        trusted_header:            # optional
          header: X-Forwarded-User
          proxies: ["127.0.0.1"]
          users:
            - name: alice@example.org
              allow: {see: ["*"], bind: ["*"]}
    """

    model_config = ConfigDict(extra="forbid")
    clients: list[_TokenEntry] = Field(default_factory=list)
    adapters: list[_AdapterEntry] = Field(default_factory=list)
    trusted_header: _TrustedHeaderModel | None = None

    @classmethod
    def load(cls, path: Path) -> AuthFile:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return cls.model_validate(data)

    def authenticator(self) -> Authenticator:
        """The authenticators this file configures, tried in order."""
        chain: list[Authenticator] = [TokenFile(self)]
        if self.trusted_header is not None:
            chain.insert(0, TrustedHeader(self.trusted_header))
        return AnyOf(chain)


def _allow(model: _AllowModel) -> AllowList:
    return AllowList(see=tuple(model.see), bind=tuple(model.bind))


class TokenFile:
    """Bearer tokens from an :class:`AuthFile`: clients on any path, adapters on theirs."""

    def __init__(self, auth: AuthFile) -> None:
        self._clients = {
            e.token_sha256: Identity(e.name, "client", _allow(e.allow)) for e in auth.clients
        }
        self._adapters = {
            e.token_sha256: Identity(
                e.name, "adapter", engine_ids=tuple(e.engine_ids or [e.name])
            )
            for e in auth.adapters
        }

    def authenticate(self, request: Request) -> Identity | None:
        token = bearer_token(request)
        if token is None:
            return None
        digest = hash_token(token)
        for table in (self._clients, self._adapters):
            for stored, identity in table.items():
                if hmac.compare_digest(stored, digest):
                    return identity
        return None


class TrustedHeader:
    """A user name from a header that a trusted reverse proxy sets after signing in.

    Only connections from the proxy's own addresses are believed. The proxy must strip
    the header from the requests it receives, or anyone could send it.
    """

    def __init__(self, config: _TrustedHeaderModel) -> None:
        self._header = config.header.lower()
        self._proxies = [ipaddress.ip_network(p, strict=False) for p in config.proxies]
        self._users = {u.name: _allow(u.allow) for u in config.users}
        self._default = _allow(config.default) if config.default is not None else None

    def authenticate(self, request: Request) -> Identity | None:
        user = request.headers.get(self._header, "").strip()
        # A comma means the header came more than once, or a proxy appended to one the
        # client sent: there is no telling which value the proxy set.
        if not user or "," in user or not self._from_proxy(request.remote_address):
            return None
        allow = self._users.get(user, self._default)
        return Identity(user, "client", allow) if allow is not None else None

    def _from_proxy(self, address: str | None) -> bool:
        if address is None:
            return False
        try:
            ip = ipaddress.ip_address(address)
        except ValueError:
            return False
        # A dual-stack listener reports an IPv4 proxy as ::ffff:a.b.c.d.
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        return any(ip in network for network in self._proxies)


class AnyOf:
    """The first identity any of several authenticators returns."""

    def __init__(self, authenticators: Sequence[Authenticator]) -> None:
        self._authenticators = list(authenticators)

    def authenticate(self, request: Request) -> Identity | None:
        for authenticator in self._authenticators:
            identity = authenticator.authenticate(request)
            if identity is not None:
                return identity
        return None


# -- Origins -----------------------------------------------------------------------------

#: The origins of pages served from this machine, on any port: the OpenRoIS Inspector of
#: docker compose and of its dev server, and service applications in development.
LOCAL_ORIGINS = tuple(
    f"{scheme}://{host}:*"
    for scheme in ("http", "https")
    for host in ("localhost", "127.0.0.1", "[::1]")
)


def origin_allowed(origin: str, patterns: Sequence[str]) -> bool:
    """Whether the Origin of a browser's WebSocket upgrade is one the patterns allow.

    A pattern is an origin, such as ``https://robots.example.org``, compared without
    regard to case; an origin ending in ``:*``, which allows that origin on any port and
    without one; or ``*``, which allows every origin. The origin ``null``, which a
    sandboxed page or a file sends, matches only ``*``.
    """
    origin = origin.strip().lower()
    for pattern in patterns:
        pattern = pattern.strip().lower()
        if pattern == "*":
            return True
        if pattern.endswith(":*"):
            base = pattern[:-2]
            if origin == base or re.fullmatch(re.escape(base) + r":\d{1,5}", origin):
                return True
        elif origin == pattern:
            return True
    return False


# -- Logs --------------------------------------------------------------------------------

#: What stands for a credential in a log record.
REDACTED = "REDACTED"

_CREDENTIALS = (
    # The value of a token query parameter, in a request line or a URL, also with a name
    # spelled with percent escapes, which the query parser accepts as well.
    (re.compile(r"(?i)([?&](?:t|%74)(?:o|%6f)(?:k|%6b)(?:e|%65)(?:n|%6e)=)[^&#\s\"']+"),
     r"\1" + REDACTED),
    # The value of an Authorization header, as websockets logs headers at debug level.
    (re.compile(r"(?im)^([<>] authorization:\s*).*$"), r"\1" + REDACTED),
)

#: The loggers of the websockets package, which log every request line and header at
#: debug level.
WEBSOCKETS_LOGGERS = ("websockets.server", "websockets.client")


class RedactCredentials(logging.Filter):
    """Replaces bearer tokens in log records with ``REDACTED``.

    It covers the ``token`` query parameter and the ``Authorization`` header, which
    the websockets package logs at debug level with every request.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        redacted = message
        for pattern, replacement in _CREDENTIALS:
            redacted = pattern.sub(replacement, redacted)
        if redacted != message:
            record.msg, record.args = redacted, None
        return True


_REDACT = RedactCredentials()


def redact_credentials_in_logs() -> None:
    """Install :class:`RedactCredentials` on the websockets loggers, once."""
    for name in WEBSOCKETS_LOGGERS:
        log = logging.getLogger(name)
        if _REDACT not in log.filters:
            log.addFilter(_REDACT)
