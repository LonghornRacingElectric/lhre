# Track Builder

`lhr_track_builder` turns detected cone markers into an ordered centerline on
`/lhr/track/centerline`. It also publishes green centerline visualization
markers on `/lhr/track/centerline_markers`.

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
  centerline candidates.

To use the original geometry-only Delaunay pairing, set
`pairing_strategy:=boundary` and `boundary_use_color:=false`. This disables
same-color rejection and filters edges only by track width, even when colors
are available. The default `boundary_use_color:=true` retains color-aware
filtering. Edges involving unknown-color cones are accepted by geometry in
either mode.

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
`max_points` candidates. Without odometry, it starts at midpoint zero.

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
- `fixed_width_beam_search` uses the same initial heading, moving sector,
  duplicate suppression, and step score, but retains up to `beam_width` partial
  paths at each depth. Each path has its own heading and remaining candidates.
  All valid extensions compete globally by accumulated step cost; multiple
  survivors can come from the same parent. Exact cost ties use the sequence of
  input indices. Dead ends are discarded when other paths can advance. If none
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
sections; increase it if legitimate gaps terminate the path. The sector does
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
classified pairing, deletion-marker handling, and unclassified-cone warnings.
Run them in the ROS environment with
`colcon test --packages-select lhr_track_builder` from the workspace root.

