# ADR-042: Deploy an Artemis schema union at Pi startup

- **Status:** Accepted
- **Date:** 2026-12

## Context

One Artemis server receives data from one BEVO Pi. The car can use firmware
from a branch. The server currently builds its schema from a checkout, and
its catalog prefers a BEVO build with that checkout's CAN definitions.

## Decision

Keep the server code and enrollment policy on main. CI builds a schema
union from verified branch inputs and publishes the server images by digest.
The producer keeps its CAN definitions. The server retains existing field
numbers, definitions, and storage pools.

The server stages a release before activation. The Pi requests activation
at telemetry startup. The server verifies the running consumers before it
advertises the new schema. The Pi then activates its verified projection.
Treat the release catalog and its running deployment as separate states.

## Alternatives considered

A branch-specific server build couples an operator's checkout to a car's
firmware. A runtime descriptor alone leaves generated consumers and storage
models with incompatible definitions.

## Consequences

Branch enrollment and conflicts can be reviewed in a pull request. Startup
is the coordination point for deployments and recovery. A second concurrent
producer requires a separate decision about producer identity and storage.
See the [schema union runbook](../../apps/telemetry/schema_registry/README.md).
