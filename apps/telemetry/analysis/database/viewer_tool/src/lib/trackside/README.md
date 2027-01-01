# Trackside helpers

Client types, session coordination, presence and telemetry calculations for
`/trackside-live`. Network requests use the authenticated viewer API.

`readings.ts` finds previous actual GPS and cumulative-energy observations
across unrelated pool updates. It does not fill chart gaps or consume restored
last-known values. Power uses the elapsed time between actual energy readings, and at least 0.5 s.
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

Tests run with `npm run test:driveday -- tests/trackside`.
