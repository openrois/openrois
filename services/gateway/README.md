# openrois-gateway

![Python](https://img.shields.io/badge/Python-3.12+-3776AB?logo=python&logoColor=white)

The OpenRoIS gateway: the process that hosts the main RoIS HRI Engine and faces the network.

Adapters and lower gateways connect to it as child engines on the path `/adapter`. Service
applications connect as clients on any other path. The gateway discovers each child engine's
components, aggregates their profiles, holds the bindings, runs command sequences across
the child engines, and routes every RoIS call and every event to where it belongs. It composes
`Engine` and `WsServer` from [`openrois-engine`](https://github.com/openrois/openrois/blob/dev/engine/README.md) into a process with
configuration, logging and a graceful stop.

## Install

```bash
pip install openrois-gateway
```

The gateway needs Python 3.12 or later. With [uv](https://docs.astral.sh/uv/), which fetches
Python itself, it runs with no install:

```bash
uvx --python 3.12 --from openrois-gateway openrois-gateway
```

## Run

```bash
openrois-gateway                      # listens on ws://127.0.0.1:8765
openrois-gateway --host 0.0.0.0 --auth-file auth.yaml
python -m openrois.gateway --config gateway.yaml
```

Ctrl+C or SIGTERM stops the gateway: it closes every connection with code 1001 and exits
with code 0.

The gateway binds loopback by default. Phones, headsets and robots on other machines need
another interface, since they cannot reach a gateway on loopback. Authentication is
optional and off by default: without an auth file, anyone who reaches the gateway can see
and command every robot behind it, and the gateway logs a warning when it listens beyond
loopback. Turn authentication on before it listens on a network you do not control. It has
no TLS of its own: put a reverse proxy that terminates TLS in front of it whenever traffic
leaves the machine.

## Authentication

The auth file names every client and adapter that may connect, and what each client may
see and bind (OpenRoIS extension, outside the RoIS messages; see section 17.12 of
[the RoIS reference](https://github.com/openrois/openrois/blob/dev/docs/rois-reference.md)).
Create it with the `auth` command, which prints each new token once and stores only its
SHA-256, in a file readable by its owner only:

```bash
openrois-gateway auth add lobby-app --see 'reachy-mini/*' --bind 'reachy-mini/*'
openrois-gateway auth add dashboard --see '*'          # sees everything, binds nothing
openrois-gateway auth add reachy-mini --adapter
openrois-gateway auth list
openrois-gateway --auth-file auth.yaml
```

`--see` and `--bind` are shell-style patterns on the whole ref, `engine_id/name`, and may
repeat. A client without `--see` sees everything, and without `--bind` binds nothing. An
adapter's token serves only its own engine id, its name by default, and `--engine-id`,
repeatable, lists others, for example every engine below a lower gateway.

The auth file is the simple, built-in method, for labs and small deployments on a network
you control, not for anything public-facing. [Securing a gateway](https://github.com/openrois/openrois/blob/dev/docs/securing-a-gateway.md)
shows the production setup, with a reverse proxy that terminates TLS and signs users in.

- **Clients** send the token in the `Authorization: Bearer` header. The Python, JavaScript
  and Unity SDKs take a `token` option and read `OPENROIS_TOKEN` by default. Browsers,
  which cannot set WebSocket headers, send it in the `token` query parameter, as the
  JavaScript SDK does there.
- **Adapters** take their token from `OPENROIS_ADAPTER_GATEWAY_TOKEN`.
- A component a client may not see answers like one that does not exist. A component it
  may see but not bind answers `bind` with `ERROR`.

The gateway logs `Authentication on: N clients, M adapters` at startup and each identity
that signs in by name, and never logs a token, also at `--log-level debug`. The file can also trust a user name header
set by a reverse proxy that signs users in:

```yaml
clients:
  - name: lobby-app
    token_sha256: 9f86d0...
    allow: {see: ["reachy-mini/*"], bind: ["reachy-mini/*"]}
adapters:
  - name: reachy-mini
    token_sha256: 2c26b4...
    engine_ids: [reachy-mini]  # optional, by default the name
trusted_header:              # optional
  header: X-Forwarded-User
  proxies: ["127.0.0.1"]     # addresses or networks the proxy connects from
  users:
    - name: alice@example.org
      allow: {see: ["*"], bind: ["*"]}
  default: {see: ["*"], bind: []}   # optional, for a signed-in user not listed
```

## Docker

```bash
# From the repository root.
docker build -f services/gateway/Dockerfile -t openrois-gateway .
docker run --rm -p 127.0.0.1:8765:8765 openrois-gateway
```

Inside the container the gateway listens on every interface, so Docker can publish the port.
Publish it on `127.0.0.1`, or mount an auth file into the container and name it with
`OPENROIS_GATEWAY_AUTH_FILE`. The gateway runs as uid 10001 there, and `auth add` makes the
file readable by its owner only, so give it to that uid (`sudo chown 10001 auth.yaml`) or
run the container as yourself (`--user "$(id -u)"`). Settings come from `OPENROIS_GATEWAY_*` variables (`-e`) or flags after the
image name.

[`compose.yaml`](https://github.com/openrois/openrois/blob/dev/compose.yaml) at the repository root runs the gateway with the
[mock adapter](https://github.com/openrois/openrois/blob/dev/testing/mock-adapter/README.md) behind it, as a local demo
without authentication, published on `127.0.0.1` only:

```bash
docker compose up --build
python testing/conformance/wire_check.py
```

The check connects as a client, waits until the adapter's components appear, and runs the
[conformance list](https://github.com/openrois/openrois/blob/dev/testing/conformance/README.md). It needs only the `websockets`
package and exits with 0 when every scenario passes.

## Configuration

Each source overrides the one before it: the defaults, a YAML file, the environment, and the
command-line flags.

| Setting | Flag | Environment | Default |
|---------|------|-------------|---------|
| Interface to bind | `--host` | `OPENROIS_GATEWAY_HOST` | `127.0.0.1` |
| TCP port, `0` for a free one | `--port` | `OPENROIS_GATEWAY_PORT` | `8765` |
| Engine id in the profile | `--engine-id` | `OPENROIS_GATEWAY_ENGINE_ID` | `gateway` |
| Log level: `debug`, `info`, `warning`, `error` | `--log-level` | `OPENROIS_GATEWAY_LOG_LEVEL` | `info` |
| Seconds to wait for a child engine's reply | `--child-timeout` | `OPENROIS_GATEWAY_CHILD_TIMEOUT` | `10` |
| Auth file of identities and allow lists | `--auth-file` | `OPENROIS_GATEWAY_AUTH_FILE` | None |
| Origins of the web pages that may connect, repeatable | `--allowed-origin` | `OPENROIS_GATEWAY_ALLOWED_ORIGINS`, comma-separated | `http://localhost:*`, `http://127.0.0.1:*`, `http://[::1]:*` and their `https` forms |
| YAML file with settings | `--config` | `OPENROIS_GATEWAY_CONFIG` | None |

The YAML file is a flat mapping with the setting names below. A key it does not know is an
error.

```yaml
host: 127.0.0.1
port: 8765
engine_id: gateway
log_level: info
child_timeout: 10
auth_file: auth.yaml   # optional
allowed_origins:       # optional, replaces the default
  - https://robots.example.org
  - http://localhost:*
```

A browser applies no same-origin rule to WebSockets, so the gateway refuses an upgrade
whose `Origin` is not in `allowed_origins`, with HTTP 403, before authentication. Programs
and adapters send no `Origin` and always pass. An origin ending in `:*` allows any port, and
`*` allows every page, with a warning at startup. Behind a reverse proxy, add its public
origin, as [securing a gateway](https://github.com/openrois/openrois/blob/dev/docs/securing-a-gateway.md#allowed-origins)
shows.

| Exit code | Meaning |
|-----------|---------|
| `0` | Stopped by a signal |
| `1` | The gateway could not start, for example because the port is taken |
| `2` | The configuration is invalid |

## Embed

```python
import asyncio

from openrois.gateway import Gateway, GatewayConfig


async def main() -> None:
    gateway = Gateway(GatewayConfig(port=0))
    stop = asyncio.Event()
    # run() serves until SIGTERM, SIGINT, or until the event is set.
    await gateway.run(stop)


asyncio.run(main())
```

`start()` and `stop()` are available on their own, and `port` reports the bound port.

## Test

```bash
pip install -e "./services/gateway[dev]"
cd services/gateway && pytest && mypy && ruff check src/ tests/
```

## Status

Alpha, pre-1.0, unstable API. The gateway answers the RoIS method catalog that the
JavaScript SDK and the OpenRoIS Inspector speak, with the RoIS behavior of CP1 to CP3 that
[`openrois-engine`](https://github.com/openrois/openrois/blob/dev/engine/README.md) implements, and makes no conformance claim.
It authenticates its peers when given an auth file. Health endpoints and a compose healthcheck are
next on the [roadmap](https://github.com/openrois/openrois/blob/dev/docs/roadmap.md).

## License

Apache-2.0.
