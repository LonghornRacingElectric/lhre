---
name: run-bobsim-target
description: Run a BobSim make target (standard evaluation, envelope, lap sim, sweep) from simulation/ in Docker. Use when someone asks for a GGV, YMD, lap time, steady-state or transient result.
---

# Run a BobSim target

## Procedure

1. From `simulation/`, list the targets:

   ```bash
   make bobsim T=help
   ```

2. Pick the target. See the tier table in [bobsim.md](../../bobsim.md#tiers).
   The GGV, YMD and lap targets do not run on our car yet. See
   [The Lite tier](../../bobsim.md#the-lite-tier).
3. Run the target on our car:

   ```bash
   make car T=<target>
   ```

   `make car` hands BobSim `vehicle/vehicle.yml` and an output folder
   under `out/car/<target>/`, so `bobsim/` is never written. See
   [bobsim.md](../../bobsim.md#run-a-bobsim-target-on-our-car). Run a
   long target in the background. To run a
   candidate copy, add `VEHICLE=out/<name>/vehicle.yml`. See
   [bobsim.md](../../bobsim.md#run-a-bobsim-target-on-a-candidate).
4. For FourPost, check the outputs. For a candidate, add the same
   `VEHICLE` as in step 3:

   ```bash
   make four-post-acceptance T=standard-eval-four-post
   make four-post-acceptance T=standard-eval-four-post VEHICLE=out/<name>/vehicle.yml
   ```

   Report each `UNAVAILABLE` check with the result. It is not a pass.
5. Find the outputs in `out/car/<target>/`, or `out/car/<target>--<name>/`
   for a candidate. The metrics are in `generated_results/`. Lap, envelope
   and optimization results keep their BobSim path, for example
   `bobsim/optimization/results/`. A CSV file of 1 MiB or more is not copied.
   Find it under `.bobsim/` in that output folder. `identity.json` names the
   commits, the vehicle sha256 and the image. Do not commit them.

## Limits

- `make bobsim T=<target>` runs BobSim's own car, not ours. Use it only
  for BobSim's car. Tell the user which car gave a result.
- `make car` fails if `bobsim/` has local changes. Commit or discard
  them first.
- `make car` fails the targets that write into `bobsim/`, such as
  `shark-overlay`. See the list in
  [bobsim.md](../../bobsim.md#run-a-bobsim-target-on-our-car). Run such a
  target with `make bobsim`, and say that it used BobSim's car.
- Say which BobSim SHA gave the result. For `make car`, it is in
  `identity.json`. For `make bobsim`, get it with
  `git -C bobsim rev-parse HEAD`.
