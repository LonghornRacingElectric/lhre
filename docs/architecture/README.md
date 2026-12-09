# Architecture Decision Records

Numbered, dated records of the decisions that shape this repo — the ones a
new member would otherwise ask "why are we doing it this weird way?" about,
three years after everyone who made the decision graduated.

## Index

| ADR | Decision | Status |
| --- | -------- | ------ |
| [001](001-monorepo.md) | One monorepo; `main` is always the current car | Accepted |
| [002](002-bazel.md) | Bazel with hermetic toolchains, not CMake | Accepted |
| [003](003-lhal.md) | App code depends on LHAL interfaces, never ST HAL | Accepted |
| [004](004-docs-next-to-code.md) | Docs live next to code, published as one site | Accepted |
| [005](005-telemetry-in-monorepo.md) | Telemetry migrates into this repo, Rust via rules_rust | Accepted |
| [006](006-pi-binary-deploys.md) | The Pi gets static binary bundles, not the repo | Accepted |
| [007](007-can-schema-in-repo.md) | CAN schema source in-repo; generated files never checked in | Accepted |
| [008](008-can-spec-pipeline.md) | One CAN spec in textproto; all derived artifacts generated | Accepted; ADR-026 replaces rate tiers |
| [009](009-autonomy-outside-bazel.md) | Autonomy (ROS 2) builds with colcon, outside Bazel | Accepted |
| [010](010-telemetry-stack-in-bazel.md) | Telemetry server stack builds in Bazel, its tests run beside Docker | Superseded by ADR-011 |
| [011](011-bazel-owned-telemetry-images.md) | Bazel owns every telemetry stack image; Compose only runs loaded tags | Accepted |
| [012](012-simulation-outside-bazel.md) | Simulation runs BobSim in Docker, outside Bazel | Accepted. ADR-015 replaces its study layout line. |
| [013](013-driveday-viewer-outside-bazel.md) | The drive day viewer is a local Next.js app, outside Bazel | Superseded |
| [014](014-deployed-telemetry-schema.md) | Generate server artifacts while preserving the deployed telemetry schema | Accepted |
| [015](015-study-layout.md) | A study is a README, a study.yml and a run.py | Accepted |
| [016](016-fmu-artifact-boundary.md) | Identified full-vehicle FMU artifact for autonomy | Accepted |
| [017](017-tests-gate-merges.md) | Tests and linters gate merges; reviews check intent | Accepted |
| [018](018-windows-shell-free.md) | Windows builds are shell-free; no MSYS2 or Git Bash | Accepted |
| [019](019-hil-job-service.md) | PM2 dashboard and restricted SSH runner for HIL jobs | Accepted |
| [020](020-cpp-node-packages.md) | On-car autonomy nodes are C++ cores in component shells, one package per node | Accepted |
| [021](021-schema-release-metadata.md) | Generate schema compatibility metadata without changing telemetry transport | Accepted |
| [022](022-bevo-release-intersection.md) | BEVO projects its installed release against the authoritative deployed server | Accepted; extends ADR-021 |
| [023](023-running-server-schema-authority.md) | Read the authoritative schema from matching running server images | Accepted |
| [024](024-frequency-pool-telemetry.md) | Generated Timescale frequency pools, session/time identity, explicit additive schema updates | Superseded by ADR-025 |
| [025](025-artemis-storage-scope.md) | Preserve Orion; scope frequency pools to Artemis; retire old-car runtime paths | Accepted |
| [026](026-explicit-native-rates.md) | CAN timing uses explicit native rates instead of tiers | Accepted |
| [027](027-per-car-signal-catalogs.md) | Immutable per-car signal catalogs with explicit current selection | Accepted |
| [028](028-artemis-query-gateway.md) | Current Artemis catalog and session/time query gateway; preserve Orion legacy paths | Accepted |
| [029](029-artemis-native-observations.md) | Fresh Artemis observations, explicit presence and nanosecond receipt identity | Accepted |
| [030](030-coordinated-schema-releases.md) | Coordinate server schema releases and BEVO startup updates | Accepted |
| [031](031-shared-query-gateway.md) | Shared Artemis queries, Kafka live coverage and disposable Arrow caches | Accepted |
| [033](033-vcu-sil-fmu-host.md) | VCU SIL steps the firmware as a library beside a car-model FMU | Accepted |
| [035](035-hil-ci-runner.md) | The autonomy CI job runs on a self-hosted runner on hil | Accepted |
| [036](036-foxglove-only-viewer.md) | Foxglove is the autonomy stack's only viewer | Accepted |
| [037](037-merge-queue.md) | PRs merge through GitHub's merge queue | Accepted |

## ADRs vs. READMEs

Both exist, on purpose, and they don't overlap:

- **READMEs** (next to the code) are *living how-to docs*: what a directory
  is, how to use its targets, current gotchas. They're rewritten freely as
  the code changes.
- **ADRs** are *decision records*: the context at the time, the options on
  the table, why one won. They are **immutable** — when a decision changes,
  don't edit the old ADR; write a new one and mark the old one
  `Superseded by ADR-NNN`. The old record stays, because "what did we
  believe then, and what changed" is exactly the information turnover
  destroys.

Where a decision already has a long-form why page (e.g.
[build-system.md](../build-system.md)), the ADR stays short and links to it
— the ADR is the durable index entry, not a duplicate.

## When to write one

Write an ADR for decisions that bind the whole repo or outlive one board:
repo layout, build system, a new abstraction layer or enforcement rule, a
convention everyone must follow. Don't write one for local implementation
choices — those belong in the adjacent README or a comment.

## Format

Create `docs/architecture/NNN-short-slug.md` (next free number), add it to
the index above, and follow this skeleton:

```markdown
# ADR-NNN: Title stating the decision

- **Status:** Accepted | Superseded by [ADR-MMM](MMM-slug.md)
- **Date:** YYYY-MM

## Context

The problem and the constraints, as they were at the time.

## Decision

What was decided, stated plainly.

## Alternatives considered

Each option that was on the table, and why it lost.

## Consequences

What this makes easy, what it costs, what it commits us to.
```
