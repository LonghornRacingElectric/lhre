# BeamNG model of Orion

This folder generates a BeamNG mod of Orion from `vehicle/vehicle.yml`.
Phase 1 is a car that drives in BeamNG.drive. Later phases add BeamNG.tech
camera and LiDAR sensors. The target is an 80% copy of the car: the same
mass, geometry, wheel rates, tires and power, with simple aero.

## Licence

This folder is GPL-3.0. The text is in [LICENSE](https://github.com/LonghornRacingElectric/lhre/blob/main/simulation/beamng/LICENSE).
The rest of lhre is MIT
([ADR-040](../../docs/architecture/040-gpl-beamng-folder.md)).

- Code here may import, use or adapt BobSim and BobLib code. Adapted code
  keeps the notices of its source.
- Do not import `beamng` from MIT code outside this folder.
  `test_mit_code_does_not_import_the_gpl_folder` checks this.
- The generator writes friction numbers derived from the tire `.tir` files
  into the mod. The owners of the tire data must settle its repo-wide
  licence. This folder does not settle it.

## What is here

| Path | What it does |
| ---- | ------------ |
| `generator/` | `vehicle.yml` to the JBeam, the vehicle files and the Lua, in a mod folder |
| `mesh/` | Part GLBs to one DAE (COLLADA) mesh with materials, plus FSAE cone props |
| `mesh/blend/` | The meshes from the Orion render scene in Blender (phase 3) |
| `lua/` | Vehicle Lua that the generator copies into the mod: aero, maneuvers, wheel runout |
| `drive/` | Scripted maneuvers through the game's MCP server. Each run writes a CSV |
| `compare/` | The same metrics from BeamNG runs and BobSim standard evaluation runs |
| `tests/` | Unit tests that run without the game, in `make unit` |
| `paths.py` | The mod name and the default BeamNG user folder |

## Requirements

- BeamNG.drive 0.40.6 on Windows. We tested only this version.
- Python 3.11 or newer on the host, with `numpy` and `PyYAML`. The
  scripts run next to the game, not in the simulation container.
- The BobSim submodule at `simulation/bobsim`. The generator imports
  BobSim's damper curve resolver. Run `make init` in `simulation/` once.
- Blender 5.3 only for `mesh/blend/`.

Read the game's `NOTE_FOR_MODDERS.md` before you mod. Do not change files
in the game folder. Do not commit BeamNG's own files: stock parts,
materials, textures or scripts. They are BeamNG's copyright.

## Generate the mod

Run these from `simulation/`:

```bash
python -m beamng.mesh --out <mod>          # meshes and cone props
python -m beamng.generator --out <mod>     # JBeam, vehicle files, Lua
python -m beamng.generator pack --out <mod>  # optional: a zip next to <mod>
```

`<mod>` defaults to `%LOCALAPPDATA%/BeamNG/BeamNG.drive/current/mods/unpacked/lhr_orion`.
The mod is generated. Do not commit it.

- `--no-meshes` writes no flexbodies, for a physics-only car.
- `--mu-scale` scales the tire friction.
- `--report <file>` writes the derived numbers as JSON.

In the game, open the vehicle selector and pick
"Longhorn Racing Electric Orion". A flat map such as `smallgrid` or
`gridmap_v2` is best for checks.

To keep tests away from your own game settings, start the game with its
own user folder: `BeamNG.drive.exe -userpath <folder>`.
Then the mod goes into `<userpath>/current/mods/unpacked/lhr_orion`.

## How the model maps vehicle.yml

`vehicle.yml` uses x forward, y left and z up, with the origin on the
ground under the front axle. BeamNG uses x left, y backward and z up. So
the generator writes BeamNG (x, y, z) = (y, -x, z).

- **Nodes.** Each suspension pickup is a node at its `vehicle.yml` point.
  The uprights are cages of the ball joints, the tie-rod end and two axle
  nodes.
- **Mass.** Eight box nodes carry the sprung mass and the driver. Their
  places match the whole-car mass and CG exactly, and the sprung inertia
  tensor of `vehicle.yml`. Link masses go to their end nodes, split by the
  link CG.
- **Springs and dampers.** One equivalent beam at each corner runs from a
  ball joint to the bellcrank rod pickup. Its rate gives the
  `vehicle.yml` wheel rate through the bellcrank motion ratio. Its preload
  holds the car at the design ride height. The damper beam uses the BobSim
  damper curve, scaled in the same way.
- **Anti-roll bars.** A torsion bar between the lower ball joints gives the
  `vehicle.yml` roll stiffness.
- **Steering.** The front tie rods are hydros. Full input gives a mean
  road-wheel angle of 0.55 rad, the lock in the autonomy vehicle file. The
  handwheel lock of 120.8 deg comes from the rack travel per turn.
- **Tires.** BeamNG pressure wheels with 16 rays. The friction comes from
  the PAC2002 `.tir` peak (PDY1) at nominal load. Load sensitivity is a
  fit to the same file.
- **Powertrain.** An electric motor with the `vehicle.yml` torque curve and
  power cap, a limited-slip differential with the `vehicle.yml` preload
  and lock, and two half shafts. Regen uses the same power cap.
- **Aero.** Constant drag and lift coefficients from the BobSim aero map at
  the design pose. A Lua controller puts the forces on four nodes. The
  four forces give the total lift and the pitch moment of the map.

## Stability rules

BeamNG integrates the node and beam model explicitly at 2000 Hz. A stiff
beam on a light node explodes the car on the first frame. Then the camera
follows the nodes to infinity, and you see the map from below.

- The sum of beam rates at a node stays below `m * 3500^2` N/m. The
  generator scales structural beams to fit. A test checks every node.
- Damper beams use a 60 Hz damping cutoff. At 500 Hz the car exploded on
  spawn.
- Hub beams scale with the hub node mass, to a 2400 rad/s target.
- The tire sidewall rate comes from a calibration in the game: sidewall
  rate against measured vertical stiffness. It stays at or below 55 kN/m.
  Stiffer sidewalls made the tread unstable under wheelspin.

## Approximations

| Item | Model | Car |
| ---- | ----- | --- |
| Spring and damper | One equivalent beam per corner, no pushrod or bellcrank | Pushrod, bellcrank and coilover |
| Tire vertical stiffness | 90.1 kN/m (sidewall cap) | 98.9 kN/m |
| Wheel spin inertia | about 0.13 kg m^2 from the tire and hub nodes | 0.02 kg m^2 |
| Chassis torsional stiffness | about 197 kN m/rad (linear statics of the beams) | 300 kN m/rad |
| Aero | Constant coefficients at the design pose | Map against ride height and pitch |
| Brake torque | 1.3 times the friction limit, split by the brake bias: 687 N m front, 131 N m rear, per wheel | Not in `vehicle.yml` |
| Battery | 6 kWh, an assumption | Not in `vehicle.yml` |
| Driver camera | 0.45 m behind the front axle, 0.85 m high, an assumption | Not in `vehicle.yml` |
| Wheel meshes | Turned onto the axle | The CAD wheels have about 1.0 deg of camber. `vehicle.yml` has 0 deg |

The aero map at the clipped design pose puts the centre of pressure behind
the rear axle: about -17 N front and 321 N rear at 15 m/s. The front
steering is anti-Ackermann: 0.513 rad inner and 0.587 rad outer at full
lock.

## Control the game from scripts

BeamNG.drive 0.40.6 has a built-in MCP server: JSON-RPC over HTTP at
`http://127.0.0.1:29292/mcp`. Turn it on with the `enableMcp` setting:

```text
BeamNG.drive.exe -lua "settings.setValue('enableMcp', true)"
```

`setValue` saves the setting. Do not use `-nowebservers`, because it turns
the server off. The server can load a level, spawn the car, send inputs,
read electrics, run vehicle Lua and take screenshots.

BeamNGpy cannot control BeamNG.drive. Its `-tcom` start flag loads
`tech/techCore`, and BeamNG.drive has no `tech` folder. We read this in
the game's Lua. We did not try it. BeamNGpy and the sensors need a
BeamNG.tech licence. The `beamngpy` backend in `drive/` is a stub until we
have one.

## Drive scripts

`drive/` runs scripted maneuvers on `lhr_orion` and saves one CSV and one
JSON for each run. The vehicle extension
`lua/vehicle/extensions/lhr_orion/maneuver.lua` runs each maneuver at
physics rate. The game reads `_` in an extension name as `/`, so its name
is `lhr__orion_maneuver`. Load it by path: `extensions.load("lhr_orion/maneuver")`.

1. Turn on the MCP server and start the game.
2. From `simulation/`, run `python -m beamng.drive steady-state`. The other
   maneuvers are `step-steer`, `ramp-steer` and `accel-0-60`.
3. Find the results in `out/beamng/drive/`.

The maneuvers read their speeds, steer amplitudes and timing from BobSim's
standard evaluation configs at the pin. The JSON of each run names the
BobSim file and SHA. BobSim has no 0 to 60 km/h run, so `accel-0-60` is an
lhre definition. Add `--dry-run` to print the parameters without the game.
The default level is `smallgrid`, which has no walls to hit.

## Compare with BobSim

1. From `simulation/`, run `make car T=standard-eval-steady-state` and
   `make car T=standard-eval-transient`.
2. Run `python -m beamng.compare`. It reads `out/beamng/drive/` and
   `out/car/`.
3. Read `out/beamng/compare/summary.md`. `summary.csv` has the same rows.

The same code computes the understeer gradient, the steer gradients, the
step-steer rise time and overshoot, and the 0 to 60 km/h time for both
simulators. It uses BobSim's run CSVs when `make car` copied them, and
BobSim's metrics CSV when it did not. The `BobSim source` column says
which. `make car` does not copy a run CSV of 1 MiB or more, so a step-steer
value at 20 m/s may be missing. Plots appear only when matplotlib is
installed.

## Meshes

`mesh/meshes.json` lists each part GLB, its mesh name and the node groups
that carry it. The default parts are the autonomy model's GLBs in
`autonomy/ros2/src/lhr_vehicle/meshes/parts`. The converter writes plain
COLLADA in Python, because BeamNG vehicle meshes must be DAE and Blender 5
has no COLLADA exporter. Any GLB set with the same names works, for
example a GLB export from SOLIDWORKS.

A wheel entry has `"spin": true`. The converter then turns the wheel mesh
so that its spin axis is on the axle. The axis comes from the area inertia
of the mesh. A wheel mesh that is tilted from its axle wobbles as it spins.
The CAD wheels have about 1.0 deg of camber, so before this fix the rim
edge moved up to 3.6 mm to each side on each turn.

### Meshes from the Blender scene

`mesh/blend/` makes the car meshes from the Orion render scene
`000_Render.blend` by Pranav Joshi. It also takes a `.glb` or `.gltf`
scene, which Blender imports into an empty scene. The scene and every file
made from it stay outside the repo. Do not commit them.

1. `extract.py inventory` runs in Blender on the `.blend` file, or on an
   imported `.glb` or `.gltf` file. It writes the objects, materials and
   visibility of the scene to `inventory.json`.
2. `python -m beamng.mesh.blend plan` applies `part_rules.json`. It puts
   each part in a group of `mesh/meshes.json` or drops it. It fits the
   scene axes to the wheel centres in `vehicle/vehicle.yml`. It gives each
   part a triangle budget.
3. `extract.py build` evaluates the scene at frame 0. It decimates each
   part, joins each group and exports one Z-up GLB for each group.
4. `python -m beamng.mesh vehicle --input-up z` converts the GLBs to the
   DAE.

`python -m beamng.mesh.blend run --source <scene> --out <scratch folder> --blender <blender.exe> --mod <scratch mod root>`
does all four steps. Run it from `simulation/`.

#### Source: the April scene plus 5 parts from SVN

The meshes use Pranav's April scene for the geometry and the materials.
Five parts changed in SVN after April. The build takes these parts from
computa's SOLIDWORKS export of the SVN car, `Orion_BeamNG.glb`
(2026-12-09). The GLB also stays outside the repo.

| Part | Change in SVN |
| ---- | ------------- |
| Rear wing 4th element shell | The trailing edge is 12.3 mm higher and 14.8 mm further aft |
| Heel rest 26-DYN-2100-18 | Revision R15 replaces R11 |
| Catch can | 26 mm lower |
| Chain guard | 16 mm lower |
| VCU enclosure 26-BDY-2600-01-R2 | New. The April scene does not have it |

The seat, the steering wheel and the dash come from the April scene,
because the SVN car does not have them. The SVN driver mannequin is not
used, because the mod has its own driver. The rib and the foam core of
the 4th element are inside the wing. Neither version is used.

To make the meshes again:

```text
python -m beamng.mesh.blend run --source <000_Render.blend> --svn <Orion_BeamNG.glb> --out <scratch folder> --blender <blender.exe> --mod <scratch mod root> --fresh
```

- The `svn` section of `part_rules.json` names each SVN part by its part
  number. `node` selects the GLB node. `replaces` selects the scene
  objects to remove. `material` is a target name, or `inherit` to use
  the main material of the removed part.
- `python -m beamng.mesh.blend svn` reads only the selected nodes from
  the GLB and writes `svn_parts.glb` in the scratch folder. The `run`
  command does this when you give `--svn`. Each Blender run then adds
  `svn_parts.glb` to the scene.
- The GLB holds the vehicle frame (x forward, y left, z up) in a Y-up
  glTF container. The script moves the parts into the scene frame with
  `expected_rotation` and `expected_translation` from the rules file.
  Then it stores them Y-up, so that the Blender importer puts them back
  Z-up.
- A part number in `node` that the GLB does not have stops the run. A
  `replaces` pattern that removes nothing stops the run when the part
  uses `inherit`.

#### Materials

- Material name rules come first. Then the `by_part` rules give a
  material to parts with no material or a plain CAD colour, by part
  number or subsystem. For example, the differential parts become dark
  metal and the suspension parts become aluminium. A plain CAD colour
  with no `by_part` rule goes to black, grey or the nearest accent colour.
- Pranav's `Carbon Fibre` is a Checker Texture of two dark greys. The
  build bakes 8 by 8 squares to a 256 px PNG tile in the scratch folder.
  It projects the tile on each face along the nearest axis, at 36 mm a
  tile. Each square is then 4.5 mm, about the size on the rear wing in
  the render. Each build makes the PNG again. Do not commit it.
- Closed parts get single-sided materials. The carbon skins are solids
  0.2 mm thick. A double-sided material also draws the inner face of a
  skin, 0.2 mm behind the outer face, and the game lights it with a
  normal that points away from the camera.
- A single-sided material hides an inside-out part. So the build turns
  each closed part that has a negative volume outward before it
  decimates. `build_report.json` lists the parts that it turned and the
  open surfaces.
- Some panels are open surfaces, for example the nosecone and the side
  panels, and they face into the car. A single-sided material then hides
  the near panel, and the camera sees the inside of the far panel
  through it. The small parts between them look like dark specks. So the
  build turns each open surface to face away from the long axis of the
  car. It also gives the surface a two-sided copy of its material, named
  `<target>_2s`.
- The build does not decimate a part with a target that has
  `"decimate": false`. The carbon skins are 0.2 mm thick, and
  decimation can fold them over. The carbon parts are about 55,000
  triangles. The other parts share the rest of the budget.
- The rear wing is about 1.2 m from the nearest body node. When the car
  settles, the flexbody moves the wing vertices by some millimetres, and
  not all by the same amount. The ribs and spars inside the wing then
  show through the skins as pale patches. The patches are not there
  before the physics starts. The rule `rear_wing_internals` removes
  these parts. Rigid nodes for the wing in the jbeam can remove the
  cause.

- The rules file holds everything that depends on the source: the part
  patterns, the frame hints, the exclusions and the material patterns. A
  new source needs its own rules file, given with `--rules`.
- The first rule that matches a part wins, and each rule gives its reason.
- Four wheel centres fit 8 rotations equally well, so three named hints
  pick one.
- The build turns off the Boolean modifiers that cut with the hidden
  cutaway box `Plane.002`. Without that, half of each wing and of the
  nosecone is missing.
- One Blender run needs about 9 GB of RAM. Each run checks for 10 GB of
  free RAM before it loads the scene. `--min-free-gb` changes the limit.
- BeamNG vehicle DAEs have no LODs, so the build makes none.
- The scene has no driver. With these meshes the game logs one error for
  the missing `lhr_orion_driver` mesh.

The build with the SVN parts gives 1,516,006 triangles and a DAE of
270 MB. It has 26 materials: 15 targets and 11 two-sided copies. The car
loads, rests and drives in the game.

## Phase 1 results

We ran these checks in BeamNG.drive 0.40.6 on `gridmap_v2` and
`smallgrid`, with the mod from this folder.

- The car spawns and stays stable. The game logged 0 instability events at
  rest, under full-throttle wheelspin and in turns at 34 m/s.
- The reference node rests 0.145 m above the ground. The design value is
  0.150 m. The tires deflect 7.1 mm under the static load.
- At 53% throttle the car reaches 34 m/s in about 6 s. Steering input +1
  turns right, as in stock BeamNG cars.
- A 5 deg left handwheel step at 15 m/s gives a positive yaw rate and
  lateral acceleration, so the signs are correct.
- Wheel runout at a steady 15 m/s and 30 m/s: the hub centre moves 0.3 mm
  or less from side to side. The hub tilts 0.2 deg or less on its axle.
  The upright toe changes by 0.3 deg or less.

## Open problems for phase 2

- **Steering gain.** At 15 m/s a 5 deg handwheel step gives a 0.43 deg
  mean road-wheel angle. The kinematics give 1.27 deg. The tie rod follows
  its command. The tie-rod pickup and the upright yield under the tire
  moment. Extra beams between the corner pickups did not change it. At
  full lock the angle is correct.
- **Torsional stiffness** is about 2/3 of the `vehicle.yml` value. Heavier
  pickup nodes would allow stiffer beams, but they move the box out of its
  inertia solution.
- **Wheel spin inertia** is about 6 times the car's value, because the tire
  and hub nodes carry the wheel mass on the rim.
- **Throttle and brake switching at physics rate** made the rear uprights
  swing 21 deg in toe at 5 m/s. A smooth throttle gives 0.6 deg or less.
  Keyboard driving may excite the same mode.
- **No BobSim comparison yet.** The drive and compare tools work, but we
  did not run the full set against `make car`.
- **BeamNG.tech licence** for BeamNGpy, cameras and LiDAR.

## Diagnostics

`lua/vehicle/extensions/lhr_orion/runout.lua` measures each wheel's hub
runout and the upright camber and toe swing at physics rate. Load it with
the MCP tool `run_lua_vehicle`:
`extensions.load("lhr_orion/runout")`, then
`extensions.lhr__orion_runout.setSpeed(15)`,
`extensions.lhr__orion_runout.start(3)` and, after 3 s,
`return extensions.lhr__orion_runout.summary()`. The summary gives the
peak-to-peak value and a zero-crossing frequency of each signal.

## Tests

`make unit` in `simulation/` runs `beamng/tests/` with the other unit
tests. They need no game. To run only these tests on the host, run
`python -m pytest -q beamng/tests` from `simulation/`.

- `test_beamng_generator.py`: mass, CG and axle loads equal
  `vehicle.yml`. The sprung inertia matches. Nodes sit at the pickup
  points in the BeamNG frame. The wheel rates, motion ratios and preload
  are consistent. The JBeam names only nodes and groups that exist. The
  output is byte-identical between runs. Every node is inside the
  stability budget. The damper cutoff and the sidewall cap stay in place.
- `test_beamng_mesh.py`: the DAE writer, the materials and the wheel spin
  alignment.
- `test_beamng_blend.py`: the Blender-scene rules, frame fit and budget.
- `test_beamng_drive.py` and `test_beamng_compare.py`: the maneuver
  parameters, the MCP client with a fake transport, and the metrics.
