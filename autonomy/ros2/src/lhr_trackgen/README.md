# lhr_trackgen

Generate seeded cone tracks and publish ground-truth scene markers on
`/lhr/track/cones`. These positions belong to the scene; LiDAR perception
receives only the simulated cloud. Boundary namespaces and IDs remain
`left_cones` and `right_cones` for the simplified detector.

## Competition cones

`cone_geometry.py` defines the nominal envelopes from
[2026 Driverless Specification, Table 1](https://www.formulastudent.de/fileadmin/user_upload/all/2026/rules/FS_Driverless_Specification_2026_v1.1.pdf):

| Kind | Square base | Height | Mass | Stripe |
| --- | --- | --- | --- | --- |
| Blue | 228 mm | 325 mm | 0.45 kg | White |
| Yellow | 228 mm | 325 mm | 0.45 kg | Black |
| Small orange | 228 mm | 325 mm | 0.45 kg | White |
| Large orange | 285 mm | 505 mm | 1.05 kg | Two white |

The displayed markers are colored triangle meshes, with their origin at the
base center on the ground. They replace spheres without changing cone IDs.
The square foot, 32-sided conical body and stripe colors share one definition
with the generated Gazebo assets. The headless ray caster uses the same
height, body radius and square foot, with a continuous circular body.

`publish_cones` sends the track once, on a latched topic. The track does not
change, and with the meshes the message is about 3.5 MB long, so a repeat
would keep each subscriber busy.

The rule table specifies the envelope, not the molded profile. The ideal
pointed body, 10 mm base thickness and stripe heights are approximations;
measure a real WEMAS cone before treating the shape as a calibrated target.
Colors do not yet alter simulated LiDAR intensity or reflectivity.

## Optional start/finish gate

Set `start_finish_cones:=true` on the MVS launch to place four large orange
cones around the first centerline pair, in namespace `start_finish`. They
appear in the LiDAR scene with their own dimensions; neither their IDs nor
colors reach the detector. The default is false to preserve existing track
fixtures. It is ignored on `acceleration` and `skidpad`, whose layouts already have
their own gates. This marks a scene gate, not an implemented lap timing system or
an assertion that the generated track is event compliant. Entry/exit layouts
for the closed courses remain future work (acceleration has both); all four
cone asset types are available in Gazebo.

Run `colcon test --packages-select lhr_trackgen` for envelope and marker
contract checks. See [Gazebo](../lhr_gazebo/README.md) for mesh regeneration.

## Track layout

`autocross` and `oval` produce closed, paired boundaries at the requested
width (3.5 m by default). Normals follow the actual curve. Cone spacing is
an upper bound on either boundary, including the closing gap (default 2 m);
turns receive extra pairs so the outside boundary stays well marked. Width
jitter is removed. These dimensions describe cone centers, not clear space
between the square feet.

Autocross reduces the seeded radial and angular perturbations until the
centerline bend radius is at least the larger of 6 m and twice the width,
and neither boundary crosses itself or the other boundary. `jitter_m` is
therefore an upper bound. Impossible dimensions fail rather than publishing
a folded track. Seeds remain reproducible, but layouts change from older
versions; regenerate Gazebo worlds before comparing the two simulators.
The legacy `simple` debug layout retains its original behavior.
`test/test_track_layout.py` checks spacing, width, closure and crossings
across several seeds for both styles.

`acceleration` is a fixed rules layout instead (DD.4.2, D.9.1): a straight
along +x, a 7 m entry lane, start line at x = 0, 75 m to the finish, then a
75 m exit lane. Its 4.9 m is clear width between cone bases, so centers sit
half a base further out and `pairing_width_m('acceleration')` (5.13 m) is
the spacing the Gazebo launch gives the track builder. The kinematic launch
does not pass it yet, so acceleration runs only under Gazebo. Large
orange cones flank both lines and small orange marks the exit lane; they
stay in the left/right lists, with the kind on each marker. Only
`cone_spacing_m` applies, not the seed or `width_m`.
`test/test_acceleration.py` checks the layout.

`skidpad` is the third fixed rules layout; it has [its own section](#skidpad).

Node cleanup tolerates an already-stopped ROS context after launch shutdown.

## Skidpad

`skidpad_geometry.py` is the reference for the skidpad layout. The world
generator, `publish_cones` and the metrics read it. The skidpad planner and
the mission manager have its numbers and `SkidpadLaps` in C++
([`skidpad_laps.hpp`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/ros2/src/lhr_mission_manager/include/lhr_mission_manager/skidpad_laps.hpp)),
and `lhr_mission_manager`'s `test_cpp_skidpad.py` compares the two, so they
agree on one course. Its frame: the origin on the timing line midway between the circle centers, +x toward
the right circle's center, +y the way the car crosses the line on every lap.

| What | Value | Source |
| --- | --- | --- |
| Circle centers | 18.25 m apart, at x = -9.125 and 9.125 | D.10.1 |
| Inner and outer circles | 15.25 m and 21.25 m across, the 3.0 m path between | D.10.1 |
| Entry and exit lanes | 3.0 m wide, tangent to the inner circles at the crossing | D.10.1 |
| Inner ring | 17 cones inside each inner circle, the first beside the crossing | DD.4.3 |
| Outer ring | 13 cones outside each outer circle, the quarter facing the crossing open, the end cones at the lane mouths and the rest about 22.4 degrees apart | D.10 |
| Staging | foremost part 15 m before the line, on the entry lane | DD.4.3 |
| Stop | within 25 m past the line, in the exit lane | DD.4.3 |
| Laps | right circle twice clockwise, left circle twice counterclockwise, then exit | DD.4.3 |

Cones stand outside the path with their bases on the lines, so each center
is half a base (0.114 m) off its line and the 3.0 m stays clear. The outer
rings' end cones stand where the outer line meets the lane edge, touching
both, so the lanes keep their 3.0 m too. Blue is the
left boundary in the driving direction: the right circle's outer ring and
the left circle's inner ring. The rules give no coordinates for the orange
cones, so these are simulation choices: small orange lane cones every 2 m
along both lane edges from 9.6 m out (1.92 m past the outer rings' end cones)
to 21.6 m behind the line and 25.6 m past it, and four large orange cones
before and after the line, inside each inner circle halfway between the
crossing cone and its neighbor. No two cones are closer than 1.92 m, so the
LiDAR detector's 1.5 m association radius never merges two of them.

`route_points` is the ordered route along the lane centerlines: entry,
the right circle twice, the left circle twice, exit. `SkidpadLaps` counts
laps the way D.10.1 defines one, a forward crossing of the timing line to
the next, and says which circle each went round from the heading the car
turned through in between, not from where a planner thinks it is. A
crossing after less than three quarters of a turn is jitter on the line
and counts for nothing; a lap out of the 2 right, 2 left order fails the
count for good, as incorrect laps are a DNF. A pose with a NaN or an
infinity is skipped
([#406](https://github.com/LonghornRacingElectric/lhre/issues/406)).

`generate_skidpad_track` returns the blue and yellow rings and
`skidpad_orange` the orange cones; seed and the generic track options do not
change the layout. `publish_cones` publishes the orange cones in their own
`orange_small` and `orange_large` namespaces. `test/test_skidpad.py` checks
the dimensions against the rules, cone counts and colors, that no base
intrudes on the path, the cone spacing, the route order and the lap count.

## Rules-compliant autocross

`track_style:=rules_autocross` selects the DD.4.4.1 geometry envelope from
[the track rules reference](../../../docs/rules/fsae-track-and-events.md).
The existing `autocross` generator and its MVP seeds remain unchanged.

The new generator joins straight pieces, smooth alternating-offset chicanes
and slaloms, a half-turn whose radius decreases toward its apex, and a
constant-radius return turn. The two lanes run back beside each other, centered about the map origin.
A private seeded random source selects lengths, feature amplitudes, and
turn radii; the same seed and dimensions reproduce the same ordered pairs.
This is a bounded course family, not a sampler of every possible legal layout.

| Check | Acceptance |
| --- | --- |
| Centerline lap length, including closure | 200–500 m |
| Longest straight, including one across the index seam | At most 80 m |
| Tightest centerline circumradius | At least 4.5 m (9 m turning diameter) |
| Clear width between boundary segments | At least 3 m |
| Boundary intersections | None, within a side or across sides |
| Remote same-side sections | At least 0.5 m between conservative cone-base envelopes |

The last separation is a simulation guard, not a quoted event requirement.
`check_envelope(left, right)` returns the four measured limits and rejects
invalid geometry. It checks segment distances, not just distances between
cone vertices, so nearby return lanes cannot hide a crossing or a narrow gap.
Straightness uses a 1e-5 sine-of-heading-change tolerance. Turning diameter
is interpreted conservatively as a centerline diameter. These are layout
checks, not proof of vehicle drivability, staging, or event compliance.

For this style, `width_m` means **minimum clear width**, unlike legacy styles'
cone-center spacing. Paired centers include the square base's circumscribed
diameter and a 0.10 m chord/serialization reserve. Thus actual clear width
can slightly exceed the request. The radius is chosen with a reserve above
4.5 m; `radius_m`, `jitter_m` and `num_waypoints` apply only to legacy styles.
`cone_spacing_m` remains an upper bound on either boundary, capped at 2 m.
Widths below 3 m and nonpositive/nonfinite spacing fail immediately.

Each sampled candidate is checked after cone placement. Rejected candidates
consume the next values from the same seeded stream; after 100 failures the
generator raises an error instead of returning an invalid course. Tests
cover 100 seeds at four widths, known valid/invalid layouts, regeneration,
world serialization, and micrometre-rounded hashes of the five original MVP seeds.

Generate a world and run it from `autonomy/ros2`:

```bash
python3 src/lhr_gazebo/scripts/generate_world.py --style rules_autocross \
  --seed 1 --width 3 --output data/rules_autocross_seed1.sdf
ros2 launch lhr_gazebo gazebo_demo.launch.py track_style:=rules_autocross \
  seed:=1 width_m:=3 world:="$(pwd)/data/rules_autocross_seed1.sdf" \
  gui:=false perception:=lidar estimator:=ekf
```

Use the same width and spacing for world generation and launch. Gazebo's
planner pairing width accounts for cone bases in both perception branches.
Metrics reads the selected world's ordered pairs, including return sections;
no reference route is supplied to perception or control. See the
[gate runner](../../../testing/tools/gate/README.md) and
[fault runner](../../../testing/tools/fault_injection/README.md) for campaigns.

## Fixed extreme autocross courses

The seven `extreme_*` styles are deterministic edge cases for #212, built
from analytic-tangent straights, turns, chicanes and slaloms. See
[the world catalog](../lhr_gazebo/worlds/README.md#extreme-autocross-set) for
names, measured limits, regeneration and the gate command. Their only seed
is 1; generic dimension and spacing parameters do not alter named fixtures.
Dense analytic poses define the shape; physical cones use boundary arc-length
stations below 2 m apart. Circular interpolation preserves the 4.5 m turns,
piece endpoints preserve complete approaches, and chord reserve protects
minimum road clearance. The 500 m target is the scored closed polyline. Every returned layout
passes the same envelope checker. Each call returns independent lists so a
consumer cannot mutate a cached fixture. Legacy generators are unchanged.

`rules_autocross.measure_route` and `segment_distance` expose the same closed
route measurements and exact boundary separation used by the checker. The
[competition importer](../lhr_gazebo/worlds/competition/README.md) reuses them
for an explicit audit without changing source cone geometry or registering
fixed competition layouts as procedural generators.
