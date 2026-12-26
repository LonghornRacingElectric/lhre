# meshes

`orion.stl` is Orion's own geometry, not a stand-in. It is what
`vehicle_viz` draws on `/lhr/vehicle/body`, and it replaced the `ASSUMED`
chassis box that used to stand for the body.

Binary STL, 84,101 triangles, 4.2 MB, sha256 `6e700c0cbbb6`. Units are
**metres** already, so the marker scale is 1. It spans 2.8713 x 1.4154 x
1.1183 m.

`build_mesh.py` builds it from the two CAD exports and is the only thing
that should. Re-run it rather than editing the mesh.

`parts/` holds a newer export split into the parts that move: the sprung
body, four uprights and four wheels with real tyres, and from an add-on
export the suspension links, dampers and a seated driver. `vehicle_scene`
draws those; see [parts/](#parts-the-moving-parts) at the end.

## Frame

The CAD origin is the **front axle centreline at ground level**, x
forward, y left, z up. That is REP-105's orientation with a different
origin, so placing it in `base_link` (rear axle at ground) is one
translation:

```
base_link_x = cad_x + wheelbase_m
```

No rotation, no sign flip, no scaling. `vehicle_viz` reads the wheelbase
from `vehicle/vehicle.yml` rather than repeating 1.5494 here.

This was not taken on trust. The wheel export resolves into four
separable bodies, each a 0.4064 x 0.2032 x 0.4064 m box, and the front
pair sits at x = 0.000, which is what fixes the origin at the front axle.
Their centres give a wheelbase of 1.549400 m and a track of 1.212222 m
against `vehicle.yml`'s 1.5494 and 1.2122. The two exports are separate
CAD documents, and they agree: the assembly's roll hoop tops out at
1.11504 m, which is 1.115 m measured independently from the rear-frame
STEP export through a different toolchain.

One number disagrees and is worth knowing: the CAD wheel is 0.4064 m
outside diameter (16.0 in exactly), so a 0.2032 m radius, against
`wheel_radius_m: 0.2045`. 1.3 mm, most likely unloaded against effective
rolling radius. The wheel's axle also sits at z = 0.1999 rather than
0.2032, so the modelled tyre dips 3.3 mm below the ground plane.

Those wheels are a simplified analysis body, so do not read
`wheel_width_m` off them. Their 0.2032 m width is 8.00 in exactly, as the
diameter is 16.00 in exactly, which is a round placeholder rather than a
measured section width. `autonomy.yml` keeps `wheel_width_m` as `ASSUMED`
for that reason.

## Where it came from

Two binary STL exports out of SOLIDWORKS, from the SVN working copy at
revision 11436 (checked against r11440 for newer 2026 season files):

| | source | last changed | sha256 |
| --- | --- | --- | --- |
| body | `_26-000.SLDASM` | r9480 | `d2e29db10a22` |
| wheels | `26-AER/26-AER-1000 (Analysis)/26-AER-1000 (Full Car CAD)/26-AER-1000-03 (Tires).SLDPRT` | r9936 | `f44a776b874f` |

Both were opened read-only, exported with no recentering or scaling, and
the source CAD was not saved. Nothing went to a cloud converter.

The exports themselves are not committed: the body one alone is 543 MB.
Re-exporting them needs SOLIDWORKS and the SVN working copy, so the
recipe above is the reproduction path, and the sha256 of each is recorded
so a copy that turns up later can be checked rather than assumed.

The wheels are a second file because **the saved full-car configuration
suppresses all four instances of the detailed mounted-tyre part**. The
assembly export contains no wheel-shaped body at all, which is checkable
rather than taken on faith: no connected body in it has the square x/z,
thin-y bounding box a wheel has. So the four analysis wheels are appended
at full resolution, and they are the only wheels in the mesh.

### Reduction

The body export is 10.9M triangles and 543 MB, which is not something a
viewer should fetch over a websocket. `build_mesh.py` drops coincident
duplicate triangles, drops solid bodies under 40 mm across (fasteners and
fittings: 3.6M of 10.3M triangles, 2% of the surface area), and reduces
the rest by vertex clustering on a 20 mm grid. 5500 bodies become 46, and
10.9M triangles become 84,101.

Measured against the full original, sampling both ways:

- **Committed to original: p99 7.4 mm, worst 13.7 mm.** Nothing in the
  mesh sits further than 13.7 mm outside the real surface, which is the
  direction that matters for measuring clearances with it.
- **Original to committed: p99 8.5 mm, worst 166 mm.** 99.6% of the real
  surface is within 10 mm of the mesh. The tail is the dropped small
  bodies, which have no counterpart at all.

It is reduced by clustering rather than by quadric edge collapse, which
is the usual choice and is wrong here. Quadric decimation on this mesh
both stalls, refusing to go below roughly 250k triangles however it is
asked, and places new vertices off the surface where parts touch: it put
a vertex 73 mm above the roll hoop and reached a worst case of 311 mm by
deleting whole regions. Clustering's error is bounded by the grid, which
is what makes the result safe to measure the car with.

## What it is not

**It is visualization geometry.** It is not a B-Rep reconstruction, it
carries no materials or assembly hierarchy, and it has not been validated
as collision geometry.

**It is quantized to 20 mm.** Features smaller than that survive only
approximately, and 0.1% of the original surface has no counterpart
within 20 mm. Do not measure anything off it that a 20 mm error would
change, and prefer the source exports for anything that matters.

**Assembly references were not fully validated.** The full-car document
loaded with a missing-file error flag and warnings for sharing violation,
rebuild needed, and base part not loaded. Four unsuppressed components
had saved paths pointing at another workstation; the corresponding files
exist locally, but not every reference was repaired or checked. A
successful export and a recognizable car do not prove every component
resolved, and SOLIDWORKS' own hidden-component report cannot prove it
either, because it reports lightweight components as hidden.

**It is not an answer for lidar occlusion.** It is good enough to have
caught a sensor mount buried inside the nose, and the bound it gives for
that agrees with the previous, independently produced mesh to 0.4 mm
(0.5965 m against 0.5961 m). It is not good enough to conclude that a
beam gets through a gap.

## Replacing it

A **STEP** export of the full-car assembly into `_fab/` still supersedes
all of this: real surfaces rather than a tessellation, no suppressed
wheels to paste back in, and no 20 mm grid. The useful ask of the chassis
team is a STEP export of the configuration with the mounted-tyre
instances unsuppressed and the stale references repaired.

## parts/: the moving parts

`parts/` is what [`vehicle_scene`](../../lhr_vehicle_viz/README.md#moving-parts-in-foxglove)
draws: 38 GLBs, one per part that moves on its own, and `parts.json`,
which says where each part's frame and pivots are and gives each corner's
`linkage`, the joint centres and rocker axis the suspension is solved
from. They come from two 12/7 viewer exports made for this, which are
different exports from `orion.stl`'s: the first has the body, uprights and
wheels, the add-on the suspension and the driver.

| Part | Triangles | Holds |
| --- | ---: | --- |
| `body.glb` | 123,820 | The sprung body: frame, bodywork, aero, powertrain, driver controls |
| `upright_fl.glb` to `rr` | 9,630 to 9,987 | Upright, caliper and enclosure |
| `wheel_fl.glb` to `rr` | 17,984 to 17,985 | The real mounted tyre and rim, hub and brake rotor |
| `upper_arm_*`, `lower_arm_*` | 1,784 to 2,368 | A-arm tubes, brackets and rod ends; the pushrod's bracket rides on its arm |
| `pushrod_*` | 1,322 to 1,362 | Pushrod at the front, pullrod at the rear, with both rod ends |
| `rocker_*` | 1,792 to 1,795 | Rocker (bellcrank) |
| `tie_rod_fl`, `fr`, `toe_link_rl`, `rr` | 1,326 to 1,332 | Steering and toe link with rod ends |
| `damper_*` | 1,794 to 1,820 | Damper body side: body, reservoir, spring, perch, chassis eye |
| `damper_shaft_*` | 410 to 460 | Damper shaft side: shaft and rocker eye |
| `driver.glb` | 14,133 | Seated 50th-percentile male mannequin with a 2015 helmet; optional, off by default |

3.54 MB in all: 2.83 MB for the first nine, 0.54 MB for the 28 links and
dampers and 0.17 MB for the driver, against 14.9 MB of STL. **The build is
lossless**: it welds each STL's triangle soup into shared vertices and
16-bit indices, which is where the size goes, and every vertex is the
export's own float32 value. It drops only zero-area and repeated triangles
(3,753 in the body). The add-on's meshes were already reduced by the
export itself (its README gives 1.85 mm as the largest change in any
part's bounds), so they are exact copies of simplified meshes. No normals
are stored, so Foxglove shades the parts flat. `test/test_parts.py` holds
the total under 4 MB, `orion.stl`'s size, because the whole set goes out
in one latched message and into every recording that shows the car.

Each damper is one mesh in the export, split here so it can telescope. Its
connected components that reach the rocker eye (the shaft and the eye's
ball) become `damper_shaft_*`, and the rest (body, reservoir, spring and
perch, chassis eye) `damper_*`. The spring stays rigid with the body, so
it does not compress with the stroke.

The vertices keep the export's frame: metres, x forward, y left, **z up**,
front axle at x = 0 and ground at z = 0, the same frame as `orion.stl`. A
GLB is Y-up by convention, but Foxglove only turns a model when the 3D
panel's mesh up-axis is Y-up, and the layouts here already set Z-up for
`orion.stl`, so one setting serves both.

Each wheel has three materials: dark tyre, grey rim (everything closer to
the axle than 0.15 m), and one white stripe, 20 degrees wide, across the
tyre. At 15 m/s a wheel turns about 84 degrees per 50 Hz frame, so the
rim's five spokes alias; a single mark is unambiguous up to 180 degrees
per frame. The axle is fitted from the wheel's own surface and has the
CAD's 1.0 degree of static camber, which `vehicle_scene` spins about.

### Building them

`build_parts.py` builds `parts/` from the two exports and is the only
thing that should. Neither is in git. Download both from SharePoint
(_VMS_ > Autonomous > CAD Exports),
[`2026-12-07-orion-viewer-meshes-r13248.zip`](https://utexas.sharepoint.com/sites/ENGR-LonghornRacing/LHR%20Electric/Design/_VMS_/Autonomous/CAD%20Exports/2026-12-07-orion-viewer-meshes-r13248.zip)
and
[`2026-12-07-orion-suspension-driver-addon.zip`](https://utexas.sharepoint.com/sites/ENGR-LonghornRacing/LHR%20Electric/Design/_VMS_/Autonomous/CAD%20Exports/2026-12-07-orion-suspension-driver-addon.zip),
and unzip each into a directory of its own; their files sit at the top
level. The build needs numpy:

```bash
uv run --with numpy python build_parts.py <unzipped export> <unzipped add-on>
uv run --with numpy python build_parts.py <unzipped export> <unzipped add-on> --check
```

`--check` rebuilds in memory and compares bytes with the committed files.
`parts.json` records the sha256 of every file the build reads (the
add-on's under `addon/`, since both have a `suspension_hardpoints_m.csv`),
and the zips' are below, so a copy can be checked against both. It also records the
sha256 of `build_parts.py`, so `test_parts.py` fails if the script changes
and the parts are not rebuilt, or if a part is edited by hand.

Two other packages read `parts/`. `lhr_gazebo`'s FMU models draw every part
but the driver on the sensor rig, so after a rebuild regenerate them
([generated model](../../lhr_gazebo/README.md#generated-model)). Its tests
fail until then. `lhr_lidar_sim` casts its
[self-occlusion](../../lhr_lidar_sim/README.md#self-occlusion) mask from
them at startup.

### Where it came from

A SOLIDWORKS export of the full-car assembly, made on 12/7 against SVN HEAD
r13248: `2026-12-07-orion-viewer-meshes-r13248.zip` on SharePoint (above),
5.1 MB, sha256
`7aef23b0b55b62a30981de69ad041dcdf73d27306fd948cf311b43267c1a0c6d`. It was
first passed around as `Orion_viewer_preview.zip`, the same bytes. The
local working copy was r13154, and `svn status -u` found no newer 2026
season files. Each part's saved placement was applied once; nothing was
recentred, scaled or grounded, so all nine share one frame. The native
documents were opened read-only and never saved.

| | source | last changed | sha256 |
| --- | --- | --- | --- |
| assembly | `LHRe 2026 Season/_26-000.SLDASM` | r9480 | `9e59dc30bb61` |
| hardpoints | `LHRe 2026 Season/26-HDPT-STATIC.SLDPRT` | | `7f4f4a8f6c10` |
| tyres | `LHRe 2025 Season/25-DYN/25-DYN-2000 (Unsprung)/25-DYN-2300 (Wheels)/25-DYN-2300-03-R1 (Mounted Tires Multibody).SLDPRT` | r5946 | `11a01315675a` |

The assembly still points at the 2025 mounted-tyre part, which is gone at
HEAD, so it was recovered at r9480. Five more 2025 parts were recovered the
same way (a steering wheel, its two switches, the centrelock hub and a
brake fitting). These are the real tyres and rims, not the analysis
wheels in `orion.stl`.

The hardpoints are the 32 points in `26-HDPT-STATIC.SLDPRT` (four corners,
inboard and outboard wishbone points and tie rod ends) plus each wheel's
centre from the assembly. `parts.json` carries all of them per corner. The
steer axis is the line through `upper_outboard` and `lower_outboard`. Three
assembly wheel centres differ from the hardpoint sketch's by about 0.064
mm; the parts use the assembly's, which is where the wheel meshes are.

The add-on, `2026-12-07-orion-suspension-driver-addon.zip` on SharePoint
(above), 1.7 MB, sha256
`b33817a1fa50efb5ff3a8e034b6f3faac74f1ad527cd8b98245444c824b96436`, was
first passed around as `Orion_suspension_driver_addon.zip`. It came from
the same saved placements and triangle cache as the first export, so the
two share a frame; HEAD was not rechecked for it. It has 25 STLs and three
CSVs. `link_endpoints_m.csv` gives every link's joint centres: the A-arm
ends from the hardpoint sketch, which the build checks against the first
export's CSV, and the rod ends, pushrod, damper and rocker joints from the
saved hardware. `rocker_axes_m.csv` gives each rocker's bore axis. These
are the same joints as the FMU's car in
[`vehicle/vehicle.yml`](https://github.com/LonghornRacingElectric/lhre/blob/main/vehicle/vehicle.yml)
to a micrometre, which `test_parts.py` checks, so the drawn linkage is the
one the FMU solves. Each corner's `linkage` in `parts.json` comes from
these two files; the pushrod rides on the arm whose ball joint is nearer,
the lower at the front and the upper at the rear.

### What they are not

**They are display meshes.** The export simplified each part and dropped
small hardware for its own triangle budget (894 fasteners, 76 hub bearing
parts and 200 ambiguous parts), so do not measure clearances off them. One
HV connector whose geometry landed 25 m from the car was left out, not
moved.

**Not every moving part is here.** The anti-roll bars, halfshafts,
shock-pot assemblies, rocker bearing stacks, chassis tabs and fasteners
are in neither export. The dampers' springs do not compress (above).

**The driver is a mannequin.** It is the assembly's seated 50th-percentile
male with the 2015 helmet part, not a measured driver's posture or helmet,
and the add-on's README says not to use it as a validated LiDAR occlusion
model.

**The tyres dip below the ground.** The wheel centre sits at the model's
0.1999 m, but the unloaded tyre is 0.2033 m in radius and cambered, so it
extends about 4 mm below z = 0. Nothing corrects it.

**The assembly did not load clean.** It resolved with a missing-reference
error, and some parts reported that they need a rebuild, as with
`orion.stl`. A recognizable car is not proof that every part resolved.
