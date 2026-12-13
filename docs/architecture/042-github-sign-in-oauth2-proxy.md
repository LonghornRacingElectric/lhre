# ADR-042: GitHub sign-in through oauth2-proxy for the telemetry web tools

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
in with GitHub and stands in front of every telemetry web tool. We do not write
our own sign-in.

1. The tunnel sends `telemetry.lhre.org` to oauth2-proxy only. The proxy passes
   a signed-in request to the viewer, the MQTT WebSocket or Grafana.
2. A member of the `LonghornRacingElectric` GitHub organization can use the
   tools. A member of its `telemetry` team is a viewer admin. People and levels
   are in GitHub, not in this repo or on the server.
3. The web tools listen on `127.0.0.1` only. So the proxy is the only way in
   from another computer.
4. The proxy sends a shared secret with each request, and the viewer checks it.
   The viewer does not trust a request because of the address that it came
   from. A deployed viewer with no secret refuses everyone.
5. Development mode needs no sign-in and listens on `127.0.0.1` only.

## Alternatives considered

- **Cloudflare Access.** It needs no new service on the server. But the free
  plan has a limit of 50 users, and more than 50 people may need access.
- **Repair the viewer's sign-in.** This is a smaller change. But we keep a user
  database, and the viewer's users stay separate from every other tool.
- **oauth2-proxy as middleware.** In that mode, a web server such as nginx asks
  oauth2-proxy about each request. It is for a place that already has such a
  server. We have none, so it adds a second service and a route that someone
  can forget to protect.
- **One sign-in in each tool.** Grafana can use GitHub itself. The broker
  cannot, and the viewer needs its own code.

## Consequences

- The viewer has no passwords and no user database.
- The proxy checks GitHub only when a person signs in. A person who leaves the
  organization keeps access until their session ends, at most 24 hours later.
- If the proxy or GitHub is down, nobody can sign in. A person with a session
  can still work when only GitHub is down.
- The tailnet addresses of the viewer, Grafana and the MQTT WebSocket stop
  working. Use `https://telemetry.lhre.org`, or an SSH tunnel to the server.
- Grafana keeps its own accounts for now. A person signs in to GitHub, then to
  Grafana.
- Services do not change. They use `localhost`, a Docker network or the
  tailnet, and none of them uses the public address.
- The proxy does not protect the car's broker port, Postgres or Kafka on the
  tailnet. Those need their own controls.
