# ADR-040: simulation/beamng is a GPL-3.0 folder inside the MIT monorepo

- **Status:** Accepted
- **Date:** 2026-12

## Context

lhre is MIT. BobSim, our vehicle dynamics runtime, is GPL-3.0. Until now
the rule was strict: lhre code imports BobSim and never copies it
([bobsim-boundary](../../simulation/docs/skills/bobsim-boundary/SKILL.md)).

We want a BeamNG model of Orion, generated from `vehicle/vehicle.yml`. The
generator needs BobSim's knowledge in a form that BeamNG can use. Examples
are the damper curve resolver, the aero map lookup and the use of the
PAC2002 tire data. The damper curves are a direct import. The aero lookup
follows BobSim's bilinear map with edge clipping, rewritten to put the
loads on BeamNG nodes. Such a rewrite can be a derived work of GPL code.
The generator also reads the tire `.tir` files and writes friction numbers
derived from them into the mod.

## Decision

1. `simulation/beamng/` is licensed GPL-3.0. Its own `LICENSE` file holds
   the GPL-3.0 text, and its README says so at the top.
2. Code in `simulation/beamng/` may import, use or adapt BobSim and BobLib
   code. Adapted code keeps the notices of its source.
3. MIT code anywhere else in lhre must not import from
   `simulation/beamng/`. A test in `simulation/beamng/tests/` checks this.
4. Numbers derived from the tire `.tir` data may go into the generated
   mod for now. The repo-wide licence of the tire data is a separate
   question for its owners. This ADR does not settle it.

## Alternatives considered

- **A separate GPL repo for the BeamNG model.** This gives the cleanest
  licence line. But the generator reads `vehicle/vehicle.yml`, the
  autonomy vehicle file and the part meshes on every run. A second repo
  needs a pin to lhre and a second CI. The model then drifts from the car.
- **Keep the folder MIT and only import BobSim.** This works for the
  damper curves. It does not work for logic that must change shape for
  BeamNG, such as the aero split onto nodes. Every such case needs a BobSim
  change first, and BobSim has no use for BeamNG code.

## Consequences

- One folder in the monorepo has a different licence. A contributor must
  read the folder README before copying code out of it. The root
  `LICENSE` does not cover this folder.
- The MIT code stays MIT, because nothing outside the folder imports it.
  The test fails the build if that changes.
- The folder runs on the host next to the game, not in the simulation
  container. Its unit tests run in `make unit` with the rest.
- If the tire data licence changes, the generator may have to stop
  writing numbers derived from the `.tir` data into the mod. The README
  names this risk.
