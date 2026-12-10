# Securing a Gateway

An OpenRoIS gateway can run three ways, from a laptop to a deployment that people reach
from outside. This guide walks through each, from the simplest to the one meant for
production.

| Setup | Who can connect | For |
|-------|-----------------|-----|
| [No auth file](#1-the-default-no-authentication) | Every process on this machine, or on the network when the gateway listens beyond loopback, with every permission | Development, demos, tests, a lab network you trust |
| [An auth file](#2-the-auth-file) | The clients and adapters it lists, each with its own token and allow list | Labs and small deployments on a network you control |
| [A reverse proxy with TLS and single sign-on](#3-a-reverse-proxy-with-tls) | Users your identity provider signs in, and adapters with tokens | Anything people reach from outside |

**Authentication is optional, and off by default**, so a first run needs no token. A
gateway that listens beyond loopback without an auth file says so in a warning at
startup.

> **Without an auth file, anyone who reaches the gateway can see and command every robot
> behind it.** On a shared network, such as conference or campus Wi-Fi, that is a safety
> matter for a physical robot, not only a data one. Turn authentication on before a
> gateway listens on a network you do not control. This default favors a first run, and
> will be revisited before 1.0.

Authentication and allow lists are an OpenRoIS extension that sits outside the RoIS
messages. [Section 17.12 of the RoIS reference](rois-reference.md#1712-authentication-and-allow-lists)
defines them, and [SECURITY.md](../SECURITY.md) lists what they do not cover yet.

## 1. The Default: No Authentication

```bash
openrois-gateway
```

The gateway listens on `ws://127.0.0.1:8765` and accepts every peer with every
permission, as RoIS 2.0 does. Only processes on the same machine can reach it, which is
what a developer, a demo or a test suite needs.

Headsets, phones and robots on other machines need the gateway to listen beyond
loopback:

```bash
openrois-gateway --host 0.0.0.0
```

It starts, and logs one warning: anyone on the network can see and command every robot,
and here is the command that turns authentication on. On a lab network you trust, that
can be fine. Anywhere else, go on to [section 2](#2-the-auth-file).

## 2. The Auth File

The auth file is the built-in method: a YAML file that lists every client and adapter
that may connect, with a hash of its token and, for a client, what it may see and bind.
It needs no other service, which makes it the easy way to check that authentication
works and to run a lab.

> **The auth file is not meant for anything public-facing.** Its tokens never expire,
> revoking one needs a restart, and a browser sends its token in the URL. For a
> deployment that people reach from outside, put the gateway behind a reverse proxy
> that terminates TLS and signs users in ([section 3](#3-a-reverse-proxy-with-tls)), and
> keep the auth file for the adapters.

### Create It

```bash
openrois-gateway auth add lobby-app --see 'reachy-mini/*' --see 'kachaka/*' --bind 'reachy-mini/*'
openrois-gateway auth add dashboard --see '*'
openrois-gateway auth add reachy-mini --adapter
openrois-gateway auth add kachaka --adapter
openrois-gateway auth list
```

Each `add` prints a new token once and stores only its SHA-256, in `auth.yaml` (or the
file `--file` names), readable by its owner only. Hand each token to its application or
adapter right away: the gateway cannot show it again.

- `--see` and `--bind` are shell-style patterns on the whole component ref,
  `engine_id/name`, and may repeat. Binding needs seeing. A client without `--see` sees
  everything, and without `--bind` binds nothing.
- An adapter's token serves only its own engine id, its name by default. `--engine-id`
  lists others, for example every engine below a lower gateway.

### Run With It

```bash
openrois-gateway --host 0.0.0.0 --auth-file auth.yaml
```

The gateway logs `Authentication on: 2 clients, 2 adapters`, and each identity that
signs in by name. It never logs a token, also at `--log-level debug`.

- **Clients** send their token as `Authorization: Bearer`. The Python, JavaScript and
  Unity SDKs take a `token` option and read `OPENROIS_TOKEN` by default. A browser cannot
  set that header on a WebSocket, so the JavaScript SDK sends the token in the `token`
  query parameter there, and the OpenRoIS Inspector has a token field that it never
  saves.
- **Adapters** read their token from `OPENROIS_ADAPTER_GATEWAY_TOKEN`, and never from a
  flag, which would show it in the process list.

### What a Client Sees

| The client... | Answer |
|---------------|--------|
| connects without a valid token | HTTP 401, before any RoIS message |
| uses an adapter token as a client, or the other way around | HTTP 403 |
| names a component it may not see | The same answer as for a component that does not exist: left out of `get_profile` and `search`, `UNSUPPORTED` for an operation on its ref, `BAD_PARAMETER` for the ids about it |
| binds a component it may see but not bind | `ERROR` |

### Change or Revoke a Token

Remove the entry from the auth file, or add a new one, and restart the gateway. The
gateway reads the file once, at startup.

## 3. A Reverse Proxy With TLS

The gateway speaks plain WebSocket and has no TLS of its own. In production it stays on
loopback, and a reverse proxy on the same machine faces the network: it terminates TLS,
signs users in, and forwards to the gateway. Two things in the proxy matter for
OpenRoIS:

- **WebSocket.** The proxy passes the `Upgrade` and `Connection` headers, does not
  buffer, and keeps an idle connection open for a long time, because a session can sit
  quiet between commands.
- **Access logs.** A browser sends its token in the `token` query parameter, so an access
  log that records the full URL records the token too. Turn the access log off for the
  gateway, or log the path without the query string.

### nginx

```nginx
map $http_upgrade $connection_upgrade {
    default upgrade;
    ''      close;
}

server {
    listen 443 ssl;
    server_name robots.example.org;
    ssl_certificate     /etc/ssl/robots.example.org/fullchain.pem;
    ssl_certificate_key /etc/ssl/robots.example.org/privkey.pem;

    location / {
        proxy_pass http://127.0.0.1:8765;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;
        proxy_set_header Host $host;
        # Clear it, so a client cannot claim a user if the auth file trusts this header.
        proxy_set_header X-Forwarded-User "";
        proxy_buffering off;
        proxy_read_timeout 1h;
        proxy_send_timeout 1h;
        access_log off;     # a browser's token is in the query string
    }
}
```

### Caddy

Caddy gets a certificate by itself, and passes WebSocket upgrades through without extra
settings. It writes no access log unless a `log` directive asks for one.

```caddyfile
robots.example.org {
    reverse_proxy 127.0.0.1:8765 {
        # Drop it, so a client cannot claim a user if the auth file trusts this header.
        header_up -X-Forwarded-User
        stream_timeout 24h
    }
}
```

Clients and adapters then connect to `wss://robots.example.org`, with the tokens of
[section 2](#2-the-auth-file).

### Allowed Origins

A browser sends the `Origin` of the page that opens a WebSocket, but applies no
same-origin rule to it. So the gateway checks it itself, before authentication, on every
path: an upgrade whose `Origin` is not on its list gets HTTP 403. By default the list
holds the pages of the gateway's own machine, `http://localhost:*`, `http://127.0.0.1:*`
and `http://[::1]:*` and their `https` forms, on any port, which covers the OpenRoIS
Inspector of `docker compose` and of its dev server. Programs and adapters send no
`Origin`, and always pass.

Behind a proxy, browsers open pages on its public name, so add that origin, and every
other page that connects, such as an Inspector you host elsewhere. A list you give
replaces the default, so keep the local ones if you still use them:

```bash
openrois-gateway --auth-file auth.yaml \
    --allowed-origin https://robots.example.org \
    --allowed-origin 'http://localhost:*'
```

The same list goes in `allowed_origins` of the YAML file, or in
`OPENROIS_GATEWAY_ALLOWED_ORIGINS`, separated by commas. `*` turns the check off, and the
gateway warns about it at startup.

### Single Sign-On With a Trusted Header

Instead of handing out tokens to people, let the proxy sign users in with your identity
provider, for example with [oauth2-proxy](https://oauth2-proxy.github.io/oauth2-proxy/)
in front of an OIDC provider, and pass the user name to the gateway in a header. The
auth file says which header to trust, from which addresses, and what each user may do:

```yaml
adapters:                    # adapters keep their tokens
  - name: reachy-mini
    token_sha256: 2c26b4...
    engine_ids: [reachy-mini]
trusted_header:
  header: X-Forwarded-User
  proxies: ["127.0.0.1"]     # the proxy's addresses; any other peer's header is ignored
  users:
    - name: alice@example.org
      allow: {see: ["*"], bind: ["*"]}
  default: {see: ["*"], bind: []}   # a signed-in user not listed above; leave it out to refuse them
```

With nginx and oauth2-proxy (started with `--set-xauthrequest`, listening on
`127.0.0.1:4180`), and the `map` of the nginx example above:

```nginx
server {
    # listen, server_name and certificates as above

    location /oauth2/ {
        proxy_pass http://127.0.0.1:4180;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto $scheme;
    }

    location = /oauth2/auth {
        internal;
        proxy_pass http://127.0.0.1:4180;
        proxy_set_header Host $host;
        proxy_set_header Content-Length "";
        proxy_pass_request_body off;
    }

    # Adapters authenticate with their own tokens, which the gateway checks.
    location = /adapter {
        proxy_pass http://127.0.0.1:8765;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;
        proxy_set_header X-Forwarded-User "";
        proxy_buffering off;
        proxy_read_timeout 1h;
    }

    location / {
        auth_request /oauth2/auth;
        error_page 401 = /oauth2/sign_in;
        auth_request_set $user $upstream_http_x_auth_request_user;
        # Always set, so a header the client sent never reaches the gateway.
        proxy_set_header X-Forwarded-User $user;

        proxy_pass http://127.0.0.1:8765;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;
        proxy_set_header Host $host;
        proxy_buffering off;
        proxy_read_timeout 1h;
        access_log off;
    }
}
```

The browser signs in once, and its session cookie goes with the WebSocket upgrade, so a
web application needs no token at all.

> **The gateway believes the header from the listed proxy addresses only, and believes
> it completely.** Keep the gateway on loopback, or firewalled so that only the proxy
> reaches it, and make the proxy set the header on every request it forwards, as
> `proxy_set_header` does above, so that a client cannot send its own. With
> `proxies: ["127.0.0.1"]`, every process on the proxy's machine can send the header,
> so run the gateway and the proxy on a machine where only they run, or give the proxy
> an address of its own and list that one. Every location and every other proxy that
> reaches the gateway must set or clear the header too: one that passes the client's
> headers through lets anyone claim a user.

## Checklist

- [ ] The gateway listens on `127.0.0.1`, or on a network only the proxy reaches.
- [ ] Its allowed origins name the public origin of every page that connects, and no
      `*`.
- [ ] It runs with `--auth-file`, and logs `Authentication on: ...` at startup.
- [ ] A reverse proxy terminates TLS for every connection that leaves the machine.
- [ ] No access log records query strings, where browsers carry their tokens.
- [ ] The auth file and the tokens are readable only by the people who run the gateway
      and the applications.
- [ ] Every adapter has its own token, bound to its engine ids.
- [ ] Every client's allow list names only what it needs: `see` for what it watches,
      `bind` for what it drives.
