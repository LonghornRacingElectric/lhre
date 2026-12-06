# Telemetry Bazel build

Bazel is the source of truth for every container used by the telemetry core
and its optional processors. Docker Compose does not build these images. It
starts tags that an explicit Bazel load target has placed in the local Docker
daemon.

## Image sets

The core is the minimum path that can receive, transport, enrich, persist, and
display telemetry:

| Component | Role | Image source |
| --- | --- | --- |
| Mosquitto | MQTT entry point | pinned upstream |
| PostgreSQL | durable telemetry storage | pinned upstream |
| Kafka | live event transport | pinned upstream |
| Grafana | dashboards | pinned upstream |
| ingest | MQTT forward, legacy inputs, CSV | this repo |
| db_writer | Kafka protobuf decode and batched PostgreSQL persistence | this repo |
| kafka_bridge | gRPC-to-Kafka bridge | this repo |
| field_enricher | configured derived fields | this repo |

The optional set contains `gps_classifier`, `lap_timer`, `track_mapper`,
`kafka_test`, `gg_plot`, `car_status`, `board_health`, and `events_faults`. They consume or
derive telemetry; none is required to preserve the raw stream. `kafka_base` remains a developer
template and is deliberately not a runnable stack image.

The viewer, logsync worker, and Grafana plugin build are outside this port.
Their existing npm, PM2, or legacy Docker workflows remain in place.

## Main commands

```bash
# Produce OCI layouts under bazel-bin. Docker is not touched.
bazel build //apps/telemetry:core_images
bazel build //apps/telemetry:optional_images
bazel build //apps/telemetry:all_images

# Build and load tags into the local Docker daemon.
bazel run //apps/telemetry:load_core_images
bazel run //apps/telemetry:load_optional_images
bazel run //apps/telemetry:load_all_images

# Load the core and start its Compose projects detached.
bazel run //apps/telemetry:core_up

# Docker-backed validation of the loaded image and expected executable.
bazel test //apps/telemetry:core_smoke_tests
bazel test //apps/telemetry:optional_smoke_tests
```

`build` outputs an OCI layout in `bazel-bin`; it does not write an image archive
into the source tree. `load` is the operation that calls Docker. Compose uses
the resulting `lhre/telemetry-*:...` tags and always starts with
`--no-build`, preventing a Dockerfile from silently replacing a Bazel image.

`//apps/telemetry:telemetry_images` and
`//apps/telemetry:telemetry_tarballs` are compatibility aliases for one
migration cycle. New automation uses `all_images` and `load_all_images`.

## Per-service contract

Every repo-owned runnable service exposes the same labels in its package:

| Suffix | Meaning |
| --- | --- |
| `<service>_binary` | fast host binary for development and tests |
| `<service>_image` | reproducible Linux/AMD64 OCI layout |
| `<service>_load` | load the image into the local Docker daemon |
| `<service>_push` | push the image to its fixed GHCR repository |
| `<service>_smoke_test` | load it and verify its executable in Docker |

For example:

```bash
bazel build //apps/telemetry/stack/ingest:ingest_binary
bazel build //apps/telemetry/stack/ingest:ingest_image
bazel run //apps/telemetry/stack/ingest:ingest_load
bazel test //apps/telemetry/stack/ingest:ingest_smoke_test
bazel run //apps/telemetry/stack/ingest:ingest_push -- --tag my-branch
```

The image macro transitions only the packaged binary to
`//platforms:linux_amd64`. A macOS developer can therefore build the same
container closure as CI while a direct `<service>_binary` build remains native
to the host. Repo-owned images bundle the executable's complete Bazel runfiles,
including native Linux Python wheels. The base image, Go toolchain, Python
runtime, and upstream infrastructure manifests are pinned in `MODULE.bazel`.

All `//apps/telemetry/...` targets are incompatible with native Windows.

Pinned upstream infrastructure exposes `_image`, `_load`, and `_smoke_test`.
It has no `_binary` or `_push` because this repo neither builds nor publishes
that software.

## Server workflow

