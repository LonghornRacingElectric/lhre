# Trackside helpers

Client types, session coordination, presence and telemetry calculations for
`/trackside-live`. Network requests use the authenticated viewer API.

`readings.ts` finds previous actual GPS and cumulative-energy observations
across unrelated pool updates. It does not fill chart gaps or consume restored
last-known values. Power uses the elapsed time between actual energy readings.
Energy comes from the VCU counters `net_energy` and `regen_energy`.
`normalizeLivePayload` gives them these names for each payload shape. A step
faster than 200 kW is a counter glitch (a frame read as 0), and is skipped.
`sessionCache.ts` stores the leader's shared live session in one JSON file
(`$CACHE_DIR/live_sessions/latest.json`). Each save or clear also goes on an
in-process bus. `GET /api/motec/live/session-cache/stream` is a Server-Sent
Events (SSE) stream for mirror tabs. It sends the saved session first, then
each change. Before, mirror tabs polled every 2 s, so a new lap showed there
up to 2 s late. Mirror tabs still poll every 2 s while the stream is down.
The bus works because pm2 runs the viewer as one process. Do not run the
viewer in pm2 cluster mode without a shared bus.

One client leads the live session, and the other clients mirror it
([`presence/route.ts`](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/telemetry/analysis/database/viewer_tool/src/app/api/motec/live/presence/route.ts)).
A client is one browser of one person. The server names it
`<GitHub login>/<clientId>`, so nobody can act as the client of another person.
Only the leader's page sends to the car's dash. A leader that becomes a mirror
also stops the values that its page repeats every second.
The lead moves to another client in these ways only:

- The leader grants a request.
- The leader leaves, or sends nothing for 12 s, and did not lock the lead. Then
  the client that connected first leads.
- The leader locked the lead and sends nothing for 12 s. Then each client can
  take it.
- A person with `trackside.lead` takes it. A lock does not stop them.
- The person who started the session takes it back, from any of their computers.
  A lock stops them while the leader is active.

At most three clients can hold a place. Another client can only watch, until a
place is free. This limit does not stop the last two ways in this list.

When a heartbeat fails, each page keeps its last role. A mirror stays
read-only, because its connection to the dash can still be open. Only the
first heartbeat of a page is different: if it fails, the page gets control, so
that a person alone is not locked out.

A heartbeat that fails with status 401 is not in this group. It means that the
person's sign-in ended. Then the page becomes read-only, also if it led, and
shows a button to sign in again. The page only shows this limit. The
[sign-in proxy](../../../../../../stack/oauth2_proxy/README.md) enforces it: it
closes the connection to the dash on the server.

`starter.json`, next to the saved session, holds the person who started it.
So this still works after a restart of the viewer. The clients themselves are in
memory only. After a restart, the first client that connects leads.

Tests run with `npm run test:driveday -- tests/trackside`.
