# Track Builder

`lhr_track_builder` turns detected cone markers into an ordered centerline on
`/lhr/track/centerline`. It also publishes green centerline visualization
markers on `/lhr/track/centerline_markers`. For each cone map that it receives,
it publishes the newest cone stamp on `/lhr/track/centerline/cone_map`, so that
`safety_node` can stop the car when the maps stop
([`PERCEPTION_STALE`](../lhr_safety/README.md#checks)). The stamp of a map without
cones is 0. This does not depend on
the pairing strategy. The skidpad event uses the
[C++ skidpad planner](../lhr_skidpad_planner/README.md).

The parameter `mission` is empty by default, and the node then always works. With a
name, it publishes nothing while `/lhr/mission/selected` has another one. On the car,
[the planners of all missions run](../lhr_jetson/README.md#one-planner-for-each-mission),
so only one of them can send a path. The node still stores the cones and the pose,
because some sources send a latched cone map only once.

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
as uncolored, so none has a travel direction. The Gazebo launch uses this
mode under `perception:=lidar` without fusion.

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
  path can take a normal step, and steps past a lone cone only where no
  retained path can take a fallback step. Steps to a gate that keeps one cone
  come after these, and steps past a hole in one side come last. If none can
  advance, the best current prefix is returned. Otherwise, after `beam_depth`
  expansions, the lowest-cost surviving path is returned without reversing it.
  Constraints also apply to two-point inputs.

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
ros2 run lhr_track_builder track_builder_cpp --ros-args \
  -p chaining_alg:=constrained_greedy \
  -p max_step_m:=4.0 -p max_turn_deg:=70.0 \
  -p distance_weight:=1.0 -p heading_weight:=1.0
```

To select beam search:

```bash
ros2 run lhr_track_builder track_builder_cpp --ros-args \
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
and sparse and wide gates. The Python tests run on the core through its
binding, `test_track_builder_core.cpp` has the same cases for the sanitizers,
and `test_track_builder_shell.cpp` covers the messages and the parameters.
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
  most 50 degrees from the current pair's. The second form follows tight
  sparse corners, where each gate turns by a whole gate's angle but leans
  from the step, a chord, by only half of it: on a 5 m radius with gates
  40 degrees apart, the first form alone rejected every gate. The turn limit
  keeps a step that swings sideways onto the boundary pair beside the
  current gate from qualifying, as it did on FSG and FSI when the real next
  gate was wide. Colors do not replace these tests
  ([#616](https://github.com/LonghornRacingElectric/lhre/issues/616)). With
  one wrong color, two consecutive cones on one boundary are a blue-yellow
  pair, and the chain then went to the boundary. The limit is 50 degrees
  because a hairpin with a 4.5 m center radius and a gate each 3.5 m turns by
  45 degrees at each gate.
- **The first point is a pair the car faces.** The chain starts at the
  nearest candidate within `2 * max_step_m` whose normal leans at most
  30 degrees from the vehicle yaw, so it never starts on a boundary pair
  next to the car, or on a pair across the map. If none qualifies, it starts
  at the nearest candidate. A car in a hole of one side starts beside the other
  side, see below.
- **The path starts at the last gate that the car passed.** When the chain
  starts ahead of the car, the path gets one more point in front of it: the
  nearest pair behind the car that the car faces. It must be at most
  `max_step_m` from the car, and the step from it to the start of the chain
  must turn at most 30 degrees from the vehicle yaw. The chain then follows
  the direction of that step. `pure_pursuit` estimates the curvature from the
  path on both sides of the car. A path that starts ahead of the car hides
  the bend that the car is in, so the car accelerated too early at the exit
  of a tight hairpin and hit a cone.
- **Gaps are bridged only as a fallback.** When no candidate qualifies
  inside the normal limits, a step may go up to `2 * max_step_m` (8 m by
  default) and to a wide pair up to `track_width + 2 * track_width_tolerance`
  (5.5 m by default). A fallback keeps the sector and must cross the pair it
  lands on squarely (the second form above, but with a turn of at most
  45 degrees), because a bridge can reach the far leg of a hairpin. Nor may
  it cross a pair against its colors (blue
  on the left of travel, yellow on the right). A normal step always wins:
  constrained greedy bridges only when no normal step qualifies, and beam
  search only at a depth where no retained path has a normal step. Courses
  with normal steps throughout do not change. Without pair geometry (raw
  points, `nearest`, `classified`), the chain never bridges.
- **A tight hairpin with colors gets a larger turn limit.** On a hairpin with
  a 4.5 m center radius and a gate each 4 m, each gate turns by 51 degrees,
  so the limits above end the path. When no candidate and no fallback
  qualifies, the chain can take a step of at most `1.25 * max_step_m` (5 m by
  default) to a gate that turns by at most 60 degrees. The rules let the cones
  of one boundary stand 5 m apart. The gate must have one blue and one yellow
  cone, and the step keeps the other limits of a fallback. Two more limits
  apply:
  - The gate has two other cones than the current gate. One wrong color makes
    a pair from a cone of the current gate and the next cone on the same
    boundary. Without this limit, the path left the course on 14 of 1600 maps
    of FSG and FSI with one wrong color, not on 6.
  - The step stays half of the narrowest gate (1.25 m by default) away from
    every cone.
- **A step can pass a lone cone.** Where one cone of a gate is missing, no
  pair is there, and the next gate can be too far for a fallback. On FSG, one
  missing cone then ended the path and stopped the car in 34 of 186 cases
  ([#617](https://github.com/LonghornRacingElectric/lhre/issues/617)). So
  when no step above qualifies, the chain looks for a gate up to
  `2.5 * max_step_m` (10 m by default) ahead that turns at most 60 degrees,
  and for a cone between the two gates on the left or the right side of the
  lane. The path goes half a lane beside that cone and then to the gate. Each
  of the two halves must be a valid fallback step. The path does not cross
  the gap in these cases:
  - No cone is on either side of the lane, as when a full gate is missing.
  - Straight ahead of one of the two gates, the cone is on the other side.
  - A half of the step comes within half of the narrowest gate (1.25 m by
    default) of a cone, for example a cone in the middle of the lane.

  A cone with a wrong color removes its gate in the same way, and the same
  step passes it. The path can still end, and the car then stops, where one
  missing cone leaves gates more than 10 m apart or in a tight corner. With a
  limit of 12 m, one uncolored FSG run with 10% of the cones missing left the
  course.

  We drove a kinematic car with `pure_pursuit` around FSG and FSI, with one
  fault in each run and a run for each of the 344 cones. "Hits" counts the
  runs that hit a cone or leave the course:

  | Fault | Colors | Stops before | Stops after | Hits before | Hits after |
  | --- | --- | ---: | ---: | ---: | ---: |
  | One cone missing | none | 44 | 8 | 3 | 2 |
  | One cone missing | correct | 44 | 8 | 15 | 1 |
  | One wrong color | others correct | 35 | 5 | 202 | 0 |

  The price was a limit on the tightest hairpins with correct colors. Before,
  the path could start and turn on the diagonal pairs of a blue and a yellow
  cone. The same car drove clean colored hairpins, 20 runs for each radius
  and gate spacing, and lapped this many:

  | Center radius | Gate each | Laps before | Laps after |
  | --- | --- | ---: | ---: |
  | 4.5 m | 2 m, 3 m, 3.5 m and 4 m | 20, 20, 20, 20 | 20, 20, 20, 20 |
  | 4 m | 2 m, 3 m, 3.5 m and 4 m | 20, 15, 19, 13 | 20, 20, 9, 5 |
- **The next gate can keep one cone of the current gate.** Cones 4 to 5 m
  apart are often not side by side, and the pair between two of them then
  leans by more than 30 degrees. The same occurs in a hairpin with no colors.
  Before, the path ended there, and the car stopped on a straight or in the
  turn ([#669](https://github.com/LonghornRacingElectric/lhre/issues/669)).
  So when no step above qualifies, the chain can take a step to a pair with
  one cone of the current gate and one new cone. These limits apply with and
  without colors:
  - The step is at most `max_step_m` long and stays in the sector.
  - The pair leans at most 50 degrees from the direction halfway between the
    current heading and the step.
  - The lane is at least `track_width - track_width_tolerance / 2` wide (3 m by
    default). The width is the distance from the cone that stays to the line
    through the two other cones. Three cones on one boundary give a narrow
    lane.
  - The step does not cross a pair against its colors.
- **The path goes past a hole in one side.** Where two or more cones in a row
  are missing on one side, no pair is there. Before, the path ended at the hole
  and the car stopped for good
  ([#681](https://github.com/LonghornRacingElectric/lhre/issues/681)). So
  when no step above qualifies, the chain follows the cones of the other side.
  It starts at a cone of the current gate, and the path goes half a lane beside
  each cone. The width of the lane is the mean of the widths at the two gates.
  A line of cones alone does not show that it is a side of this lane, because
  it can be a side of the next lane. So the line must come to a gate that has
  its last cone on the same side. These limits apply:
  - The line has at most 8 cones after the gate. Two of them are at most
    `2 * max_step_m` (8 m by default) apart, so the path does not cross a place
    where both sides have a hole.
  - The line and the path turn at most 45 degrees at each cone.
  - The line does not turn by more than 20 degrees and then turn back by more
    than 20 degrees. A line to the lane next to this one does that. The gate at
    the end counts as a turn too.
  - The next gate leans at most 30 degrees from the line. Its width is inside
    the filter, and the path does not cross it against its colors.
  - A cone of the other color is not in the line. A first cone with no color is
    not in the line if it is nearer to the other cone of the gate and
    straighter ahead of it.
  - The path stays half of the narrowest gate (1.25 m by default) away from
    every cone.

  The limits are not a proof. When false cones or a start gate end the path, a
  step can still go to the lane next to this one. We drove 500 random runs with
  false or missing cones and compared the path within 8 m of the car with and
  without these rules. In 16 of 170,000 planner steps, only the path with the
  rules left the lane. In 31 steps, only the path without them did.
- **A car in a hole starts beside a side.** When no gate within `max_step_m`
  has the car between its cones, the path starts beside the last cone that the
  car passed, or beside the next cone if there is none. It follows that side as
  above. The line from this cone to the next one leans at most 30 degrees from
  the vehicle yaw, and the car is at most `track_width` inside it. If neither
  side leads to a gate, the path starts at the nearest pair, as before.
- **The path goes on where the end of a hole is out of sight.** The detector
  sees 20 m, so the gate after a long hole comes late. When the path of
  constrained greedy ends before 15 m, it goes on beside the cones of one side.
  Here no gate shows that the cones ahead are a side of this lane, so the
  limits are smaller:
  - Before the hole, a second gate also has a cone on this line.
  - The line turns at most 30 degrees at each cone. The distance to the next
    cone is at most 1.5 times the distance before the hole, and at most 8 m.
  - The line ends at a cone that has a gate on its outer side. That cone can be
    a cone of the next lane.
  - The path never goes beside the last cone, because the lane can end there.
    The path ends at that place, so the car brakes for it.

  Beam search does not do this.
- **A short path tries again.** The large orange cones of the start gate stand
  outside the lane. The pair of one of them and a lane cone on the same side
  can face the path. Before, the chain went to that pair, and the path ended
  there or left the lane. Colors do not prevent this, because an orange cone
  can arrive with no color or with a wrong one. So when the path of constrained
  greedy ends before 15 m, the chain tries the steps that it did not take. It
  starts with the last gate of the path, so that the path changes as late as
  possible. It takes the first path that is at least 2 m longer. Three limits
  apply:
  - A step of the other path is at most `1.25 * max_step_m` long. Only a later
    step past a lone cone can be longer.
  - Its first step turns less than two times the sharpest turn of the short
    path. A path that ends without a turn is at the end of the mapped lane.
    There, another step can lead to a different part of the course.
  - The chain tries at most 50 steps, which limits the time of a tick.

  Beam search does not try again. It keeps `beam_width` paths, and that does
  not prevent each wrong pair at a start gate.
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

The constants are `kMaxPairLeanDeg`, `kMaxPairTurnDeg`, `kMaxBridgeTurnDeg`,
`kMaxTightTurnDeg`, `kFallbackFactor`, `kMaxAdjacentLeanDeg`,
`kConeSpacingFactor`, `kShortPathM`, `kMinLongerM`, `kMaxRetryTurnFactor`,
`kMaxRetries`, `kLoneConeStepFactor`, `kMaxLoneConeTurnDeg`,
`kMaxSideTurnDeg`, `kMaxSideCones`, `kMaxTurnBackDeg`, `kMaxOpenTurnDeg`,
`kMaxSpacingRatio`, `kMaxPublishedSpacingM` and `kLoopArcFactor` in
[`track_builder.cpp`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/ros2/src/lhr_track_builder/src/track_builder.cpp).
They are not parameters: a course that needs its own planner setting is a
stack gap. Tests in `test_chaining.py` pin a sparse uncolored corridor, a
colored one, a sparse arc under five labelings, a boundary pair next to the
car or beside the current gate, the start bound, the last gate that the car
passed, wide gates and their width bound, the fallback order in both
chainers, one wrong color, one missing cone and one missing gate, each
limit of the step past a lone cone, of the step in a tight hairpin, of the
step to a gate that keeps one cone and of the second try, 900 layouts of a
start gate, holes of two to four cones on a straight and in a turn, each limit
of the steps past them, a car in a hole, a hole with its end out of sight, holes
and lane ends beside another lane, the travel direction, the far leg of a
hairpin, the step split and the end before a lap, including its radius.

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

## C++ node

`track_builder_cpp` is the node, named `track_builder`. It is a C++ core in a
component shell
([ADR-020](../../../../docs/architecture/020-cpp-node-packages.md)).

| Piece | Files |
| --- | --- |
| Pairing, chaining and the core that holds the cone map | `track_builder.hpp`, `src/track_builder.cpp` |
| Triangulation (Qhull) | `src/delaunay.hpp`, `src/delaunay.cpp` |
| Assignment for `classified` pairing | `src/assignment.hpp`, `src/assignment.cpp` |
| ROS | `track_builder_shell.hpp`, `src/track_builder_shell.cpp` |
| Binding | `src/binding.cpp` (`lhr_track_builder_core`) |

The core has three calls. `cones(observations)` replaces the cone map,
`odom(x, y, yaw)` stores the pose, and `tick()` returns the centerline for the
timer to publish. `TrackBuilderConfig` holds the parameter defaults, and the
shell declares each parameter from it. No parameter comes from `vehicle/`.

`cones()` drops a cone with a NaN or an infinite coordinate, and
`dropped_cones` gives the count for the last cone map
([#555](https://github.com/LonghornRacingElectric/lhre/issues/555)). The node
logs the count, at most once in 5 s, and builds the track from the other
cones. Before, a NaN cone made the triangulation throw on every tick until the
next cone map. The exception escaped the timer, and in a component container
that stops every node, the drivers included. An observation that is dropped
does not move a cone with the same ID.

The node refuses these parameters at startup
([#565](https://github.com/LonghornRacingElectric/lhre/issues/565)):

- A NaN or an infinity in any parameter that is a float.
- An unknown `chaining_alg`. Before, the node started, and the timer threw
  when a path had three or more midpoints.
- An unknown `pairing_strategy`, or a chaining parameter outside the limits
  in [Chaining](#chaining).

A negative `max_points` does not fail. It drops points from the end of the
path.

With a NaN or an infinity in the odometry pose, the node publishes no
centerline and logs a warning at most once in 5 s. All four strategies do
the same. The path starts at the car, so no path is right. Before,
`boundary`, `nearest` and `classified` published a wrong path. With a bad
position, it started at the first cones in the map. With a bad yaw, it
started at the car and could run backwards. The next finite pose gives a
centerline again. `odom_finite` on the core is false while the pose is bad.

The node sends nothing, not an empty path, so the track builder does not
stop the car for one bad sample. The stop for a longer fault comes from two
other nodes:

- `safety_node` trips on a bad position in the odometry (`EKF_DIVERGED`),
  after one sample. It does not read the orientation.
- `pure_pursuit` sends no command on a bad pose, and `safety_node` then
  trips on `CMD_STALE`. Without `safety_node`, `pure_pursuit` commands zero
  speed when an open path is older than `path_timeout_sec` (1 s).

`boundary_graph` published an empty path before, which stopped the car at
once. Without `safety_node`, that stop now takes up to `path_timeout_sec`.

### Same output to the last bit

The core gives the centerlines of the Python node that it replaced
([#376](https://github.com/LonghornRacingElectric/lhre/issues/376)) to the last
bit, so recorded runs stay valid as references. Keep these choices when you
change the core:

- **Qhull with SciPy's options.** Grids of cones, and generated straights, have
  four cones on one circle, so two triangulations are equally valid. The core
  calls Ubuntu's Qhull 2020.2 (`libqhull`) with the options of
  `scipy.spatial.Delaunay` (`Qbb Qc Qz Q12 Qt`), so it splits them the same way.
  SciPy 1.11 has its own copy of Qhull 2019.1. The two gave the same triangles on
  3,971 test sets, grids and rings included. `test_numerics.py` checks this in CI.
- **SciPy's assignment solver.** `src/assignment.cpp` is a port of
  `scipy.optimize.linear_sum_assignment`, so equal costs resolve the same way.
- **CPython's math.** `math.hypot` and `math.dist` round differently from
  `sqrt(x * x + y * y)` in the last bit, and Python's `x ** 2` calls `pow()`,
  which differs from `x * x`. The core has CPython's `vector_norm` and calls
  `pow()`. `test_numerics.py` compares them with Python on 20,000 inputs.
- **No fused operations.** The core and the shell build with
  `-ffp-contract=off`. GCC on aarch64 would otherwise fuse a multiply and an add
  into one rounding.
- **The lowest index wins a tie.** A repeated cone ID keeps its first place in
  the map and takes its last position.

One case is not checked. The Python node's `boundary_graph` used NumPy dot
products, and a BLAS library with fused multiply-add on jet-sone could differ
in the last bit. That can change only a threshold decision, never a midpoint.

### Tests

- `test_track_builder_core` (gtest) runs the cases of `test_chaining.py`,
  `test_boundary.py` and `test_centerline.py` in C++, so that they also run
  under the sanitizers. It has more cases for the rest of the core:
  - the step limit, the unit of the distance cost and the direction of a
    `greedy` path
  - the pair order of `nearest` and both width limits of `classified`
  - for `boundary`, the start of the path on a track that is not along the
    map's x axis, the travel direction that cone colors give and the limits of
    the turn between two gates (50 degrees, and 45 degrees for a fallback)
  - for `boundary_graph`, each limit that ends the route, the turn limit, a
    route behind the car, a route onto a boundary and a dead end near the car
- `test_track_builder_shell` (gtest) covers the parameters (names, defaults,
  overrides and rejections), the message decoding and encoding, NaN cones, a
  step of the system clock, a node whose mission is not selected and the replay trace. Two tests cover the wiring:
  - `GivesEachParameterToTheCore` changes one core parameter at a time. The
    path must change as the core's path does.
  - `PublishesTheCenterlineFromTopicsOnTheTimer` sends a latched cone map,
    odometry and `/clock` to the running node with intra-process messages. It
    works out the centerline of a straight track by hand. Each published path
    and marker array must match it: points, frame and stamp. An empty map must
    give an empty path.

  `SaysWhichConeMapItHas` checks the stamp for `safety_node`: one for each map
  with cones, also for the latched map, and none for a path from an old map.

  The file turns DDS discovery off. Two runs on one ROS domain thus do not
  receive the messages of each other.
- `test_chaining.py`, `test_boundary.py` and `test_centerline.py` run on the
  core through the binding. `test_numerics.py` compares the math with Python
  and the triangles with SciPy.
- `test_parity.py` replays a synthetic bag with five settings. It also gives
  the core bad odometry, and 100 random cone maps for each strategy and
  chaining algorithm. It compares the centerlines with `parity_golden.json`
  ([golden files](../lhr_cpp/README.md#golden-files)). The Python core
  recorded it before its removal. Six entries of `boundary` pairing, five
  with colors and one without, are from the C++ core, because the chain rules
  changed after that.

No test covers the durability of the two outputs. The controller and the
mission manager read the path with volatile subscriptions, so a latched output
changes nothing for the car.

### Parity and timing

`lhr_track_builder.parity:TrackBuilderAdapter` feeds the core each recorded
cone map and odometry message, and ticks it on the node's 200 ms timer. It
returns every centerline: the header and each point's `x` and `y`. Use it to
show that a change to the core keeps its outputs: record them before the change
and compare after it. There is no tolerances file, because every value must
match exactly. The adapter leaves out the markers, because the shell builds them
from the same points. `test_track_builder_shell.cpp` checks their fields.

The cone input defaults to `/lhr/perception/cones_classified`, the gate stack's
planner input. Gate bags also have `/lhr/sensor/cones_detected`, which the LiDAR
branch without fusion reads. For that input, add
`--topic cones=/lhr/sensor/cones_detected`. Set `BAG` to a gate run's `bag/`
directory, and give each recording its own `--bag`:

```bash
ros2 run lhr_cpp parity --adapter lhr_track_builder.parity:TrackBuilderAdapter \
  --sim-time --bag "$BAG" --record before.json
# Change the core and build, then:
ros2 run lhr_cpp parity --adapter lhr_track_builder.parity:TrackBuilderAdapter \
  --sim-time --bag "$BAG" --reference before.json
```

The adapter uses the node's defaults, which are the gate's settings with
fusion. For a run with other settings, give its parameter file with
`--params`. Without fusion the gate sets `boundary_use_color: false`.

Run the timing on jet-sone at MAXN with stock clocks, on the same bags. Record
`jetperf status` with the result. Node mode runs the node on wall time, as on
the car, so leave out `/clock`. Gate runs record at about 0.2x real time, so
`--rate 5` replays the inputs at about the car's rate:

```bash
ros2 run lhr_cpp timing core --adapter lhr_track_builder.parity:TrackBuilderAdapter \
  --sim-time --params track-builder.yaml --bag "$BAG" --report before-core.json
ros2 run lhr_cpp timing node --node lhr_track_builder/track_builder_cpp --bag "$BAG" \
  --input /lhr/perception/cones_classified --input /lhr/vehicle/odom \
  --output /lhr/track/centerline --rate 5 --report before-node.json \
  -- --params-file track-builder.yaml -p use_sim_time:=false
```

After the change, run them again with `--baseline before-core.json` and
`--baseline before-node.json`. `track-builder.yaml` holds the run's node
parameters, from `ros2 param dump /track_builder`. The node publishes on a 5 Hz
timer, so read the CPU column of node timing, not its count of answered inputs.

### Results of the port

The [port's campaign](../../../testing/2026-12-18-track-builder-cpp-port/README.md)
compared this node with the Python node that it replaced. It has the full
tables:

- Parity on 72 jet-sone gate runs: 17,372 centerlines on
  `/lhr/perception/cones_classified`, and 8,685 on 36 of those runs on
  `/lhr/sensor/cones_detected` without color, 0 differ.
- Gate: 21 of 21 for C++ and for Python on the same commit.
- Timing on jet-sone: the C++ node uses 16 to 20x less CPU per input and a
  third of the memory. A C++ tick is about 6x faster.

Qhull takes most of a tick after a new cone map. A faster tick needs a different
triangulation, which would change outputs. The core keeps the triangulation and
the `boundary` candidates until the next cone map, so a tick without a new cone
map skips them.

## Skidpad planning

[`lhr_skidpad_planner`](../lhr_skidpad_planner/README.md#skidpad-planning) plans
the skidpad event. `mission:=skidpad` starts it in place of `track_builder`,
because a centerline built from live cones is ambiguous where the figure eight
crosses itself.

## Trace replay paths

Pass `trace_replay_lineage:=true` to the headroom harness or Gazebo launch.
The default is `false`. The node then logs the stamp of the cone map and
of the path for each path that it publishes. The map stamp is zero for an
empty path, and for a map whose cones do not all have the same stamp. A cone
that the core drops for a NaN or an infinity still counts for the stamp. See the
[headroom instructions](../../../testing/2026-12-05-orin-headroom/README.md#trace-c-replay-lineage).