`//apps/telemetry:current_schema_tar` packages the current contract and
descriptor under `/schema/` in ingest and bridge images. The
[authority's deployed mode](schema_registry/README.md) reads these artifacts
from the running containers and checks their agreement, independently of
the source checkout. GitHub deployment is not required.

[`stack/server_devtool.sh`](stack/README.md) maps every Bazel-managed component
to its `_load` target. `build`, `rebuild`, and `enable` run that target before
starting Compose; `up` only reuses already loaded tags. This keeps rebuilds
per-image while retaining a single core-stack command.

Image variables such as `TELEMETRY_INGEST_IMAGE` and
`TELEMETRY_KAFKA_IMAGE` can override the local tag in Compose. That is useful
for a branch image or a registry digest without editing YAML.

## Schema boundary and branch testing

Services consume `//apps/telemetry:current_schema_bundle`, not a physical
generator path. That target selects the protobuf, CAN JSON, Orion database
DDL, signal catalog, canonical schema manifest and descriptor generated from
`//lib/spec`; a spec edit therefore invalidates every
server-side artifact in the same Bazel graph. It remains a dependency seam,
not a runtime schema registry or multi-version decoder.

The [schema metadata](../../lib/telemetry/README.md) and BEVO's
`//apps/BEVO:pi_core_manifest` expose the same source schema identity for a
separate [BEVO updater](../BEVO/updater/README.md). Artemis uses fresh-update batches with an explicit RPC/Kafka format marker;
ingest and the bridge accept only Artemis. Their protobuf bindings and generated ORM/DDL
definitions are generated from that same source, not manually synchronized.
Use the deployed server's manifest as the reference and test schema-changing
branches with a matching server/image. Definition comparison is not runtime
filtering. Database migrations remain operator-managed.

BEVO compiles typed CAN decode tables and CSV columns into its executables;
runtime JSON schema paths are no longer used. The `can.json` output remains a
build intermediate/audit artifact. The viewer reads the generated protobuf;
its optional Prisma schema derives from the same textproto plus shared SQL
metadata. Historical-car schemas and application-derived metrics remain
separate from current-car codegen.

The optional [server schema authority](schema_registry/README.md) exposes the
deployed server schema and approved digest-pinned BEVO releases independently
of ingest. Run its dedicated Bazel/Compose targets; it is not automatically
enabled in the core stack. Admins can override server image references and the
authority's schema directory explicitly; BEVO also supports persistent local
release overrides. Neither override changes protobuf compatibility rules.

DISCOVER catalogs have a separate content-based version. The current spec
bundle declares Artemis. `bazel run //tools/spec:publish_signals` publishes that
catalog independently of database initialization and BEVO release metadata.
The Artemis query gateway reads its generated frequency pools by session/time.
Orion keeps its legacy database and wire targets for integration continuity. See the [archive guide](catalogs/README.md).

## Dependencies and CI

Python stack dependencies are declared once in `stack/requirements.txt` and
locked in `stack/requirements_lock.txt`. Update them with:

```bash
bazel run //apps/telemetry/stack:requirements.update
```

The Kafka bridge keeps `go.mod` and `go.sum` for Go tooling; rules_go and
Gazelle use those files for the Bazel graph. The telemetry CI job builds
`all_images`, runs `core_smoke_tests` and `optional_smoke_tests`, then starts
the core with Compose `--no-build` before integration tests. A run without
the repo secrets fails, except on fork PRs and Dependabot, which can't get
them and only skip the integration tests. Docker-backed tests are tagged `manual`
and `local`, so normal remote `bazel test //...` stays hermetic.

`telemetry_service_image(schema_consumer = True)` packages the generated
Artemis descriptor, semantic contract, CAN JSON and storage contract under
`/schema/`. It adds the `lhre.schema-consumer=artemis` image label so the
deployed authority checks enabled consumers against the same release. The
[release catalog](schema_registry/README.md) documents discovery and preparation.
## Query gateway packaging

`//apps/telemetry/stack/kafka:query_gateway_image` belongs to `:core_images` and
its loader/smoke test belong to the core aggregates. The Go module contains the
bridge, gateway and Grafana adapter; Bazel generates protobuf bindings and
resolves the pinned Go module graph. `telemetry_upstream_image(tars = [...])`
can add a plugin layer to a pinned upstream image. Grafana uses that option for
the Artemis datasource. Its files live outside the persistent Grafana data
volume, so an existing volume cannot hide a plugin update.

The gateway's separate catalog layer packages `/catalog/signals.json` from the
same Bazel build as its descriptor and pool contract. The shared schema tar
retains its existing four-file authority contract.
