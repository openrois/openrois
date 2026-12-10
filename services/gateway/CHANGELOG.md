# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/2.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.2.0] - 2026-12-11

### Added

- `--auth-file` (`OPENROIS_GATEWAY_AUTH_FILE`, `auth_file`): a YAML file of the identities that may connect and what each may see and bind (OpenRoIS extension). Without it the gateway accepts every peer with every permission, as RoIS 2.0 does.
- `openrois-gateway auth add NAME [--see PATTERN] [--bind PATTERN] [--adapter]` creates a token, prints it once, and adds its SHA-256 to the auth file, which it keeps readable by its owner only. `openrois-gateway auth list` lists the identities. `openrois-gateway --help` names both.
- `--allowed-origin` (`OPENROIS_GATEWAY_ALLOWED_ORIGINS`, `allowed_origins`) lists the origins of the web pages that may connect, by default the pages of this machine on any port, which covers the OpenRoIS Inspector of `docker compose` and of its dev server. Any other page gets HTTP 403, with or without an auth file, so a web page, or a DNS rebinding attack, cannot drive the gateway through a browser on its network. Programs and adapters send no `Origin` and are not affected. `*` turns the check off, with a warning at startup.
- `openrois-gateway auth add NAME --adapter [--engine-id PATTERN]` binds an adapter's token to the engine ids it may serve, by default its name. A lower gateway lists the engine ids of every engine below it. `--see` and `--bind` are refused for an adapter, and `--engine-id` for a client.
- `auth add` writes the auth file through a new file that only its owner can read and that then replaces it, so a crash leaves the old file whole. A missing or invalid auth file ends the gateway with exit code 2 and a message, not a traceback.
- The gateway logs `Authentication on: N clients, M adapters` at startup, with `trusted header` when the file has one, and each client and adapter that signs in by name.

### Changed

- Authentication is optional and off by default. A gateway that listens beyond loopback without an auth file logs one warning that anyone on the network can see and command every robot, with the command that turns authentication on and a link to the guide to securing a gateway. On loopback it notes at `info` that authentication is off.
- `openrois-gateway` 0.2.0 requires `openrois-engine` 0.2.0 or later, before 0.3.

## [0.1.0] - 2026-11-10

### Changed

- The first release numbered 0.1.0, in step with OpenRoIS 0.1.0. `openrois-gateway` 0.1.0 requires `openrois-engine` 0.1.0 or later, before 0.2.

### Fixed

- `pydantic` 2.10 or later is required, because `openrois.gateway` does not import with earlier versions, which the declared floor of 2.0 allowed.

## [0.1.0a1] - 2026-11-06

### Added

- The `openrois-gateway` command and `python -m openrois.gateway`: the main RoIS HRI Engine on a WebSocket port, with child engines on `/adapter` and clients on any other path.
- Every method of the RoIS method catalog, served to clients for the components of every child engine, with the RoIS behavior of `openrois-engine`. Binds, command ids and the abort of a client's commands when it releases a component or goes away are held at the gateway, and errors from the adapters reach the clients concerned.
- `openrois-engine` 0.1.0a2 or later is required, because a second client could not subscribe to an event before it.
- Configuration from a YAML file, `OPENROIS_GATEWAY_*` environment variables and command-line flags, each overriding the one before: the host (loopback by default), the port, the engine id, the log level and the child request timeout.
- A warning in the log when the gateway binds an address beyond loopback, since it has no TLS and no authentication.
- A graceful stop on SIGTERM and SIGINT that closes every connection with code 1001 and exits with code 0. Exit code 1 reports a gateway that cannot start, and exit code 2 an invalid configuration.
- `Gateway` and `GatewayConfig`, to run the gateway inside another program.

[unreleased]: https://github.com/openrois/openrois/compare/gateway-v0.2.0...HEAD
[0.2.0]: https://github.com/openrois/openrois/releases/tag/gateway-v0.2.0
[0.1.0]: https://github.com/openrois/openrois/releases/tag/gateway-v0.1.0
[0.1.0a1]: https://github.com/openrois/openrois/releases/tag/gateway-v0.1.0-alpha.1
