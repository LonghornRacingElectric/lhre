# Human-like driver

`humandriver/` drives Orion around the showcase course on BeamNG.tech as a
person drives, not as a servo. We made it for the 2026-12 promo video, where
it was "driver B". The driver before it steered like a servo: 20 handwheel
reversals per second, with a handwheel rate p95 at the 900 deg/s limit. On
video, that looked like a robot.

The driver is a vehicle Lua extension. A Python runner places the course,
puts the car on the line, starts the driver and steps the paused game until
the laps are done. The [camera rig](../cams/README.md) drives the same take
again and films it.

## What is here

| Path | What it does |
| ---- | ------------ |
| `beamng/lua/vehicle/extensions/lhr_orion/humandriver.lua` | The driver. It runs in each physics step and writes a 100 Hz log |
| `cli.py` | `python -m beamng.humandriver`: the runner. It saves the log and a summary |
| `take.py` | The game side of a take: setup, start, run to the end, fetch the log |
| `showcase.py` | The course data, the speed profile, the slide zones and the line smoothing |
| `metrics.py` | `python -m beamng.humandriver.metrics`: scores a log against the driver targets |
| `benchmark.py` | `python -m beamng.humandriver.benchmark`: handwheel statistics of the real driver and of logs, at 20 Hz |
| `data/` | The showcase course, its racing line, the lot frame and the driver gains |

## Requirements

