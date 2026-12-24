# Labelled drives for perception

`python -m beamng.drives` drives Orion through a cone course in BeamNG.tech
and records what its sensors would see. Each drive is a ROS 2 bag with a
label for each cone in each image. The perception code can then be scored
against the truth in lights that we cannot order at the track, such as a
low sun ahead.

The format of a drive, the check and the scorer are in
[Tools for labelled drives](../../../autonomy/testing/tools/drives/README.md).
They have the MIT licence and need no game. This folder has the GPL-3.0
licence, as the rest of `simulation/beamng`
([ADR-040](../../../docs/architecture/040-gpl-beamng-folder.md)). It imports
from the autonomy tree by file path. The autonomy tree never imports from
here.

Drives never go in git, because they are large and show game assets.

## Record

You need BeamNG.tech 0.40.6 with its licence, BeamNGpy 1.37, `zstandard` and
the mod from `python -m beamng.generator` in the user folder. Obey the lock
rules in [BeamNG.tech backend](../README.md#beamngtech-backend).

Run these from `simulation/`:

```bash
python -m beamng.drives noon --plan                  # print the plan, needs no game
python -m beamng.drives noon --home <game> --user <user folder> --out <folder>
python -m beamng.drives beamng/drives/scenarios --out <folder>   # the whole set
```

| Option | Default | Use |
| ------ | ------- | --- |
| `--out` | `out/beamng/drives` | The folder for the drives |
| `--min-free-gb` | 10 | Do not start a drive that would leave less than this on the disk, in GB |
| `--port` | 25252 | The BeamNG.tech port |
| `--no-launch` | off | Connect to a running game and never start one |
| `--quit` | off | Close the game at the end |

A game that this command starts has no window. A drive of 12 s takes about
6 minutes and 1 GB. A folder without `drive.json` is a recording that did
not finish. Delete it before you record that scenario again.

Then run [`check.py`](../../../autonomy/testing/tools/drives/README.md#check-a-drive)
on the drive and look at the pictures.

## Scenarios

A scenario is a small YAML file in `scenarios/`:

| Key | Meaning |
| --- | ------- |
| `course` | `file` (a course of [Cone courses](../README.md#cone-courses)), `level` and `area`. All cones must stand |
| `drive` | Limits for the [human-like driver](../humandriver/README.md): `lateral_mps2`, `accel_mps2`, `brake_mps2`, `top_mps`. Or `inputs`, with rows of time in s, steering from -1 (left) to 1, throttle and brake |
| `start_m` | How far before the start line the car starts. Default 0 |
| `still_s`, `moving_s` | The time before the car moves and after. Defaults 1 and 11 |
| `light` | `name`, `clouds` (`clear` or `overcast`) and the sun |
| `exposure` | `auto` (the default) or the game's `manual_exposure` as a number |
| `seed` | The seed of the sensor noise. Default 1 |

Give the sun as `sun_elevation_deg` with `sun_bearing_deg`, from the heading
of the car at the start: 0 is ahead, 90 is left, 180 is behind. You can also
use `sun_azimuth_deg`, a compass direction. Or give `time`, for example
`2027-04-17T09:30-05:00`, for the sun over Austin at that time.

The driver can pass `top_mps` by about 1.5 m/s after a hard start. The bag
has the true speed.

## How it works

The game is paused, and the recorder moves it in steps of 10 ms. So the time
of each picture is exact. A drive with the same scenario gives the same
poses. The pixels can differ a little.

- **Truth.** `lua/vehicle/extensions/lhr_orion/truthlog.lua` logs eight
  chassis nodes and the wheel speeds every 5 ms. `motion.py` fits a rigid
  body to the nodes, to within 0.03 mm. The solver rings at up to 1000 Hz, so
  the log has mean velocities and not single samples.
- **Cameras.** Each camera is a static camera that the recorder puts at the
  true mount before each picture. A camera that the game attaches to the car
  is late by an unknown time.
- **Exposure.** The game's cameras copy the exposure of the main view. The
  recorder puts the main view at the left camera, so the exposure follows
  what the ZED 2i would see.
- **LiDAR.** The game's own LiDAR gives no time for each point. `sweep.py`
  takes a ring of six depth pictures every 20 ms. It puts the beam table of
  [lhr_lidar_sim](../../../autonomy/ros2/src/lhr_lidar_sim/README.md) in
  them, with each beam at its own time and place. It adds the range noise of
  `vehicle/autonomy.yml`.
- **IMU and wheels.** `motion.py` computes the ideal readings from the
  truth. The noise models of
  [lhr_sim_fmu](../../../autonomy/ros2/src/lhr_sim_fmu/README.md) add the
  noise. The game's own IMU does not agree with the motion of the car.
- **Labels.** `boxes.py` computes the depth of each cone at each pixel and
  compares it with the depth picture. A pixel shows the cone when the two
  agree to 30 mm.

All mounts, the image size and the noise come from `vehicle/`.

## Differences from the real sensors

- The repo has no measured ZED 2i calibration. The cameras use the ideal
  pinhole of `vehicle/autonomy.yml` with an assumed field of view of 110 deg.
- The dash of the car shows the words "NO TEXTURE" in a game with no window.
  No cone appears in that part of the image.
- The images have no lens blur, no motion blur, no noise and no rolling
  shutter.
- The exposure is always settled, because the game waits. The real camera
  needs time after a change of light.
- The game's cones, paint and light are not measured. Do not tune the color
  thresholds on them. Do not tune the cones to the thresholds.
- The images come at 25 Hz.
- The clouds have intensity 0 and tag 0. The points have no error from rain,
  dust or shiny surfaces.
- A beam reads a depth picture that is up to 10 ms from its own time. At 11 to
  15 m/s, the points on the edges of a cone are 26 mm too far out on average.
  The points on the middle of a cone have no such error.
- The IMU readings pass through a filter of 10 ms (`/livox/imu`) or 15 ms
  (`/lhr/imu/data`), which gives a delay of 5 ms or 8 ms. There is no bias.
- `/lhr/vehicle/odom` is the truth and not the output of the estimator.
- The seat is empty.

## Tests

`beamng/tests/test_beamng_drives.py` runs in `make unit`. It uses synthetic
depth and motion, and needs no game.
