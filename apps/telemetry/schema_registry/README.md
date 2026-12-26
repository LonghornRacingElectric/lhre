# Server schema authority

The deployed Artemis schema is authoritative. The catalog caches verified GHCR
metadata; the separate preparation command applies additive storage changes.
Neither downloading a candidate nor checking out a commit changes the active
schema. Server executables remain operator-deployed.

## One-car schema union

Run the Artemis schema union workflow manually on main. Enable `publish`
to publish the union to the GitHub Container Registry (GHCR). The workflow
checks enrolled revisions for successful CI runs. Select a producer branch in
[enrollment.json](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/telemetry/schema_registry/enrollment.json).
Main is always enrolled. Use `track` for a verified branch tip. Use `pin`
with a full commit SHA. Use `hold` to pause a branch. Propose policy changes
through a pull request.

This workflow is optional. PR and push checks do not run the union validation.
Its Bazel test targets have the `manual` tag. The workflow runs them explicitly.
Any held enrolled branch fails validation before publication, even when main is selected.
Resolve the conflict or change that branch to `hold` before retrying.

The workflow uses the last promoted union as its storage baseline. It adds
compatible fields to existing pools and retains published definitions.
Download the `artemis-union-report` artifact and open it in the CAN Matrix.
Held branches also produce this report. Publication adds the
`artemis-union-publication` artifact with the promoted reference.
Use `initialize` only for a verified empty package. Authentication, network,
and download errors fail the run. Existing tags without a deployment tag also
fail the run. Restore the published baseline before retrying.

Existing CAN bindings must retain their frame, encoding, bit position, and array mapping.
New bindings cannot overlap another measurement's CAN bits. Display labels can change.
Main cannot remove a published measurement while retaining its protobuf field.
Older union documents without complete CAN definitions require manual baseline resolution.

Configure the server with an existing Artemis database and a checkout of main.
Use the usual Compose projects. The authority pulls and checks new images
before it offers a pending release. It waits for the Pi startup request before
it changes the running containers and database.

```json
{
  "union": {
    "cache": "/var/lib/lhre/schema-union",
    "repository_root": "/srv/lhre"
  }
}
```

1. Set `ARTEMIS_DATABASE_URL` to the Artemis database with a migration role.
2. Configure Docker with pull access to the union and telemetry image packages.
3. Set `BEVO_REGISTRY_USER` and `BEVO_REGISTRY_TOKEN` for union metadata access.
4. Set `TELEMETRY_ACTIVATION_TOKEN` to the token provisioned on the Pi.
5. Run `server_devtool.sh schema-serve --config /absolute/union.json`.

Route `profile.json`, `schema_descriptor.pb`, `pending.json`,
`pending_descriptor.pb`, and `activate` through the same authenticated HTTPS
endpoint. Forward the authorization header. Set the reverse proxy timeout
to at least the Pi activation timeout. Give the Pi read access to
`bevo-core` and provision its CAN digest as described in the
[updater runbook](../../BEVO/updater/README.md).

The startup request waits for the database writer to drain before replacing
schema consumers. A failed cutover retains the pending release for a retry.
The previous schema remains acceptable only as a verified additive subset.
The active profile identifies the actual running schema and approved producer.
The resolver publishes additions to existing pools only. Use an explicit
migration for a changed field, a new pool, or a retired definition.

## Decoder table

