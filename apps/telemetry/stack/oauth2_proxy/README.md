# GitHub sign-in (oauth2-proxy)

This is the only way from the internet to the telemetry web tools. It has two
services. Both are released images. Our part is their settings and one short
script, `dash_send.js`.
[ADR-045](../../../../docs/architecture/045-github-sign-in-oauth2-proxy.md)
gives the reasons.

- `oauth2_proxy` is [oauth2-proxy](https://oauth2-proxy.github.io/oauth2-proxy/).
  It signs a person in with GitHub.
- `access_check` is nginx with `nginx.conf.template`. It asks GitHub what the
  person may do, then passes the request to the tool. It also ends each
  connection that can send to the car's dash when the person's sign-in ends
  (`dash_send.js`).

```
browser -> Cloudflare tunnel -> oauth2_proxy 127.0.0.1:4180
                                  `-> access_check 127.0.0.1:4181
                                        |-- /          viewer          127.0.0.1:3001
                                        |-- /mqtt      telemetry team  127.0.0.1:4182 (dash_send.js)
                                        |                                `-> MQTT WebSocket 127.0.0.1:8080
                                        |              other members   MQTT WebSocket 127.0.0.1:8081
                                        `-- /grafana/  Grafana         127.0.0.1:3000
```

Everything listens on `127.0.0.1` only, so nobody can go around the sign-in
from another computer. `host_ports_test` fails if a tool does not, or if the
ports do not agree. Postgres, Kafka and the Kafka bridge also listen on
`127.0.0.1` only. The one telemetry port that other computers can reach is the
car's broker port, 1883. It has
[its own login](../ingest/README.md#the-cars-broker-login).

## Who gets in

| To do this | Do this in GitHub |
| ---------- | ----------------- |
| Give a person access | Add them to the `LonghornRacingElectric` organization. |
| Make a person an admin | Add them to the `telemetry` team. |
| Take away admin rights | Remove them from the `telemetry` team. |
| Remove a person | Remove them from the organization. |
| Change what a person or a team can change in the viewer | Nothing. Use `/admin/access` in the viewer. |

| Level | Viewer | The car's dash (`/mqtt`) | Grafana |
| ----- | ------ | ------------------------ | ------- |
| Member of the organization | Reads everything. Writes follow the access matrix. | Can watch | Role `Viewer` |
| Member of the `telemetry` team | Reads everything. Writes follow the access matrix. | Can watch and send | Role `Admin` |

The viewer's [access matrix](../../analysis/database/viewer_tool/README.md#access-matrix)
decides who can change what in the viewer. By default, only the `telemetry`
team can change what reaches the car, and every member can change drive-day
data. The matrix covers the viewer only. The `/mqtt` port and the Grafana role
above always follow the `telemetry` team.

"Send" is every command in the
[dash contract](../../../BEVO/dashd/MQTT_CONTRACT.md): messages, laps, layouts,
power targets and the vehicle control unit (VCU) mode. The broker holds these
limits, not the web page. It has one WebSocket port for each level
([`mosquitto.conf`](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/telemetry/stack/ingest/mosquitto.conf)),
and `access_check` picks the port. Neither port can read or send telemetry or
server settings.

A change in GitHub has effect in about 1 minute, also for people who are signed
in. `access_check` checks every request, and uses an answer from GitHub for
1 minute (`proxy_cache_valid`). Some details:

- **Open connections:** the check runs when a connection opens. A live MQTT,
  Grafana or viewer stream that is already open stays open until it closes. To
  close them all now, run `docker restart access_check`.
- **Open connections that can send to the dash:** these stop when the person's
  sign-in ends, 24 hours after it started. `dash_send.js` refuses the next
  message and closes the connection, so the message does not get to the broker.
  The browser cannot connect again without a new sign-in, and the Trackside page
  becomes read-only. A person who leaves the `telemetry` team can send on a
  connection that is already open until that time. To stop them now, run
  `docker restart access_check`.
- **GitHub does not answer, or answers with an error:** people who used a tool
  in the last 10 minutes continue with their last answer. Other people get an
  error, status 500.
- **GitHub refuses because of too many requests:** the last answer does not
  count. People can use up their own limit, so a removed person could use this
  to keep access.
- **Sessions:** a person signs in again after 24 hours. This time is in
  `--cookie-expire` and in `dash_send.js`. Change the two together. To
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

For example, to use Postgres and Kafka from your computer, run
`ssh -L 5432:127.0.0.1:5432 -L 29092:127.0.0.1:29092 <server>`. Then connect to
`localhost:5432` and `localhost:29092`. Their tailnet addresses do not work.

Do not point a service at `https://telemetry.lhre.org`. It gets the sign-in
page or a 401, also when it sends a valid `QUERY_API_TOKEN`.

## Configure

Do these steps in this order, and not during a drive. Step 7 restarts the
broker, Kafka, the database and Grafana. If the sign-in fails in step 6 or 7,
[go back](#go-back).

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

3. Change the live database. A fresh install gets these changes from the
   schema files, so do this step on an existing server or local stack only.
   - Let the read-only database role read `orion`. The Grafana data source
     uses this role now:

     ```bash
     docker exec -i db sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d orion' <<'SQL'
     GRANT USAGE ON SCHEMA public TO analysis;
     GRANT SELECT ON ALL TABLES IN SCHEMA public TO analysis;
     ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO analysis;
     SQL
     ```

   - Make the table of the viewer's
     [access matrix](../../analysis/database/viewer_tool/README.md#access-matrix).
     An empty table gives the defaults. Without the table, the viewer uses
     the defaults too, but nobody can change them at `/admin/access`.

     ```bash
     docker exec -i db sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' <<'SQL'
     CREATE TABLE IF NOT EXISTS public.access_rule (
         subject    text        NOT NULL,
         permission text        NOT NULL,
         effect     text        NOT NULL CHECK (effect IN ('allow', 'deny', 'inherit')),
         changed_by text        NOT NULL,
         changed_at timestamptz NOT NULL DEFAULT now(),
         PRIMARY KEY (subject, permission)
     );
     SQL
     ```

     The viewer connects as `electric`, the `$POSTGRES_USER`, which owns the
     new table. If `TELEMETRY_DATABASE_URL` names another role, also run
     `GRANT SELECT, INSERT, UPDATE ON public.access_rule TO <that role>;`.

4. In Grafana, open every data source that someone made by hand, for example the
   one for Angelique. These are not in this repo. If one uses the `electric`
   user, change it to `analysis`. Give `analysis` the same rights in that
   database first.
5. Get the new code. The pull deletes `prisma/dev.db`, the user database of the
   old viewer. The pull stops if that file has local changes. So first keep a
   copy, and put the version from git back. Run this from the root of the repo:

   ```bash
   git rev-parse HEAD  # Write this commit down.
   viewer=apps/telemetry/analysis/database/viewer_tool
   cp "$viewer/prisma/dev.db" ~/viewer-dev.db
   git update-index --no-skip-worktree "$viewer/prisma/dev.db"
   git checkout -- "$viewer/prisma/dev.db"
   git pull
   ```

   The old viewer continues to run, but it can refuse a new sign-in until step 7
   ends. Then start the sign-in: `./server_devtool.sh build oauth2_proxy` from
   `stack/`. Do not use `up` here. It starts the core stack and not the proxy.
6. Send every public request through the sign-in. Write down each route before
   you change it.
   - Point the tunnel's route for `telemetry.lhre.org` at
     `http://localhost:4180`, for every path. `cloudflared` must run on the
     server itself. In a container without host networking, its `localhost` is
     a different one.
   - A server can have more than one route from outside. List the tunnel
     processes and the Tailscale handlers:

     ```bash
     ps -C cloudflared -o pid,user,lstart
     tailscale serve status
     tailscale funnel status
     ```

   - Look at the routes of **each** tunnel, on **every** hostname. Remove each
     route and each handler that goes directly to the viewer, Grafana or
     Mosquitto (ports 3000, 3001, 8080 and 8081). The sign-in works at
     `telemetry.lhre.org` only.
   - Open <https://telemetry.lhre.org> with two GitHub accounts: a member of the
     `telemetry` team, and another member of the organization. Both must pass
     the GitHub sign-in and then see the login page of the old viewer. Do step 7
     only if both do.
7. Build the viewer and recreate the kafka and ingest projects:
   `./server_devtool.sh build kafka ingest viewer`. This also installs the new
   packages of the viewer, and prints `Installing viewer dependencies`. The old
   viewer can fail until the build ends. The new viewer refuses a request that
   did not come through the proxy. Grafana now uses the GitHub sign-in.
   Postgres and Kafka now stop answering on the tailnet, so first tell the
   people who use them from their own computer.

Then do these checks from a shell that is not signed in. Repeat them for each
public address from step 6, also for the addresses that you removed:

```bash
curl -si https://telemetry.lhre.org/api/dash/messages | head -1
curl -si https://telemetry.lhre.org/grafana/api/health | head -1
curl -si --http1.1 --max-time 10 https://telemetry.lhre.org/mqtt \
  -H 'Connection: Upgrade' -H 'Upgrade: websocket' -H 'Sec-WebSocket-Version: 13' \
  -H 'Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==' -H 'Sec-WebSocket-Protocol: mqtt' | head -1
```

The first two must not return 200. The last must not return 101.

Then open <https://telemetry.lhre.org/api/me> with the two accounts from step 6.
Only the answer for the member of the `telemetry` team may have `telemetry` in
`teams`. If an answer has `accessError`, do step 3 again.

Then run this from another computer on the tailnet. Only 1883 may answer:

```bash
for port in 1883 1885 3000 3001 5432 8080 8081 9092 29092 50051; do
  nc -zw2 <server> "$port" && echo "$port is open"
done
```

### Go back

Do these steps in this order. After step 7, Grafana trusts the headers of each
request, so no public route may go to it directly before you build the old one.

1. Get the old code and the old user database back. Use the commit that you
   wrote down in step 5. Run this from the root of the repo:

   ```bash
   viewer=apps/telemetry/analysis/database/viewer_tool
   git checkout <old commit>
   cp ~/viewer-dev.db "$viewer/prisma/dev.db"
   ```

2. Start the old services from the same shell.
   - If you did not start step 7, run `pm2 restart viewer_tool`.
   - If you started step 7, install the old packages, then build. The old
     `server_devtool.sh` does not install the packages:

     ```bash
     (cd "$viewer" && npm ci) &&
       (cd apps/telemetry/stack && ./server_devtool.sh build kafka ingest viewer)
     ```

3. Put back the routes that you wrote down in step 6.
4. Stop the sign-in: `docker rm -f oauth2_proxy access_check`.

The database changes from step 3 and the new keys in `.env` can stay. The old
viewer needs `NEXTAUTH_SECRET` and `AUTH_DATABASE_URL`, so keep them in `.env`
until the new sign-in works. To try again, start at step 5, and run
`git checkout main` before `git pull`.

## Things to know

- `access_check` sends each tool the person in `X-Telemetry-User` and the role in
  `X-Telemetry-Role`. Only the viewer also gets the GitHub login and
  `SIGN_IN_PROXY_SECRET`, in an `Authorization: Basic` header. A browser cannot
  send its own values, because the proxy replaces them.
- Only the viewer gets `X-Telemetry-Teams`: the person's organizations and
  `<organization>:<team slug>` names, separated by commas. oauth2-proxy reads
  them from GitHub at sign-in, with its default `read:org` scope, and sends
  them to nginx in `X-Forwarded-Groups`. oauth2-proxy removes an
  `X-Forwarded-Groups` header that a browser sends. nginx replaces an
  `X-Telemetry-Teams` header that a browser sends. oauth2-proxy does not read
  the teams again until the next sign-in, so they can be up to 24 hours old.
  The viewer takes the `telemetry` team from `X-Telemetry-Role` for this
  reason.
- `access_check` refuses a request from the page of another website, with
  status 403. The browser names that website in the `Origin` header, and
  `access_check` accepts only `https://telemetry.lhre.org`. The browser sends
  the sign-in cookie for the other `lhre.org` pages too, so the cookie setting
  alone does not stop them. A request with no `Origin`, such as one from
  `curl`, still needs the sign-in. If the address of the tools changes, change
  it in `nginx.conf.template` and in `--redirect-url`.
- No tool gets the person's GitHub token. It stays in the encrypted cookie, and
  nginx keeps it only in memory.
- Each person uses at most 2 GitHub requests in a minute. These count toward
  their own GitHub limit of 5,000 requests in an hour.
- After you change `nginx.conf.template`, `dash_send.js` or
  `dash_send.stream-template`, run `docker restart access_check`.
- `dash_send.js` reads the sign-in time from the sign-in cookie, after
  oauth2-proxy checks the signature of the cookie. If the time is missing,
  nothing gets to the dash. A browser with two sign-in cookies gets status 502
  from `/mqtt`, because the time can be wrong. Sign out and sign in again.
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

Run it after you change a setting or an image version. `mosquitto_test` runs the
real broker with its settings, and checks what each WebSocket port can read and
send:

```bash
bazel test --config=local //apps/telemetry/stack/ingest:mosquitto_test
```
