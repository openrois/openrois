# Mock Adapter

A working adapter that needs no robot. It hosts simulated components on the Python
engine, under the engine id `mock`, and serves them to a gateway. Each component is declared
with the profile constant of its type, or declared in the adapter for `mock/fault`.

Use it to develop clients and to exercise a gateway end to end.

| Ref | Profile | Function | Behavior |
|-----|---------|----------|----------|
| `mock/person_detection` | `OMG::PersonDetection` | sensing | Emits `person_detected` every five seconds, counting zero to three persons in turn |
| `mock/navigation` | `OMG::Navigation` | actuation | `start` drives to the first of `target_positions` for three seconds, then emits `reached_target` |
| `mock/system_information` | `OMG::SystemInformation` | | Answers `robot_position` with the robot at the origin, and `engine_status` |
| `mock/fault` | `OpenRoIS::TestFault` | function | A test fixture: its commands make the error and the profile change that the [conformance list](../conformance/README.md) checks, and its `echo` messages and `end_with` give the [wire fixtures](../conformance/README.md#wire-fixtures) arguments, results, a timeout and every way a command can end |

The person detection and navigation components take the RoIS_Common commands (`start`,
`stop`, `suspend`, `resume`), which take 0.2 seconds unless the table says otherwise. The
engine answers `component_status` for them. Navigation starts with `target_positions` set to
`["home"]`, a default that `Navigation.xml` leaves empty, so a client can start it before
setting any parameter. A `stop`, or a new `start`, ends a running drive with `ABORT`.

## Run With Docker Compose

From the repository root, start a gateway with the mock adapter behind it:

```bash
docker compose up --build
python testing/conformance/wire_check.py    # needs pip install websockets
```

The gateway listens on `ws://127.0.0.1:8765`. The check connects as a client, waits until
the adapter's components appear, and runs the conformance list.
`OPENROIS_ADAPTER_CONFIG=/opt/mock-adapter/adapter.fast.yaml docker compose up --build`
makes the simulated work ten times faster.

## Run Without Docker

```bash
# From the repository root.
pip install -e ./interfaces/python -e ./engine -e ./components/core -e ./services/gateway

# Terminal 1: the gateway, on ws://127.0.0.1:8765.
openrois-gateway

# Terminal 2: the adapter.
python testing/mock-adapter/mock_adapter.py
```

The settings come from `adapter.yaml`, named by `--config` or `OPENROIS_ADAPTER_CONFIG`,
then from the environment, then from the flags, each overriding the one before. Without a
file the defaults below apply. `adapter.fast.yaml` sets `time_scale` to `0.1`:

```bash
python testing/mock-adapter/mock_adapter.py --config testing/mock-adapter/adapter.fast.yaml
```

| Setting | In `adapter.yaml` | Flag | Environment | Default |
|---------|-------------------|------|-------------|---------|
| Gateway URL | `gateway_url` | `--gateway-url` | `OPENROIS_ADAPTER_GATEWAY_URL` | `ws://127.0.0.1:8765` |
| Engine id, the first part of every ref | `engine_id` | `--engine-id` | `OPENROIS_ADAPTER_ENGINE_ID` | `mock` |
| Token, for a gateway with an auth file | | | `OPENROIS_ADAPTER_GATEWAY_TOKEN` | None |
| Log level | `log_level` | `--log-level` | `OPENROIS_ADAPTER_LOG_LEVEL` | `info` |
| Factor on every delay | `time_scale` | | | `1.0` |

The mock adapter reaches no robot, so it ignores `robot_address`.

For a gateway with an auth file, give the adapter a token that may serve both of its engine
ids: `mock_peer` is the engine that `mock/fault` connects and disconnects to change the
profile.

```bash
openrois-gateway auth add mock --adapter --engine-id mock --engine-id mock_peer
```

## Read It as an Example

`mock_adapter.py` is a single file that shows the whole adapter shape: components written
with [`openrois-components-core`](../../components/core/README.md), settings declared as a
subclass of `AdapterConfig` and loaded with `load_adapter_config`, components hosted with
`Engine.add_component` and served with `WsClient`. To start an adapter of your own, copy
[`examples/adapter-template`](../../examples/adapter-template/README.md).

## Test

```bash
# From the repository root.
pip install -e ./interfaces/python -e ./engine -e ./components/core \
    pytest pytest-asyncio mypy ruff
cd testing/mock-adapter && pytest && mypy && ruff check .
```
