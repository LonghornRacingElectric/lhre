# Telemetry

This tree contains the server ingestion stack, processors, analysis utilities,
and the Next.js viewer. Server containers are built with Bazel; the complete
target reference and the build/load distinction are in
[BAZEL_BUILD.md](BAZEL_BUILD.md).

## Running the server

Docker, Docker Compose v2, and Bazel are required. `server_devtool.sh up` and
`build` create the repository-root `.env` from `.env.example` when it does not
exist. They also add each key that `.env.example` has and `.env` does not, with
its local value. They never change a value that is already set. On the
production server (`TELEMETRY_STORAGE_ROOT` set), they never copy the template.
They only warn about a missing `.env` or missing keys. Replace the local-only credentials before a shared deployment. Follow the
[Grafana and API setup guide](stack/kafka/grafana/README.md) to generate the
shared token and select local or production Grafana URLs.

To run the viewer against a local Artemis stack, follow
[Run Artemis on your computer](analysis/database/viewer_tool/README.md#run-artemis-on-your-computer).

```bash
# Build and load every core image, then start the core detached.
bazel run //apps/telemetry:core_up

# Or use the deploy-box interface for component-level control.
cd apps/telemetry/stack
./server_devtool.sh build
./server_devtool.sh status
./server_devtool.sh logs
```

`server_devtool.sh up` deliberately does not rebuild, so it fails on a computer
that has never built the images. Use `build` the first time. If a component
fails, `up` and `build` exit with a nonzero status. Use `build <component>`
to rebuild one image or `enable <processor>` to build and start an optional
processor. Closing logs does not stop the detached containers; use
`server_devtool.sh stop` when the stack should come down. Data volumes are
preserved unless an explicit reset command is used.

Local and CI runs use Docker-managed volumes by default. On the production
server, export `TELEMETRY_STORAGE_ROOT=/mnt/server_ssd` before running the
devtool to bind Postgres, Kafka, and logsync storage onto the SSD.

The core is Kafka/bridge, ingest with Mosquitto/PostgreSQL/Grafana and the
[Kafka database writer](stack/processors/db_writer/README.md), and the field
enricher. Optional processors are GPS classifier, lap timer, track
mapper, Kafka test, GG plot, car status, board health, and
[events/faults](stack/processors/events_faults/README.md).
Events/faults publishes Artemis fault transitions. Its service-free tests are
included in `:unit_tests`.

## Logsync

On-demand log retrieval from the BEVO Pi. It's a registered `server_devtool.sh`
component (Docker, `network_mode: host` — needs both the Pi's Tailscale IP and
the `db` container's `localhost:5432`):

```bash
cd apps/telemetry/stack
./server_devtool.sh enable logsync
curl localhost:8095/health
```

The viewer proxies it at `/log-sync`. See `stack/logsync/README.md` for deploy
and tuning details.

## Viewer

The viewer serves schema-generated signal discovery at `/api/cars/artemis/signals`.
Run `//tools/spec:publish_signals` first; serving per-car archived versions
and deployment paths are covered in the
[viewer README](analysis/database/viewer_tool/README.md#signal-discovery).

The viewer remains an npm/PM2 application rather than a Bazel image:

Artemis reads use a shared Go gateway with Kafka-backed recent windows,
bounded raw/aggregate queries and disposable Arrow caches. Grafana's Artemis
datasource supplies signal and aggregate selection; the viewer's `POST /api/query`
and analysis/live adapters use that same gateway. Configure it using the
[query guide](analysis/database/viewer_tool/src/lib/query/README.md).

```bash
cd analysis/database/viewer_tool
npm ci   # postinstall generates the Prisma clients and syncs the auth database
npm run dev -- --hostname 0.0.0.0 --port 3001
```

The viewer reads the repository-root `.env`. Its default live car is
`artemis`; set `NEXT_PUBLIC_DEFAULT_LIVE_CAR=artemis`
in an existing dotenv that still selects Orion, then rebuild the viewer.
Choose Artemis in the car picker if this browser remembers another car.
To have `npm ci` create a login,
set `VIEWER_USERNAME` and `VIEWER_PASSWORD` (and `VIEWER_ADMIN=1` for an admin)
there first; otherwise seed one with
`npm run prisma-auth-seed -- <username> <password> [admin]`.

For deployment, run `./server_devtool.sh build viewer` from `stack/` (or
`npm run build` and the checked-in `ecosystem.config.js` with PM2).

## Tests

```bash
bazel test //apps/telemetry:unit_tests
bazel test //apps/telemetry:core_smoke_tests
bazel test //apps/telemetry:optional_smoke_tests
```

Integration tests need a running core and the credentials from `.env`:

```bash
set -a
source .env
set +a
bazel test --config=local //apps/telemetry:integration_tests \
  --test_output=errors \
  --test_env=POSTGRES_USER --test_env=POSTGRES_DB \
  --test_env=POSTGRES_PASSWORD --test_env=POSTGRES_HOST \
  --test_env=POSTGRES_PORT --test_env=ELECTRIC_PWD \
  --test_env=GRAFANA_PWD --test_env=ANALYSIS_PWD \
  --test_env=KAFKA_BROKERS
```

Bazel receives only the listed variables; the ignored root `.env` is never an
action input or container-image layer. The container images, server ingestion,
and integration targets run on Linux and macOS and are intentionally
incompatible with native Windows.

Docker-backed targets are manual/local and are exercised by the
`Telemetry`, `Telemetry stack tests` and
`Telemetry stack tests (routing and recovery)` jobs in `ci.yml`. The Bazel jobs stay
service-free.
