# GitHub sign-in (oauth2-proxy)

[oauth2-proxy](https://oauth2-proxy.github.io/oauth2-proxy/) is the only way
from the internet to the telemetry web tools. It signs a person in with GitHub,
then passes the request on. It is a released image, so there is no code of ours
here, only its settings. [ADR-042](../../../../docs/architecture/042-github-sign-in-oauth2-proxy.md)
gives the reasons.

```
browser -> Cloudflare tunnel -> oauth2-proxy 127.0.0.1:4180
                                  |-- /          viewer          127.0.0.1:3001
                                  |-- /mqtt      MQTT WebSocket  127.0.0.1:8080
                                  `-- /grafana/  Grafana         127.0.0.1:3000
```

The three tools listen on `127.0.0.1` only, so nobody can go around the proxy
from another computer. `host_ports_test` fails if one of them does not, or if
the ports do not agree.

## Who gets in

| To do this | Do this in GitHub |
| ---------- | ----------------- |
| Give a person access | Add them to the `LonghornRacingElectric` organization. |
| Make a person a viewer admin | Add them to the `telemetry` team. |
| Remove a person | Remove them from the organization. |

The proxy asks GitHub about a person **only when they sign in**. A session
lasts 24 hours (`--cookie-expire`). So a removed person can keep access for up
to 24 hours, and a new admin must sign out and sign in again. To end every
session now, change `OAUTH2_PROXY_COOKIE_SECRET` and start the proxy again.

A person outside the organization sees an error page with status 500. This is
how oauth2-proxy reports a refusal from GitHub.

Grafana also has its own accounts. A person signs in to GitHub first, then to
Grafana.

## Services and scripts

A service does not sign in with GitHub, and it does not need to. Give a service
the address on its own side of the proxy:

| The caller runs | Address | Check |
| --------------- | ------- | ----- |
| On the server | `localhost`, for example `http://127.0.0.1:8090` for the query gateway | The service's own token or password |
| In a container on `telemetry_network` | The container name, for example `db:5432` | The service's own token or password |
| On the car | The tailnet address of the broker | Tailscale |
| On your computer | An SSH tunnel to the server | SSH, then the service's own token |

Do not point a service at `https://telemetry.lhre.org`. It gets the sign-in
page or a 401, also when it sends a valid `QUERY_API_TOKEN`.

## Configure

Do these steps in this order, and not during a drive. Step 5 restarts the
broker, the database and Grafana.

1. Ask an owner of the GitHub organization to create an OAuth app in the
   **organization's** settings, under Developer settings. An app in a personal
   account stops when that person leaves, and the organization may block it.
   - Homepage URL: `https://telemetry.lhre.org`
   - Authorization callback URL: `https://telemetry.lhre.org/oauth2/callback`
2. Set these in the root `.env` on the server:

   | Setting | Value |
   | ------- | ----- |
   | `OAUTH2_PROXY_CLIENT_ID` | The client ID of the OAuth app |
   | `OAUTH2_PROXY_CLIENT_SECRET` | A client secret of the OAuth app |
   | `OAUTH2_PROXY_COOKIE_SECRET` | The output of `openssl rand -hex 16` |
   | `SIGN_IN_PROXY_SECRET` | The output of `openssl rand -hex 32` |

3. Start the proxy: `./server_devtool.sh up oauth2_proxy` from `stack/`.
4. Point the tunnel's route for `telemetry.lhre.org` at
   `http://localhost:4180`, for every path. Remove each route that goes
   directly to the viewer, Grafana or Mosquitto, on **every** hostname.
   `cloudflared` must run on the server itself. In a container without host
   networking, its `localhost` is a different one.
5. Build the viewer and recreate the ingest project:
   `./server_devtool.sh build viewer ingest`. The viewer now refuses a request
   that did not come through the proxy.

Then do these checks from a shell that is not signed in. Repeat them for each
hostname that the tunnel ever had:

```bash
curl -si https://telemetry.lhre.org/api/dash/messages | head -1
curl -si https://telemetry.lhre.org/grafana/api/health | head -1
curl -si --http1.1 --max-time 10 https://telemetry.lhre.org/mqtt \
  -H 'Connection: Upgrade' -H 'Upgrade: websocket' -H 'Sec-WebSocket-Version: 13' \
  -H 'Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==' -H 'Sec-WebSocket-Protocol: mqtt' | head -1
```

The first two must not return 200. The last must not return 101.

## Things to know

- The viewer gets the GitHub login and `SIGN_IN_PROXY_SECRET` in an
  `Authorization: Basic` header, and the teams in `X-Forwarded-Groups`. The
  proxy replaces these headers when a browser sends its own.
- The proxy sends the same header to Grafana. Grafana's basic auth must stay
  off (`GF_AUTH_BASIC_ENABLED`). With it on, Grafana counts each request as a
  failed login. After a few requests, it locks the Grafana account that has the
  same name as the GitHub login.
- The proxy stops a response that does not start in 120 seconds
  (`--upstream-timeout`). Cloudflare has its own limit too.
- If a setting is empty, Compose refuses to start the proxy.

## Test

`oauth2_proxy_test.py` runs the real image with the flags of
`docker-compose.yml` against a fake GitHub. It needs Docker, so it is a manual
target. CI runs it in the `Telemetry stack tests` job.

```bash
bazel test --config=local //apps/telemetry/stack:oauth2_proxy_test
```

Run it before you change a flag or the image version.