See the [ROS 2 workspace reference](../../README.md#lhr_track_builder-track_builder)
for topics and all parameters.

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


## Skidpad planning

`mission:=skidpad` in the Gazebo launch replaces this package's autocross
planner with `skidpad_acquisition` (the executable name is retained). It
acquires the layout, validates colored entry/gate observations, and follows
`ENTRY -> RIGHT_1 -> RIGHT_2 -> LEFT_1 -> LEFT_2 -> EXIT -> STOPPED`. The rigid template's dimensions live
in `lhr_trackgen.skidpad_geometry`, shared with world generation. Inputs are
`cone_topic` and `/lhr/vehicle/odom`, both in `map`. Simulated
perception uses `/lhr/sensor/cones_detected`. LiDAR uses the fusion node's
`/lhr/perception/cones_verified` and `require_camera_colors:=true`, which
accepts only physical camera blue/yellow/orange namespaces. Inferred sides
cannot authorize a route. Camera exposure timestamps must be fresh, and a
repeated exposure cannot increase the stable-frame count. Confirmed circular
and orange positions from the sensor map are retained within the run across
camera occlusion, even before they enter the planner ROI. Circle fitting,
approach and gate authorization filter that measured history to the current
planner range/FOV after motion; a remembered out-of-ROI gate cannot authorize
entry. A later confirmed color
replaces an ID's prior role. Removed map IDs and IDs displaced by more than
twice `fit_inlier_distance` lose their retained observations. Unknown LiDAR positions can support the circle geometry, but never count
toward the required camera-colored support on each boundary. This uses
measured history, never inferred sides.
Empty or stale
camera input stops approach; loss during a route latches the existing hold.

The planner filters every candidate to a rear-axle-centered radius of 15 m
and a forward 240-degree FOV (including after vehicle motion). Smaller views
are supported. Larger views are rejected. Sim perception additionally disables
accumulation, so its output contains only currently visible cones. LiDAR's map
is filtered again at the planner; this does not change the physical sensor FOV.

Only translation and orientation are fitted. Initial guesses come from cone
chords: two points and a known boundary radius give two candidate centers.
Candidates are scored against both radii, merged within twice the inlier
distance, and paired when their separation is within four times the inlier
distance of the published center separation. The initial vehicle heading
resolves the template's symmetry; template +y points along entry. No staging
translation, world SDF, or generated cone coordinates enter the fitter.

At most 48 spatially spread observations generate chords; all unique input
observations score candidates and participate in the initial refinement. The best bounded
set of rigid-pose hypotheses, including the previous fit when competitive,
is refined using `soft_l1` nonlinear least squares and an analytic Jacobian.
After the first solve, cones outside `fit_inlier_distance` are excluded from
both the residual vector and analytic Jacobian of the next solve. Assignments
and the inlier mask are recomputed against all original unique observations
after each solve, so a cone can re-enter if the refined pose supports it.
Each solve holds both assignments and the mask fixed. Acceptance requires
both to stabilize within five rounds, including the initial solve; otherwise
that hypothesis is rejected. The final pose, RMS, rank and support checks use
the same retained set. `fit_inlier_fraction` still uses the original unique
observation count as its denominator, so trimming cannot hide poor coverage.
Translation is unrestricted, while yaw stays
within the configured heading prior. Fits on a yaw bound, rank-deficient fits,
insufficient angular/boundary support and comparable conflicting fits are
rejected. Unique cone positions must support both circles and both radii.
Displaced-cone regressions compare the accepted pose and support with a fit
omitting that cone, across all four boundaries, inward/outward offsets and
partial views of a noisy transformed layout. Distance rejection cannot identify
a displaced cone that still lies on another compatible boundary. Rejected
cones have no contribution to the final solve, but can affect initialization
and which hypothesis is selected.
Known blue/yellow labels constrain assignments: left inner/right outer are
blue, left outer/right inner are yellow. Uncolored observations can support
geometry acquisition, but route authorization also requires at least two
colored inliers on each boundary. Experimental side inference is not a
substitute for verified color perception. Orange markers are excluded from
circle fitting. The fitted circle centers locate the timing line. At least
one orange row next to that line must have measured cones on both lateral
sides, aligned within 0.2 m. The nearer row can hide the farther row from the
camera; unobserved cones are not invented or required to be visible.
Camera orange supplies observations to both role validators:
the route's fitted-frame checks separate the entry/exit lane from the pairs
bracketing the timing line. This infers event role, not physical cone size;
size classification is not supplied by the current camera classifier.

Acquisition phases are `ACQUIRE`, `APPROACH`, `HOLD`, and `ACQUIRED`.
A robust parallel-line fit to the observed small orange lane cones can
supply a finite approach path while the layout fit stabilizes. It requires
three cones per side spanning at least 3.8 m (a 4 m nominal span with
0.2 m allowance for measured cone centroids), width 2.8-3.2 m, heading within
15 degrees of the car, side slopes within 5 degrees, and 0.2 m residuals.
Vehicle footprint clearance and stopping room shorten the supported path.
No fresh orange camera observations means no LiDAR approach authorization.
The raw uncolored LiDAR map cannot authorize entry.

Only mission `DRIVING` permits a nonzero speed cap. Creep is bounded by
0.5 m/s and 5 m accumulated odometry travel. A conservative simulation envelope
uses 0.5 m/s² braking, 0.5 s latency and a 0.5 m margin. These are simulation
assumptions, not validated hardware braking performance. Stale inputs,
invalid frames, insufficient corridor support or exhausted travel cause a hold;
odometry jumps latch a fault until node restart. `ACQUIRED` requires a stable
fit, an observed orange pair across the lane next to the center timing line,
verified colored boundaries, an entry corridor, and speed below 0.05 m/s
for one second. Route following starts only under mission `DRIVING`.

The fit is evaluated at 5 Hz, counting only new observation messages.
Persistence is a stability check, not independent statistical evidence.
The ideal sim view fits the circles from staging. It still creeps until the
large timing markers are observed; this never uses hidden world coordinates.
All thresholds below are initial simulation values, not measured vehicle limits.
Every parameter is exposed by the Gazebo launch with the same name and type.

| Parameter | Default | Meaning |
| --- | --- | --- |
| `fov_deg` | `240.0` | Forward total view, degrees; maximum 240 |
| `max_range_m` | `15.0` | Maximum view radius, m; maximum 15 |
| `cone_topic` | `/lhr/sensor/cones_detected` | Cone input; LiDAR launch selects `/lhr/perception/cones_verified` |
| `require_camera_colors` | `false` | Require fresh measured camera namespaces; LiDAR skidpad launch requires true |
| `acquisition_speed` | `0.5` | Creep cap, m/s; maximum 0.5 |
| `acquisition_distance` | `5.0` | Total travel budget, m; maximum 5 |
| `acquisition_timeout` | `0.5` | Input receipt freshness, seconds |
| `fit_rms_limit` | `0.10` | Maximum inlier radial RMS, m |
| `fit_inlier_distance` | `0.25` | Inlier radial distance, m |
| `fit_inlier_fraction` | `0.8` | Minimum fraction of circular candidates explained |
| `fit_min_cones_per_circle` | `6` | Unique cones per center; also two per radius |
| `fit_min_arc_deg` | `60.0` | Minimum angular coverage per center |
| `fit_stable_frames` | `5` | Consecutive consistent fits (0.1 m / 1 degree) |
| `fit_min_chord_m` | `2.0` | Minimum cone-pair separation for center proposals, m |
| `fit_max_centers` | `12` | Maximum spatially distinct center candidates, at least 2 |
| `fit_max_hypotheses` | `6` | Maximum rigid-pose hypotheses to refine |
| `fit_heading_tolerance_deg` | `45.0` | Allowed template yaw deviation from entry-heading prior; less than 90 |
| `skidpad_speed` | `3.0` | Route speed cap, m/s; maximum 5 |
| `skidpad_max_cte` | `0.65` | Maximum local route projection error, m; maximum 0.75 |
| `skidpad_exit_distance` | `12.0` | Rear-axle stop target after the center finish line, m; front envelope must remain within 25 m |

The route stores an increasing arc length and a segment identity alongside
sampled positions. Four circle traversals have distinct progress values even
where coordinates repeat. The accepted layout is frozen for that run. Each
update projects only near prior progress, bounded by speed and elapsed time,
and requires forward tangent agreement. Backward motion subtracts progress.
Lap transitions require signed angular progress, all four sectors, and a
forward center-line crossing near x=0; gate hysteresis prevents double counts.
Position jumps, excessive CTE or stale inputs during a route latch a hold
until node restart. There is no fallback to autocross chaining.

`/lhr/track/centerline` contains only a short local forward route window, so
pure pursuit never searches duplicate laps. `/lhr/planning/speed_limit` caps
its speed. In the exit, observed orange sides must validate the straight lane;
the available observation extent, vehicle front envelope and a margin bound
the stop target. A conservative 0.5 m/s² stopping profile lowers the cap to
zero. Speed below 0.05 m/s for one second after all four laps publishes
`/lhr/skidpad/complete` (`Bool`), allowing the mission manager to finish.
The 12 m default target leaves room inside the 25 m exit requirement.

`/lhr/skidpad/acquisition` remains the JSON status topic and includes phase,
fit and camera-colored support, any route rejection reason, traveled approach
distance, route progress, laps, directed
crossings, CTE and faults. `/lhr/skidpad/layout` displays fitted middle circles;
`/lhr/skidpad/visible_cones` displays the current accepted view. Orange lane
and gate observations are retained within a run to build its route; they are
not loaded from the generator or reused across restarts.

Restart from fresh simulator state for another trial. Functional tests cover
transformed/noisy fits, labels, missing support, view limits, stale inputs,
Go gating, approach travel limits, analytic derivatives, four ordered laps,
repeated coordinates, reverse/jittered crossings, jumps and stopping.
The ideal sim/truth demo validates route integration, not real perception,
EKF drift, cone-contact scoring or the no-shortcuts MVP gate.
