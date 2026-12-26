# CI workflows

The unified `ci.yml` checks pull requests, merge queue runs, pushes to `main`
and `vms/telemetry-pdr`, weekly and manual runs. `All checks passed` aggregates
the path-gated jobs. PR, merge queue and push checks never publish artifacts
([ADR-037](architecture/037-merge-queue.md)).

## Autonomy CI image

`autonomy-image.yml` builds the image that the autonomy jobs in `ci.yml`
run in. It pushes the image to GHCR from `main`, every week and by hand,
and it gates no merge. A PR moves the digest that `ci.yml` pins
([tools/ci/autonomy_image](../tools/ci/autonomy_image/README.md),
[ADR-039](architecture/039-autonomy-ci-image.md)).

## Ready-made Lite FMU

`ready-lite-fmu.yml` builds the Lite FMU of our car for Intel and ARM Linux
when a build input changes on `main`. It gates no merge. It adds the files to
the `lite-fmu` release, but only after a person makes that release. A PR run
builds and checks the FMU and shares nothing
([how it works](../simulation/docs/fmu.md#ready-made-lite-fmu)).

## Deployment releases

Publication requires an explicit **Run workflow → publish** selection. After
verification, that manual run publishes the Bazel-built ARM64 BEVO core and a
matching server contract bundle. Generated artifacts come from the tested revision, including
executable-only fixes; publication is not conditional on a schema-hash change.
The Telemetry job checks wire compatibility against the PR base, the merge
group's parent commit in the merge queue, or the previous push revision.

The bundle binds the source revision, protobuf descriptor/semantic manifest,
CAN definitions, storage contract, generated additive SQL, wire lock and BEVO
image digest. Both artifacts get `sha-COMMIT` tags. The deployment channel moves
only after publication, only for the configured branch, and only when that
commit is still its head. Publication jobs serialize channel promotion. The
server resolves discovery tags to immutable digests before using them.

An operator publishes a reviewed revision using **CI → Run workflow →
publish**, or:

```bash
gh workflow run ci.yml --ref YOUR_BRANCH -f publish=true
```

`TELEMETRY_DEPLOY_BRANCH` is a repository variable, defaulting to
`main`. Only manual publication on that branch can promote the
deployment channel. Manual publication elsewhere creates immutable releases
without admitting them to automatic server discovery.
GHCR uploads require `packages: write`; all verification jobs retain read-only
permissions. Registry credentials use `GITHUB_TOKEN` and are removed after the
job. Existing organization packages must grant this repository Actions access.

Publication does not deploy server software or migrate a database. The
[server catalog](../apps/telemetry/schema_registry/README.md) caches verified
metadata. The selected release is prepared during operator deployment; only
matching running consumers and applied storage become authoritative. BEVO then
selects its release at coordinated startup after modem/network initialization.

The Telemetry job builds and smoke-tests images. It then runs these checks
with disposable Docker services and no deployment credentials:

- Actual VCU firmware frames through Rust BEVO, MQTT, Kafka, Timescale and logger CSVs.
- Query gateway history, live data and Grafana panels.
- Schema routing to accepted and quarantine topics.
- Fault and board-health events through Kafka.
- Additive storage preparation, updater reconciliation and recovery after consumer failure.

The native BEVO and gateway checks each use a fresh stack. The other Docker
tests run sequentially. Each selected run executes the service-backed tests.
Authenticated GHCR downloads and release publication remain manual.

The additional deployment integration suite requires the configured server
secrets. Missing secrets fail trusted runs. Forks and Dependabot skip only
that suite after the secret-free checks complete.
