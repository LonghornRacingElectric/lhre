# ADR-046: A login for the car on the MQTT broker

- **Status:** Accepted
- **Date:** 2026-12

## Context

The car sends telemetry to the broker on the telemetry server, over Tailscale. The
car also takes commands from the broker: layout, event mode, and the numbers that
the driver sees. The broker port had no login. Every computer on the tailnet could
send false telemetry or a command to the car.

[ADR-045](045-github-sign-in-oauth2-proxy.md) put the people behind one sign-in.
The car is not a person, and its connection does not go through that proxy.

The broker also disconnects a client when another client uses the same client ID.
The IDs of the car's programs and of ingest were in this public repo. So a person
with no rights at all could stop the telemetry.

## Decision

1. The car signs in to the broker with the user name `car` and a password. The
   broker checks it. `car.acl` lists the topics that the car's programs use, and
   the broker refuses all others.
2. Port 1883 is for the car only. The server's own programs use a second port, with
   no login. Only `127.0.0.1` and the Docker network can reach it.
3. The password is in the root `.env` of the server and in
   `/etc/default/bevo-telemetry` on the car. It is not in this repo.
4. The broker gives each client its ID. No program of ours has a fixed one.
5. We do this in two stages, because the car and the server do not change at the
   same time. In stage 1, the broker accepts the login and also a client with no
   login. In stage 2, it refuses a client with no login.

Stage 2 starts when each client on the car's port signs in. The
[steps](../../apps/telemetry/stack/ingest/README.md#the-cars-broker-login) say how
to check this. Stage 2 is one small change: `allow_anonymous false` for the car's
port, no `topic readwrite #` in `car.acl`, and a Compose file that refuses an
empty password.

## Alternatives considered

- **Only a Tailscale access rule.** It can limit port 1883 to the car. It is a good
  second control, and it needs no code. But it is not in this repo, no test covers
  it, and it does not limit the topics.
- **Mosquitto's dynamic security plugin.** It can add users while the broker runs.
  We have one user. A password file is enough.
- **TLS with a certificate for the car.** Tailscale already encrypts the connection
  and checks the computer. Certificates expire, possibly on a race day.
- **One login for each program on the car.** A person who can read one password on
  the car can read the other. Two passwords add work and no protection.

## Consequences

- Until stage 2, a computer on the tailnet can still send to the car with no login.
- A wrong password on the car stops live telemetry, also in stage 1. The car's own
  log continues.
- A program on another computer that sends to the dash must run on the server, or use
  an SSH tunnel. The viewer is the way in for people.
- After a new topic is added to `publishd` or `dashd`, `car.acl` needs it too. The
  broker refuses a message without an error, because MQTT 3.1.1 has none for this.
- A signed-in browser can no longer disconnect the car or ingest with their client
  ID. ADR-045 lists this as an open problem.
