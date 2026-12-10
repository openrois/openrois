# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/2.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.2.0] - 2026-12-11

### Added

- Authentication and authorization of the peers of a `WsServer`, an OpenRoIS extension outside the RoIS messages, in `openrois.engine.auth`. An `Authenticator` checks every WebSocket upgrade request, before any RoIS message: one without a valid identity gets HTTP 401, and an identity on the wrong path (a client on `/adapter`, an adapter elsewhere) gets 403. `AuthFile` reads a YAML file of hashed bearer tokens for clients and adapters, and optionally trusts a user name header set by a reverse proxy on listed addresses (`TrustedHeader`). A bearer token comes in the `Authorization` header, or in the `token` query parameter for browsers, which cannot set WebSocket headers.
- Each client identity carries an allow list of component refs, as shell-style patterns: the refs it may see (`search`, `get_profile`, `query`, `subscribe`) and the refs it may bind (`bind`, `bind_any`). The Command interface needs a bind. A component the session may not see answers like a component that does not exist: `UNSUPPORTED` for an operation on its ref, and `BAD_PARAMETER` for `get_command_result`, `get_event_detail` and `get_error_detail` on its ids. A component it may see but not bind answers `bind` with `ERROR`.
- `WsServer(authenticator=...)`, `Engine.open_session(identity=..., allow=...)`, and `WsServer.authenticates`. The server logs each identity that signs in by name, never its token.
- `WsClient(token=...)` and the adapter setting `gateway_token`, which an adapter takes from `OPENROIS_ADAPTER_GATEWAY_TOKEN`, and never from a flag, which would show it in the process list. An adapter that predates the setting picks the variable up unchanged.
- `WsServer` and `WsClient` install `RedactCredentials` on the websockets loggers, which log every request line and header at debug level, so a `token` query parameter or an `Authorization` header shows as `REDACTED` in the log.
- An adapter token serves only the engine ids its entry lists in `engine_ids`, as shell-style patterns, by default its name. The gateway refuses a child engine whose profile names another engine id, at discovery and after every profile change, and closes its connection with code 1008. So one adapter's token cannot register components under another adapter's engine id, which the allow lists of clients name.
- `WsServer(allowed_origins=...)` refuses a WebSocket upgrade whose `Origin` is not on the list with HTTP 403, before authentication and on every path, because a browser applies no same-origin rule to WebSockets. A request without an `Origin`, from a program, passes. `origin_allowed` and `LOCAL_ORIGINS` give the patterns: an origin, an origin ending in `:*` for any port, or `*`.
- A client limited by an allow list learns nothing of the components it may not see from the errors, events and conditions of others: an error of a child engine reaches only the sessions that may see one of its components, a child's event whose id names another engine is dropped, and the argument names a `query` or `subscribe` condition accepts come only from components the session may see. A client whose allow list sees `*` is not limited at all.

### Changed

- `openrois-engine` 0.2.0 requires `openrois-components-core` 0.2.0 or later, before 0.3, and `openrois-interfaces` 0.1.0 or later, before 0.3.

## [0.1.0] - 2026-11-10

### Changed

- The first release numbered 0.1.0, in step with OpenRoIS 0.1.0. `openrois-engine` 0.1.0 requires `openrois-interfaces` 0.1.0 or later, before 0.2.

### Fixed

- A parent engine that reconnects, such as a restarted gateway above a running adapter, can name the same command ids again. Before, a valid command whose id the parent had used before it left ended with `ERROR`. An engine now forgets the commands of its parent when the parent's session ends.

## [0.1.0a4] - 2026-11-09

### Changed

- **Breaking:** the engine reaches its components through `ComponentSource`, in `openrois.engine.source`, whose operations carry the names of the RoIS operations they serve: `execute`, `set_parameter`, `get_parameter`, `get_command_result`, `query`, `subscribe`, `unsubscribe`, `get_event_detail` and `get_error_detail`. `LocalComponents` and `ChildEngine` implement it. Code that implements or calls `ComponentContract` from `openrois.engine.contract` uses `ComponentSource`, with `execute` for `run`, `get_command_result` for `command_result`, `get_event_detail` for `event_detail` and `get_error_detail` for `error_detail`. Adapters and gateways built on `Engine` need no change.

## [0.1.0a3] - 2026-11-08

### Fixed

- `pydantic` 2.10 or later is required, because `openrois.engine` does not import with earlier versions, which the declared floor of 2.0 allowed.
- `rois.command.release` also aborts the caller's commands on the component that are still waiting their turn in an `execute` sequence or branch. They complete with `ABORT` at the release and never start. Before, they still ran once their turn came, even after another session had bound the component. The engine that holds the binds needs this release, which for clients of a gateway is the gateway.

## [0.1.0a2] - 2026-11-06

### Fixed

- A second client of a gateway can subscribe to an event another client already subscribes to. It got `ERROR`, because the child engine returned the first subscription for it. Adapters need this release too, since the fix is in the child engine.

## [0.1.0a1] - 2026-11-05

### Added

- `Engine`, the recursive RoIS HRI Engine. It answers the 16 methods and 4 notifications of the RoIS method catalog for its local components and its child engines, so one class serves an adapter, a gateway and a middle tier. It implements the RoIS interfaces, profiles and common messages (CP1 to CP3) as section 16 of `docs/rois-reference.md` records them, without a conformance claim.
- Sessions, and binds on every component by RoSO function: one bind at a time on actuation components, one per session on the others.
- Command sequences with branches, engine-assigned command ids, start timeouts, `set_parameter` and the RoIS_Common default.
- `component_status` per session, and the error channel: `raise_status`, `clear_status`, `rois.system.notify_error` and `get_error_detail`.
- Queries and events with arguments, and component selection by CQL2-Text condition. AudioStreaming and VideoStreaming are served like any other profile.
- `LocalComponents` for the components of a process, `ChildEngine` for a child engine, and `ComponentContract`, the interface behind which both live.
- `WsServer` for a gateway and `WsClient` for an adapter, which reconnects with a growing delay.
- The adapter configuration loader, `openrois.engine.config`, which reads `adapter.yaml`, the environment and flags.
- Type information for every public name (`py.typed`).
- `openrois-interfaces` 0.1.0a5 or later is required, because the engine reads the `Branch` model that release introduced.

[unreleased]: https://github.com/openrois/openrois/compare/engine-v0.2.0...HEAD
[0.2.0]: https://github.com/openrois/openrois/releases/tag/engine-v0.2.0
[0.1.0]: https://github.com/openrois/openrois/releases/tag/engine-v0.1.0
[0.1.0a4]: https://github.com/openrois/openrois/releases/tag/engine-v0.1.0-alpha.4
[0.1.0a3]: https://github.com/openrois/openrois/releases/tag/engine-v0.1.0-alpha.3
[0.1.0a2]: https://github.com/openrois/openrois/releases/tag/engine-v0.1.0-alpha.2
[0.1.0a1]: https://github.com/openrois/openrois/releases/tag/engine-v0.1.0-alpha.1
