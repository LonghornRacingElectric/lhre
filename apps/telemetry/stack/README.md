# Telemetry server stack

This directory contains the server-side ingestion path, Kafka bridge, and
derived-data processors. The complete image and target model is documented in
the [Bazel build guide](../BAZEL_BUILD.md).

`server_devtool.sh` is the deploy-box interface. Its core is `kafka`, `ingest`,
and `field_enricher`; those Compose projects also start the pinned brokers,
database, and Grafana images. The ingest project also runs the core
[database writer](processors/db_writer/README.md): protobuf persistence consumes
Kafka rather than MQTT's in-memory queues. Rebuilding ingest loads both service
images. Commands are detached by default:

```bash
./server_devtool.sh build          # Bazel build/load core, then Compose up
./server_devtool.sh build ingest   # rebuild/load only the ingest project
./server_devtool.sh up             # reuse already loaded images
./server_devtool.sh enable gg_plot # build/load and start one processor
./server_devtool.sh schema-serve --config /absolute/releases.json # foreground schema authority
./server_devtool.sh logs
```

The optional [events/faults processor](processors/events_faults/README.md) is
available with `./server_devtool.sh enable events_faults`. It decodes Artemis
diagnostics and publishes raised/cleared events to `fault_events`, waiting for
output acknowledgments before committing input offsets. Fault state is held in
memory; it is a live channel rather than a durable fault ledger.

The [schema authority](../schema_registry/README.md)'s `schema-serve` mode
reads the actual running ingest and bridge images, rather than the checkout
or a newly generated output. Rebuild both with `build kafka ingest` for a
schema deployment. The authority refuses mixed schemas during a rollout and
observes matching replacements on its next request. Its approved GHCR list
remains operator-owned; this command does not publish images or update BEVO.

`./server_devtool.sh apps` builds and starts the apps tier: the viewer, logsync
and the [GitHub sign-in proxy](oauth2_proxy/README.md). The proxy is the only way
to the viewer, Grafana and the MQTT WebSocket from another computer. Without its
settings in `.env`, `apps` starts the first two and then fails.

For Bazel-managed components, `build` invokes each component's `_load` target
and then `docker compose up --no-build`. Logsync and the PM2 viewer retain their
existing non-Bazel workflows.

`build viewer` first compares `package-lock.json` with the lock file of the last
install. If they differ, it prints `Installing viewer dependencies` and runs
`npm ci`. So a pull that changes a package needs no extra step. The running
viewer loads its packages from the same folder, so it can fail until the build
ends. The old packages and Prisma clients stay in `.node_modules.prev` and
`.prisma.prev` during the build. If the install, a check or the build fails, or
if a signal stops it, the devtool puts them back. After a `kill -9`, the next
`build viewer` does that first.

Then `build viewer` runs `npm run lint` and `tsc --noEmit` before
`npm run build`, because `next build` deletes the live build before its own
checks. It also copies the old build to
`.next.prev` and puts it back if `npm run build` fails, or if Ctrl-C or a
dropped SSH session (INT, TERM or HUP) stops the build. In all these cases,
the running viewer does not change. A stop during the backup copy deletes the
partial `.next.prev`. A `kill -9` or a power loss cannot run the restore. If `.next.prev` is left over from such a stop, `build viewer`
stops and keeps it, because it may hold the last good build. The Linux devtool is authoritative for the new
image path; the Windows script has not yet been ported to the Bazel loader.
The devtool explicitly passes the repository-root `.env` to Compose for
variable interpolation, including database passwords and Grafana URL settings;
the services also load it into their environments. See the
[Grafana and API setup guide](kafka/grafana/README.md) for tokens, URLs, example
dashboards and connection checks.
Before creating ingest containers (`up`, `create`, `run`, or `watch`), the devtool resolves
`//apps/telemetry:current_schema_sql` and `//apps/telemetry:new_car_schema_sql`,
and mounts generated Artemis DDL into
Postgres. A `lib/spec` edit therefore reaches a newly initialized server
database without checking generated SQL into the source tree.
For these commands the devtool invokes Bazel even when the DDL output already exists, so Bazel
checks spec dependencies instead of reusing a file merely because it is
present. Compose receives the selected path explicitly after `sudo` as well
as without sudo. An explicit `ORION_DB_INIT_SQL` or `ARTEMIS_DB_INIT_SQL` override must be an existing
absolute file; missing overrides fail rather than falling back.

