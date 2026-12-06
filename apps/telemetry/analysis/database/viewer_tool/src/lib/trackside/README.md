# Trackside helpers

Client types, session coordination, presence and telemetry calculations for
`/trackside-live`. Network requests use the authenticated viewer API.

`readings.ts` finds previous actual GPS and cumulative-energy observations
across unrelated pool updates. It does not fill chart gaps or consume restored
last-known values. Power uses the elapsed time between actual energy readings.
Tests run with `npm run test:driveday -- tests/trackside`.
