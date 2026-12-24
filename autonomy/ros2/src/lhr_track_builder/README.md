# Track Builder

`lhr_track_builder` turns detected cone markers into an ordered centerline on
`/lhr/track/centerline`. It also publishes green centerline visualization
markers on `/lhr/track/centerline_markers`. The skidpad event uses the
[C++ skidpad planner](../lhr_skidpad_planner/README.md).

## Pairing

The `pairing_strategy` parameter selects one of four algorithms. The
fourth, `boundary_graph`, has [its own section](#local-unclassified-corridor).

- `nearest` pairs each blue (`left_cones`) cone with the nearest unused yellow
  (`right_cones`) cone. This strategy requires classified cones.
- `classified` computes a minimum-cost one-to-one left/right assignment within
  `track_width +/- track_width_tolerance`, leaving unmatched cones unused.
  Neither demo launch selects it; it remains available by setting
  `pairing_strategy:=classified` when running `track_builder` directly.
  It depends on correct side labels; sparse detections can cause the experimental classifier to mislabel
  a boundary and leave gaps or an incorrect path.
- `boundary` (default) Delaunay-triangulates all cone positions without considering
  color, extracts the unique triangle edges, then rejects blue-blue and
  yellow-yellow edges. Blue-yellow edges and edges involving an unknown-color
  (`cones`) marker are retained only when their length is within
  `track_width +/- track_width_tolerance`. Accepted-edge midpoints become
  centerline candidates. Edges up to `track_width + 2 * track_width_tolerance`
  are also kept, as wide candidates the chain uses only as a fallback. Each
  candidate carries its cone pair's direction to the chain; see
  [Sparse and wide gates](#sparse-and-wide-gates).

To use the original geometry-only Delaunay pairing, set
`pairing_strategy:=boundary` and `boundary_use_color:=false`. This disables
same-color rejection and filters edges only by track width, even when colors
are available. The default `boundary_use_color:=true` retains color-aware
filtering. Edges involving unknown-color cones are accepted by geometry in
either mode. The chain rules in [Sparse and wide gates](#sparse-and-wide-gates)
apply in both modes; with `boundary_use_color:=false` every pair is treated
as uncolored, so none is exempt from them. The Gazebo launch uses this mode
under `perception:=lidar` without fusion.

Classification comes from marker namespaces (`left_cones`, `right_cones`,
and unclassified `cones`), not the displayed marker RGB color. Receiving
unclassified cones emits a warning at most once every five seconds. With
`boundary`, the message explains that geometry is used for those cones; with
`nearest` or `classified`, it explains that they are ignored and suggests
selecting `boundary`.
Deletion markers are ignored when reading the current cone map.
The warning does not interrupt processing or discard stored detections.

Delaunay triangulation can fail for fewer than three points or degenerate
layouts such as collinear cones; the node publishes no new path for those
inputs.

All candidate midpoints are ordered with the configured `chaining_alg` before
the published path is capped by `max_points`. With odometry, chaining starts
at the midpoint nearest the vehicle, even when it lies beyond the first
`max_points` candidates. With `boundary` pairing, every chaining algorithm,
`greedy` included, starts instead at the nearest candidate within
`2 * max_step_m` whose cone pair the vehicle faces, and at the nearest
candidate only when none does ([Sparse and wide gates](#sparse-and-wide-gates)).
Without odometry, it starts at midpoint zero. With `boundary` pairing and
`constrained_greedy` or beam search, long steps are split before the cap, so
`max_points` counts the inserted points too.

## Camera fusion in Gazebo

With `perception:=lidar enable_stereo_camera:=true
enable_camera_lidar_fusion:=true`, Gazebo launch connects `cone_topic` to
`/lhr/perception/cones_classified` and selects `pairing_strategy:=boundary`
with `boundary_use_color:=true`. Camera blue/yellow arrive as `left_cones`/
`right_cones`; same-known-color Delaunay edges are rejected, while edges
involving unknown `cones` keep the width filter. For orange, fusion preserves
the LiDAR namespace (`left_cones`, `right_cones`, or `cones`) so geometry can
still pair acceleration finish/exit cones. Physical orange is retained on the
separate inspection map; it is not an exclusion from planning.

Fusion automatically enables the existing LiDAR side classifier as fallback,
even if `lidar_classify_sides:=false` was supplied. Camera labels override those
sides only with confirmed fresh evidence. Losing a match or exceeding the
camera-age limit returns to the current LiDAR side; if that side is unknown,
boundary pairing still uses geometry. The fallback classifier is experimental:
its errors can still affect the path during camera loss.

Without fusion, Gazebo keeps `/lhr/sensor/cones_detected` and uses
`boundary` pairing with `boundary_use_color:=false` to bootstrap motion
before inferred side labels are available. The `sim` perception branch is
unchanged. Fusion launch tests check actual node subscription topics in both
estimators and a real image/TF/DDS integration exercises camera priority,
conflicts, dropout, recovery, pairing results and orange geometry fallback. Live
Gazebo autocross/EKF visuals were confirmed manually; see the
[validation record](../lhr_gazebo/README.md#fusion-planner-validation-2026-11-01)
for the stationary run and remaining live-interruption evidence.

## Chaining

- `greedy` visits every midpoint using nearest-neighbor steps and
  reverses the result if its initial direction opposes the vehicle heading.
- `constrained_greedy` (default) searches a sector centered on the last accepted midpoint.
  The sector initially follows vehicle yaw, then follows each accepted segment.
  Without odometry, the nearest distinct midpoint at least `min_step_m` away
  supplies the initial heading; this cannot establish the car's forward direction.
  Candidates outside the step limits or sector half-angle are rejected. Among
  eligible points, the lowest score wins:

  ```text
  distance_weight * distance / max_step_m
    + heading_weight * (heading_error / radians(max_turn_deg)) ** 2
  ```

  Exact score ties use input index. Coincident points and points closer than
  `min_step_m` to an accepted point are permanently suppressed. Chaining stops
  when no candidate qualifies, returning the valid prefix without reversing it
  or reconnecting leftover points. The constraints also apply to two-point inputs.
  With `boundary` pairing, the cone pair behind each candidate adds the rules
  in [Sparse and wide gates](#sparse-and-wide-gates).
- `fixed_width_beam_search` uses the same initial heading, moving sector,
  duplicate suppression, and step score, but retains up to `beam_width` partial
  paths at each depth. Each path has its own heading and remaining candidates.
  All valid extensions compete globally by accumulated step cost; multiple
  survivors can come from the same parent. Exact cost ties use the sequence of
  input indices. Dead ends are discarded when other paths can advance. With
  `boundary` pairing, fallback steps compete only at a depth where no retained
  path can take a normal step. If none
  can advance, the best current prefix is returned. Otherwise, after
  `beam_depth` expansions, the lowest-cost surviving path is returned without
  reversing it. Constraints also apply to two-point inputs.

Shared constrained-greedy and beam-search parameters are read at startup:

| Parameter | Default | Meaning |
| --- | --- | --- |
| `min_step_m` | `0.3` | Minimum midpoint separation (m); zero still suppresses exact duplicates |
| `max_step_m` | `4.0` | Maximum step distance (m) |
| `max_turn_deg` | `70.0` | Sector half-angle relative to the current heading (degrees) |
| `distance_weight` | `1.0` | Preference for nearer candidates |
| `heading_weight` | `1.0` | Preference for smaller heading changes |

All values must be finite, with `0 <= min_step_m < max_step_m`,
`0 < max_turn_deg <= 180`, and nonnegative weights with at least one positive.
Defaults are starting values for simulation tuning, not validated vehicle limits.
Increase `heading_weight` to discourage zigzags; reduce it if the path skips
nearby corner points. Reduce `max_step_m` to discourage jumps across track
sections. `boundary` pairing already bridges gaps up to twice `max_step_m`,
so a real layout does not need a larger value. The sector does
not enforce curvature, boundary clearance, or self-intersection constraints.

Beam search adds two startup parameters, both positive integers:

| Parameter | Default | Meaning |
| --- | --- | --- |
| `beam_width` | `3` | Maximum number of partial paths retained globally per depth |
| `beam_depth` | `10` | Maximum number of midpoint additions after the starting point |

The default beam depth returns at most 11 midpoints, including the start.
This is a single bounded search; it does not repeatedly search and commit a
point to produce a longer path. Costs are compared only at equal depths.
Width 1 follows constrained greedy's choices up to the depth limit. A wider
beam preserves more alternatives, but requires more work and still cannot
recover paths discarded at an earlier depth. Increase depth for a longer
published prefix. Neither setting guarantees a globally optimal path.

For example, after building and sourcing the workspace:

```bash
ros2 run lhr_track_builder track_builder --ros-args \
  -p chaining_alg:=constrained_greedy \
  -p max_step_m:=4.0 -p max_turn_deg:=70.0 \
  -p distance_weight:=1.0 -p heading_weight:=1.0
```

To select beam search:

```bash
ros2 run lhr_track_builder track_builder --ros-args \
  -p chaining_alg:=fixed_width_beam_search \
  -p beam_width:=3 -p beam_depth:=10
```

The same eight chaining parameters can be passed directly to the Gazebo demo
in either perception mode. For example:

```bash
ros2 launch lhr_gazebo gazebo_demo.launch.py perception:=lidar \
  chaining_alg:=fixed_width_beam_search beam_width:=5 beam_depth:=20
```

See the [Gazebo launch reference](../../README.md#running) for a full tuning
example. Values take effect at startup; `greedy` ignores constrained
step/score settings, and beam width/depth affect only beam search.

Functional tests cover direction, moving sectors, scoring, gap termination,
duplicates, pairing integration, path caps after vehicle-relative chaining,
global beam pruning, accumulated path costs,
depth limits, alternatives to greedy dead ends, geometry-only pairing,
classified pairing, deletion-marker handling, unclassified-cone warnings,
and sparse and wide gates. `test_node.py` holds the cases about the Python
node's messages and parameters. The others build cores, so
`test_cpp_core.py` runs them on the C++ core too ([C++ node](#c-node)).
Run them in the ROS environment with
`colcon test --packages-select lhr_track_builder` from the workspace root.

See the [ROS 2 workspace reference](../../README.md#lhr_track_builder-track_builder)
for topics and all parameters.

## Sparse and wide gates

Our generated courses put cones about 2 m apart along each boundary, below
the width filter, so every accepted edge crosses the track. Real layouts do
not ([#225](https://github.com/LonghornRacingElectric/lhre/issues/225)). AMZ
FSG spaces cones along a boundary 3.5 m apart (median) and up to 7.2 m, and
is up to 5.2 m wide; FSI is similar. Two consecutive cones on one boundary
then pass the width filter. If either has no color, its midpoint is on the
boundary and the chain can drive to it. Before this change, the car turned
into the boundary at the FSG start, and on FSI it followed a boundary into a
cone. Gates spaced beyond `max_step_m`, or wider than the filter, also ended
the path. With `boundary` pairing, constrained greedy and beam search
handle this with the cone pair behind each candidate, and no per-course
parameter:

- **Pairs must face the path.** A cross-track pair spans the path, so its
  normal points along it; a pair of two consecutive cones on one boundary
  leans about 90 degrees. A pair qualifies in either of two ways. Its normal
  leans at most 30 degrees from the path direction halfway between the
  current heading and the step. Or it crosses the step squarely: its normal
  leans at most 30 degrees from the step itself, and its cone line turns at
  most 45 degrees from the current pair's. The second form follows tight
  sparse corners, where each gate turns by a whole gate's angle but leans
  from the step, a chord, by only half of it: on a 5 m radius with gates
  40 degrees apart, the first form alone rejected every gate. The turn limit
  keeps a step that swings sideways onto the boundary pair beside the
  current gate from qualifying, as it did on FSG and FSI when the real next
  gate was wide. Blue-yellow pairs are exempt on normal steps, because their
  colors already confirm them, so generated courses with colored cones chain
  the same points as `main`.
- **The first point is a pair the car faces.** The chain starts at the
  nearest candidate within `2 * max_step_m` whose normal leans at most
  30 degrees from the vehicle yaw (or that is blue-yellow), so it never
  starts on a boundary pair next to the car, or on a colored pair across the
  map. If none qualifies, it starts at the nearest candidate.
- **Gaps are bridged only as a fallback.** When no candidate qualifies
  inside the normal limits, a step may go up to `2 * max_step_m` (8 m by
  default) and to a wide pair up to `track_width + 2 * track_width_tolerance`
  (5.5 m by default). A fallback keeps the sector and must cross the pair it
  lands on squarely (the second form above), whatever its colors: colors
  confirm that a pair spans a track, not this path, and a bridge can reach
  the far leg of a hairpin. Nor may it cross a pair against its colors (blue
  on the left of travel, yellow on the right). A normal step always wins:
  constrained greedy bridges only when no normal step qualifies, and beam
  search only at a depth where no retained path has a normal step. Courses
  with normal steps throughout do not change. Without pair geometry (raw
  points, `nearest`, `classified`), the chain never bridges.
- **Long steps are split.** `pure_pursuit` aims at path vertices and
  estimates curvature from the vertices `curvature_window` (5) indices either
  side, as tuned on generated courses with midpoints about 1 m apart. On FSG,
  steps of 3 to 8 m let it aim past a kink and cut it into a cone. The
  published path splits any step longer than 1.5 m into equal pieces, before
  the `max_points` cap. Generated courses have no such steps. The spacing and
  `curvature_window` are tuned together; change one, retest the other.
- **A path ends before it laps.** With bridged gaps, the chain on a fully
  mapped course can run a whole lap and end beside the car. `pure_pursuit`
  takes an open path, so it then brakes and steers for that end: on FSI the
  car stopped for a minute, or swerved into a `STEER_TRACKING` trip. The
  published path ends where it comes back within `max_step_m` of its first
  point after more than `4 * max_step_m` of travel.

The constants are `MAX_PAIR_LEAN_RAD`, `MAX_PAIR_TURN_RAD`,
`FALLBACK_FACTOR`, `MAX_PUBLISHED_SPACING_M` and `LOOP_ARC_FACTOR` in
[`track_builder_core.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/ros2/src/lhr_track_builder/lhr_track_builder/track_builder_core.py),
and the C++ core uses the same values.
They are not parameters: a course that needs its own planner setting is a
stack gap. Tests in `test_chaining.py` pin a sparse uncolored corridor, a
colored one, a sparse arc under five labelings, a boundary pair next to the
car or beside the current gate, the start bound, wide gates and their width
bound, the fallback order in both chainers, the color exemption and travel
direction, the far leg of a hairpin, the step split and the end before a
lap, including its radius.

The facing test is a heuristic. An offline replay drives the reference line
of all 19 courses (FSG, FSI, the generated seeds and the extremes) with
20 m of accumulated perception, with no colors, true colors, colors only
where the camera looks, colors after a delay, and half the cones colored.
Each rule above was kept only if no path came within 0.9 m of a boundary
in its first 12 m and none was shorter than 8 m. Judging pairs against the
step alone, or loosening the 30 degree limit on the first form to 40 or
45 degrees, failed FSG and FSI there. One gap remains without colors: when
the far leg of a hairpin is within about 6 m, its diagonal pairs can cross
a bridging step squarely, and the chain can jump to it. With colors the
travel direction stops that; at 5 m, `main` already pairs across the gap.

## Local unclassified corridor

`pairing_strategy:=boundary_graph` selects a geometry-only local corridor.
`mvs_demo.launch.py` uses it under `perception:=lidar`, including when
`lidar_classify_sides:=true`; the Gazebo launch never does. It connects
Delaunay edge midpoints through shared triangles, limits gaps to
`max_path_gap_m` (4 m), turns to `max_path_turn_deg` (60 degrees), and
length to `planning_horizon_m` (30 m). It needs odometry and publishes an empty
path when no forward corridor exists. The controller then stops. This option
does not replace the default color-aware `boundary` pairing or its configurable
chaining algorithms.

Node cleanup tolerates an already-stopped ROS context after launch shutdown.

## C++ node

The node has a C++ port
([#376](https://github.com/LonghornRacingElectric/lhre/issues/376),
[ADR-020](../../../../docs/architecture/020-cpp-node-packages.md)). Both
versions are installed.

| Piece | Python | C++ |
| --- | --- | --- |
| Logic, no ROS | `track_builder_core.TrackBuilderCore` | `track_builder_core` (`include/lhr_track_builder/track_builder.hpp`) |
| ROS node | `track_builder` | `track_builder_cpp`, the component `lhr_track_builder::TrackBuilderShell` |
| Python binding of the C++ core | | `lhr_track_builder_core` |

Both cores have one API: `cones(observations)` replaces the cone map,
`odom(x, y, yaw)` stores the pose, and `tick()` returns the centerline for
the timer to publish. The Python node is a shell over the Python core, and
the C++ shell is the same over the C++ core. Both shells keep the node name
`track_builder`, the topics, the QoS, the 19 parameters and their defaults.
The C++ core's `TrackBuilderConfig` holds those defaults, and the shell
declares each parameter from it. No parameter comes from `vehicle/`.

`cones()` drops a cone with a NaN or an infinite coordinate, and
`dropped_cones` gives the count for the last cone map
([#555](https://github.com/LonghornRacingElectric/lhre/issues/555)). Both
nodes log the count, at most once in 5 s, and build the track from the
other cones. Before, a NaN cone made Delaunay raise on every tick until
the next cone map. In the C++ node the exception escaped the timer. In a
component container that stops every node, the drivers included. An
observation that is dropped does not move a cone with the same ID.

Both nodes refuse these parameters at startup
([#565](https://github.com/LonghornRacingElectric/lhre/issues/565)):

- A NaN or an infinity in any parameter that is a float.
- An unknown `chaining_alg`. Before, the node started, and the timer raised
  when a path had three or more midpoints.
- An unknown `pairing_strategy`, or a chaining parameter outside the limits
  in [Chaining](#chaining).

With a NaN or an infinity in the odometry pose, the nodes publish no
centerline and log a warning at most once in 5 s. All four strategies do
the same. The path starts at the car, so no path is right. Before,
`boundary`, `nearest` and `classified` published a wrong path. With a bad
position, it started at the first cones in the map. With a bad yaw, it
started at the car and could run backwards. The next finite pose gives a
centerline again. `odom_finite` on both cores is false while the pose is
bad.

The nodes send nothing, not an empty path, so the track builder does not
stop the car for one bad sample. The stop for a longer fault comes from two
other nodes:

- `safety_node` trips on a bad position in the odometry (`EKF_DIVERGED`),
  after one sample. It does not read the orientation.
- `pure_pursuit` sends no command on a bad pose, and `safety_node` then
  trips on `CMD_STALE`. Without `safety_node`, `pure_pursuit` commands zero
  speed when an open path is older than `path_timeout_sec` (1 s).

`boundary_graph` published an empty path before, which stopped the car at
once. Without `safety_node`, that stop now takes up to `path_timeout_sec`.

`track_builder_impl` picks the version in `gazebo_demo.launch.py` (both
perception branches) and `mvs_demo.launch.py`. C++ is the default. To run
the Python node:

```bash
./scripts/run_gazebo_demo.sh track_builder_impl:=python
./scripts/run_demo.sh track_builder_impl:=python
```

### Same output to the last bit

The C++ core gives the Python core's centerline exactly, not within a
tolerance. These choices make that possible:

- **Qhull with SciPy's options.** `scipy.spatial.Delaunay` runs Qhull with
  `Qbb Qc Qz Q12 Qt`. Grids of cones, and generated straights, have four
  cones on one circle, so two triangulations are equally valid. The C++
  core calls Ubuntu's Qhull 2020.2 (`libqhull`) with the same options, so it
  splits them the same way. SciPy 1.11 has its own copy of Qhull 2019.1.
  The two gave the same triangles on 3,971 test sets, grids and rings
  included. `test_cpp_core.py` checks this in CI.
- **SciPy's assignment solver.** `classified` pairing uses
  `scipy.optimize.linear_sum_assignment`. `src/assignment.cpp` is a port of
  SciPy's solver, so equal costs resolve the same way.
- **CPython's math.** `math.hypot` and `math.dist` round differently from
  `sqrt(x * x + y * y)` in the last bit, and Python's `x ** 2` calls
  `pow()`, which differs from `x * x`. The core ports CPython's
  `vector_norm` and calls `pow()`. `test_cpp_core.py` compares them with
  Python on 20,000 inputs.
- **No fused operations.** The core and the shell build with
  `-ffp-contract=off`, as the other ports do.
- **Python's order for ties.** Every `min()`, `sort()` and set iteration in
  the Python core gives the first lowest index. The C++ core keeps that order.
  A repeated cone ID keeps its first place in the map and takes its last
  position, as a Python `dict` does.

`boundary_graph` uses NumPy dot products, which NumPy sends to BLAS
(`libblas3` in the images). On x86, reference BLAS gives the same result as
`a.x * b.x + a.y * b.y`. On jet-sone, a BLAS built with fused
multiply-add could differ in the last bit. We did not check this. Only a
threshold decision can change, never a midpoint value, because midpoints
are averages of cone positions.

In both cores, a negative `max_points` drops points from the end of the
path, as a Python slice does.

### Tests

- `test_track_builder_core` (gtest) runs the cases of `test_chaining.py`,
  `test_boundary.py` and `test_centerline.py` on the C++ core, so that they
  also run under the sanitizers. It has more cases for the rest of the core:
  - the step limit, the unit of the distance cost and the direction of a
    `greedy` path
  - the pair order of `nearest` and both width limits of `classified`
  - for `boundary`, the start of the path on a track that is not along the
    map's x axis, which cone colors confirm a pair and the 45 degree limit of
    the turn between two gates
  - for `boundary_graph`, each limit that ends the route, the turn limit, a
    route behind the car, a route onto a boundary and a dead end near the car
- `test_track_builder_shell` (gtest) covers the parameters (names, defaults,
  overrides and rejections), the message decoding and encoding, NaN cones and
  the replay trace. Two tests cover the wiring:
  - `GivesEachParameterToTheCore` changes one core parameter at a time. The
    path must change as the core's path does.
  - `PublishesTheCenterlineFromTopicsOnTheTimer` sends a latched cone map,
    odometry and `/clock` to the running node with intra-process messages. It
    works out the centerline of a straight track by hand. Each published path
    and marker array must match it: points, frame and stamp. An empty map must
    give an empty path.

  The file turns DDS discovery off. Two runs on one ROS domain thus do not
  receive the messages of each other.
- `test_cpp_core.py` runs the three Python files on the C++ core through the
  binding. It also compares the math with Python and the triangles with SciPy.
- `test_parity.py` replays a synthetic bag through both cores.

No test covers the durability of the two outputs. The controller and the
mission manager read the path with volatile subscriptions, so a latched output
changes nothing for the car.

### Parity and timing

The parity adapter `lhr_track_builder.parity:TrackBuilderAdapter` feeds
each recorded cone map and odometry message to both cores. It ticks both on
the node's 200 ms timer. It compares every centerline: the header and each
point's `x` and `y`. It does not compare the markers. Both shells build them
from the same points with fixed fields, and `test_track_builder_shell.cpp`
checks the C++ fields against the Python node's. The adapter has no
tolerances file: every value must match exactly.

The cone input defaults to `/lhr/perception/cones_classified`, the gate
stack's planner input. Gate bags also have `/lhr/sensor/cones_detected`,
which the LiDAR branch without fusion reads. Run both, from `autonomy/ros2`
with the workspace sourced. Set `BAG` to a gate run's `bag/` directory, and
give each recording its own `--bag`:

```bash
ros2 run lhr_cpp parity --adapter lhr_track_builder.parity:TrackBuilderAdapter \
  --sim-time --bag "$BAG" --report track-builder-parity.json
ros2 run lhr_cpp parity --adapter lhr_track_builder.parity:TrackBuilderAdapter \
  --sim-time --bag "$BAG" --topic cones=/lhr/sensor/cones_detected
```

The adapter uses the node's defaults, which are the gate's settings with
fusion. For a run with other settings, give its parameter file with
`--params`. Without fusion the gate sets `boundary_use_color: false`.

To check the port on the gate, run the default gate once with each version
on the same build, from `autonomy/ros2`. Then run the parity above on its
bags, with both cone topics:

```bash
OUT=data/tb-python EXTRA='track_builder_impl:=python' ../testing/tools/gate/run_gate.sh
OUT=data/tb-cpp EXTRA='track_builder_impl:=cpp' ../testing/tools/gate/run_gate.sh
```

Measure the cost of the two versions on jet-sone at MAXN with stock clocks,
on the same bags. Record `jetperf status` with the result. Node mode runs
both nodes on wall time, as on the car, so leave out `/clock`. Gate runs
record at about 0.2x real time, so `--rate 5` replays the inputs at about
the car's rate:

```bash
ros2 run lhr_cpp timing core --adapter lhr_track_builder.parity:TrackBuilderAdapter \
  --sim-time --params track-builder.yaml --bag "$BAG" --report track-builder-core-timing.json
ros2 run lhr_cpp timing node --python lhr_track_builder/track_builder \
  --cpp lhr_track_builder/track_builder_cpp --bag "$BAG" \
  --input /lhr/perception/cones_classified --input /lhr/vehicle/odom \
  --output /lhr/track/centerline --rate 5 --report track-builder-node-timing.json \
  -- --params-file track-builder.yaml -p use_sim_time:=false
```

`track-builder.yaml` holds the run's node parameters, from
`ros2 param dump /track_builder`. The node publishes on a 5 Hz timer, so
read the CPU column of node timing, not its count of answered inputs.

### Results

The [port's campaign](../../../testing/2026-12-18-track-builder-cpp-port/README.md)
has the full tables:

- Parity on 72 jet-sone gate runs: 17,372 centerlines on
  `/lhr/perception/cones_classified`, and 8,685 on 36 of those runs on
  `/lhr/sensor/cones_detected` without color, 0 differ.
- Gate: 21 of 21 for C++ and for Python on the same commit.
- Timing on jet-sone: the C++ node uses 16 to 20x less CPU per input and a
  third of the memory. A C++ tick is about 6x faster.

Qhull takes most of a C++ tick after a new cone map. SciPy runs the same
Qhull code, so that tick cannot get much faster without a different
triangulation, which would change outputs. The C++ core keeps the
triangulation and the `boundary` candidates until the next cone map, so a
tick without a new cone map skips them. Through the binding, the odometry call is slower than a Python attribute
store. The C++ node calls the core directly.

## Skidpad planning

Gazebo uses [`lhr_skidpad_planner`](../lhr_skidpad_planner/README.md) by default.
This section describes the Python reference and the shared planner behavior.

The figure eight crosses itself, so a centerline built from live cones is
ambiguous at the crossing. `mission:=skidpad` (with `track_style:=skidpad`)
replaces `track_builder` with `skidpad_planner`, which follows the known
rules geometry instead ([#114](https://github.com/LonghornRacingElectric/lhre/issues/114)).
The layout and its frame live in
[`lhr_trackgen.skidpad_geometry`](../lhr_trackgen/README.md#skidpad), shared
with the world generator, the mission manager and the metrics.

**Acquisition, from geometry.** The car stages at a known spot (DD.4.3:
foremost part 15 m before the timing line, on the entry lane), so its first
odometry pose plus that distance is a prior for the whole layout. While the
car is parked, `skidpad_fit.fit_layout` pulls the prior onto the cones on
`cone_topic`: it assigns each cone to the nearest of the four rings at their
cone-center radii (cones stand outside the 3.0 m path, so a center is half a
base off its line), solves for the rigid layout pose with a robust loss,
drops cones more than `fit_inlier_distance` off a ring and solves again until
the assignment stops changing. Orange lane and timing cones fall out as
outliers. A fit counts only with `fit_min_cones_per_circle` inliers on each
circle, two on each ring, `fit_min_arc_deg` of arc per circle, an inlier RMS
under `fit_rms_limit`, all three pose terms observable, and a pose within
`fit_max_offset_m` and `fit_max_heading_deg` of the prior. The prior's
heading also settles the mirror ambiguity: the two circles are the same shape.

Color is not part of the fit. LiDAR side labels mean nothing on a circle,
and from staging the ZED's 110 degree view holds about two outer cones per
circle, so requiring camera color kept acquisition waiting forever. With
`color_topic` set (the launch sets fusion's `/lhr/perception/cones_fused`),
camera-confirmed blue and yellow are a check: a fit is refused when at least
three of them disagree with the ring the fit puts them on and they outnumber
the ones that agree. That catches a fit facing the wrong way without making
color a gate.

Until `fit_stable_frames` consecutive fits agree within `fit_stable_m` and
1 degree, the planner publishes an empty centerline, so the mission manager
stays OFF and the car does not move. Then it publishes the layout pose on
`/lhr/skidpad/layout` (latched) and starts the route.

**Route.** `skidpad_route.SkidpadRoute` is one finite traversal in the
layout frame: the entry lane from the car to the timing line, the right
circle twice clockwise, the left circle twice counterclockwise, then the exit
lane to `exit_distance_m`. The repeated circles share every coordinate, so
the car's progress is searched only just ahead of where it already is, and
only a forward crossing of the timing line moves it to the next lap
(`SkidpadLaps`, the same counter the mission manager uses). The planner
publishes the `route_ahead_m` of route ahead of the car on
`/lhr/track/centerline` every 50 ms, which pure pursuit drives as it drives
any open path, braking to a stop at its end. The circles are driven at the
lane centerline radius (9.125 m), at pursuit's own speed (`v_max` and
`a_lat_max`); there is no separate skidpad speed.

**Driving needs no cones.** The route runs on odometry against the fitted
layout, so a fusion hiccup or stale cones cannot stop it. While cones keep
arriving, each is a refit started from the current layout: one that moves it
less than `refit_max_step_m` and `refit_max_step_deg` is applied at
`refit_gain`, and `/lhr/skidpad/status` reports the count and the last
correction. The detector's map averages each cone over the run, so this
follows the map, not the latest scan: it shows drift and corrects it slowly,
it does not relocalize per scan. That needs per-scan detections, a follow-up.

**Faults escalate.** Leaving the route by more than `max_cte_m`, crossing
the timing line out of order, or passing it without a lap latches a fault:
the centerline goes empty and the planner publishes `true` on
`/lhr/mission/emergency` every tick, as `safety_node` does, so the mission
manager goes to EMERGENCY instead of the car sitting in DRIVING. Odometry
older than `odom_timeout_s` only withholds the path; `safety_node` owns
stale odometry. A planner fault stays latched for the launch. The route does
not restart on a mission reset either: after a safety trip and reset the car
drives on from where it stopped, and the mission manager keeps its lap count
for the same reason ([lhr_mission_manager](../lhr_mission_manager/README.md#skidpad)).

| Parameter | Default | Purpose |
| --- | --- | --- |
| `cone_topic` | `/lhr/sensor/cones_detected` | Cone positions, any namespace, `map` frame |
| `color_topic` | empty | Camera colors for the check; empty skips it |
| `fit_inlier_distance` | 0.3 | Ring residual (m) that keeps a cone |
| `fit_rms_limit` | 0.15 | Inlier RMS (m) a fit must stay under |
| `fit_min_cones_per_circle` | 6 | Inliers each circle needs (at least 3) |
| `fit_min_arc_deg` | 60.0 | Arc each circle's inliers must span |
| `fit_max_offset_m` | 1.5 | How far the fit may move from the staging prior |
| `fit_max_heading_deg` | 10.0 | How far it may turn from the prior |
| `fit_stable_frames` | 5 | Consecutive agreeing fits before acquisition |
| `fit_stable_m` | 0.1 | Agreement between consecutive fits (m) |
| `fit_range_m` | 20.0 | Only cones this close to the car take part |
| `refit_max_step_m` | 0.3 | Largest refit move followed while driving |
| `refit_max_step_deg` | 2.0 | Largest refit turn followed while driving |
| `refit_gain` | 0.3 | Share of an accepted refit applied (at most 1) |
| `route_ahead_m` | 10.0 | Route published ahead of the car |
| `exit_distance_m` | 15.0 | Where the exit lane path ends, past the line |
| `max_cte_m` | 1.0 | Distance off the route that faults |
| `odom_timeout_s` | 0.5 | Odometry age that withholds the path |

The Gazebo launch exposes each as `skidpad_<name>` in both perception
branches ([lhr_gazebo](../lhr_gazebo/README.md#skidpad)).
`test/test_skidpad_fit.py`, `test_skidpad_route.py` and
`test_skidpad_planner.py` cover the fit from what staging sees, outliers,
the prior gate, the route order, faults and their escalation.

## Trace replay paths

Pass `trace_replay_lineage:=true` to the headroom harness or Gazebo launch.
The default is `false`. The C++ node then logs the stamp of the cone map and
of the path for each path that it publishes. The map stamp is zero for an
empty path, and for a map whose cones do not all have the same stamp. A cone
that the core drops for a NaN or an infinity still counts for the stamp. See the
[headroom instructions](../../../testing/2026-12-05-orin-headroom/README.md#trace-c-replay-lineage).