- BeamNG.tech 0.40.6 and BeamNGpy 1.37, as for the
  [BeamNG.tech backend](../README.md#beamngtech-backend). BeamNG.tech needs
  its own licence.
- The mod in the user folder of the game. Run
  `python -m beamng.generator --out <user folder>/current/mods/unpacked/lhr_orion`
  (see [Generate the mod](../README.md#generate-the-mod)). The generator
  copies every Lua file under `beamng/lua/`, so the driver comes with the
  mod. The course extension and the cone shapes come with it too
  (`python -m beamng.mesh cones`, see [Cone courses](../README.md#cone-courses)).
- Python 3.11 or newer with `numpy` and `PyYAML`.

## Run a take

From `simulation/`, with BeamNG.tech running on port 25252 or with `--home`
and `--user` so that the command starts it:

```bash
python -m beamng.humandriver --port 25252 --tag take
python -m beamng.humandriver.metrics out/beamng/humandriver/take.csv
```

The defaults give the final showcase take: 3 laps, the `showcase` slide set,
the room clip and room push, a 6.0 m/s2 braking limit, the gains in
`data/showcase_gains.json`, visual cones and a 2.5 s settle. The command
writes:

- `out/beamng/humandriver/<tag>.csv`: the driver's log, byte for byte as the
  game wrote it. Its md5 is the take's md5 on every OS.
- `out/beamng/humandriver/<tag>.json`: the end state, the lap times, the game's
  cone hits, `cone_check` (the number of visual cones and the worst cone
  height above the ground, in m), the speed profile limits and
  `k_smooth_m`, the profile lap time, the gains, the `csv_md5` and the
  arguments.

The exit code is 0 when the driver finished its laps and the game gave back
its log. It is 1 when the driver stopped early (`lost`, `spin`, `timeout`,
`stalled`, `stopped` or `failed`) or when the log is empty. It is 2 when no
game answered. `--dry-run` prints the line, the profile lap time and the
start pose with no game. `--help` lists the options. The speed profile
options (`--ay`, `--ax`, `--brake`, `--vmax`) are in m/s2 and m/s.

The driver writes its log only when its run ends. So if the runner ends the
take first, at `--time-limit-s` or after a stall, it stops the driver and
waits for the log. It saves that part of the take, with the state `stopped`
or `stalled`. A take that ended on its own keeps its end state and its log.
The runner also gives `--time-limit-s` to the driver as the gain
`time_limit_s`. The driver counts it from its own start, after the setup,
so the runner's limit comes first.

`metrics` reads the summary JSON next to each CSV. It finds the braking zones
with the take's speed profile limits and curvature smoothing (`k_smooth_m`).
Without them in the summary, it uses the runner's defaults. It prints one JSON
line for each log, with a `pass` block for the targets in [Targets](#targets).
A log with no drive-phase rows, from a driver that stopped before the launch,
gets an `error` and `"pass": {"drove": false}`. The other logs are still
scored.

## How it drives

- **Steering.** The feedforward is the mean curvature of the line from 0.05 s
  to 0.40 s ahead. The rack ratio (4.0) and the understeer gradient (17 deg/g)
  turn it into a handwheel angle. The line error and the course-angle error
  come back slowly: 3.5 rad/s (about 0.55 Hz), damping 1.0 and a slow
  integral. There is no yaw-rate loop, so nothing fast can chatter. The hands
  are a second-order filter (2.8 Hz, damping 0.8) with a 400 deg/s rate limit.
- **Catches.** The counter-steer is the sideslip past what a gripping car has
  in this corner: the kinematic sideslip less 0.55 deg for each m/s2 of
  lateral acceleration. It adds to the normal steering at a gain of 1 on the
  road wheels, with a little damping from the sideslip rate. So the front
  keeps its slip angle as the rear steps out, as a driver steers where the car
  goes. In a catch the hand filter goes to 4 Hz and the rate limit to
  900 deg/s. The hands stay in catch mode for about 0.5 s after the slide, and
  the counter-steer releases with a 0.12 s lag, so the car does not swing
  after a catch.
- **Pedals.** One planned acceleration comes from the speed profile ahead.
  This car regenerates about 3 m/s2 off the throttle, so a lift is the first
  brake. The brake comes on only past 3.8 m/s2 of planned deceleration. It
  stays on as one squeeze until the plan is above 2.4 m/s2, and it has dwell
  times. The driver has one right foot: the brake waits for the throttle to
  come up, and the throttle waits for the brake. Both pedals go through a foot
  filter (2.0 Hz and 2.5 Hz).
- **Throttle limits.** All the limits set one cap. The cap drops at once,
  holds for 0.25 s and then rises at 0.8 per second, but only when the limit
  clears it by 0.06. So the throttle lifts and rolls back on, and it never
  flutters. The limits are:
    1. A rear friction circle, `1 - 0.85 (ay / 9)^2`. Its ay is the larger of
       the lateral acceleration that the line asks for in the next 0.5 s and
       the acceleration that the car has now. So the throttle rolls in as the
       corner opens.
    2. Wheelspin: the throttle now, less a part of the rear slip past 0.08.
       It never goes below 0.25.
    3. The sideslip and the sideslip rate toward the outside of the turn:
       3 deg and 10 deg/s, more in a slide zone.
- **Brake.** The brake has a ceiling of 0.22, just under the front lock. The
  fronts of the drive-day car lock, and then the car cannot steer. A slow trim
  lowers the ceiling if a front wheel slips. The driver looks 0.35 s ahead for
  the speed and 0.6 s ahead for the plan, so it brakes earlier, not harder.
- **Exit slides.** In a slide zone the friction circle opens and the slip
  target goes to 0.3. The throttle squeezes on over 0.6 s and then holds the
  zone's target sideslip with sideslip and sideslip-rate feedback. It eases off
  if the car runs wide of its aim.
- **Start.** The car settles on the parking brake for 2.5 s with the wheel
  straight. Then a progressive launch holds the throttle under
  0.42 + 0.035 per m/s up to 8 m/s, as a driver feeds in the power from rest.
  The log column `phase` is 0 in the settle and 1 after it. Lap 1 counts from
  the launch.

The driver skips the RTD (ready to drive) sequence of the car. Every gain has
a default in the Lua. A gains file overrides some of them by name, for
example `{"kb": 0.010}`. `--gains` merges a JSON object over the file.

## The showcase course

The course is on the asphalt drag block of `hirochi_raceway`, in a lot frame
(u, v in m) of its own. `data/` holds 77 KB of text:

| File | What it holds |
| ---- | ------------- |
| `showcase.yaml` | The course: 238 cones in the fssim format with `lhr_cones`, in the lot frame. `python -m beamng.course` reads it |
| `showcase_line.csv` | The racing line: 806 points 0.5 m apart, in the lot frame, with the curvature (1/m) and the course section of each point |
| `showcase_lot.json` | The angle (rad) and the origin (m) that put the lot frame in the level, and the outline of the paved lot |
| `showcase_gains.json` | The driver gains of the final take |

Design scripts outside the repo made the course and the line for the video.
The files here are lossless text copies of that design's `showcase5.yaml`,
`line5.npy`, `frame.npz` and `gains/s1.json`. The section of each line point
is the section of the nearest design point. The design's other columns are
not here, because nothing reads them. A test checks that the defaults give
the line and the profile of the final take.

The slide zones come from `SLIDE_SETS` in `showcase.py`. Each zone names a
section, the part of the section from `lo` to `hi` (fractions along it), the
mode, the target sideslip `beta` in deg, the speed allowance `vsc` over the
profile, the margin `cut` in m/s past which the throttle closes, and the aim
offset `bias` in m. Add a set to try other slides.

## Results

The final take ran on black-ridge (AMD Ryzen 9 5950X, Windows 10) on
2026-12-17. Two runs in parallel gave the same log, md5
`f203b65623446c7fdb3013dcb6035d07`. The mod was the full-mesh render build of
that day, config `drive_day_1208`.

| Check | Final take |
| ----- | ---------- |
| Laps | 42.49 s, 40.92 s, 40.98 s. The lap ends are at 45.00 s, 85.92 s and 126.88 s of the log |
| Cones | 0 hits. The closest cone is 0.26 m from the car's footprint. All 238 cones are on the ground |
| Slide peaks: S1 exit, keyhole, N1 | 19.8 deg to 19.9 deg, 19.2 deg to 20.0 deg, 22.0 deg to 27.8 deg |
| Speed | 35 km/h on average, 66 km/h at the top |
| Brake | 17 applications, no pumps, at most 0.22 |

### Against the real driver

`python -m beamng.humandriver.benchmark --real-dir <folder> out/beamng/humandriver/take.csv`
compares the handwheel with the real driver's. The real traces are the
handwheel angles that a video tracker read from the 2026-12-08 GoPro clips
93, 99 and 100 (`final_<clip>.npz`, 20 Hz, outside the repo). Only moving,
valid stretches count: faster than 3 m/s and at least 4 s long. The same
rule applies to a driver log, on its `speed_mps` column, so the launch and
slow stretches do not count for either driver. That gives 88.9 s of the
real driver and 122.8 s of the final take. A source with no such stretch, a
log with no drive-phase rows or a log with no `speed_mps` column gets an
`error` entry in the JSON in place of the statistics.

| Handwheel | Final take, 100 Hz log | Final take at 20 Hz | Real driver at 20 Hz |
| --------- | ---------------------- | ------------------- | -------------------- |
| Reversals per second | 1.87 | 1.73 | 1.91 |
| Power above 3 Hz, as a share of the power above 0.3 Hz | 0.2 % | 0.1 % | 0.4 % |
| Rate p50 | 79 deg/s | 79 deg/s | 37 deg/s |
| Rate p95 | 255 deg/s | 252 deg/s | 323 deg/s |

A reversal is a sign change of the handwheel rate, among the samples where
the rate is above 25 deg/s. The 100 Hz column is from `metrics`, over the
whole drive phase. The 20 Hz columns are from `benchmark`. They take the
mean of each 5 log samples, as a 20 Hz camera blurs the wheel. The video tracker adds noise, so
the real driver's rate and high-frequency numbers are an upper bound.

### Targets

`metrics` judges a log against these targets, from the first driver work:

| Target | Final take |
| ------ | ---------- |
| At most 4 handwheel reversals per second | Pass |
| At most 10 % of the handwheel power above 3 Hz | Pass |
| Handwheel rate p95 at most 400 deg/s | Pass |
| One brake squeeze in each pass through a braking zone: no pumps, and no second application | No pumps. We did not check this take for a second application |
| No throttle reversals closer than 1/6 s | Fail: 4 pairs |
| No cone hit, and no cone within 0.10 m of the footprint | Pass |
| 3 laps, each at most 39.4 s | Fail: 40.92 s to 42.49 s. The servo take ran 38.5 s to 39.3 s |
| Slide peaks from 15 deg to 25 deg | Fail: N1 reached 27.8 deg in lap 2 and 25.9 deg in lap 3 |
| No spin: the laps end and the sideslip stays under 40 deg | Pass |

A pump is a brake application less than 1 s after a release, with the
throttle under 0.1 between them. A pass through a braking zone starts 50 line
points (about 25 m) before the zone and ends at its end. A second application in the same
pass fails the target too, at any gap. The footprint is a rectangle from the
ref node: 1.5 m ahead, 1.1 m back and 0.71 m to each side. `metrics`
measures a cone from it with the same rectangle test as the game's hit
check (`footprint_space` in `beamng/course/ghost.py`).

We accepted the N1 slides. Each one lasts about 0.6 s, the car catches it
once with no fishtail, and no cone comes closer than 0.26 m.

## Gotchas

- **The arcade gearbox swaps the pedals at a standstill.** So the driver holds
  the car with the parking brake in the settle, and it gives no brake under
  1.5 m/s.
- **A take belongs to one machine.** The physics is deterministic on one
  machine, but not bit-identical across CPUs. The same inputs gave md5
  `f203b656` on black-ridge and `889ce317` on hil (Intel Xeon E5-2650 v4,
  Linux). The paths differ by at most 0.67 m. Film a take on the machine that
  drove it, with that machine's CSV (see the
  [camera rig](../cams/README.md#gotchas)).
- **The design line zigzags.** It moves a few cm from point to point, and its
  curvature column is noisy (step p95 0.12 1/m). The runner smooths x and y
  (Gaussian, 0.75 m) and takes the curvature of the smoothed line (smoothed
  1.5 m). The driver takes the line tangent from a 2 m chord. Without this,
  the preview and the heading error carry the noise.
- **Aim inside only a little.** The servo driver needed an aim 1.2 m to 1.6 m
  inside the line through a slide. Driver B slides less wide, so that aim put
  it into the inside cones, and in a slide the nose sweeps the inside cones.
  The `showcase` set aims 0.4 m inside at S1 and N1 and 0.25 m outside at the
  keyhole, with the room clip.
- **The room push.** `--room-push 0.5 --room-margin 1.8` moves the aim up to
  0.5 m away from a boundary cone that the line passes closer than 1.8 m. That
  is 0.94 m of space past the car's half width and the cone.
- **N1 overshoots.** Its slides go 10 deg to 14 deg past the target, so its
  target is 9 deg and the others are 18 deg.
- **Match the brake limit to the brake ceiling.** The profile's braking limit
  must be what the 0.22 ceiling gives, 6.0 m/s2. With 7.5 m/s2 the car
  arrives fast, the fronts lock and the car runs wide.
- **More grip in the profile is slower.** A lateral limit of 8 m/s2 made the
  laps slower than 7.5 m/s2: the car slides more and loses time.
- **Line ends.** Older copies of the log, saved with `Path.write_text` on
  Windows, have CRLF line ends and a different md5. This runner writes the
  game's bytes. For an old copy, take the md5 of the game's own file in
  `<user folder>/current/lhr_orion/humandriver/` or the summary's `csv_md5`.

## Tests

`tests/test_beamng_humandriver.py` runs in `make unit` with no game. It
checks:

- The course data: sizes, line ends, the closed line, the sections and the
  lot frame against the course placement.
- The speed profile limits, the slide zones, the aim ramp, the room clip, the
  room push and the line smoothing. Also the edges: smoothing windows longer
  than the loop or shorter than one point step, and a start with no offset.
- That the defaults give the final take's line, profile lap time and gains.
- The runner on a stand-in game: the setup order, the stall and time limits,
  the stop of a driver that still runs, the saved bytes and the exit codes.
- The metrics and the benchmark on synthetic logs: the footprint rectangle,
  the brake count in each zone pass across a lap boundary, the defaults with
  no summary, and a handwheel that does not move.

The Lua driver runs only in the game, and no test drives it. The tests check
its contract with Python: the extension name and file, the log columns
against the values it writes and against the columns that the tools read, the
line fields that it reads, and that it reads every gain in the gains file.
