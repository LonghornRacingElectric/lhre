# ADR-045: GitHub sign-in through oauth2-proxy for the telemetry web tools

- **Status:** Accepted
- **Date:** 2026-12

## Context

The viewer had its own sign-in: NextAuth, a SQLite user database and bcrypt
passwords. An audit in 2026-12 found these problems:

- The middleware did not cover `/api`. Most routes had no check, and some of
  them write data.
- The user database, with a password hash in it, was tracked in this public
  repo.
- Anyone who knew `NEXTAUTH_SECRET` could make a valid session.
- The browser reaches the MQTT broker through the viewer's hostname, at
  `/mqtt`. No sign-in covered that path.

Each tool also had its own users. Nobody had one place to add a person, remove
a person or see who has access.

The Cloudflare tunnel only carries traffic. It does not ask who a person is.

## Decision

[oauth2-proxy](../../apps/telemetry/stack/oauth2_proxy/README.md) signs people
in with GitHub and stands in front of every telemetry web tool. Behind it, nginx
asks GitHub what the person may do. We do not write our own sign-in.

1. The tunnel sends `telemetry.lhre.org` to oauth2-proxy only. A signed-in
   request goes through nginx to the viewer, the MQTT WebSocket or Grafana.
2. A member of the `LonghornRacingElectric` GitHub organization can use the
   tools. A member of its `telemetry` team is an admin of the viewer and of
   Grafana, and can send commands to the car's dash. Other members can only watch
   the dash. People and levels are in GitHub, not in this repo or on the server.
3. nginx checks every request with the person's own GitHub token. It uses an
   answer for 1 minute. So a change in GitHub has effect in about 1 minute.
4. Grafana takes the person and the role from nginx. It has no sign-in of its own
   for people who come through the proxy.
5. The web tools listen on `127.0.0.1` only. So the proxy is the only way in
   from another computer. Postgres, Kafka and the Kafka bridge also listen on
   `127.0.0.1` only.
6. The proxy sends a shared secret to the viewer with each request, and the
   viewer checks it. The viewer does not trust a request because of the address
   that it came from. A deployed viewer with no secret refuses everyone.
7. Development mode needs no sign-in and listens on `127.0.0.1` only.
8. The broker has two WebSocket ports: one that can send to the dash, and one
   that can only watch it. nginx picks the port from the person's level. A
   browser gets no broker password, and the viewer has no code for this check.
9. A connection that can send to the dash ends when the person's sign-in ends,
   24 hours after it started. nginx has no limit on the age of a connection, so a
   short script in nginx (`dash_send.js`) refuses the first message after that
   time. The page in the browser is not trusted to stop.

## Alternatives considered

- **Cloudflare Access.** It needs no new service on the server. But the free
  plan has a limit of 50 users, and more than 50 people may need access.
- **Repair the viewer's sign-in.** This is a smaller change. But we keep a user
  database, and the viewer's users stay separate from every other tool.
- **oauth2-proxy as middleware.** In that mode, nginx is in front and asks
  oauth2-proxy about each request. If someone adds a route and forgets that
  check, the route is open to everyone. Here, nginx is behind oauth2-proxy, so a
  mistake in nginx cannot open a tool to a person who is not signed in.
- **oauth2-proxy without nginx.** It reads the organization and the teams only
  when a person signs in. A removed person keeps access until the session ends.
  Its cookie refresh does not solve this. It does not read the teams again, and
  it cannot end a cookie that a person keeps.
- **Dex between oauth2-proxy and GitHub.** Dex reads the teams again when a
  session refreshes. But it keeps one refresh token for each person. In our test,
  a sign-in on a second device ended the session on the first one.
- **One sign-in in each tool.** Grafana can use GitHub itself. But it reads the
  team only at sign-in, and it needs a second GitHub OAuth app. The broker cannot
  use GitHub, and the viewer needs its own code.

## Consequences

- The viewer has no passwords and no user database.
- A person who leaves the organization loses access in about 1 minute. A
  connection that is already open stays open until it closes. One that can send
  to the dash stays open until the sign-in ends, at most 24 hours.
- If GitHub is down, nobody can sign in. People who are active continue with the
  last answer from GitHub.
- The tailnet addresses of the viewer, Grafana and the MQTT WebSocket stop
  working. Use `https://telemetry.lhre.org`, or an SSH tunnel to the server.
- The tailnet addresses of Postgres and Kafka stop working too. A person who uses
  them from their own computer needs an SSH tunnel.
- Every member of the organization can open Grafana, and can send SQL to its data
  sources. So the Orion data source now uses the read-only `analysis` role. It
  used the database superuser before. Each data source that someone made by hand
  on the server needs the same check.
- Older personal Grafana accounts do not move to the GitHub accounts. A person
  who edits dashboards must be in the `telemetry` team.
- Grafana trusts every request that reaches its port on the server. Programs on
  the server and containers on its Docker network can act as an administrator.
- Services do not change. They use `localhost`, a Docker network or the
  tailnet, and none of them uses the public address.
- The broker refuses a command without an error, because MQTT 3.1.1 has none for
  this. So the viewer itself must tell a person that they cannot send.
- A signed-in browser can still use the MQTT client ID of the car or of a server
  program. The broker then closes the connection of the real one. Mosquitto 2.0
  has no setting that stops this for one port only.
- The proxy does not protect the car's broker port, 1883, on the tailnet. That
  port needs its own control.
