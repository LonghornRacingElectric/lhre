# Skidpad Planner

The skidpad planner fits the cone rings to the car's staging pose.
It uses the fitted layout to publish a path through the four timed laps
and the exit lane. The mission manager and planner share the C++ lap counter.

## Code layout

`skidpad_planner_cpp` is the node, named `skidpad_planner`. It is a C++ core in
a component shell
([ADR-020](../../../../docs/architecture/020-cpp-node-packages.md)).

| Piece | Files |
| --- | --- |
| Layout fit and color check | `skidpad_fit.hpp`, `src/skidpad_fit.cpp` |
| Route and progress | `skidpad_route.hpp`, `src/skidpad_route.cpp` |
| Planner: acquisition, refits, faults, status | `skidpad_core.hpp`, `src/skidpad_core.cpp` |
| ROS | `skidpad_shell.hpp`, `src/skidpad_shell.cpp` |
| Binding | `src/binding.cpp` (`lhr_skidpad_planner_core`) |
| Defaults for the launch file | `lhr_skidpad_planner/defaults.py` |

The planner publishes the path and status every 50 ms.
It reports acquisition progress every 5 s.
The C++ `PlannerConfig` holds the parameter defaults. `defaults.py` reads them
through the binding, so that the launch file and the node have one source.

The fit uses the staging rule: the foremost point of the car is 15 m behind the
timing line. `SkidpadShell` reads this point from the vehicle files. It is the
front of the body or of the front wheels, whichever is further forward.

## Run the node

From `autonomy/ros2`, build and test the package in the ROS 2 workspace.

```sh
colcon build --symlink-install --packages-up-to lhr_gazebo
source install/setup.bash
colcon test --packages-select lhr_skidpad_planner lhr_gazebo
colcon test-result --verbose
```

Gazebo uses this node for `mission:=skidpad` in both perception modes.
The kinematic demo has no skidpad mission.

## Start checklist

