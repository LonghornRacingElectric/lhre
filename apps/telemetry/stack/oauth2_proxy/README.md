# GitHub sign-in (oauth2-proxy)

This is the only way from the internet to the telemetry web tools. It has two
services. Both are released images, so there is no code of ours here, only
settings. [ADR-042](../../../../docs/architecture/042-github-sign-in-oauth2-proxy.md)
gives the reasons.

- `oauth2_proxy` is [oauth2-proxy](https://oauth2-proxy.github.io/oauth2-proxy/).
  It signs a person in with GitHub.
- `access_check` is nginx with `nginx.conf.template`. It asks GitHub what the
  person may do, then passes the request to the tool.

```
browser -> Cloudflare tunnel -> oauth2_proxy 127.0.0.1:4180
                                  `-> access_check 127.0.0.1:4181
                                        |-- /          viewer          127.0.0.1:3001
                                        |-- /mqtt      MQTT WebSocket  127.0.0.1:8080
                                        `-- /grafana/  Grafana         127.0.0.1:3000
```

Everything listens on `127.0.0.1` only, so nobody can go around the sign-in
from another computer. `host_ports_test` fails if a tool does not, or if the
ports do not agree.

## Who gets in

| To do this | Do this in GitHub |
| ---------- | ----------------- |
| Give a person access | Add them to the `LonghornRacingElectric` organization. |
| Make a person an admin | Add them to the `telemetry` team. |
| Take away admin rights | Remove them from the `telemetry` team. |
| Remove a person | Remove them from the organization. |

| Level | Viewer | Grafana |
| ----- | ------ | ------- |
| Member of the organization | Everything but the next row | Role `Viewer` |
| Member of the `telemetry` team | Can take control of a live session | Role `Admin` |

A change in GitHub has effect in about 1 minute, also for people who are signed
in. `access_check` checks every request, and uses an answer from GitHub for
1 minute (`proxy_cache_valid`). Some details:

- **Open connections:** the check runs when a connection opens. A live MQTT,
  Grafana or viewer stream that is already open stays open until it closes. To
  close them all now, run `docker restart access_check`.
- **GitHub does not answer, or answers with an error:** people who used a tool
  in the last 10 minutes continue with their last answer. Other people get an
  error, status 500.
- **GitHub refuses because of too many requests:** the last answer does not
  count. People can use up their own limit, so a removed person could use this
  to keep access.
- **Sessions:** a person signs in again after 24 hours (`--cookie-expire`). To
  end every session now, change `OAUTH2_PROXY_COOKIE_SECRET` and start the proxy
  again.

A person outside the organization cannot sign in. They see an error page with
status 500, because this is how oauth2-proxy reports a refusal from GitHub.

## Grafana

A person does not sign in to Grafana. `access_check` sends Grafana their name
and role, and Grafana makes the account at the first visit
(`GF_AUTH_PROXY_*` in the [ingest Compose file](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/telemetry/stack/ingest/docker-compose.yml)).

- The account name is `github:<login>`. So a GitHub login never gets an older
  Grafana account with the same name, such as `admin`. Older personal accounts
  stay in Grafana, but nobody signs in to them through the proxy.
- Do not change a role in Grafana. GitHub replaces it at the next request.
- Every person who can sign in can send SQL to a Grafana data source, also
  without a panel for it. **A data source must use a database role that can only
  read.**
- To use Grafana's own `admin` account, open an SSH tunnel to the server's
  `127.0.0.1:3000` and sign in with its password.
- Grafana trusts the headers of every request that reaches port 3000. These can
  reach it without the sign-in: a program on the server, a container on
  `telemetry_network`, and a person with SSH access. Each can act as a Grafana
  administrator. So can a member of the `telemetry` team, with a data source
  that points at Grafana itself.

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

Do these steps in this order, and not during a drive. Step 7 restarts the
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

3. Let the read-only database role read `orion`. The Grafana data source uses
   this role now:

   ```bash
   docker exec -i db sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d orion' <<'SQL'
   GRANT USAGE ON SCHEMA public TO analysis;
   GRANT SELECT ON ALL TABLES IN SCHEMA public TO analysis;
   ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO analysis;
   SQL
   ```

4. In Grafana, open every data source that someone made by hand, for example the
   one for Angelique. These are not in this repo. If one uses the `electric`
   user, change it to `analysis`. Give `analysis` the same rights in that
   database first.
5. Start the sign-in: `./server_devtool.sh up oauth2_proxy` from `stack/`.
6. Point the tunnel's route for `telemetry.lhre.org` at
   `http://localhost:4180`, for every path. Remove each route that goes
   directly to the viewer, Grafana or Mosquitto, on **every** hostname.
   `cloudflared` must run on the server itself. In a container without host
   networking, its `localhost` is a different one.
7. Build the viewer and recreate the ingest project:
   `./server_devtool.sh build viewer ingest`. The viewer now refuses a request
   that did not come through the proxy. Grafana now uses the GitHub sign-in.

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

- `access_check` sends each tool the person in `X-Telemetry-User` and the role in
  `X-Telemetry-Role`. Only the viewer also gets the GitHub login and
  `SIGN_IN_PROXY_SECRET`, in an `Authorization: Basic` header. A browser cannot
  send its own values, because the proxy replaces them.
- No tool gets the person's GitHub token. It stays in the encrypted cookie, and
  nginx keeps it only in memory.
- Each person uses at most 2 GitHub requests in a minute. These count toward
  their own GitHub limit of 5,000 requests in an hour.
- After you change `nginx.conf.template`, run `docker restart access_check`.
- The proxy stops a response that does not start in 120 seconds
  (`--upstream-timeout`). Cloudflare has its own limit too.
- If a setting is empty, Compose refuses to start the proxy.

## Test

`oauth2_proxy_test.py` runs the real oauth2-proxy, nginx and Grafana with their
settings from this repo, against a fake GitHub. It needs Docker and `openssl`,
so it is a manual target. CI runs it in the `Telemetry stack tests` job.

```bash
bazel test --config=local //apps/telemetry/stack:oauth2_proxy_test
```

Run it after you change a setting or an image version.
