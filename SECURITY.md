# Security Policy

## Supported Versions

OpenRoIS is **alpha, pre-1.0 software**. Only the latest commit on the `dev` branch
receives fixes. There are no long-term support branches before `v1.0`.

| Version | Supported |
|---------|-----------|
| `dev` (latest) | Yes |
| Tagged `0.x` pre-releases | No, upgrade to the latest `dev` |

## Current Security Posture

Please read this before deploying OpenRoIS.

From 0.2, the gateway can **authenticate its peers and limit what each client may do**,
as an OpenRoIS extension outside the RoIS messages
([docs/rois-reference.md](docs/rois-reference.md), section 17.12).
[Securing a gateway](docs/securing-a-gateway.md) walks through the setups, from a laptop
to a deployment behind a reverse proxy.

- **An auth file.** `openrois-gateway --auth-file auth.yaml` checks every WebSocket
  upgrade before any RoIS message. `openrois-gateway auth add NAME` creates a random
  token for a client or an adapter, prints it once, and stores only its SHA-256. A
  connection without a valid token gets HTTP 401, and a client token used to register
  an adapter, or the other way around, gets 403.
- **A trusted header.** Behind a reverse proxy that signs users in, the auth file can
  trust a user name header, from the proxy's addresses only.
- **Allow lists.** Each client lists the component refs it may see and the refs it may
  bind. A component a client may not see answers like one that does not exist.
- **Adapter engine ids.** Each adapter token serves only the engine ids its entry lists,
  so one adapter cannot take another adapter's engine id and the components clients'
  allow lists name by it.
- **No token in the logs.** The gateway, adapters and the Python SDK show the `token`
  query parameter and the `Authorization` header as `REDACTED`, also at debug level.
- **Allowed origins.** A browser applies no same-origin rule to WebSockets, so without a
  check any web page, or a DNS rebinding attack, could drive a gateway through the
  browser of someone on its network. The gateway refuses a WebSocket upgrade whose
  `Origin` is not on its list, by default the pages of its own machine, with or without
  an auth file. Programs, which send no `Origin`, are not affected.
- **Optional, and off by default.** Without an auth file the gateway accepts every peer
  with every permission, as RoIS 2.0 does, and binds loopback, so a first run needs no
  token. Bound beyond loopback without an auth file, it logs a warning that anyone on the
  network can command the robots, with the command that turns authentication on.

Bound beyond loopback without an auth file, anyone on the same network can see and command
every robot behind the gateway. On a shared network, such as conference or campus Wi-Fi,
that is a safety matter for a physical robot, not only a data one. The default favors a first run on one machine or a lab network. It will be
revisited before 1.0.

What it does not do yet:

- **No TLS.** The gateway speaks plain WebSocket. Put a reverse proxy that terminates
  TLS in front of it whenever traffic leaves the machine, above all when clients send
  tokens.
- **Tokens in URLs.** Browsers send their token in the `token` query parameter, which
  proxies and browser history may record. Prefer the `Authorization` header wherever
  the client can set it, which every SDK except the browser one does.
- **No expiry or revocation list.** A token is valid until its line is removed from the
  auth file and the gateway restarts.
- **No per-operation roles.** An allow list says what a client may see and bind, not
  which commands it may run on a component it holds.
- **Profile changes reach every client.** A client learns when the profile changed, also
  when only components it may not see came or went, though not which ones.
- **The MCP server's HTTP mode.** `openrois-mcp` over streamable HTTP has no
  authentication of its own: whoever reaches its port acts with the gateway token the
  server holds. It listens on loopback by default. Keep it there, or use stdio.
- **No origin check in the MCP server.** Its HTTP mode checks neither the `Origin` of a
  request nor any credential, so a web page a local browser opens could reach it.
- **The auth file is the simple method.** It suits labs and small deployments on a
  network you control. For anything public-facing, let a reverse proxy sign users in and
  pass a trusted header, as the guide shows.

As a result:

- Run a gateway that others can reach **with an auth file and behind TLS**.
- Run a gateway without an auth file beyond loopback only on a network you trust, such as
  a lab network or a container network, never on a shared one.
- Keep the auth file and the tokens readable only by the people who run the gateway and
  the applications.

## Reporting a Vulnerability

Please **do not open a public issue** for a security problem.

Email **info@coarobo.com** with the subject "OpenRoIS security report".

GitHub private vulnerability reporting is intentionally not enabled yet. The alpha
releases implement the message-passing framework only, and access control sits outside
the middleware, so advisory reports would not describe an OpenRoIS defect. It will be
enabled when authentication and session management land (a planned milestone on the
roadmap).

Please include the affected component and version or commit, a description of the issue,
the steps to reproduce it, and the impact you expect.

## What to Expect

- We aim to acknowledge a report within five working days.
- We will confirm the issue, determine the affected versions, and tell you what we plan
  to do.
- We will credit you in the release notes unless you prefer otherwise.
- Because the project is pre-1.0, fixes normally ship on `dev` rather than as a
  backported patch release.

## Scope

In scope: the OpenRoIS engine, gateway, component framework, SDKs, interface types, and
the examples in this repository, including a way around the authentication and the
allow lists described above.

Out of scope: vulnerabilities in the physical robots, virtual avatars, or digital services behind an adapter, in
third-party dependencies (please report those upstream), and the known limits listed
above, such as the absence of TLS in the gateway itself.
