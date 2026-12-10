# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/2.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.2.0] - 2026-12-11

### Added

- `RoISClient.ConnectAsync(url, token: ...)` sends a bearer token to a gateway that authenticates (OpenRoIS extension), in the `Authorization` header of the WebSocket upgrade. Without `token`, it takes the `OPENROIS_TOKEN` environment variable (`RoISClient.TokenVariable`). A gateway that refuses the token answers HTTP 401, raised as `RoISConnectionException`. A token with a character a header cannot carry is refused with `ArgumentException` before connecting, and no message quotes the token.

### Changed

- **Breaking:** `WebSocketTransport.ConnectAsync(url, token, cancellationToken)` takes the token before the cancellation token. A caller that passes a `CancellationToken` by position names it: `cancellationToken: ct`.
- The package version is 0.2.0, in step with OpenRoIS 0.2.0.
- The bundled `OpenRoIS.Interfaces` assembly is version 0.2.0, with the same types as 0.1.0.

## [0.1.0] - 2026-11-10

### Changed

- The first release numbered 0.1.0, in step with OpenRoIS 0.1.0. `org.openrois.sdk` 0.1.0 bundles `OpenRoIS.Interfaces` 0.1.0, and is tested against `openrois-gateway` and `openrois-engine` 0.1.0.

## [0.1.0-alpha.1] - 2026-11-07

### Added

- `RoISClient`, a client for an OpenRoIS engine over WebSocket, for Unity 6000.0 and later, on desktop, mobile and VR headsets. It has one method per operation of the RoIS method catalog, each taking the IDL parameters in IDL order, returning a `Task` of the out parameters as generated models, and taking an optional `CancellationToken` last:
  - System: `RoISClient.ConnectAsync(url, requestTimeout, connectTimeout, cancellationToken)`, `DisconnectAsync()`, `GetProfileAsync(condition)` and `GetErrorDetailAsync(errorId, condition)`.
  - Command: `SearchAsync(condition)`, `BindAsync(componentRef)`, `BindAnyAsync(condition)`, `ReleaseAsync(componentRef)`, `GetParameterAsync(componentRef)`, `SetParameterAsync(componentRef, parameters)`, `ExecuteAsync(commandUnitList)` and `GetCommandResultAsync(commandId, condition)`.
  - Query: `QueryAsync(queryType, condition)`.
  - Event: `SubscribeAsync(eventType, condition)`, `UnsubscribeAsync(subscribeId)` and `GetEventDetailAsync(eventId, condition)`.
- `await using` runs `DisconnectAsync()` when a block ends. `DisconnectAsync()` is safe to call twice, in turn or overlapping.
- Every result is read through the generated models of `OpenRoIS.Interfaces`. A result whose return code is a failure raises `RoISException`, which carries the return code and the method.
- `GetProfileAsync()` returns an `EngineProfile`: the engine profile together with the profile of every component it lists, keyed by fully qualified ref.
- `ExecuteAsync()` runs commands in order. A `ConcurrentCommands` item gives its commands by branch: the branches run at the same time and each branch runs its commands in order. The engine assigns each command's id, and `ExecuteAsync()` returns the ids from the engine's answer, in order, branch by branch.
- `On(name, listener)` and `Off(name, listener)`: `rois.event.notify_event`, `rois.command.completed`, `rois.system.notify_error` and `rois.system.profile_changed` with their params as generated models, `close` with the close code and reason, and `error` with the exception.
- Listeners run in the `SynchronizationContext` that was current at `ConnectAsync()`, which on the Unity main thread is the main thread, so they can call Unity APIs.
- A message that cannot be used, and a listener that throws, reach the `error` listeners, or the log if there are none: the player log in a player and the Console window in the Editor. Neither stops the client.
- In the Editor, every client ends when Play Mode ends and before an assembly reload, also with domain reload off, and `ConnectAsync()` fails while Play Mode is ending. The Editor waits at most 1 second for an engine that stopped answering, then drops the connection.
- `WebSocketTransport` (`OpenRoIS.Sdk.Transport`), under `client.Transport`, with a raw `SendAsync` for methods outside the catalog, and request and connect timeouts as `TimeSpan` values (30 and 10 seconds by default). It accepts messages of up to 16 MiB, and a larger one closes the connection with code 1009.
- The exceptions `TransportException`, `RoISConnectionException`, `RequestTimeoutException` and `RpcException`.
- The JSON-RPC 2.0 layer of the SDK, in the namespace `OpenRoIS.Sdk.JsonRpc`, for an application that manages its own socket. `JsonRpcBuilder` builds request and notification strings, `JsonRpcParser` parses an incoming message into a request, a response, an error or a notification, and `JsonRpcRequest`, `JsonRpcResponse`, `JsonRpcError`, `JsonRpcErrorObject`, `JsonRpcNotification`, `JsonRpcMessage`, `JsonRpcMessageType` and `JsonRpcErrorCode` model the messages.
- The RoIS message types and the CQL2-Text `Condition` builders of `OpenRoIS.Interfaces` 0.1.0-alpha.6, bundled in the package with `System.Text.Json` 8.0.6 and the assemblies it needs, so the package compiles in a clean Unity project. A Unity that ships its own `System.Text.Json`, such as 6000.6, uses its own copy.
- Support for stripped builds: the assemblies that `System.Text.Json` reads by reflection are preserved.
- A `Navigation Session` sample, which runs connect, bind, execute and the completed notification against the mock adapter.

[unreleased]: https://github.com/openrois/openrois/compare/sdk-unity-v0.2.0...HEAD
[0.2.0]: https://github.com/openrois/openrois/releases/tag/sdk-unity-v0.2.0
[0.1.0]: https://github.com/openrois/openrois/releases/tag/sdk-unity-v0.1.0
[0.1.0-alpha.1]: https://github.com/openrois/openrois/releases/tag/sdk-unity-v0.1.0-alpha.1