[decoders.json](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/telemetry/schema_registry/decoders.json)
records known schema IDs, their Artemis payload format and operator approval.
The [decode router](../stack/ingest/README.md#decode-router) has one compiled
decoder for the deployed schema. Approving another ID does not make its bytes
decodable; it remains quarantined with `decoder_unavailable`. The checked-in
unapproved entry is a synthetic demo ID, not a downloadable schema bundle.

## Automatic catalog and deployment

An explicit manual CI publication run publishes digest-pinned BEVO and server
metadata releases after verification. PR and push checks do not publish. Only
manual publication on the configured deployment branch promotes the discovery
channel. The default deployment branch is `main`. The server bundle contains the
protobuf manifest/descriptor, CAN definitions, storage contract, generated
additive SQL, wire lock and the matching BEVO image reference. The mutable
`deployment` tag is discovery only; installed/prepared selections use digests.

Create an operator-owned configuration:

```json
{
  "catalog": {
    "cache": "/var/lib/lhre/schema-catalog",
    "branch": "main",
    "repository": "ghcr.io/longhornracingelectric/telemetry-release"
  }
}
```

Set `catalog.branch` to require releases from another branch. The catalog rejects
releases from other branches during discovery and cached reads.

Set `ARTEMIS_DATABASE_URL` to the existing Artemis database using an owner
connection for preparation and a read-capable connection for serving. Private
GHCR packages use `BEVO_REGISTRY_USER` and `BEVO_REGISTRY_TOKEN`; credentials
are not stored in the cache.

```bash
./apps/telemetry/stack/server_devtool.sh schema-sync --config /absolute/releases.json
```

The command prints an immutable bundle reference. Check out the intended
server source, then set `TELEMETRY_RELEASE_CONFIG` to that configuration and
`TELEMETRY_RELEASE_REFERENCE` to the printed digest reference. `build` runs
schema preparation before replacing any containers. Preparation verifies the
local Bazel-generated contracts against the chosen bundle and the deployed
schema, applies additions transactionally, and leaves existing measurements
intact. It does not cross-compile BEVO on the server. It refuses renames,
retirements, semantic changes, type changes and pool moves. An explicit migration
is required for those changes. Rollback keeps additive columns and old migration
records; no volume reset or historical backfill is automatic.

Preparation can also run explicitly:

```bash
./apps/telemetry/stack/server_devtool.sh schema-prepare --config /absolute/releases.json --reference ghcr.io/longhornracingelectric/telemetry-release@sha256:REPLACE_WITH_DIGEST
./apps/telemetry/stack/server_devtool.sh build
./apps/telemetry/stack/server_devtool.sh schema-serve --config /absolute/releases.json
```

The database must already be reachable. Normal initialization provisions a new
volume. `schema-prepare --bootstrap` is restricted to an uninitialized database;
it does not bypass validation of existing storage.

With a catalog configured, the authority requires matching metadata from
`ingest`, `kafka-bridge`, `db-writer`, `field_enricher_processor`, and running
schema consumers on `telemetry_network`. Images carry the
`lhre.schema-consumer=artemis` label. Known older optional processors are also
detected and must be rebuilt if their metadata is missing. Missing/mixed
consumers or an unapplied storage ID return HTTP 503, never a candidate schema.
Use `--network` for a differently named deployment network. A first upgrade must
rebuild all enabled consumers to package their CAN/storage metadata.

Discovery refreshes every 60 seconds. The cache retains active, previous and
prepared selections within a five-release budget. Registry failures preserve
verified metadata and do not stop telemetry. The profile adds
`can_json_sha256`, `storage_id`, `selection_policy: prefer_deployed` and a
`preferred_release_id` derived from the core metadata. This lets BEVO keep
identical binaries without downloading them. Schema and CAN definitions must
both match for preferred selection. Each fallback intersection remains specific
to one producer release and the deployed server.

## Manual release list

The configuration below retains explicit release selection without automatic
catalog refresh or the extended storage readiness gate.

## Configure and run

For the current deployment from a cloned repository, use the running
containers as the authority. A branch name or `git pull` alone does not
identify what the server is executing: the last loaded images may still be
older. Rebuild both schema consumers from the intended checkout:

```bash
./apps/telemetry/stack/server_devtool.sh build kafka ingest
```

The images package their matching generated contract and descriptor at
`/schema/`. This is metadata from the same Bazel inputs as their protobuf
bindings; neither daemon reads new runtime schema definitions.

Create an operator-owned `releases.json`, preferred-first:

```json
{
  "releases": [
    "ghcr.io/longhornracingelectric/bevo-core@sha256:replace-with-the-64-character-image-digest"
  ]
}
```

An empty list is valid: a compatible installed release still suffices; an
incompatible/missing installation has no install candidate. Mutable tags,
missing configuration and malformed digests are rejected. Configuration is
loaded at startup; restart this service after changing it.

```bash
./apps/telemetry/stack/server_devtool.sh schema-serve \
  --config /absolute/releases.json
```

This foreground command starts the authority with `--deployed`. It inspects
the actual running `ingest` and `kafka-bridge` container IDs/image IDs, copies
and validates both packaged schemas on each HTTP request, and requires them
to agree. A container replacement during the read, stopped/restarting
consumer, mounted-over metadata, missing metadata, or different schemas
returns HTTP 503. It never substitutes the checkout's or its own bundled
schema. The profile includes those deployment identities for inspection.
The devtool handles Docker's sudo requirement; a direct Bazel invocation can
run `//apps/telemetry/schema_registry:deployed_registry_binary` with
`--docker-sudo`. This target has no dependency on the checkout's textproto
artifacts, so starting it does not regenerate the schema. Container names are
configurable with
`--ingest-container` and `--bridge-container`.

Older deployed images need one rebuild of both consumers to acquire `/schema`.
Changing the checkout without rebuilding them leaves the advertised schema
unchanged. Rebuilding both updates the authority on its next request without
restarting it. Keep the foreground command running under your existing
service manager for persistent deployment; it does not launch with `build`.

The default bind is `127.0.0.1:8085`. `/profile.json` exposes the semantic
schema, descriptor digest and approved OCI references;
`/schema_descriptor.pb` exposes the serialized descriptor. Put this service
behind the server's authenticated HTTPS reverse proxy for Pi access. The
updater verifies the descriptor hash and requires HTTPS except on loopback.

Container deployment is independent of the data stack:

```bash
bazel run //apps/telemetry/schema_registry:schema_registry_load
export TELEMETRY_SCHEMA_RELEASES=/absolute/releases.json
docker compose -f apps/telemetry/schema_registry/docker-compose.yml up -d --no-build
```

Compose also publishes only on loopback. Bazel builds the executable/runfiles
and includes its schema artifacts. **Deploy this authority from the same
revision/artifacts as the deployed ingest image**, not the newest checkout.
Rebuilding this service alone does not update the actual server schema.
This container's default mode is an explicit build-time snapshot, not the
host's `--deployed` mode. Prefer `schema-serve` for the cloned-server workflow;
the authority container is not granted Docker access.

## Update sequence and live verification

The isolated Docker check can run entirely on a development machine:

```bash
bazel test --config=local //apps/BEVO/updater:docker_updater_test --test_output=errors
```

It starts the actual server consumers and dependencies using Bazel-built
images and temporary data, then tests HTTP reconciliation, stopped-consumer
failure preservation and restart recovery. No GHCR credentials or Pi are
needed. See the [updater test notes](../../BEVO/updater/README.md#local-regression-tests)
for its isolation and coverage boundaries.

BEVO initiates the exchange when an operator or scheduler runs its `check`
or `update` command. It fetches `/profile.json` and the matching descriptor,
verifies their identities, and computes the intersection against its own
installed release. If another executable is needed, it pulls an approved
prebuilt GHCR digest. Before activating downloaded files or a new plan it
fetches the profile again; changed deployment/schema/release approval aborts
activation and preserves `current`. There is no GitHub deployment requirement
or server-initiated push to BEVO.

An existing publisher loads its plan once. Coordinate a BEVO update/restart
with server schema deployments; the final profile recheck is not a distributed
transaction and cannot prevent a server change after that check. This does
not verify database migrations or change proto3 default-value semantics.

For a real server check without installing a reverse proxy, open an SSH
tunnel from the test machine:

```bash
ssh -N -L 18085:127.0.0.1:8085 user@SERVER
```

In a second terminal, with an available GHCR release approved in `releases.json`:

```bash
export BEVO_SERVER_URL=http://127.0.0.1:18085/profile.json
bazel test --config=local //apps/BEVO/updater:live_server_test \
  --test_env=BEVO_SERVER_URL --test_env=BEVO_SERVER_TOKEN \
  --test_env=BEVO_REGISTRY_USER --test_env=BEVO_REGISTRY_TOKEN \
  --test_output=errors
```

Set registry credentials only when the package is private. This manual target
downloads the real approved artifacts, installs into a temporary directory,
verifies the deployed schema identity in the activated plan and checks that
a repeated update keeps that release. It does not touch `/opt/bevo`, execute
ARM binaries, or restart services. It can run on Linux/macOS without a Pi;
executing the daemons and verifying CAN hardware still require a Pi.

Normal `bazel test //...` instead exercises a real loopback HTTP authority and
the standalone updater with locally built OCI artifacts, including failure
preservation when the authority returns 503. Deployment-reader tests cover
mixed/replaced containers and the actual packaged metadata paths. They need
neither Docker nor GHCR; the live target is opt-in and needs both the running
server and an available approved release.

## Server admin override

Existing component Compose variables such as `TELEMETRY_INGEST_IMAGE` let an
admin pin manually loaded images or registry digests. Use the actual variable
in each component's Compose file. `TELEMETRY_SCHEMA_REGISTRY_IMAGE` separately
overrides this service's image. No automatic server executable updater is added.

For a manually deployed server build, publish its matching
`schema_contract.json` and `schema_descriptor.pb` together. Run the authority
with `--schema-directory /absolute/deployed-schema`, or set
`TELEMETRY_SERVER_SCHEMA_DIR`, to explicitly replace its built-in schema.
For containers mount that directory read-only and set the variable to its
container path in a local Compose override. Startup verifies that manifest
identity and descriptor definitions agree; there is no latest-schema fallback.

The server's declared schema remains the source of truth. Admin overrides
change deployment selection, not compatibility. Database migrations and
server deployment stay operator-managed; existing ingest behavior is preserved.

For an executable rollback, select a cached active/previous digest and its
matching checkout, then pass `--rollback` to `schema-prepare`, or set
`TELEMETRY_RELEASE_ROLLBACK=1` for `build`. Rollback verifies that the older
storage contract was applied and remains intact. It does not execute older DDL,
remove added columns, or remove newer read interfaces.
Rollback across newly added frequency pools requires an explicit migration:
older writer models cannot maintain session merges for pools they do not know.

Missing or corrupt cached candidates are logged and excluded from selection;
they do not hide a healthy deployed schema. A later verified refresh repairs
a corrupt entry. Deployed-consumer or storage disagreement still returns 503.
