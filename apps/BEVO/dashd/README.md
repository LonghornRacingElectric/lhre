# dashd

Driver display backend. Subscribes to cand's IPC snapshot stream, serves it
to the kiosk browser over WebSocket (port 8001, on the Pi itself only), and relays pit-to-car
messages from MQTT (contract in [MQTT_CONTRACT.md](MQTT_CONTRACT.md)).
Persists dash layout choices under `/var/lib/bevo-dash/`.

- `frontend/` — the React kiosk UI. Built with `npm run build`, served as
  static files by `deploy/bevo_dash_serve.service`; **not** built by Bazel.
  Its jest tests run in CI (the `BEVO dash frontend` job); locally:
  `npm ci --ignore-scripts && CI=true npm test`.
- `deploy/` — Pi kiosk deployment: systemd units, labwc autostart, Plymouth
  splash, `install.sh`/`deploy.sh` runbooks. Nonhermetic by nature.

Config via `DASHD_*` env vars (MQTT host/port — see `main.rs`).
`BEVO_MQTT_PASSWORD` is the password of the
[car's broker login](../../telemetry/stack/ingest/README.md#the-cars-broker-login),
the same as for publishd.

The IPC schema is Artemis. The dashboard still consumes cached snapshots; fresh
updates for storage and logging use separate cand sockets.