The shared `orion_schema.sh` path setup is also used by the integration runner.
Teardown, logs, configuration inspection, and start/restart of existing
containers only supply the selected absolute path for Compose interpolation;
they neither build SQL nor require its output to exist. Stopping services
therefore works while the spec is invalid or Bazel is unavailable. No dummy SQL
or checked-in fallback is mounted. The Windows tool applies the same path and
startup checks, but still requires images loaded through the Bazel workflow.

Direct Compose use must set `ARTEMIS_DB_INIT_SQL`. The mount is read-only
and does not create missing host paths. New volumes initialize the `artemis`
database and shared `telemetry` metadata; no Orion database is created.
Existing database volumes are not migrated by rebuilding this initialization
file. Apply Artemis additions with the [schema command](../scripts/README.md). Integration tests do not create missing tables to conceal a failed init.
See the [integration runner notes](tests/README.md) before using its
volume-removing cleanup.

Starting/rebuilding/reloading the viewer also builds the shared schema bundle
and exports `ORION_PROTO_PATH` and `ARTEMIS_PROTO_PATH`. Node/PM2 remains outside Bazel, but the viewer's
Orion and Artemis protobuf and Prisma definitions are Bazel outputs.

Disk preflight uses Docker's data root on Linux. On macOS, that path exists
inside Docker Desktop's VM, so the devtool reports free space on the host
filesystem backing Docker Desktop instead. It also checks the daemon before
running preflight; start Docker Desktop when the daemon-unavailable message is
shown.

Docker-managed volumes are the default, which works on Linux, macOS, and CI.
The production server opts into bind-backed storage explicitly:

```bash
export TELEMETRY_STORAGE_ROOT=/mnt/server_ssd
./server_devtool.sh up
```

This preserves the deploy box's existing `app_data/telemetry_db`, `kafka-data`,
and `logsync` paths below that root. Set `TELEMETRY_DB_DIR`, `KAFKA_DATA_DIR`,
or `LOGSYNC_DATA_DIR` to override an individual location. Storage settings
affect creation of a missing volume; the devtool never replaces an existing
Docker volume implicitly.

All Python services use the shared `requirements.txt` and committed
`requirements_lock.txt`. Do not add a new per-service lock. Add a runtime pin
to the shared input and run `bazel run //apps/telemetry/stack:requirements.update`.

Integration tests under `tests/` assume the core is already running. They are
manual/local targets because they require Docker and credentials. The data-flow
test publishes an Artemis update batch over MQTT and requires that exact batch
in raw Kafka plus its decoded values in the Artemis Grafana topic.

## Adding Artemis to an existing database volume

Initialization scripts run only for a new Postgres volume. Keep existing Orion
data. Build `//apps/telemetry:new_car_schema_sql`, create an empty `artemis`
database with the database owner, and apply that generated initialization file:

```bash
docker exec db sh -c 'createdb -U "$POSTGRES_USER" --template=template0 --locale=C --encoding=UTF8 artemis'
docker exec -i db sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d artemis' < bazel-bin/lib/codegen/telemetry/artemis_db_init.sql
```

Run `npm run prisma-cars-register` from the viewer directory against the shared
metadata database (`TELEMETRY_DATABASE_URL`). This adds Orion ID 5 and Artemis
ID 6 through Prisma, refusing conflicting IDs and preserving historical rows.
The pristine C-locale template avoids inheriting obsolete locale-version
metadata when an older volume moves to the Timescale image.
Subsequent Artemis field additions use the explicit schema apply command.

## Release-coordinated deployment

The [schema catalog](../schema_registry/README.md) discovers immutable release
bundles. With `TELEMETRY_RELEASE_CONFIG` and `TELEMETRY_RELEASE_REFERENCE` set,
`build` prepares additive Artemis storage before replacing containers. A failed
preflight stops the build. `schema-sync` discovers a candidate and
`schema-prepare` runs preparation explicitly; neither command deploys server
images. All schema consumers package their generated CAN/storage metadata and
are checked before the automatic authority advertises a new schema.