Do these steps before each skidpad run, and again after each reset. After a reset,
[select the mission](../lhr_mission_manager/README.md#select-a-mission-and-run-again)
again too:

1. Push the car to the entry lane. Put its foremost point 15 m before the
   timing line. The software can already run.
2. Point the car straight at the timing line, in the middle of the lane. Stay
   within 5 degrees and 0.3 m to each side. The planner starts a car up to
   10 degrees and 1 m off, but the body can then touch a cone of the entry lane.
3. Let the car stand still. The fit needs `fit_stable_frames` cone maps while
   the car moves less than `fit_stable_m`.
4. Read `/lhr/skidpad/status`. `phase` must be `ENTRY`. If it is `ACQUIRE`,
   `waiting` tells you why, for example `the car is not at the staging spot:
   turned 12.0 degrees to the left, its nose is 0.3 m too far left and 0.1 m too
   far back`. Correct the car. No restart and no reset is necessary. The message
   can give the angle up to about 20 degrees. For a larger error it says
   `no fit from N cones in range`.
5. Give the go only when the mission state is READY.

After the mission state is READY, do not push the car. A car that is more than
`max_cte_m` from its route, or that crosses the timing line before the go, trips
the emergency. Then push the car back and send a reset.

## Tests

- `test_skidpad_fit` (gtest) covers partial and noisy cones, wrong and
  repeated cones, a large staging error, the limits relative to the prior in
  each direction, the cones and the arc of each circle, cones on each ring,
  cones that do not fix the layout, the error limit, the Jacobian and the color
  check. `find_layout` must find the layout at each staging angle from -20 to 20
  degrees, and must refuse a layout with too many cones on its path.
- `test_skidpad_route` (gtest) covers the four laps, the timing line, the
  exit, the lap order and the largest distance from the route. A car that
  faces or moves backward must cause a fault, but a small step back of the pose
  must not. The path must stay at the car on the second lap of each circle.
- `test_skidpad_core` (gtest) covers the staging pose, the steady fit, the
  cone range, the color check, the refit steps in position and heading, a
  layout heading near 180 degrees, cones before the first odometry, old
  odometry and the latched emergency, also after the odometry stops. Each limit
  refuses zero, negative, infinite and NaN values.
  - A car that the crew pushes to the line must start. A car that rolls, or is
    past the timing line, must wait with no fault. The message must name the
    direction of the error, on both sides of each staging limit.
  - In OFF, a car that moves after the fit must lose its path with no fault.
    From READY on, a pose or a cone map that jumps must not move the layout.
    After the go, the planner must not start from a new layout.
  - The step to OFF must clear a fault and the laps.
- `test_skidpad_shell` (gtest) covers the parameters, the topic names, the
  message conversion and the replay lineage. Each limit must change the
  planner as the same field of `PlannerConfig` does. The test also runs the
  node on its topics, with intra-process messages and sim time:
  - The car drives the complete figure eight in a rotated map. The test
    calculates the route from the dimensions in rule D.10.1 and compares each
    path with it. It also checks the layout, the markers and the order of the
    phases.
  - The car drives the figure eight again in a map that drifts by 2.6 m. The
    cones arrive in each tick. The refits must keep the path and the published
    layout on the cones.
  - The planner must publish the stamp of each cone map that it receives, also
    of a map without a usable refit.
  - Wrong camera colors and old odometry must empty the path without an
    emergency. A car off the route must cause an emergency in each tick, also
    after it comes back. The step of `/lhr/mission/status` to OFF must clear it.
  - With another mission selected, the node must publish nothing. A new selection
    must start the fit from the beginning.
- `test_executable.py` runs the installed `skidpad_planner_cpp` with a refused
  `refit_gain`. It fails if the executable does not find the node in its
  library, which the build does not check.
- `test_skidpad_fit.py`, `test_skidpad_route.py` and `test_skidpad_planner.py`
  run the core through the binding. They cover the fit from what staging sees,
  outliers, the prior gate, the route order, faults and their escalation.
- `test_mission_reset.py` runs this core and the core of the mission manager
  together, with a second run after the finish. After a reset at eight places on the route, the car must stay still,
  also after an early go. From the staging spot it must then drive all four laps.
- `test_defaults.py` pins the defaults that the Gazebo launch file declares.
- `test_parity.py` replays synthetic runs. See [Parity](#parity).

The file `test_skidpad_shell.cpp` sets `ROS_AUTOMATIC_DISCOVERY_RANGE` to
`OFF`. Two runs on one ROS domain then do not disturb each other.

## Skidpad planning

The figure eight crosses itself, so a centerline built from live cones is
ambiguous at the crossing. `mission:=skidpad` (with `track_style:=skidpad`)
replaces `track_builder` with this planner. The planner follows the known rules
geometry instead ([#114](https://github.com/LonghornRacingElectric/lhre/issues/114)).
The world generator, the mission manager and the metrics use the same layout and
frame ([`lhr_trackgen.skidpad_geometry`](../lhr_trackgen/README.md#skidpad)).

### Acquisition from geometry

The car stages at a known spot (DD.4.3: foremost part 15 m before the timing
line, on the entry lane). The pose of the parked car plus that distance thus
tells where the layout must be. A heading error of the car moves this expected
layout to the side, by 0.3 m for each degree. One fit from there is not
sufficient, so `find_layout()` fits from 21 headings, up to
2 x `fit_max_heading_deg` to each side. Each fit does these steps:

1. It gives each cone to the nearest of the four rings. The ring radii are at
   the cone centers. The cones stand outside the 3.0 m path, so a center is half
   a base off its line.
2. It solves for the rigid layout pose with a robust loss.
3. It drops cones more than `fit_inlier_distance` off a ring, and solves again
   until the assignment does not change. Orange lane and timing cones become
   outliers here.

The layout that holds the most cones is the only candidate. If it fails a check,
there is no layout. The next best one is not a substitute, because it can pass by
chance some meters from the correct place. These are the checks:

- Each circle has `fit_min_cones_per_circle` inliers, and each ring has two.
- The inliers of each circle span an arc of `fit_min_arc_deg`.
- The inlier root mean square (RMS) error is at most `fit_rms_limit`.
- The cones determine all three terms of the pose.
- The path of the layout is clear: at most one cone on it for four inliers. A
  wrong layout puts its path across cones. Some false detections must not stop
  the start.
- The foremost point of the car is within `fit_max_offset_m` of the staging spot
  of this layout and within `max_cte_m` to the side, and the car points along the
  lane within `fit_max_heading_deg`. If not, `waiting` in the status and a log
  message tell the crew how far the car is off and in which direction. The
  heading also settles the mirror ambiguity, because the two circles have the
  same shape.

Until `fit_stable_frames` consecutive fits agree within `fit_stable_m` and
1 degree, and the car stands still within `fit_stable_m`, the planner publishes
an empty centerline. The mission manager then stays OFF and the car does not
move. After that the planner publishes the layout pose on `/lhr/skidpad/layout`
(latched) and starts the route.

The mission state on `/lhr/mission/status` decides what a cone map can do:

| Mission state | A cone map |
| --- | --- |
| OFF | Finds the layout again. The crew can push the car: the path goes empty, and comes back when the car stands at the staging spot |
| READY | Refits the layout in small steps. Finds a layout only if there is none |
| DRIVING, EMERGENCY, FINISHED | Refits the layout in small steps. Never starts from a new layout, because the car would then start when nobody expects it |

With no mission manager, the planner keeps the first layout that it finds.

### How often the fit finds the layout

This table compares the heading search with one fit from the expected layout,
which the planner used before. Each cell is 100,000 random starts of the C++ fit,
with up to 0.7 m of position error on each axis. Each scenario has 13 heading
errors, from 0 to 12 degrees. The cones have 0.03 to 0.08 m of noise (standard
deviation).

| Cones | Method | 0 deg | 4 deg | 6 deg | 8 deg | 9 deg | 11 deg | Wrong layouts, 0 to 12 deg |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| All seen | One fit | 100% | 66% | 22% | 0% | 0% | 0% | 0 |
| | Search | 100% | 100% | 100% | 96% | 93% | 0% | 0 |
| 30% missing, 6 false | One fit | 90% | 54% | 9% | 0% | 0% | 0% | 5, up to 3.9 m |
| | Search | 90% | 90% | 89% | 86% | 83% | 0% | 0 |
| 50% missing, 12 false | One fit | 40% | 18% | 2% | 0% | 0% | 0% | 35, up to 4.1 m |
| | Search | 39% | 39% | 39% | 38% | 37% | 0% | 14, up to 0.6 m |
| 20% missing, 3 false, a cone line of another course | One fit | 98% | 62% | 16% | 0% | 0% | 0% | 318, up to 5.0 m |
| | Search | 95% | 95% | 95% | 91% | 89% | 0% | 1, 0.34 m |

A layout is wrong if it is more than 0.3 m or 2 degrees off. The search refuses
more starts than one fit when cones of another course stand on the path. From
7 degrees on, the limit at the foremost point of the car refuses some starts.
These are simulated cone maps. No data from the real car is in this table.

The search costs more than one fit. In OFF each cone map took 1.2 ms (p50) and
2.1 ms (p99) on a desktop PC, and one fit took 0.09 ms and 0.17 ms. From READY on,
each cone map costs one fit, as before. The search has no measurement on the Orin.

### Color check

Color is not part of the fit. LiDAR side labels mean nothing on a circle. From
staging, the 110 degree view of the ZED camera holds about two outer cones per
circle. A fit that required camera color waited forever.

With `color_topic` set, the colors are a check. The launch file sets fusion's
`/lhr/perception/cones_fused`. The planner refuses a fit when at least three
camera-confirmed blue and yellow cones disagree with the ring that the fit puts
them on, and they outnumber the cones that agree. The check catches a fit that
faces the wrong way.

### Route

`SkidpadRoute` is one finite traversal in the layout frame. It has these parts:

1. The entry lane from the car to the timing line.
2. The right circle twice, clockwise.
3. The left circle twice, counterclockwise.
4. The exit lane to `exit_distance_m`.

The repeated circles share every coordinate. The planner thus looks for the
car's progress only just ahead of its last place. Only a forward crossing of the
timing line moves the car to the next lap (`SkidpadLaps`, the counter that the
mission manager also uses).

The planner publishes the `route_ahead_m` of route ahead of the car on
`/lhr/track/centerline`. Pure pursuit drives it as it drives any open path, and
brakes to a stop at its end. The circles use the radius of the lane centerline
(9.125 m) and pure pursuit's own speed (`v_max` and `a_lat_max`). There is no
separate skidpad speed.

### Driving needs no cones

The route runs on odometry against the fitted layout, so stale cones or a pause
in fusion cannot stop it. While cones keep coming, each cone map is a refit that
starts from the current layout. The planner applies a refit that moves the
layout less than `refit_max_step_m` and `refit_max_step_deg`, at `refit_gain`.
`/lhr/skidpad/status` reports the count and the last correction.

The detector's map averages each cone over the run, so the layout follows the
map, not the latest scan. It shows drift and corrects it slowly. It does not find
the car again from each scan, because that needs detections for each scan.

The planner can thus drive without new cones, but it then drives on odometry
alone, and nothing corrects the drift. `safety_node` stops the car in that case.
For each cone map that it receives, the planner publishes the newest cone stamp
on `/lhr/track/centerline/cone_map`, and `safety_node` trips on
[`PERCEPTION_STALE`](../lhr_safety/README.md#checks) when the stamps stop for
1 s. A map without a usable refit also counts. In a part of each lap too few
cones are in range for a refit, and that is not a fault.

### Faults

Each of these latches a fault:

- The car leaves the route by more than `max_cte_m`.
- The car crosses the timing line out of order.
- The car passes the timing line without a lap.
- The car crosses the timing line in READY. The mission manager counts the laps
  from the go, so its count would be one lap behind.

The centerline then goes empty. The planner publishes `true` on
`/lhr/mission/emergency` on every tick, as `safety_node` does, so the mission
manager goes to EMERGENCY and does not stay in DRIVING.

In OFF there is no fault. The planner drops the layout and looks for a new one,
because the mission manager ignores an emergency and a reset in OFF.

Odometry older than `odom_timeout_s` only withholds the path, because
`safety_node` owns stale odometry.

### Reset

The planner starts from the beginning when the mission state changes to OFF. That
is the step that `/lhr/mission/reset` causes after an emergency or the finish, and the first
state of a mission manager that starts again. The mission manager clears its lap
count on the same step, so the two always agree
([lhr_mission_manager](../lhr_mission_manager/README.md#skidpad)). The planner
does not listen to `/lhr/mission/reset`, because the mission manager can refuse a
reset.

A reset never moves the car. The path stays empty until the car stands at the
staging spot, and the mission manager then waits for a new selection and a new go. A run
that stopped in the laps thus starts again from the line.

### Parameters

| Parameter | Default | Purpose |
| --- | --- | --- |
| `mission` | empty | The mission of this planner. With a name, the planner publishes nothing while `/lhr/mission/selected` has another one ([why](#more-than-one-planner)). Empty means always |
| `cone_topic` | `/lhr/sensor/cones_detected` | Cone positions, any namespace, `map` frame |
| `color_topic` | empty | Camera colors for the check; empty skips it |
| `fit_inlier_distance` | 0.3 | Ring residual (m) that keeps a cone |
| `fit_rms_limit` | 0.15 | Inlier RMS (m) a fit must stay under |
| `fit_min_cones_per_circle` | 6 | Inliers each circle needs (at least 3) |
| `fit_min_arc_deg` | 60.0 | Arc each circle's inliers must span |
| `fit_max_offset_m` | 1.5 | How far (m) the foremost point of the car may be from the staging spot |
| `fit_max_heading_deg` | 10.0 | How far the car may be turned at the staging spot |
| `fit_stable_frames` | 5 | Consecutive agreeing fits before acquisition |
| `fit_stable_m` | 0.1 | Agreement between consecutive fits, and how far the car may move meanwhile (m) |
| `fit_range_m` | 20.0 | Only cones this close to the car take part |
| `refit_max_step_m` | 0.3 | Largest refit move followed while driving |
| `refit_max_step_deg` | 2.0 | Largest refit turn followed while driving |
| `refit_gain` | 0.3 | Share of an accepted refit applied (at most 1) |
| `route_ahead_m` | 10.0 | Route published ahead of the car |
| `exit_distance_m` | 15.0 | Where the exit lane path ends, past the line |
| `max_cte_m` | 1.0 | Distance off the route that faults, also the limit to the side at the staging spot |
| `odom_timeout_s` | 0.5 | Odometry age that withholds the path. The age is on a [steady clock](../../README.md#clocks-on-the-car), and a negative age also withholds the path |

The Gazebo launch exposes each but `mission` as `skidpad_<name>` in both perception
branches ([lhr_gazebo](../lhr_gazebo/README.md#skidpad)).

### More than one planner

On the car, the planners of all missions run
([car stack](../lhr_jetson/README.md#one-planner-for-each-mission)). With `mission`
set, this planner is quiet while another mission is selected: it sends no path, status,
layout or emergency. It then ignores the cones. When its mission is selected, it starts
from the beginning, because the crew can move the car before that.

## Parity

`lhr_skidpad_planner.parity:SkidpadAdapter` feeds the core each recorded
odometry, cone, color and mission state message, and ticks it on the 50 ms timer.
A bag can lack the mission state. Use it to show that a change to the core keeps
its outputs: record them before the change and compare after it.

A gate run records odometry and LiDAR cones by default. Add the fused cones for
a replay with the default color check. See
[the gate instructions](../../../testing/tools/gate/README.md).

```sh
SEEDS= ACCEL_REPEATS=0 SKIDPAD_REPEATS=3 IMU_SEED=19 \
  RECORD_TOPICS='/lhr/perception/cones_fused /lhr/skidpad/layout /lhr/skidpad/status' \
  OUT="$PWD/data/skidpad" ../testing/tools/gate/run_gate.sh
printf '%s\n' 'color_topic: /lhr/perception/cones_fused' > /tmp/skidpad-params.yaml
ros2 run lhr_cpp parity --adapter lhr_skidpad_planner.parity:SkidpadAdapter \
  --bag data/skidpad/runs/skidpad_r1/bag --sim-time \
  --params /tmp/skidpad-params.yaml --record before.json
# Change the core and build, then:
ros2 run lhr_cpp parity --adapter lhr_skidpad_planner.parity:SkidpadAdapter \
  --bag data/skidpad/runs/skidpad_r1/bag --sim-time \
  --params /tmp/skidpad-params.yaml --reference before.json \
  --tolerances src/lhr_skidpad_planner/tolerances.yaml
```

Set the parameters to match the launch. Repeat `--bag` to replay more
recordings.

The adapter returns layout positions and yaw, path coordinates, emergency
flags, and the JSON status fields.
[`tolerances.yaml`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/ros2/src/lhr_skidpad_planner/tolerances.yaml)
allows 0.1 mm of layout position error, 0.1 mrad of yaw error, and 0.3 mm of path
coordinate error for differences in floating-point arithmetic.
The rounded status fields allow one unit of their displayed precision.
Phase, lap order, support counts, and fault strings must match exactly.

`test_parity.py` replays synthetic runs and compares them with
`parity_golden.json` ([golden files](../lhr_cpp/README.md#golden-files)). The
Python planner wrote the `staging` entry before its removal. The C++ planner
wrote the `drive` and `fault` entries again, because their layout moved by 2 mm.
The older fit did not move from its start when the layout was at the map origin.

The crossing cone on each side lies on its own inner ring and the opposite
outer ring. With noise-free cones, floating-point rounding can select a
different ring and change the support counts. See
[#476](https://github.com/LonghornRacingElectric/lhre/issues/476) for the
tie-break follow-up.

## Timing

Run the [timing harness](../lhr_cpp/README.md#timing-harness) on the Orin at
MAXN with stock clocks. Use the same bags, parameters, and adapter as parity.
Record `jetperf status` with the timing result.

```sh
ros2 run lhr_cpp timing core --adapter lhr_skidpad_planner.parity:SkidpadAdapter \
  --bag data/skidpad/runs/skidpad_r1/bag --sim-time \
  --params /tmp/skidpad-params.yaml --report core.json

ros2 run lhr_cpp timing node --node lhr_skidpad_planner/skidpad_planner_cpp \
  --bag data/skidpad/runs/skidpad_r1/bag \
  --input /clock --input /lhr/vehicle/odom --input /lhr/sensor/cones_detected \
  --input /lhr/perception/cones_fused --output /lhr/track/centerline \
  --report node.json \
  -- -p use_sim_time:=true -p color_topic:=/lhr/perception/cones_fused
```

To compare two builds, give the report of the earlier one with `--baseline`.

## Measured results

These results compare this planner with the Python planner that it replaced
([#382](https://github.com/LonghornRacingElectric/lhre/issues/382)).

The December 6, 2026 hardware-in-the-loop (HIL) Gazebo gate passed all
three runs with each planner. The
[gate and replay report](../../../testing/2026-12-06-skidpad-cpp-port/README.md)
lists the configuration, per-run scores, parity results, and rerun instructions.

The December 14, 2026 timing run used a Jetson AGX Orin with ROS 2 Jazzy.
Both planners came from [5ed12f57](https://github.com/LonghornRacingElectric/lhre/commit/5ed12f5750ce1d17befbd237519f0a5f8a0bfae4).
The C++ build used Release mode.
`nvpmodel -q` reported MAXN (mode 0).
`jetperf status` reported `clocks: stock (power mode 0000)`.
The GPU clock floor was 306 MHz. The CPU0 clock floor was 729 MHz.

Both tests replayed the same 106.1 s recorded Gazebo skidpad run.
The recording was `hr-data/inputs/gate/runs/skidpad_r1/bag` on the Orin.
The SHA-256 digest of `bag_0.mcap` was
`ac0965712cec15cf46383b83d9b1ebf0cba7213372ca2f40f8c150a701cea4ca`.
The recording contains odometry and LiDAR cones. This replay used no color topic.

The core test retained three passes after one warm-up pass.
The tick row contains 3,906 samples per implementation at a 50 ms simulated period.

| Core operation | Python p50 / p99 | C++ p50 / p99 |
| --- | ---: | ---: |
| Timer tick | 954.8 / 1,002.3 µs | 47.1 / 61.6 µs |
| Cone input | 11,188.4 / 18,766.8 µs | 91.4 / 165.2 µs |
| Odometry input | 1.1 / 2.9 µs | 2.1 / 5.5 µs |

The node test replayed the recording at its original rate for each planner.
It measured process central processing unit (CPU) time above the idle rate.
The harness sent 69,015 messages to each planner and counted 1,302 paths from each.
The replay included clock, odometry, and cone messages.
The node cost per timer tick uses the number of published paths as its denominator.
The per-path figure includes input callbacks between timer ticks.

| Node metric | Python | C++ |
| --- | ---: | ---: |
| CPU above idle per published path | 62.19 ms | 4.09 ms |
| CPU above idle per replayed input | 1.173 ms | 0.077 ms |
| Peak resident memory | 100.0 MiB | 32.0 MiB |

## Measure replay lineage

Pass `trace_replay_lineage:=true` to the headroom harness or Gazebo launch.
The default is `false`. The planner then logs, for each centerline that is not
empty, the stamp of the cone map that last updated the layout. A rejected fit
leaves the previous layout and its cone-map stamp in use. See the
[headroom instructions](../../../testing/2026-12-05-orin-headroom/README.md#trace-c-replay-lineage).
