# BEVO release updater

Separate deployment tooling, not part of `cand`, `loggerd` or `publishd`.
It checks the [server schema authority](../../telemetry/schema_registry/README.md),
keeps a compatible installed executable release, or installs an approved
prebuilt OCI release. It computes a release-specific numeric intersection
for `publishd`. Acquisition and protobuf types remain compiled into each
executable. It never builds on the Pi or
loads new protobuf types into an executable. It installs only
[signed releases](#signed-releases).

## Build and publish

On the build machine:

```bash
bazel build //apps/BEVO:pi_core_image //apps/BEVO/updater:standalone
bazel run //apps/BEVO:pi_core_push -- --tag release-name
```

The `:standalone` archive builds on Linux, macOS and Windows without bash.
This permits Windows builds to package the updater for the Pi.

A release that you push by hand has no signature, so the updater refuses it.
Only the CI `publish` job signs a release, and it can run only on `main`.

Authenticate the build machine to GHCR first. CI publication is manual; PR and
push checks only validate. Use the pushed **image digest**, not a tag, in the server's
release list. The default repository is
`ghcr.io/longhornracingelectric/bevo-core`. Private packages need a Pi token
with `read:packages`; see [GHCR authentication](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry).

An explicit manual CI `publish` run publishes the core image and a matching
server contract bundle after verification. Between the two it signs the core
image. The job uses the GitHub environment `release`, which permits only
`main`. Only a run on the configured deployment branch promotes the discovery
channel, so that branch must be `main` too. See the
[CI runbook](../../../docs/ci.md).

The image is an artifact carrier, not a container run on the Pi. Layer one
contains `pi_core_manifest.json`, `schema_contract.json`,
`schema_descriptor.pb` and `can.json`. Layer two contains exactly
`bin/cand`, `bin/loggerd` and `bin/publishd`. OCI layers and individual files
are digest-verified. Dashboard and logsync are not included.
The CAN JSON is hashed for release auditing and preferred-build selection; decode tables and CSV
columns are compiled into the executables, not loaded from this file.

Copy `bazel-bin/apps/BEVO/updater/bevo_updater.pyz` to the Pi. It needs only
Python 3.9+: no Docker, Bazel, Cargo, pip installation, source checkout or
compilation. Field metadata is validated against serialized protobuf
descriptors at build/server startup; the updater checks descriptor digests.

## Signed releases

A matching sha256 proves that a file did not change. It does not prove who
built the file. So the updater also needs a signature from a key that is
pinned in
[signature.py](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/BEVO/updater/signature.py).
[ADR-044](../../../docs/architecture/044-sign-bevo-releases.md) gives the
reasons for a team key.

- **What is signed:** the exact bytes of `pi_core_manifest.json`. That file
  holds the sha256 of all three executables, the schema contract, the
  descriptor and `can.json`. The updater checks each of them before it
  activates a release. `reconciliation.json` is not signed. The updater makes
  it on the Pi from the signed schema and the server profile.
- **Where the signature is:** in the GHCR repository of the release, under the
  tag `sig-<sha256 of pi_core_manifest.json>`. The release image does not
  change, so an updater from before this check can still install it.
- **When the updater checks it:** before every `install` and every
  `reconcile`, for `update` and `startup`. The check runs before the
  executables download. The updater keeps the signature in
  `/opt/bevo/core/signatures`, so a later `reconcile` needs no registry.
- **What `check` and `update` print:** `"signature": "valid"`, or the reason
  why the updater does not trust the release. They print it for `keep` too, and
  `keep` leaves the release installed in each case. `startup` does not look for
  the signature of a release that it keeps.

There is no option to skip the check, and the server cannot turn it off. The
check has these limits:

- A signature has no end date. A server can still offer an older signed release.
- A signature shows that the `publish` job on `main` released the files. It does
  not show that the source or the Bazel remote cache is good.
- The updater itself is not signed. The team deploys it over SSH.

### If the updater refuses a release

The installed release does not change, and the car can still run it. `startup`
returns `offline-keep` with the reason. `update` stops with the reason.

| Reason in the message | What to do |
| --------------------- | ---------- |
| It has no signature | Publish the release again with CI, from `main`. |
| Its signature is not valid for a key that this updater trusts | Compare `TRUSTED_KEYS` on the Pi with the CI key. If they agree, do not install the release. Find who published it. |
| The updater could not download its signature | Run `update` again when the network works. |

If the car must run another release now, use the
[admin override](#admin-override).

An unsigned release that is already installed keeps running. But the updater
refuses to `reconcile` it when the server schema changes. `publishd` then keeps
its old plan until you install a signed release.

### Make the key

A maintainer does this one time. Use OpenSSL 3.

1. Create the GitHub environment `release`. Permit only the `main` branch, and
   add required reviewers. Without this limit, any person who can push a
   branch can read the key.
2. Make the key and store it in that environment:

   ```bash
   umask 077
   openssl genpkey -algorithm ed25519 -out bevo-release.pem
   gh secret set BEVO_RELEASE_SIGNING_KEY --env release < bevo-release.pem
   ```

3. Print the public key:

   ```bash
   openssl pkey -in bevo-release.pem -pubout -outform DER | tail -c 32 | od -An -v -tx1 | tr -d ' \n'
   ```

4. Add the 64 hex characters to `TRUSTED_KEYS` in `signature.py`, in a PR.
5. Store a copy of `bevo-release.pem` where only maintainers can read it. Then
   delete the file.

### Change the key

1. Add the new public key to `TRUSTED_KEYS`. Keep the old key there.
2. Deploy the bundle to each Pi. The updater does not update itself.
3. Replace the secret in the `release` environment.
4. Publish from `main`, then run `update` on each Pi.
5. Remove the old key from `TRUSTED_KEYS`, and deploy the bundle again.

If the old key leaked, do not keep it in step 1. Replace it with the new key,
then do steps 2 to 4. Until step 4 is complete, the updater refuses every
install and `reconcile`. The installed release keeps running.

### Start to use signatures on a car

Releases from before this check have no signature. Use this order, so that the
car always has a release that it can install:

1. [Make the key](#make-the-key), and merge its public key to `main`.
2. Publish from `main`. The job fails if it cannot sign the release.
3. Make sure that the server profile lists the new image digest.
4. Keep the old updater on the Pi, and run `update --upgrade`. It can install
   the signed release, because the image format did not change.
5. Deploy the bundle to the Pi in the shop, not at the track. This installs the
   new updater. The deploy command also restarts telemetry, which runs `startup`.
6. Run `update` with the network connected. The result must contain
   `"signature": "valid"`. The Pi now has the signature, so a later `reconcile`
   needs no registry.

Do not deploy a bundle while `TRUSTED_KEYS` is empty. Its updater refuses every
install. Do not delete `/opt/bevo/core` before a signed release exists. The
updater would have no release to install, and telemetry would not start.

## Check and update

```bash
python3 bevo_updater.pyz check --root /opt/bevo/core \
  --server-url https://telemetry.example/schema/profile.json
python3 bevo_updater.pyz update --root /opt/bevo/core \
  --server-url https://telemetry.example/schema/profile.json
```

Remote downloads require HTTPS; HTTP is permitted only on loopback. Private
registry credentials use `BEVO_REGISTRY_USER` / `BEVO_REGISTRY_TOKEN` and are
not stored. Set `BEVO_SERVER_TOKEN` when the server's reverse proxy requires
Bearer authentication. `--repository` explicitly changes the allowed repository;
candidates from other repositories and mutable tags are rejected.

For a server deployed from a clone, run the authority through the
[server's `schema-serve` command](../../telemetry/schema_registry/README.md).
That mode checks the matching metadata in the running ingest and bridge
containers on every request. GitHub does not deploy or synchronize the
server; checking out a branch without rebuilding those images has no effect.

After fetching the descriptor and selecting/downloading a release, the CLI
fetches the profile again immediately before activation (or returning a
`check`/`keep` result). Changed deployment, schema or approved releases abort
the operation with the existing activation intact. This catches changes
during a download; it does not lock the server against later deployments.

The server profile is authoritative and orders approved releases
preferred-first. Automatic catalog profiles request a build matching the deployed
protobuf and CAN definitions. Identical executable metadata is kept; a changed
plan alone is reconciled without a binary download. Manual profiles retain the
compatible-installed-release policy. `--upgrade` selects the first compatible approved release even when
the installed one suffices. Shared numeric paths must preserve names, types,
cardinality, units, enum meanings and array layouts. Additive protobuf fields
may be absent on either side; equal schema hashes are not required.
Incompatible shared definitions are excluded from the uplink while other
shared fields continue. This is an intersection of the actual installed or
selected release and the deployed server, independent of other available
images. Renames at the same numeric path are conservatively excluded;
numbers alone cannot establish unchanged meaning. Enum values must exist
with the same meaning on both sides. Repeated fields retain their full
ordered layout; elements are never renumbered or shifted.

Artemis releases require `projection_version: 2` and
`wire_format: artemis_updates_v1`, covering values and presence together.
Legacy schema fixtures retain version 1. Active BEVO has no Orion fallback.
Older binaries require a prebuilt supported replacement from the approved
GHCR list. The updater never compiles a replacement. No shared measurement,
incompatible root fields, or no usable prebuilt release is an error.

`check` only reports the decision. `update` stages and verifies all three
executables plus their matching schema/audit assets and `reconciliation.json`, then atomically switches
`/opt/bevo/core/current`. Only current and previous managed releases are kept;
there is no persistent image/build cache. Failed validation/download leaves
the active symlink unchanged. No compatible candidate is an error, not an
arbitrary fallback.

When the installed executable release suffices but the server schema has
changed, action `reconcile` stages those same verified executables with a new
plan. It contacts GHCR only if the Pi does not have the signature of the
release. `keep` means both release and plan already
match. Activation identity includes the executable metadata and plan digest;
the previous complete release/plan remains available for rollback. Plans are
validated against both manifests and bound to the exact executable digests.

The updater does not restart running services; output reports `restart_required`.
Set `BEVO_CORE_ROOT=/opt/bevo/core` in the telemetry service environment and
restart at an operator-approved time. The [launcher](../nonhermetic/README.md)
resolves `current` once, so all core processes use the same release. The
separately installed dashboard still uses `BEVO_BIN_DIR`.

`publishd` loads the selected plan once at startup. Run the updater and
coordinate a telemetry restart whenever the authoritative server schema
changes; an already-running publisher does not poll it. CAN acquisition,
IPC consumers and local logging retain the complete producer snapshot.
Only pit-bound publishing projects fields. Missing/invalid plans fail
startup; malformed snapshots are dropped without publishing original bytes.

Artemis projection filters values and explicit presence masks together. Omitted
fields do not become fresh zero observations in native batches. CAN layout
identity is separate from protobuf compatibility; passive decoding cannot prove
that flashed board firmware matches those definitions.

## Startup synchronization

The bootstrap service powers GPS and the cellular modem through the existing
GPIO scripts and configures CAN first. It then runs `startup`, allowing up to
60 seconds for the complete synchronization attempt before resolving the core release and
starting daemons. Configure `/etc/default/bevo-telemetry`:

```bash
BEVO_CORE_ROOT=/opt/bevo/core
BEVO_UPDATER=/absolute/bevo_updater.pyz
BEVO_SERVER_URL=https://telemetry.example/schema/profile.json
BEVO_NETWORK_WAIT_S=60
```

The Pi bundle includes the standalone updater. Keep it and GPIO bootstrap
scripts outside managed executable releases. On network, registry or validation
failure, `startup` verifies the installed executables and their existing plan
before returning `offline-keep`. Missing/damaged activations fail updater verification. If the updater itself
cannot execute, bootstrap pins the pre-existing activation and continues the
normal launcher checks; the publisher still validates its release-bound plan. A
running stack checks every five minutes but never activates or restarts itself;
apply a new release at the next coordinated startup. Explicit admin-pinned
`BEVO_CORE_RELEASE` bypasses automatic startup synchronization.

## Admin override

A manual release directory contains the same four metadata/assets files and
`bin/` executables:

```bash
python3 bevo_updater.pyz override --root /opt/bevo/core --release /mnt/manual-release
python3 bevo_updater.pyz clear-override --root /opt/bevo/core
```

The updater does not check the signature of an override, and it prints a
warning. This is the way to run an unsigned release, for example a branch build
at the track. It needs a shell on the Pi and a local directory. A person with
that access can also replace the updater, so a check here protects nothing. The
server and the release image cannot start an override.

An override persists: automatic checks/updates report it without contacting
server or registry until cleared. Local digests/platform are verified, but
server compatibility selection is explicitly bypassed; the admin owns that
decision. For a projection-capable release the override creates an explicit
identity plan against its own schema, preserving all its defined fields.
This deliberately bypasses the server comparison. Clearing does not change
installed/running executables. The next
update checks compatibility, and it refuses to `reconcile` an unsigned release. A retained previous release can be the manual
rollback source.

`BEVO_CORE_RELEASE=/absolute/installed-release` directly pins
the launcher, taking precedence over `BEVO_CORE_ROOT`; that directory still
requires a validated release plan. Explicit overrides are
not automatic fallbacks and do not make incompatible schemas compatible.

## Local regression tests

Telemetry CI runs the deployed-container test. To run the same check locally, start Docker and use:

```bash
bazel test --config=local //apps/BEVO/updater:docker_updater_test --test_output=errors
```

The test loads the Bazel-built images and starts actual ingest and
bridge processes with isolated Kafka, MQTT and PostgreSQL. The database starts with an older additive storage fixture built by the normal
generator, then preparation applies the selected release artifacts. It checks that the authority
reads the running images, the standalone updater activates a matching plan
with unchanged core executables, and a repeated update keeps that release.
Stopping the bridge must produce HTTP 503 and preserve the activation;
restarting it must restore successful checks. The test removes its own
containers/network and uses temporary database/install state. It does not
reuse the normal stack's volumes, publish to GHCR or exercise sensor delivery.
Its initial core files come from the locally built release layers; the
separate live-server test covers actual registry downloads.
Both live-state targets always execute when selected; Bazel cannot reuse a
previous passing test result instead of checking the current Docker/server state.

The package test runs an actual loopback HTTP authority and the standalone
updater archive, verifies plan activation from the server's schema and
preserves the old installation on HTTP 503. It never needs a Pi or registry.

For the real deployed server and GHCR path, use the opt-in
`//apps/BEVO/updater:live_server_test` target described in the
[authority runbook](../../telemetry/schema_registry/README.md#update-sequence-and-live-verification).
It installs into a temporary root and verifies a second update keeps the
release. It accepts catalog deployments with additional schema consumers.
It requires an approved, signed GHCR digest and actual server URL;
private services also require credentials. A Pi is needed only for executing
the ARM daemons and checking hardware, not for this copy/activation test.

```bash
bazel test --config=local //apps/BEVO/updater:updater_test //apps/BEVO/updater:package_test
```

The updater tests sign their releases with the throwaway key in
[testing.py](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/BEVO/updater/testing.py).
No updater for the Pi trusts that key. The tests refuse a release with no
signature, with the signature of another key, and with the signature of another
release. They compare `signature.py` with the test vectors of RFC 8032 and with
a signature from OpenSSL. The package test also runs the shipped archive and
requires it to refuse a release that the throwaway key signed.

The updater tests inject registry responses and download, staging-write and
activation failures. They require the active release to remain intact and a
failed activation to be retryable. The package test reads the Bazel-built OCI
layout directly from runfiles; it never pulls/pushes an image or contacts GHCR.
It also reconciles that current car release against a changed server field,
requiring only the affected numeric path to be excluded while the installed
producer schema stays unchanged.
All installation roots are temporary. These tests run in normal presubmit
and postsubmit without credentials, Docker or a Pi. Real GHCR authentication
and running the ARM executables remain a manual deployment check.

The Docker updater test also prepares additive Timescale storage, preserves an
existing row, sends zero/false through MQTT → Kafka → the actual writer, and
runs the pool-storage correctness cases against its disposable database.
