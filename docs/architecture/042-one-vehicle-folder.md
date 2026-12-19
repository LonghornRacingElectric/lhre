# ADR-042: Autonomy reads the car from vehicle/, in two files

- **Status:** Accepted
- **Date:** 2026-12

## Context

[ADR-012](012-simulation-outside-bazel.md) made `vehicle/` the one place
for vehicle numbers. Autonomy kept its own copy in
`autonomy/ros2/src/lhr_vehicle/config/vehicle.yaml`, and ADR-012 called the
move a follow-up.

On 2026-12-15 the copy agreed with `vehicle/vehicle.yml` to rounding on the
wheelbase, track, wheel radius, sprung mass and sprung inertia. The wheel
mass did not agree. Autonomy used 8.5 kg on each wheel. `vehicle.yml` gives
9.03 kg on each front wheel and 8.30 kg on each rear wheel, as the sum of
the unsprung mass and the link masses. The two files also use different
origins: autonomy's `base_link` is the rear axle, and `vehicle.yml` puts
x = 0 at the front axle.

Most of the autonomy file has no place in `vehicle.yml`: the body box, wheel
width, steering limits, speed limit, brake requirements and sensor mounts.
`vehicle/bundle.yml` records the SHA-256 of `vehicle.yml`, and the FMU is
built from it. A change to `vehicle.yml` needs a new `bundle_id` and an FMU
rebuild.

## Decision

- `vehicle/autonomy.yml` holds the numbers that only autonomy uses. Its
  schema is `lhr.vehicle.v2`. It is not a bundle member.
- `lhr_vehicle`'s Python and C++ loaders read `autonomy.yml` and the
  `vehicle.yml` in the same folder. They take the wheelbase, track, wheel
  radius, sprung mass, sprung inertia and each axle's wheel mass from
  `vehicle.yml`. `autonomy.yml` does not repeat them.
- The loaders convert the frame: the wheelbase is the front wheel centre x
  minus the rear one, and the track is twice the front wheel centre y. They
  refuse a file whose front and rear track or wheel radius differ by more
  than 1 mm.
- The package installs both files into its `share/lhr_vehicle/config/`
  folder. CMake finds them in the checkout, or at `/opt/lhr/vehicle` in the
  dev container.
- `vehicle_sha256()` covers both files.
- A change to `vehicle/autonomy.yml` alone does not run the BobSim jobs in
  CI.

## Alternatives considered

- **One file, with an `autonomy:` section in `vehicle.yml`.** Every edit to
  a sensor mount would change the bundle id and force an FMU rebuild. BobSim
  would also carry keys that it does not read.
- **Keep the copy and test that it agrees** (lhre #526). The copy stays, so
  two files hold the same number. The test only says when they differ.
- **Move the autonomy file to `vehicle/` and keep its own wheelbase and
  masses.** This moves the copy but does not remove it.

## Consequences

- An edit to a wheel centre, wheel radius or mass in `vehicle.yml` changes
  the autonomy car. The committed Gazebo models then fail `lhr_gazebo`'s
  staleness test until someone regenerates them.
- The Gazebo model's wheels changed from 8.5 kg to 9.03 kg front and
  8.30 kg rear, and the chassis from 160.6 kg to 160.64 kg.
- `lhr_vehicle` needs the repo's `vehicle/` folder at build time. A build
  of `autonomy/` alone, without the rest of the repo, fails in CMake with a
  message that names the missing files.
