# BeamNG model of Orion

This folder generates a BeamNG mod of Orion from `vehicle/vehicle.yml`.
Phase 1 is a car that drives in BeamNG.drive. Later phases add BeamNG.tech
camera and LiDAR sensors. The target is an 80% copy of the car: the same
mass, geometry, wheel rates, tires and power, with simple aero.

For what the model matches on the real car and what it does not, read
[How close the model is to Orion](fidelity.md).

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
- `course/data/cota_lot_e_2026_12_08.yaml` is MIT, not GPL-3.0. It is
  team data from our own GNSS logs, and the MIT autonomy stack may use it.
- The driver model is not in the repo. Its meshes and textures go into
  the mod with their own licences: the helmet is CC BY 4.0, the rest is
  CC0 or ours. The generator writes the credit that CC BY 4.0 asks for
  into every mod. See [Driver credits](#driver-credits).
- The livery artwork in `livery/orion_comp/` is not GPL-3.0 and not
  MIT. It is © Longhorn Racing Electric and its livery designers. The
  sponsor logos in it are trademarks of their owners, used with the
  team's permission for the car livery. See
  [livery/orion_comp/LICENSE.md](livery/orion_comp/LICENSE.md).

## What is here

| Path | What it does |
| ---- | ------------ |
| `generator/` | `vehicle.yml` to the JBeam, the vehicle files and the Lua, in a mod folder. `generator/data/orion_vcu.json` has the competition motor limits and pedal path. `generator/data/orion_shell.json` has the bodywork boxes |
| `generator/crash.py` | The crash behaviour: the beams that yield or break, the parts that come off together and the impact attenuator. `generator/data/orion_crash.json` has the beam loads of normal driving that set its limits. See [Crash behaviour](#crash-behaviour) |
| `generator/cockpit.py` | The cockpit part: steering wheel prop, dash screen, lights and the RTD sequence. `generator/cockpit_logic.py` is its firmware reference model |
| `generator/driver.py` | The driver slot: the driver model with arms on the wheel and a head that leans, or the mannequin. `generator/driver_pose.py` is the reference model of its arms and head. See [Driver](#driver) |
| `generator/sound.py` | The drivetrain sound part, from the 12/08 GoPro clip. See [Drivetrain sound](#drivetrain-sound) |
| `sound/orion_1208/` | The pump sound loop cut from the clip. It has its own licence |
| `mesh/` | Part GLBs to one DAE (COLLADA) mesh with materials, plus FSAE cone props. `mesh/driver_meshes.json` is the spec of the driver model |
| `mesh/blend/` | The meshes from the Orion render scene in Blender (phase 3) |
| `mesh/livery.py`, `mesh/livery_art.py` | The livery UV set, the skin files and the skin textures. See [Livery skins](#livery-skins) |
| `livery/` | The livery panel map `panels.json`, the frame powder coat source `frame_colour.json` and the competition artwork `orion_comp/`, which has its own licence |
| `mesh/frame_graph.py` | The tube graph of the Orion frame, from the SVN car's GLB, in `generator/data/orion_frame.json` |
| `lua/` | Vehicle Lua that the generator copies into the mod: aero, VCU pedal path, maneuvers, crash log and crash controller, wheel runout, tire rig, cockpit. `lua/ge/` has the game engine extensions, the crash targets among them |
| `dash/` | Installs the BEVO dash app in the mod and feeds it from the game |
| `drive/` | Scripted maneuvers through BeamNG.drive's MCP server or through BeamNGpy and BeamNG.tech. Each run writes a CSV. `drive/abuse.py` judges the abuse runs and `drive/crash.py` the crash runs |
| `replay/` | Replays a drive day's measured inputs open loop and compares the yaw, sideslip and rear wheelspin with the car. See [Replay a drive day](#replay-a-drive-day) |
| `compare/` | The same metrics from BeamNG runs and BobSim standard evaluation runs |
| `course/` | Places a cone course from `lhr_gazebo/worlds` in a level and puts Orion at its start. See [Cone courses](#cone-courses) |
| `humandriver/` | A human-like driver that drives the showcase course on BeamNG.tech for videos, with its course data and log metrics. See [Human-like driver](humandriver/README.md) |
| `cams/` | Drives a logged take again and films it from many cameras through the game's render views. See [Camera rig](cams/README.md) |
| `drives/` | Records labelled test drives for the autonomy perception code: a ROS 2 bag with the ZED 2i, Mid-360, IMU and wheel speeds, and a label for each cone. See [Labelled drives](drives/README.md) |
| `media/` | Video tools: the telemetry HUD, the effects sound, the EDL edit engine and the colour finish. See [Media tools](media/README.md) |
| `tirerig/` | A tire rig in the game: one Orion wheel on a sled, swept in slip angle and compared with PAC2002 |
| `photomatch/` | Compares game screenshots with photos of the car from the same camera pose. See [Photo-matched comparisons](#photo-matched-comparisons) |
| `tests/` | Unit tests that run without the game, in `make unit` |
| `paths.py` | The mod name and the default BeamNG user folder |

## Requirements

- BeamNG.drive 0.40.6 on Windows. We tested only this version.
- Python 3.11 or newer on the host, with `numpy` and `PyYAML`. The
  scripts run next to the game, not in the simulation container.
- `photomatch/` also needs SciPy and Pillow. It does not need OpenCV.
- The BobSim submodule at `simulation/bobsim`. The generator imports
  BobSim's damper curve resolver. Run `make init` in `simulation/` once.
- Blender 5.3 only for `mesh/blend/`.
- BeamNG.tech 0.40.6 and BeamNGpy 1.37 only for the `beamngpy` drive
  backend. See [BeamNG.tech backend](#beamngtech-backend). BeamNG.tech
  also runs on Linux. See [BeamNG.tech on Linux](#beamngtech-on-linux).

Read the game's `NOTE_FOR_MODDERS.md` before you mod. Do not change files
in the game folder. Do not commit BeamNG's own files: stock parts,
materials, textures or scripts. They are BeamNG's copyright.

## Generate the mod

Run these from `simulation/`:

```bash
python -m beamng.mesh --out <mod>          # meshes and cone props
python -m beamng.mesh driver --driver-glb <driver GLB> --out <mod>  # optional: the driver model
python -m beamng.generator --out <mod>     # JBeam, vehicle files, Lua
python -m beamng.generator pack --out <mod>  # optional: a zip next to <mod>
```

`<mod>` defaults to `%LOCALAPPDATA%/BeamNG/BeamNG.drive/current/mods/unpacked/lhr_orion`.
The mod is generated. Do not commit it.

`pack` writes `lhr_orion.zip` next to `<mod>`, or to the path of `--zip`.
It is a mod that you can share. Put it in the `mods` folder of the user
folder. Do not unzip it. `pack` stores each file that deflate does not
make smaller. BeamNG 0.40.6 reads an entry as stored when its compressed
size is equal to its size. With deflate, the game could not read the cone
info files, which are about 50 bytes.

For a mod with the meshes of a Blender build (see
[Meshes from the Blender scene](#meshes-from-the-blender-scene)), pass the
mesh spec of that build to the generator:

```bash
python -m beamng.generator --out <mod> --mesh-spec <build folder>/meshes.json
```

The default spec, `mesh/meshes.json`, finds no GLB for the side wings. So
the side wings part then gets no flexbody, and the Unveiling config shows
no side wings. The generator prints a warning when a DAE of the mod has a
mesh that no part shows. The stages of rounds 7 to 9 (2026-12-10 and
2026-12-11) had this fault.

The game keeps a cooked copy of each mesh in
`<user folder>/current/temp/vehicles/lhr_orion/`. Your own user folder is
`%LOCALAPPDATA%/BeamNG/BeamNG.drive`. The game cooks a DAE again only if
the DAE is newer than its `.cdae`. After you install or swap a DAE:

1. Run `touch` on each installed DAE. A copy made with `cp -p`, or a
   restore from a backup, keeps the old file time.
2. Delete `<user folder>/current/temp/vehicles/lhr_orion/`.

If you skip these steps, the game can show the old mesh with the new
skin, and the livery looks scrambled.

- `--no-meshes` writes no flexbodies, for a physics-only car.
- `--mu-scale` scales the tire friction. The default is 1.0, the grip of
  the BobSim comparison. See **Tires** in
  [How the model maps vehicle.yml](#how-the-model-maps-vehicleyml).
- `--report <file>` writes the derived numbers as JSON.
- `--chassis core` (the default) or `--chassis frame` sets what carries
  the sprung mass. See [How the model maps vehicle.yml](#how-the-model-maps-vehicleyml).

In the game, open the vehicle selector and pick
"Longhorn Racing Electric Orion". A flat map such as `smallgrid` or
`gridmap_v2` is best for checks.

### Configurations

The default car is Orion as it ran at FSAE Electric 2026: the
competition livery and no side wings. The livery textures come from team
artwork that stays out of git (see [Livery skins](#livery-skins)). So
the generator makes the skin the default paint only when the `--out`
mod folder already has the skin part and both skin textures. Build the
skin first, or run the generator again after the skin build. A mod with
no skin gets plain carbon and no error. The side wings part stays in the
mod, so a config can put the wings on. Until a Blender build splits the
side wings out of the body mesh (the `side_wings` rule), they show in
every config.

| Config | File | Paint | Side wings | Other |
| ------ | ---- | ----- | ---------- | ----- |
| FSAE Electric 2026 (default) | `base.pc` | Competition livery, or plain carbon with no skin | Off | |
| Quick test | `quick.pc` | As the default | Off | Armed at spawn, no RTD sequence |
| Plain carbon | `plain_carbon.pc` | Plain carbon | Off | Livery build |
| Unveiling | `unveiling.pc` | Competition livery | On | Livery build |
| Realistic (team CFD aero, road grip) | `realistic.pc` | As the default | Off | Team CFD aero balance, tire grip scale 62.3%, damper scale 119.5% |
| Drive day 12/08 | `drive_day_1208.pc` | As the default | Off | The team's GoPro, aero 25% to team CFD, tire grip scale 45%, damper scale 100% |

The generator writes the default, Quick test, Realistic and Drive day
12/08. The livery build writes Plain carbon and Unveiling. Only Drive day 12/08 has the GoPro. The comp photos have none,
so the other configs leave the Roll Hoop Camera slot empty.

On 2026-12-12 we removed three configs and one part:

- "Road grip (0.623)" (`road_grip.pc`) was the default car at a tire
  grip scale of 62.3%. To get the same car, set the "Tire grip scale" in
  the tuning menu.
- "Drive day" (`drive_day.pc`) was the default car with the GoPro. To
  get the same car, put the GoPro part on the default car.
- "FSAE Electric 2026 (legacy airless tires)" (`base_airless.pc`) was
  the car of release r10. It used the part `lhr_orion_tires_airless`,
  the airless tire and damper trim of r10, which is also gone.
  `tests/data/r10_airless_tire.json` keeps the r10 tire and damper rows,
  and the tests compare the air part against them.

Results below that name these configs or the airless part are records.
The generator deletes the files of the three configs from an existing
mod folder.

The `lhr_orion_tires` slot ("Tires") holds the tire part and the damper
beams that go with it, so the tire always runs with its own damper trim.
Its one part, `lhr_orion_tires_air`, "Hoosier 16x7.5-10 (pressurized,
about 9 psi)", sets 9.75 psi. The game holds 8.9 psi of it at rest, the
real car's pressure. The `.tir` fit stays at 12 psi. See
[Round 9 results](#round-9-results),
[Air pressure at rest](#air-pressure-at-rest) and
[The real car's pressure](#the-real-cars-pressure).

The `lhr_orion_aero_balance` slot ("Aero Balance") holds the aero
controller. All three parts give the map's downforce and drag at the
design pose. Only the split between the axles differs:

- `lhr_orion_aero_yml`, "vehicle.yml as read (CoP behind rear axle)",
  is the default. It takes the moment about `aero_ref_m`, as BobLib does:
  -17 N on the front axle and 322 N on the rear at 15 m/s. BobSim
  comparisons use it.
- `lhr_orion_aero_cfd`, "Team CFD (59% front)", takes the map's pitching
  moment about a point 2.0 m ahead of the front axle, which fits the aero
  team's centre of pressure plot. That puts 58.8% of the downforce on the
  front axle. See the aero balance item in
  [Data questions for vehicle modeling](#data-questions-for-vehicle-modeling).
- `lhr_orion_aero_cfd25`, "25% to team CFD (10% front)", is 25% of the
  way from the `vehicle.yml` part to the CFD part. The lift of each force
  node is 75% of its `vehicle.yml` lift and 25% of its CFD lift. That
  puts 10.4% of the downforce on the front axle. The replay of the 12/08
  drive matched the real car best with this part. The Drive day 12/08
  config uses it, on a grip scale of 0.45. See
  [Session 93 on 2026-12-08](#session-93-on-2026-12-08).

The team CFD balance changes the car in these checks on BeamNG.tech
(2026-12-11, 9 psi, rear split, runs `t58_*` to `t70_*`):

- **Pitch.** `aero.lua` has fixed coefficients and no ride-height term.
  With the `vehicle.yml` balance the nose lifts 0.16 deg per
  100 (m/s)^2 of speed squared, and the CFD balance has almost no drift.
  `DAMPER_SCALE_AIR` was set with the `vehicle.yml` balance, and that
  drift is part of its pitch steps. At the same scale the CFD car's mean
  FRF peak is 2.33 deg/g. `CFD_DAMPER_SCALE_AIR` = 1.35 brings it to
  1.85 deg/g, the real car's, with a gain of 0.89 deg/g and a damping
  ratio of 0.26. The `cfd_air` block of `generator/data/pitch_1208.json`
  keeps the fits, and `tests/test_beamng_damper_trim.py` checks them.
  Its brake steps use 60% pedal, because of the next item.
- **Stops at full pedal.** On the raw TTC grip the CFD car lifts its
  rear wheels: 75 mm to 94 mm in the pitch-step stops, and about 0.42 m
  in a straight stop from 27 m/s. The `vehicle.yml` balance puts about
  900 N more on the rear axle at 25 m/s and holds it down. On the road
  grip config the CFD car stops at 1.2 g to 1.3 g with 24 mm of lift.
- **Full-throttle scrub corners at a fixed steer.** On the raw grip the
  CFD car spins in 2 of 9 corners, at 25 and 30 m/s at a steer of 0.25.
  On the road grip config it spins in 9 of 9, and in 8 of 9 with the
  motor torque capped at 124 N m. The `vehicle.yml` car spins in none.
  This test does not countersteer. On 12/08 the real car slid each time
  the drivers pushed the throttle hard, and they caught it. So a spin
  here is information, not a failure.
- **Gamepad corners under full throttle.** The yaw ripple is 0.042 and
  0.023 rad/s from 10 and 15 m/s, against 0.009 and 0.014 rad/s with
  the `vehicle.yml` balance. With the torque capped at 124 N m it is
  0.014 and 0.012 rad/s.
- **Front anti-roll bar.** At 2 times (the tuning menu's front bar
  scale) the yaw oscillation in corners above 12 m/s^2 drops from 0.125
  to 0.014 rad/s, and the spin at 20 m/s goes. The full-lock spins at 25
  and 30 m/s stay, and the gamepad ripple does not change.
- **Replay of the 12/08 drive.** On the road grip, the `vehicle.yml`
  balance gets a third of the car's rear wheelspin. The CFD balance gets
  all of it, but spins in 10 of 15 windows. 25% of the way to the CFD
  balance, on a grip of 0.5, matches the car best. See
  [Session 93 on 2026-12-08](#session-93-on-2026-12-08).

The Realistic config puts the CFD balance, the road grip and
`CFD_DAMPER_SCALE_AIR` together, for a drive against the 12/08 day. It
sets the CFD part in the Aero Balance slot, `lhr_grip` to 0.623 and
`lhr_damper` to 119.5%. The tuning menu's "Damper scale" (Suspension,
80% to 160%, 100% by default) multiplies the damping of the four
dampers on the air tires. 100% is `DAMPER_SCALE_AIR`. The default stays
the `vehicle.yml` balance.

The Drive day 12/08 config is the best match of the replay of the 12/08
drive (see [Session 93 on 2026-12-08](#session-93-on-2026-12-08)). It
puts the `lhr_orion_aero_cfd25` part in the Aero Balance slot, sets
`lhr_grip` to 0.45 and `lhr_damper` to 100%, and adds the team's GoPro.
Use it to drive against the 12/08 video. Do not read the 25% part as the
car's real aero balance. It probably stands in for something else that
the model gets wrong: the tire model or the open-loop replay method.
The LSD lock is not a likely cause. The replays do not change from the
old lock to a spool (see [Drexler differential](#drexler-differential)).

`CFD25_DAMPER_SCALE_AIR` is the damper trim for the 25% part:

- With the method of the CFD trim (the five pitch steps on the raw
  grip, brake steps at 60% pedal), the mean pitch peak is 1.84 deg/g at
  1.13, the `vehicle.yml` trim. So the config keeps the damper scale at
  100%.
- On grip 0.5 the full-pedal steps spin and lock the tires, and the
  step fits fail (R^2 down to 0.47).
- With half-throttle and 25% brake steps, grip 0.5 and the raw grip give
  2.01 and 2.05 deg/g at 1.13. The CFD part at its trim gives 2.07 deg/g.
  So the grip of the config does not move the trim.

The `cfd25_air` block of `generator/data/pitch_1208.json` keeps the fits
(runs `t76*`, 2026-12-12), and `tests/test_beamng_damper_trim.py` checks
them.

Checks of the config on BeamNG.tech, with its own `.pc` (2026-12-12,
runs `t77_*` and `t78_*`):

- The `.pc` gives the same car as a build with numbers (the 25% part as
  the default, a damper scale of 1.13 and grip 0.5 from a `.pc`). The
  five pitch step fits and two scrub corners agree in every digit.
- Replay of session 93: 8 spins in 15 windows, a rear slip ratio of
  0.75, 5.3 deg of sideslip growth at the car's slides, 2.7 s to yaw
  divergence and a speed error of +1.8 m/s without the spins. That is
  close to the 25% row on grip 0.5 in the session 93 table.
- Full-throttle scrub corners at a fixed steer: 4 of 9 spin, at 20 m/s
  and 25 m/s.
- Gamepad corners: at half throttle the yaw ripple is 0.004 and
  0.005 rad/s from 10 and 15 m/s. At full throttle the car spins. The
  `vehicle.yml` car on grip 0.5 spins there too, and the 25% part on the
  raw grip does not. So the grip makes these spins, not the aero part.
- Abuse runs: 6 of 22 pass, against 7 of 22 for the default car. The
  full-brake runs fail on front wheel shake, 2.5 deg to 3.5 deg against a
  limit of 2.0 deg. The `vehicle.yml` car shakes there too, on grip 0.5
  and more on the raw grip.

`jbeam_doc.car_part(jbeam, aero)` gives the main part with the tire part
and an aero part merged in, as the game builds the car.

To keep tests away from your own game settings, start the game with its
own user folder: `BeamNG.drive.exe -userpath <folder>`.
Then the mod goes into `<userpath>/current/mods/unpacked/lhr_orion`.

## How the model maps vehicle.yml

`vehicle.yml` uses x forward, y left and z up, with the origin on the
ground under the front axle. BeamNG uses x left, y backward and z up. So
the generator writes BeamNG (x, y, z) = (y, -x, z).

The generator also reads `vehicle/autonomy.yml`. It takes the steering
lock and the steering rate from that file. It reads the file through the shared Python loader
([vehicle/loader](../../vehicle/loader/README.md)), not with its own YAML
code. So the BeamNG model and the autonomy stack get the same numbers,
after the same checks. A change to the file's layout then needs a change
in the loader only. The generator loads the loader from its file path, so
the loader needs no install and no ROS. The loader also checks the
`vehicle.yml` beside `autonomy.yml`. `--vehicle` replaces only
`vehicle.yml`. The steering still comes from the repo's `autonomy.yml`.

- **Frame.** The chassis holds the tube graph of the Orion frame, part
  26-BDY-2100-01, from `generator/data/orion_frame.json` (see
  [Frame graph](#frame-graph)). Frame nodes closer than 50 mm merge. That
  joins the bend pieces of the hoops and leaves 40 nodes and 83 tubes.
  The main hoop top is node `f21c`, for the LiDAR later.
- **Chassis variants.** The `--chassis` option sets what carries the
  sprung mass and the pickups. See [Frame stiffness](#frame-stiffness).
    - `core`, the default: 8 payload nodes form a stiff core, as the box
      did in round 2. The pickups, the meshes and the wing loads go on the
      core. The frame nodes weigh 0.1 kg each and hang on the core.
    - `frame`: the tubes carry the load. Each tube is a beam. BeamNG beams
      carry axial load only, so one beam across each joint angle below
      150 deg stands in for the bending stiffness of the welded joint. The
      generator adds a brace beam where a node can still swing out of
      plane. Each pickup sits on a tab about 30 mm off the tubes, so it
      hangs on its 4 nearest frame nodes. The frame nodes carry twice
      their tube mass, 56 kg in all.
- **Pickups.** Each suspension pickup is a node at its `vehicle.yml` point.
  The pickups of one axle and the bellcrank rod pickups also tie to each
  other. These beams stand in for the bulkhead plates, the tabs and the
  rack housing.
- **Wishbones.** Each ball joint has a link to each of its two inner
  pickups, as on the car. It also has links to two pivot points on the
  line through those pickups, 0.3 m ahead of and behind the ball joint's
  foot on that line. A ball joint keeps its distance to every point on
  that line, so the pivot links do not change the kinematics. The pickups
  are only 80 to 100 mm from the foot. So with the pickup links alone, the
  light ball joint nodes moved 6.5 to 9.3 mm per kN fore and aft, and the
  front uprights pitched 30 to 40 deg under full braking in the game. With
  the pivot links it is 1.0 to 1.3 mm per kN. The pivot points are
  0.2 kg chassis nodes. Each hangs on its nearer pickup and on the 3
  nearest carrier nodes.
- **Uprights.** Each upright is a cage of the ball joints, the tie-rod
  end, a back node 100 mm behind the axle and two axle nodes 180 mm apart.
  The back node stands for the caliper and takes the brake reaction (see
  [The front lock: the fix](#the-front-lock-the-fix) and
  [Rear toe compliance](#rear-toe-compliance)). It was 70 mm behind the
  axle up to r11.
  At the front, the hub, the disc and the bearings sit on the axle nodes,
  0.65 kg each. The rest of the upright and caliper mass is split 15% to
  the upper ball joint, 20% to the lower ball joint, 45% to the tie-rod
  end and 20% to the back node. The steer path runs through those nodes,
  so it gets a stiffer budget. The lower ball joint has the pivot links
  too (see **Wishbones**), so it needs more budget than in round 3. The
  rear keeps 0.5 kg axle nodes and an even split. With the front split at
  the rear, the rear toe moved 1.1 deg per kN of side force instead of
  0.71 deg, and the car spun under full throttle on a straight.
  On the default `core` chassis, the rear upright's beam rates are split
  for a stiffer toe (see [Rear toe compliance](#rear-toe-compliance)).
- **Mass.** Eight payload nodes inside the frame carry the rest of the
  sprung mass and the driver. Their places match the whole-car mass and CG
  exactly, and the sprung inertia tensor of `vehicle.yml`. Link masses go
  to their end nodes, split by the link CG. The body and driver meshes
  ride only on the nodes that carry the load: the core or the frame.
- **Springs and dampers.** One equivalent beam at each corner runs from a
  ball joint to the bellcrank rod pickup. Its rate gives the
  `vehicle.yml` wheel rate through the bellcrank motion ratio. Its preload
  holds the car at the design ride height. The damper beam uses the BobSim
  damper curve, scaled in the same way, and then by a trim scale. That
  scale makes the pitch response match the real car. It depends on the
  tire, so the damper beams are in the tire part: `DAMPER_SCALE_AIR`
  (1.13) with the pressurized tires. The airless tires of r10 used
  `DAMPER_SCALE` (1.15). See [Damper trim](#damper-trim) and
  [Pitch trim with air](#pitch-trim-with-air).
- **Anti-roll bars.** A torsion bar between the lower ball joints gives the
  `vehicle.yml` roll stiffness. The tuning menu has a "Front anti-roll bar
  scale" under Suspension, from 100% to 300%, 100% by default. It
  multiplies the front bar's rate. The bar's damping stays at the 100%
  value. A bar at 2 times with 2 times the damping made the game reset
  the car, because the light lower ball joint is at the explicit step's
  limit for damping. With the damping held, 2 and 3 times are stable.
- **Steering.** The front tie rods are hydros. Full input gives a mean
  road-wheel angle of 0.55 rad, the lock in `vehicle/autonomy.yml`. The
  handwheel lock of 120.8 deg comes from the rack travel per turn. The
  steering ratio near centre is 4.1 to 1, as in BobSim.
- **Steering dampers.** A real rack, column and driver's hands damp the
  steering. The game's beams have no friction, and the light upright nodes
  cannot take much beam damping in the explicit step. So damping-only
  torsion bars about each kingpin stand in for them, on all four
  corners. Each bar runs from the tie-rod inner pickup across the kingpin
  to one upright node: the two axle nodes, the tie-rod end and the back
  node. Each bar adds 0.4 of m / dt of damping at its node, where m is
  the node mass and dt the 0.5 ms step. That gives 15.2 N m s/rad about
  each front kingpin and 13.3 N m s/rad about each rear one. A front wheel
  in the air has a steer mode of about 14 Hz. The bars give it a damping
  ratio of about 0.6. Without them, only the 5% beam damping held it.
  The rear bar to the outer axle node also has a spring, which stiffens
  the rear toe (see [Rear toe compliance](#rear-toe-compliance)).
- **Steer stops.** A rack has end stops. A bounded beam from each front
  tie-rod end to the lower rear inner pickup stands in for them. It is
  slack from the outer lock to the inner lock, and it holds from 3.0 deg
  past each lock, at 2 MN/m with a 1 mm build-up. Its length changes 0.8
  to 0.9 mm per deg at the locks, the most of any upright and pickup pair.
  Without the stop, a front wheel pushed past the lock could reach the
  point where the steering arm and the tie rod line up, and turn round.
  Past its peak, the tire pushes the outer wheel up to about 2.4 deg past
  the lock. A stop 0.5 deg past the lock made the wheel bounce on it (see
  [Front shake at full lock](#front-shake-at-full-lock)).
  The generator sets the free range with the upright turned about its
  kingpin at ride height. But the stop runs from the upright to a chassis
  node, so wheel travel also changes its length, by about 0.1 mm for each
  mm of travel at the locks. That moves the point where the stop engages
  by about 1.1 deg for each 10 mm of wheel travel. So the margin must also
  cover the roll and heave of the outer wheel in a full-lock corner.
  A stop that does not move with wheel travel would need less margin.
  One option is a stop on the tie-rod line, from the rack end to the
  steering arm, as the rack's own end stops act. The tie rod holds that
  length through wheel travel. It is not built or tested.
  The stop carries no load inside the lock, so it is not in the node
  budget. With the stops engaged, the top frequency of the `core` model
  stays at 3478 rad/s. That of the `frame` model goes from 3540 to
  3610 rad/s, which we did not try in the game.
- **Ackermann.** Orion's front geometry is anti-Ackermann: 0.513 rad inner
  and 0.587 rad outer at lock. BobSim's rack kinematics (a sliding rack
  with fixed tie rods) give the same angles to 0.001 rad. This is the
  car's geometry, not a generator error. The tie-rod outer point is 57 mm
  ahead of the axle and about 10 mm inboard of the kingpin.
- **Tires.** BeamNG pressure wheels with 16 rays. The friction comes from
  the PAC2002 `.tir` peak (PDY1) at nominal load. Load sensitivity is a
  fit to the same file. Two constants from the tire rig convert them to
  node friction (see [Fit results](#fit-results)). The tread nodes are
  0.1 kg and the hub nodes 0.055 kg, so a wheel is 4.96 kg with a spin
  inertia of 0.16 kg m^2. With 0.03 kg hub nodes the car exploded under
  full-throttle wheelspin, so the hub mass stays.
- **Grip level.** The default is the raw TTC fit: the `.tir` has
  `LMUY = LMUX = 1`, and `--mu-scale` is 1.0. The BobSim comparison runs
  at the same grip. BobSim copies `LMUY` and `LMUX` from the `.tir`, and
  no comparison config, `vehicle.yml` or `bundle.yml` scales them. The
  generator also multiplies the friction by the `.tir`'s `LMUY`, so the
  two stay equal if the file changes.
    - In the game, the tuning menu has a "Tire grip scale" under Wheels,
      100% by default, from 40% to 120%. It multiplies the tire friction
      without a rebuild. The Drive day 12/08 config sets 45%.
    - The Realistic config sets it to 62.3%. That is the
      team's road scale. Abishek Rathnakumar correlated 0.6225 to the
      skidpad lap time, and `simulation/studies/front-ackermann/study.yml`
      records it. It is unreviewed and not validated.
    - Use 100% for any comparison with BobSim.
- **Powertrain.** An electric motor, a limited-slip differential and two
  half shafts. A controller, `lua/vehicle/controller/lhr_orion/vcu_pedal.lua`,
  stands in for the VCU pedal path (see **Pedal** below). The motor limits are those of competition Orion, not the
  220 N m, 80 kW and 6500 rpm motor in `vehicle.yml`. They come from
  `generator/data/orion_vcu.json`, which names its sources:
    - The torque against motor speed is the default and autocross map of
      the VCU, `power_limit_torque` in
      `VCU/firmware/Core/Inc/params/default_params.h` of `lhre-2026` at
      commit `b513a5a` (2026-06-13), the last `main` commit before
      competition. It holds 210 N m to 2400 rpm and falls to 103 N m at
      6000 rpm. That is about 65 kW at the shaft.
    - The VCU power limit, `power_limit_w`, is 70 kW. With this map it
      does not bind.
    - The inverter clamps the motor speed at 6000 rpm. The torque falls
      to 14 N m at 6100 rpm and to 0 at 6200 rpm. With the 3.31 to 1
      drive and the 0.2045 m wheel, 6000 rpm is 38.8 m/s (86.8 mph), a
      ceiling. This is from the team's records, not from the repo. The drive-day log
      audit in #powertrain on 2026-07-23 found two bursts on 2026-06-07
      that reached 6104 rpm. The VCU asked for about 105 N m, but the
      inverter gave about 14 N m at 480 V and about 11 kW DC, so it was a
      speed clamp, not the power limit. In #electronics on 2026-03-11 the
      team gave the inverter speed limit as 5500 or 6000 rpm and the
      field-weakening break speed as 6000 rpm. ELC has not confirmed the
      inverter setting. Above 6000 rpm the VCU map itself keeps asking for
      103 N m, because `TorqueMap.c` clamps its lookup speed there.
    - Regen is off. `regen_linelock.disable` is true in the same file. The
      game blends regen into the brake pedal on the rear axle, which moves
      brake torque to the rear. In one straight full-brake run from
      27 m/s with regen on, the car turned 54 deg. With regen off, it
      turned 1 deg.
    - One-pedal driving is off too (`defaultRegenStrength` 0 in the
      `vehicleController` section). The game's default, 3 of 3, took 15%
      off the throttle above 2.5 m/s even with no regen torque: throttle =
      (pedal - 0.15) / 0.85. At half pedal the car got 70% of the VCU's
      torque. If you cycle the regen level in the game, the offset comes
      back.
    - The model does not use the settings of the 2026-12-08 drive day,
      which changed from session to session. In session 93 (the GoPro
      clip) the torque followed the full map: up to 205.6 N m, and
      205.6 N m times `accel_pedal_travel` to the power 1.5. Sessions 99
      and 100 peaked at about 124 N m.
- **Pedal.** The game's electric motor reads its throttle as a power
  request. At low speed, a part throttle then gives the full torque. The
  VCU asks for the torque map times a pedal fraction instead. The `vcu_pedal`
  controller copies the competition VCU (`lhre-2026` commit `b513a5a`).
  It sets the motor's `torqueCoef` to that fraction every physics step.
  The data is in `generator/data/orion_vcu.json`:
    1. `APPS.c` filters the pedal travel with an exponential moving
       average, `pedal_ema_alpha` = 0.35, once per VCU loop.
    2. `app_freertos.c` sleeps `CONTROL_LOOP_PERIOD_MS` = 3 ms after each
       loop, so the filter time constant is about 7 ms.
    3. `apply_deadzone` maps a travel of 0.09 to 0.74 onto 0 to 1.
    4. `TorqueMap.c` applies `pedal_map` (a straight line at competition)
       and raises the result to `pedal_curve_exponent` = 1.5.
  At 30% pedal the fraction is 0.18 of the map torque at any speed. From
  74% pedal it is 1. Traction control is off at competition
  (`traction_control.enabled = false`), so the model has none.
    - The game's throttle is the pedal travel before the deadzone, as
      `apps1_travel` and `apps2_travel` are on the car. The telemetry
      channel `accel_pedal_travel` comes after the filter and the
      deadzone (`APPS.c`). To replay a log, use the mean of the two
      `apps` travels, not `accel_pedal_travel`. Otherwise the deadzone
      applies twice and the car gets up to 1.5 times the torque.
- **Differential.** Orion's Drexler FS2017 LSD in ramp option 1 (40 deg
  on drive, 50 deg on coast), with a 16.5 N m preload. `LSD_OVERRIDE` in
  `generator/build.py` sets these values in place of the `vehicle.yml`
  preload and lock fractions, which have no source. BobLib's clutch holds
  `preload + fraction * |T_in| / 2`. The game's LSD holds
  `lsdPreload + lsdLockCoef * |T_in|`. So `lsdLockCoef` and
  `lsdRevLockCoef` are half the fractions: 0.30 and 0.21. The sources,
  the convention and the checks are in
  [Drexler differential](#drexler-differential).
- **Brakes.** 1500 N m for the four wheels, split by the `vehicle.yml`
  bias of 0.84: 630 N m on each front wheel and 120 N m on each rear.
  `vehicle.yml` gives only the bias. BobSim then takes BobLib's
  `VCURecord.mechanicalBrakeTorqueLimit`, which is 1500 N m. The brake
  reacts on the upright back node, which lies in the wheel's centre plane
  at axle height. On the tie-rod end, 59 mm inboard of that plane, the
  reaction also made a yaw couple of about 320 N m on each front upright
  under full braking. `brakeSpring` is 50 on the air tire part. It was
  100, as on stock cars, on the airless part of r10. A locked wheel winds up
  0.02 rad or 0.01 rad, not the 0.1 rad of the game's default of 10.
- **Collision triangles.** The frame triangles have zero `dragCoef`,
  `liftCoef` and `skinDragCoef`. The game gives each triangle drag and
  lift unless they are zero, and the aero map already gives all of it.
- **Bodywork shell.** Seven boxes stand in for the nose, the two halves
  of the front wing, the two sidepods, the undertray and the rear wing, so
  that cones and other cars hit the bodywork and not only the frame.
    - `generator/data/orion_shell.json` gives each box from the 1st to the
      99th percentile of the body mesh vertices in its region. The mesh is
      `body.glb` of the A+ Blender scene build, which stays outside the
      repo.
    - Each box corner is a 5 g node, or 10 g on the four panel boxes (see
      [Bodywork panels](#bodywork-panels)). Its 7 box beams and 3 mounts
      to the nearest carrier nodes sum to m times (2400 rad/s)^2, well
      below the stability cap. The shell is soft: a cone pushes it in by a few
      cm.
    - The payload box gives the shell's mass, so total mass, CG and sprung
      inertia stay exact. The shell's 0.24 kg sits up to 1.9 m from the
      CG. The payload box gives up that inertia, so the core's torsional
      stiffness falls from 185 to 184 kN m/rad.
    - The shell triangles have zero drag and lift, as the frame triangles
      do. The shell nodes do not touch the ground.
    - Only the `core` chassis has the shell. The `frame` variant's payload
      box is 21 mm wide on each side of its CG. The shell's lateral
      inertia out at the wing tips does not fit in it.
- **Aero.** Constant drag and lift coefficients from the BobSim aero map at
  the design pose. The aero balance part sets the split between the axles
  (see the Aero Balance slot above). A Lua controller puts the forces on the frame nodes at
  the front and rear wing mounts. In the `core` variant those light frame
  nodes moved 1.1 mm against the core at 27 m/s, so the forces go on the
  four lowest core nodes, as on the round 2 box. The forces give the total
  lift and the pitch moment of the map.
  BobLib does the same: it applies the map loads at `aero_ref_m`, with
  positive pitching moment nose-down, and it clamps a ride height outside
  the grid to the edge. At 15 m/s both give 304 N of downforce. With the
  `vehicle.yml` balance that is -17 N on the front axle and 322 N on the
  rear, and the centre of pressure is at x = -1.638 m, 89 mm behind the
  rear axle. The team CFD balance gives 179 N on the front axle and
  125 N on the rear. See "Data questions" below.

## Stability rules

BeamNG integrates the node and beam model explicitly at 2000 Hz. A stiff
beam on a light node explodes the car on the first frame. Then the camera
follows the nodes to infinity, and you see the map from below.

- The sum of beam rates at a node stays below `m * 3500^2` N/m. The
  generator scales structural beams to fit. A test checks every node. At
  3750 rad/s the car went unstable under wheelspin, and at 4000 rad/s on
  spawn.
- The highest natural frequency of the whole node and beam model stays at
  or below 3540 rad/s. The node rule assumes heavy neighbours, and light
  nodes beamed to each other ring higher. The model at commit `d61b4e61`
  rang at 3539 rad/s and passed the wheelspin runs. Both chassis variants
  first rang at 3849 rad/s and exploded on spawn. The generator softens
  the beams of the highest mode until the model meets the limit. A test
  checks both variants.
- In the `frame` variant, a light node limits only its own beams. The
  generator hands the rate that it cannot use back to the other beams of
  its heavy neighbours. That raised the frame torsion from 54 to
  62 kN m/rad. The `core` variant exploded on spawn with this hand-back,
  so it keeps a single pass.
- Damper beams use a 60 Hz damping cutoff. At 500 Hz the car exploded on
  spawn. The cutoff also takes damping away: the damper end nodes are too
  light for the damper rates, and the damper delivers only 37% to 64% of
  its curve. See [Where the damping goes](#where-the-damping-goes).
- Hub beams scale with the hub node mass, to a 2400 rad/s target.
- The tire sidewall rate comes from a calibration in the game: sidewall
  rate against measured vertical stiffness. It stays at or below 55 kN/m.
  Stiffer sidewalls made the tread unstable under wheelspin. The
  calibration is for the airless tire. With air the side beams are in
  tension, and the expansion rate sets the vertical stiffness. See
  [Tire refit with air](#tire-refit-with-air).
- The tread and sidewall rates stay at the calibrated values when the node
  weights change. Tread nodes of 0.075 kg went unstable under
  full-throttle wheelspin on `smallgrid`. At 0.1 kg the car passed five
  wheelspin and cornering stress runs.
- The tire L-beams (`wheelReinfBeamSpring`) stay at the calibrated rate.
  At 3 and 6 times that rate the rear tires failed under full-throttle
  wheelspin. A test checks the sum of the tire beam rates at the tread and
  hub nodes. The hub nodes use 99% of their budget, the tread nodes 63%.

## Crash behaviour

The `core` chassis can deform and break in a crash. The `frame` variant
cannot, and its beams keep no yield or break force.

Before this change, no beam could yield or break. In the
[crash runs](#crash-runs) on the model of commit `d517919f`, the car
bounced back from a rigid wall at 55% to 82% of its speed. Two runs
diverged, and the game reset the car:

- In the 45 deg wall run, the front-left lower ball joint went 9 cm into
  the wall. The unbreakable links from the 260 kg core pushed it in at
  10.6 m/s. Then the contact moved the corner's nodes 4 cm to 13 cm in
  one 0.5 ms step. The beams at the ball joint carried 2.5 MN to 3.5 MN,
  and the node speeds rose from 66 m/s to 7000 m/s.
- On the ramp, the front-left corner diverged in the same way when its
  tire hit the ramp.

The game's contact with a static wall lets light nodes go into it. The
0.1 kg frame nodes went 37 mm into the wall at 10 m/s and 187 mm at
30 m/s. So a corner must break off before it goes deep into an obstacle,
and the frame must crush instead of giving the energy back.

### Deform and break rules

Every limit stays at least 2 times above the peak force of its beam kind
in normal driving. `generator/data/orion_crash.json` has these peaks. They
come from the crash logs of the 22 [abuse runs](#abuse-runs). The beam
peaks are from the model before this change. The peaks of the panel
boxes come from a model with the panel limits out of reach. The torsion
bar peaks are from the model after the change, because the log had no
torsion bars before. A test checks the margin. Of the kingpin bars, only
the rear bars to the outer axle node have a spring. So only they carry a
torque that can break them.

| Part | Beams | Limit | Peak in normal driving |
| --- | --- | --- | --- |
| Frame | Tubes, joint beams and the frame nodes' mounts on the core | Yield (`beamDeform`) at 6 kN | 0.16 kN |
| Front corner | Wishbone legs and pivot links | Break (`beamStrength`) at 32 kN | 15.4 kN |
| Rear corner | Wishbone legs, pivot links and the toe link | Break at 20 kN | 4.41 kN |
| Bodywork panels: front wing halves, nose, rear wing | Each box's mounts on the carrier nodes, and the beams of the box | Mounts break at 400 N. Box beams yield at 160 N | 200 N and 80 N |
| Collision shell: sidepods, undertray | Each box's mounts on the carrier nodes | Break at 500 N | 70 N |
| Impact attenuator | Crush beams to the front core nodes | Yield at 45 kN in all, along the car | Not loaded |
| Anti-roll bars | Torsion bar | Break at 0.5 rad of twist, at every front bar scale of the tuning menu | 0.15 rad |
| Kingpin bars | Torsion bars about each kingpin | Break at 2000 N m | 180 N m |

- **Corners come off whole.** Each corner has a break group. When one
  link breaks, the game breaks every beam of the group: the links, the
  spring, the damper, the bump stop, the tie rod and the steer stops. So
  the upright and the wheel come off together. Each wheel names its
  corner's spring beam as its axle beam. When it breaks, the game frees
  the wheel from the motor and the brakes.
- **Torsion bars go with their corner.** The game breaks the beams of a
  group but not its torsion bars. In a side hit, a kingpin bar between the
  chassis and a corner that broke off diverged, and the game reset the
  car. The controller `lua/vehicle/controller/lhr_orion/crash.lua` sets
  the spring and the damping of a corner's kingpin bars to zero when its
  group breaks. An anti-roll bar goes with either corner of its axle.
- **Bodywork boxes come off whole.** Each box has its own break group.
  The front wing is two boxes, one on each side of the centre line, so a
  hit on one side breaks that half off. See
  [Bodywork panels](#bodywork-panels).
- **Leading shell corners touch.** The front corners of the nose, the
  outer top front corner of each front wing half and the top corners of
  the rear wing take part in collisions. Before, no shell corner did.
  The other shell corners, and all corners lower than 0.15 m, stay out
  of collisions.
- **The rest holds.** The core, the payload box, the uprights, the hub
  and the tire beams get no new yield or break force.

### Bodywork panels

The meshes of the front wing halves, the nose and the rear wing ride on
the nodes of their bodywork boxes, not on the chassis. So in a hard hit
the part bends with its box and flies off when the box breaks off.

- **The mesh split.** In the Blender build, `mesh/blend/part_rules.json`
  puts the front wing (`26-AER-23xx`) in `front_wing_left` or
  `front_wing_right` by the nearest wheel, the rear wing and its swan
  necks (`26-AER-22xx`, `26-AER-1100`) in `rear_wing`, and the nosecone
  (`26-AER-21xx`) in `nosecone`. Before, all of them were in `body`.
  `mesh/meshes.json` maps each group to the node group
  `lhr_orion_panel_<box>` of its box. The entries are optional, so a
  mesh build from the `lhr_vehicle` parts, which do not have these GLBs,
  still works. The livery UV1 does not change, because each livery panel
  is made of whole surfaces of one part.
- **The cut at the centre line.** The main plane of the front wing
  (`26-AER-2303-02`) and its two spars (`26-AER-2303-03`) are each one
  part from one endplate to the other. The nearest wheel put all three in
  `front_wing_left`. So the full main plane broke off with the left half,
  and the right half stayed with its flaps and no main plane. The rule
  `front_wing` now has `"halves": true`. The build cuts each of its parts
  that crosses the centre line, and each half goes to the group of its
  own side. The panel `fw_main` projects its artwork on a plane, so the
  cut does not move the livery.
- **The seam.** In the game, the halves do not sit exactly where the
  mesh puts them. In a crash run log, the nodes of the two wing boxes
  were up to 0.6 mm away from a mirror image of each other. A seam where
  the halves only meet then opens a little, and the gap shows the inside
  of the wing. So each half has a tongue that reaches 4 mm past the
  centre line, under the skin of the other half. A gap in the seam shows
  the tongue, which looks like the skin. Toward its end, the tongue
  shrinks toward the mid line and the mid chord of the section, to 0.8 mm
  under the skin, or 40 % of the half thickness where the section is
  thin. So its end does not show when the halves sit at different
  heights. A shrink, not a move along the normals, keeps the skins in
  order at the thin trailing edge. The seam edges are sharp, so the
  tongue does not change the shading of the skin next to the seam. The
  cut comes after decimation, so both halves have the same vertices on
  the centre line.
- **The broken end.** A cap closes each loop at the end of the tongue,
  so the half has no open edge. The cap of the outer skin covers the
  whole section, so a broken end shows plain carbon.
- Earlier seams failed the stills. Two halves that only met showed a
  dashed line along the centre line of the parked car. So did a cap
  flush with the skin, and a cap behind a band under the skin of its own
  half. A tongue without sharp seam edges showed a step in the shading
  along the centre line. A cap of only the skin wall left the broken end
  open, and the artwork showed on the inside of the lower skin.
- A close-up still of the parked car from 1 m still shows a faint dark
  line one pixel wide along the seam, under the nose. A still from
  2.4 m does not show it.
- **The nosecone** is the body skin from the nose back to the main hoop.
  Its flexbody takes the nose box and the chassis nodes. So its front
  moves with the nose box, its back stays on the chassis, and the skin
  between them stretches and tears when the nose box breaks off.
- **Heavier panel nodes.** The panel boxes have 10 g corners, the other
  boxes 5 g. A box that breaks off takes the energy of its soft mounts,
  so it flies off at about 3.2 F / (m x 2400 rad/s) for a break force F
  and a corner mass m. At 5 g and 500 N, that is about 130 m/s. At 10 g
  and 400 N, about 50 m/s. A lower force does not work: the cone run
  puts 200 N on a front wing mount. The panel nodes take their mass from
  the payload box, which then has less inertia to give, so the core's
  torsional stiffness falls. To keep it above 184 kN m/rad, the IA nodes
  went from 0.15 kg to 0.08 kg.
- **A cone strike can damage the panels.** See
  [Cone strikes](#cone-strikes).
- **The aero stays.** The aero map pushes on the chassis nodes, so a car
  that has lost its wings keeps their downforce. This is a known gap.
- The `frame` variant has no bodywork boxes. Its panel meshes ride on
  the chassis.

### Cone strikes

A cone strike can bend or tear off a front wing half or the nose. This is
harsher than a real FSAE car, whose front wing usually survives a cone
strike with a scuff or a bent flap. One reason is the cone: the game's
cone has 3 times the FSG mass on purpose, so that it does not make the
car unstable (see [Knocked cones](#knocked-cones)). Gray accepted this on
2026-12-20, rather than remove the wing's collision or raise the limits.
Higher limits did not work: with a yield at 400 N before a break at
800 N or 1200 N, the walls only crushed the panels in place. The wing and
the nose keep their collision faces and corners.

Straight strikes on BeamNG.tech 0.40.6 on hil, 2026-12-20, at 10, 15 and
20 m/s:

| Strike | What came off |
| --- | --- |
| Small or large cone at the middle of a wing half or at its endplate, 12 runs | Nothing. A large cone at the endplate at 20 m/s went into the rear left wheel and broke that corner off |
| Small cone on the centre line | The left wing half at 15 m/s. At 20 m/s the left half bent 12 mm. Nothing at 10 m/s |
| Large cone on the centre line | The nose at each speed |

The crash suite has three cone runs (see [Crash runs](#crash-runs)). The
results are in [Crash results](#crash-results).

### Crash results

The table compares the [crash runs](#crash-runs) before and after this
change, in BeamNG.tech 0.40.6 on hil, on `smallgrid`, with the `base`
config. "Off" lists the parts that came off: a node of the part moved
more than 0.3 m against the chassis. The g values come from the
chassis velocity, so they are the car's deceleration, not a driver's.

| Run | Before: resets | Before: peak / mean (g), rebound | After: resets | After: peak / mean (g), rebound | After: off |
| --- | ---: | --- | ---: | --- | --- |
| `crash-ia-7mps` | 0 | 55 / 39, 0.82 | 0 | 20 / 17, 0.32 | Nose |
| `crash-wall-10mps` | 0 | 78 / 54, 0.73 | 0 | 46 / 25, 0.33 | Nose, left front wing half |
| `crash-wall-20mps` | 0 | 147 / 101, 0.60 | 0 | 101 / 61, 0.29 | Nose, both front wing halves, rear wing, two rear corners |
| `crash-wall-30mps` | 0 | 206 / 125, 0.72 | 0 | 119 / 84, 0.29 | Nose, both front wing halves, two rear corners |
| `crash-wall45-20mps` | 1 | Diverged | 0 | 134 / 6, 0.00 | Nose, left front wing half, two left corners |
| `crash-offset-left-15mps` | - | Not run | 0 | 14 / 2 | Left front wing half, two left corners |
| `crash-parked-20mps` | 0 | 42 / 21 | 0 | 36 / 15 | Nose, right front wing half |
| `crash-side-15mps` | 0 | 33 / 15 | 0 | 30 / 12 | Left sidepod, undertray, three corners |
| `crash-ramp-20mps` | 1 of 2 | Diverged once | 0 | No hit | Left front wing half, rear wing, two left corners |
| `crash-cone-small-15mps` | - | Not run | 0 | 2 / 0 | Left front wing half |
| `crash-cone-large-20mps` | - | Not run | 0 | 4 / 1 | Nose |
| `crash-cones-20mps` | - | Not run | 0 | 7 / 6 | Nose, undertray, rear left corner. The car hit the first 2 cones |
| `crash-steer-*` (5 runs) | 0 | No hit | 0 | No hit | None |

- The "after" model never diverged in 17 runs, and no node passed
  1000 m/s against the chassis. Light nodes still reach high speeds for a
  short time: a front frame node reached 522 m/s in the parked car run
  and a side frame node 329 m/s in the side hit. The bodywork panels
  that broke off moved at most 62 m/s against the chassis.
- In the offset run, only the left half of the front wing breaks off.
  The right half and the nose stay on.
- The same run on the same model gives the same CSV in the game's stepped
  mode. A run on the ramp diverged on the old model once in two runs. So
  a single clean run on a model does not prove that it cannot diverge.
- The mean deceleration of the 45 deg wall run is low because the car
  slides along the wall. The car turns round but does not move back from
  the wall, so it has no rebound.
- The car flies after the 20 and 30 m/s wall hits. The rebound is its
  backward speed in the 1 s after the contact, so it includes that
  flight. At 30 m/s the car moved back at 8.4 m/s 0.5 s after the
  contact, in the air.
- The IA crushed 0.14 m at 7 m/s, 0.24 m at 10 m/s, 0.43 m at 20 m/s and
  0.63 m at 30 m/s. Past 0.2 m it goes behind the bulkhead line, because
  no beam stops it there.
- The steer runs did not diverge on either model, on `smallgrid` in the
  stepped mode. So they did not find the two instabilities that a player
  saw in BeamNG.tech. In the run with 50% throttle, the steering arm node
  reached 60 m/s against the chassis when the steer stop engaged, on both
  models.

Normal driving, in the 22 abuse runs:

- With only the yield and break limits, and no IA and no touching shell
  corners, every run gave the same CSV as before, bit for bit. No limit
  was reached.
- With the panel limits out of reach, every run gave the same CSV as
  with the panel limits, bit for bit. So no panel limit is reached in
  normal driving. In the 5 m/s cone run, the highest panel beam force is
  199 N, and no panel comes off.
- In the 7 corner runs, the full change moved no angle by more than
  0.30 deg and no lateral acceleration by more than 0.18 m/s^2. Shell
  corners of 5.001 g instead of 5 g, with no other change, moved them by
  up to 0.20 deg and 0.28 m/s^2. In the 15 runs that lock, slide or spin,
  the metrics moved about as much as with the 5.001 g corners. A wheel's
  peak steer angle moved by up to 5.0 deg, against 3.7 deg. One run
  changed its result. The gamepad corner at 10 m/s and full throttle now
  passes, because the check no longer finds its second yaw swing of
  0.03 rad/s. The cone run pushes the cone 21 m, as before.

### Impact attenuator

The team has no impact attenuator (IA) test data. So the model uses the
FSAE IA test as an interim target: a 300 kg mass at 7.0 m/s into a rigid
barrier. The IA must absorb at least 7350 J, with a mean deceleration of
at most 20 g and a peak of at most 40 g. These numbers come from the 2021
FSAE rules. We did not check the 2026 text.

The IA is four nodes of 0.08 kg, 0.2 m ahead of the front bulkhead and
0.2 m apart. Their mass comes out of the payload box. Sixteen crush beams
join them to the four front core nodes and yield at 45 kN in all, along
the car. 45 kN is 15.3 g on 300 kg, and it absorbs 7350 J in 163 mm. A
test checks these numbers. The IA nodes ring at 2400 rad/s on their own
beams, below the cap. With the heavier panel nodes of the bodywork, the
core's torsional stiffness is 184.1 kN m/rad. It was 186.0 kN m/rad
before the IA and the panels.

In `crash-ia-7mps`, the car of 261 kg hits the wall at 6.7 m/s. Its mean
deceleration is 17 g and its peak 20 g, inside the FSAE limits. The IA
crushes 0.14 m. The car comes back at 32% of its speed, because the
elastic beams of the model give part of the energy back. Before this
change, the same run gave 39 g mean, 55 g peak and 82%.

## Approximations

| Item | Model | Car |
| ---- | ----- | --- |
| Spring and damper | One equivalent beam per corner, no pushrod or bellcrank | Pushrod, bellcrank and coilover |
| Tire vertical stiffness | 94 kN/m from 300 to 650 N and 120 kN/m from 650 to 1100 N, rolling on the tire rig, with air at 8.9 psi | 98.9 kN/m |
| Tire cornering stiffness | 7% high at 300 N, 28% low at 650 N, 36% low at 1100 N (tire rig, air at 8.9 psi) | PAC2002 |
| Rear tire sliding friction | 1.4 times the peak friction, so a sliding rear tire keeps its force (see [Rear sliding friction](#rear-sliding-friction)) | Falls past the peak, 18% to a slip ratio of 0.5 at 660 N in the `.tir` fit |
| Differential lock and preload | Drexler ramp option 1 from the manual's theoretical table, and 16.5 N m read as the breakaway torque of one wheel with the other held (see [Drexler differential](#drexler-differential)) | Bias not measured. The ramp option is from memory, and the preload method is not known |
| Tire pneumatic trail | 37 mm at 300 N, 43 mm at 650 N, 45 mm at 1100 N (tire rig, air at 8.9 psi) | 16 mm, 31 mm and 44 mm (PAC2002) |
| Wheel spin inertia | 0.16 kg m^2 from the tire and hub nodes | 0.02 kg m^2 in `vehicle.yml`, which looks too low |
| Chassis torsional stiffness | 184 kN m/rad with the `core` chassis, 61 kN m/rad with the `frame` chassis (linear statics of the beams) | 300 kN m/rad |
| Steering compliance | 53.5 mdeg/(N m) at the front wheel, 15.7 mdeg/(N m) at the rear with the rear toe bar (linear statics, `core` chassis). The test allows 53.6 mdeg/(N m) at the front: the 100 mm brake arm adds 1.3% front steer compliance, approved by Gray on 2026-12-11. | Much stiffer |
| Rear toe compliance | 0.18 deg/kN under side force at the contact patch, 0.125 deg/kN under drive force, with the rear toe bar (linear statics, `core` chassis) | 0.1 to 0.15 deg/kN (team estimates, not a measurement, see [Rear toe compliance](#rear-toe-compliance)) |
| Ball joint fore and aft | 1.0 to 1.3 mm per kN (linear statics, `core` chassis) | Much stiffer |
| Steering damping and friction | Torsion bars about each kingpin: 15.2 N m s/rad front, 13.3 N m s/rad rear. The rear bar to the outer axle node also has a 2354 N m/rad spring for the toe. No friction | Rack and column friction and damping, and the driver's hands |
| Bodywork | Seven soft boxes from the body mesh. The four panel boxes (front wing halves, nose, rear wing) have 10 g corners and come off whole at 400 N on a mount. The sidepods and the undertray have 5 g corners and come off at 500 N | Carbon nose, wings, sidepods and undertray |
| Crash | The frame yields, the corners and the bodywork break off, and an impact attenuator crushes, at limits 2 times above the loads of normal driving (see [Crash behaviour](#crash-behaviour)) | No crash or IA test data |
| Pedal | The competition VCU filter, deadzone and curve, in a Lua controller at physics rate | The VCU at a 3 ms loop |
| Frame | 40 nodes and 83 axial beams, with beams across the joints for bending | Welded steel tubes |
| Tire aligning moment | About 6 N m per m/s^2 of lateral acceleration on each front wheel, measured from the tie-rod force | About 3 N m from the PAC2002 trail of 31 mm plus the 12 mm mechanical trail |
| Aero | Constant coefficients at the design pose | Map against ride height and pitch |
| Brake torque | BobLib's 1500 N m limit, split by the brake bias: 630 N m front, 120 N m rear, per wheel | Not in `vehicle.yml` |
| Battery | 6 kWh, an assumption | Not in `vehicle.yml` |
| Driver camera | The eye of the driver model in pose B: 0.795 m behind the front axle, 0.80 m high, 65 deg field of view, on six heavy payload and frame nodes | Not in `vehicle.yml` |
| Roll hoop camera | On the hoop top node with an offset. The look comes from the closest chassis nodes, 1.2 deg off in pitch and 1.1 deg in yaw | The GoPro on its clamp, with HyperSmooth |
| Tire and rim markings | One texture from IMG_2858 on all four wheels, twice a turn | Moulded Hoosier letters and the OZ print |
| Wheel meshes | Turned onto the axle | The CAD wheels have about 1.0 deg of camber. `vehicle.yml` has 0 deg |

### Data questions for vehicle modeling

The generator matches BobSim on these points, except where it says so.
They may still be wrong in `vehicle.yml`. We did not change
`vehicle.yml`. The vehicle modeling team (Arjun, Arnav and computa's
audit) checked them in December 2026. Most are known, and they do not
matter at the speeds we drive. They are notes, and the model does not
change for them.

- **Aero balance.** The aero map puts the centre of pressure behind the
  rear axle in all 25 grid cells. At 15 m/s that is -17 N on the front
  axle and 322 N on the rear. Vehicle modeling confirmed the arithmetic.
  Recover the CFD origin and axis convention before anyone changes `My`
  or `aero_ref_m`. The map changes only with pitch and heave.
  The aero team's Orion design binder ("Aerodynamics - 2026 Design
  Binder", SharePoint, 2026 competition design binders) has the same
  5 by 5 map (Fluent on TACC, 15 m/s) and a plot of the centre of
  pressure against the front ride height (its Figure 4.5). That plot
  puts the centre of pressure 36% to 50% of the wheelbase behind the
  front axle. The map's `My / Fz` plus 2.00 m fits all 21 readable
  points of the plot to 3 mm to 4 mm rms. So the map's moment reference
  is probably 2.0 m ahead of the front axle, not the 1.0 m of
  `aero_ref_m`. At the clamped cell that puts the centre of pressure at
  41% of the wheelbase, with 59% of the downforce on the front axle. The
  binder gives 183 N on the front wing, 134 N on the rear wing and 30 N
  on the side wings, and its driver feedback reports oversteer at high
  speed from the aero. `vehicle.yml` is unchanged. Vehicle modeling
  should confirm the CFD origin. The game car has this balance as an
  option (see the Aero Balance slot).
- **Aero ride heights.** `vehicle.yml` gives the ride-height points at the
  wheel centres, z = 0.200 m. The map grid ends at 0.107 m front and
  0.126 m rear, so BobLib always clamps to the grid edge. Vehicle modeling
  confirmed this. BobSim's own example vehicle uses 80 mm and 87 mm,
  inside the grid.
- **Drag.** The clamped nominal cell of the map gives 175 N at 15 m/s,
  which is a CdA of about 1.27 m^2. The map spans 1.12 to 1.31 m^2. The
  drive-day log audit in #powertrain on 2026-07-23 measured an effective
  CdA of 0.938 m^2 in a coastdown. The generator uses the map.
- **Coasting drag.** Each wheel hub has a constant drag of 4.55 N m
  (`HUB_DRAG_NM`), about 89 N at the tires for the four. The motor's
  0.5 N m friction adds about 8 N. On 2026-12-08 the car lost 0.70 m/s^2
  to 0.80 m/s^2 coasting in a straight line at 7 m/s to 10 m/s (session
  93: GoPro GPS and accelerometer, telemetry torque request 0 and no
  brake). The VCU asked for no regeneration. Coast-downs of the Drive day
  12/08 config on BeamNG.tech gave 0.202 + 0.00309 v^2 m/s^2 without the
  hub drag. With it they gave 0.711, 0.860 and 1.060 m/s^2 at 7.8, 10.6
  and 13.2 m/s. The drag stands in for rolling resistance, brake pad drag
  and the bearings, which the data cannot split.
  The r14 build put the same drag in the motor (6.0 N m). It matched the
  coast too, but it held back the spinning rear axle with about 20 N m at
  the wheels. In a straight line from 5 m/s at 0.6 throttle, the rear no
  longer broke away. In the replay of session 93, the median peak rear
  slip ratio fell from 0.71 to 0.39, against the car's 0.67. On the four
  hubs, the rear axle carries half of the drag.
- **Motor limits.** `vehicle.yml` gives a 220 N m, 80 kW motor to
  6500 rpm. Competition Orion ran the VCU map: 210 N m to 2400 rpm, then
  down to 103 N m at 6000 rpm (64.7 kW at the shaft), with a 70 kW limit.
  The inverter held 6000 rpm (see **Powertrain** above). Vehicle modeling
  confirmed these values. The generator uses the competition values. The
  speeds at 6000 rpm (86.8 mph) and 6500 rpm (94.1 mph) are ceilings, not
  speeds the car is sure to reach.
- **Brake torque.** `vehicle.yml` gives only the bias. BobSim and the
  generator use BobLib's default limit of 1500 N m.
- **Wheel spin inertia.** `vehicle.yml` gives 0.02 kg m^2 for each wheel,
  which looks too low. A 16x7.5-10 tire of about 4 kg on a 10 in rim is
  about 0.12 to 0.17 kg m^2. The tread alone, at about 0.19 m, gives about
  0.09 kg m^2. The model uses 0.16 kg m^2, from its tire and hub node
  masses. A value measured or calculated from the rotating parts is
  necessary.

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
BeamNG.tech licence. The `beamngpy` backend in `drive/` drives BeamNG.tech
(see [BeamNG.tech backend](#beamngtech-backend)).

## Drive scripts

`drive/` runs scripted maneuvers on `lhr_orion` and saves one CSV and one
JSON for each run. The vehicle extension
`lua/vehicle/extensions/lhr_orion/maneuver.lua` runs each maneuver at
physics rate. The game reads `_` in an extension name as `/`, so its name
is `lhr__orion_maneuver`. Load it by path: `extensions.load("lhr_orion/maneuver")`.

1. Turn on the MCP server and start the game.
2. From `simulation/`, run `python -m beamng.drive steady-state`. The other
   maneuvers are `step-steer`, `sine-steer`, `ramp-steer`, `accel-0-60`,
   `top-speed`, `abuse`, `crash` (see [Crash runs](#crash-runs)),
   `playback` (see [Playback](#playback)) and `replay` (see
   [Replay a drive day](#replay-a-drive-day)).
3. Find the results in `out/beamng/drive/`.

### BeamNG.tech backend

`--backend beamngpy` runs the same maneuvers on BeamNG.tech through
BeamNGpy. The MCP backend and BeamNG.drive stay the default.

```text
python -m beamng.drive step-steer --backend beamngpy --home <BeamNG.tech folder> --user <user folder>
```

- **Stepped mode.** The backend sets the game to deterministic mode with
  100 graphics steps in each simulated second and pauses it. The physics
  stays at 2000 Hz, so each graphics step is 20 physics steps. The runner
  then advances the game from Python, 50 steps (0.5 s) between two status
  reads. The maneuver Lua runs in each physics step. So a run gets the
  same physics steps whatever the load on the PC, and the game moves only
  when the runner steps it. `--steps-per-second` changes the step rate.
  It must divide 2000 Hz into whole physics steps.
- **The same start for each run.** The backend spawns the car again, waits
  until the vehicle Lua answers, and then teleports the car with a reset
  to the pose where the level first put it. It then settles the car for
  0.5 s. Without this, each car would start where the run before it
  ended.
- **Instability events.** BeamNG.tech runs without the MCP server, so the
  game engine extension `lua/ge/extensions/lhr_orion/instability.lua`
  counts them. The JSON of each run has the count, as with the MCP backend.
- **The game.** The command connects to BeamNG.tech on `--port` (default
  25252). If no game answers, BeamNGpy starts one with `--home` and
  `--user`. `--no-launch` stops the command instead. At the end the command
  sets the game back to real time and leaves it open for the next command.
  It disconnects even when the game does not answer that request.
  `--quit` closes it. Put the mod in the user folder that the game uses:
  generate it with `--out <user folder>/current/mods/unpacked/lhr_orion`.
- **No GPU.** `--no-gpu` (in `python -m beamng.drive`, `beamng.course`
  and `beamng.replay run`) starts the game with `-headless -gfx null`,
  through BeamNGpy's `nogpu`. Use it for every run without a camera:
  maneuvers, validations, replays and coast-downs. On 2026-12-12 a run's
  physics CSV was the same to the byte as a D3D12 run. The game used about
  1.7 GB of RAM and one core, at about 0.96 times real time in stepped
  mode. The three GPU resets on this PC from 2026-12-10 to 2026-12-12 all
  came in rendered sessions. Only the video capture
  (`python -m beamng.replay.capture`) needs rendering.
- **Licence.** BeamNG.tech needs its own licence, which is personal. Gray
  has an academic licence until about 2027-04-09. A teammate who wants to
  use this backend must get their own licence from BeamNG. Do not share a
  `tech.key`. Without BeamNG.tech, use the MCP backend.
- **One game for each instance.** A game instance is one user folder and
  one port. BeamNG.drive's MCP server uses port 29292 and BeamNG.tech uses
  25252, so both games can run at once. On a shared PC, each instance has
  its own lock file next to the user folders, for example `game.lock` for
  BeamNG.drive and `game.tech.lock` for BeamNG.tech. Take the lock of an
  instance before you start its game, and delete it when you close the
  game. Start a second game only with 8 GB of free RAM or more, and not
  while a Blender build runs.
- **Tests.** CI has no BeamNG. `tests/test_beamng_drive.py` drives the
  backend with a fake BeamNGpy, as it drives the MCP backend with a fake
  transport.

Checks against BeamNG.drive, with the same mod on `smallgrid` (round 7):

- **Repeatability.** Two runs of the same maneuver in stepped mode give
  bit-identical CSVs and drive logs. We checked the step steer and the
  full-trigger gamepad corner at 15 m/s. Each run takes about 20 s.
  BeamNG.drive runs of the same model differ a little from run to run.
- **The same results.** The 0 to 60 km/h time is 1.454 s (BeamNG.drive:
  1.471 s). The steady-state ay max, the handwheel and sideslip
  gradients, the step steer gains, the pitch and accelerations at the
  trigger and the abuse results are inside the spread of three BeamNG.drive
  runs. The tire rig gives the same fit as on BeamNG.drive.
- **The graphics frame rate changes the results.** The vehicle input
  path updates once in each graphics frame. Our unattended BeamNG.drive
  runs ran at about 30 frames per second, which is likely the game's
  background frame limit. BeamNG.tech steps at 100. The 15 m/s
  understeer gradient is -1.07 deg/g on BeamNG.tech and -1.49 to
  -1.52 deg/g on BeamNG.drive. The yaw rise time is 69 ms against 57 ms.
  On BeamNG.tech at 40, 100 and 200 steps per second, the understeer
  gradient is -1.35, -1.07 and -0.98 deg/g, and the yaw rise time is 64,
  69 and 73 ms. So results from BeamNG.drive depend on how fast the
  window draws. This is probably also the cause of the run-to-run spread
  of the road-wheel understeer gradient.

### BeamNG.tech on Linux

BeamNG.tech 0.40.6 has a Linux build in its `BinLinux/` folder. It renders
only with Vulkan. BeamNG calls Linux support experimental, for Ubuntu
22.04 and 24.04. We ran it on two team machines on 2026-12-12: hil
(Ubuntu 26.04, Xeon E5-2650 v4, Quadro M4000 8 GB, 60 GB of RAM) and
red-mesa (Ubuntu 24.04, Ryzen 7 5800HS, RTX 3060 Laptop 6 GB, 16 GB of
RAM).

To install it:

1. Copy the BeamNG.tech folder to the machine. Leave out `Bin64/`,
   `BinArm64/`, `_CommonRedist/` and the `.exe` files. The rest is 55 GB.
2. Put your own `tech.key` in that folder, with mode 600. The licence
   rule of the [BeamNG.tech backend](#beamngtech-backend) applies.
3. Make the files in `<BeamNG.tech folder>/BinLinux/` executable. A copy
   from Windows may not keep the execute bit.
4. Install the NVIDIA driver, which has the Vulkan driver, and
   `python3-venv`. `ldd` found no missing library on either machine.
5. Make a venv with `beamngpy==1.37`, `numpy` and `PyYAML`.
6. Put the mod in `<user folder>/current/mods/unpacked/lhr_orion`. The
   Linux build also uses the `current` folder.

The drive scripts do not pass `-headless` when they start the game, and a
remote machine has no display. So start the game yourself, then run the
drive command with `--no-launch`:

```bash
cd <BeamNG.tech folder>
export VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/nvidia_icd.json PULSE_SERVER=unix:/nonexistent
BinLinux/BeamNG.tech.x64 -nosteam -tcom -tport 25252 -tcom-listen-ip 127.0.0.1 \
  -headless -gfx null -userpath <user folder> &
cd <lhre>/simulation
python -m beamng.drive step-steer --backend beamngpy --no-launch --port 25252
```

- `-headless` opens no window and needs no display. The game then uses
  no sound device.
- `-gfx null` renders nothing and needs no GPU. A camera sensor needs
  rendered frames, so leave `-gfx null` out for a camera run.
- `VK_ICD_FILENAMES` lets the game see only the NVIDIA GPU. red-mesa also
  has an AMD GPU in its processor.
- `PULSE_SERVER` points the sound library at no sound server. Without it,
  the game crashed at start on red-mesa, where a desktop session runs a
  sound server.
- Each instance needs its own port and user folder, as on Windows. To
  close a game, add `--quit` to the last drive command.
- From another PC, forward the port over SSH:
  `ssh -N -L 25263:127.0.0.1:25252 <machine>`. Then run the drive command
  with `--port 25263 --no-launch`. The game listens only on 127.0.0.1.
  The backend uses only this one port.

Checks with the r13 mod and the Base config on `smallgrid`:

- The tests in `beamng/tests` pass on hil with Python 3.14.
- Two runs of the 15 m/s step steer give bit-identical CSVs, with and
  without `-gfx null`, on each machine. The same run from black-ridge
  through an SSH tunnel to hil gives the CSV of the run on hil.
- The CSVs of hil and red-mesa are not bit-identical. In the step steer,
  the yaw rate differs by up to 0.0067 rad/s and ay by up to
  0.26 m/s^2 from sample to sample. The means over the last 2 s agree
  within 0.2%. The two machines have different processors, which may
  cause this.
- `replay` ran 3 windows of session 93 on hil, and
  `python -m beamng.replay compare` read the runs.

The speed of the stepped runner, as simulated time over wall time, for
20 s of driving at 100 steps per second:

| Machine | Instances at once | `-gfx null` | Rendered on the GPU |
| --- | --- | ---: | ---: |
| hil | 1 | 0.96 | 0.45 |
| hil | 2 | 0.95 to 0.96 | 0.21 each |
| hil | 3 | 0.85 to 0.96 | - |
| hil | 4 | 0.89 to 0.96 | - |
| red-mesa | 1 | 0.96 | 0.96 |
| red-mesa | 2 | 0.96 | 0.52 each |
| red-mesa | 3 | 0.96 | - |
| red-mesa | 1 rendered and 2 `-gfx null` | 0.96 | 0.96 |

- 0.96 is the limit of the stepped runner. BeamNG.tech on Windows also
  steps at 0.96.
- A rendered instance draws one frame in each step. hil's Quadro M4000
  draws about 45 frames per second, so it steps at 0.45. A 640 x 360
  window and Low quality did not change this (0.45 and 0.47). Two
  rendered instances share the GPU, and each gets about half.
- In real time, not stepped, one instance kept 0.99 of real time on each
  machine, and two rendered instances on red-mesa kept 0.99 each.
- A `-gfx null` instance uses about 1.5 GB of RAM and 0.6 to 1.2 cores. A
  rendered instance uses 2.0 GB to 2.4 GB of RAM and about 1.4 GB of
  VRAM.
- The first start in a new user folder builds caches. It takes 20 s to
  45 s longer, uses up to 9 cores for a short time and up to 3.3 GB of
  RAM.

### Maneuver sources

The maneuvers read their speeds, steer amplitudes and timing from BobSim's
standard evaluation configs at the pin. The JSON of each run names the
BobSim file and SHA. BobSim has no 0 to 60 km/h run, so `accel-0-60` is an
lhre definition. Add `--dry-run` to print the parameters without the game.
`sine-steer` is the sine sweep of BobSim's transient evaluation: a 5 deg
handwheel sine at 0.5, 0.75 and 1 Hz for 4 cycles. It is a slalom that
tests the transient response.
The default level is `smallgrid`, which has no walls to hit.

The runner logs the motion of the chassis, not the game's yaw rate and
accelerometer. The `lhr_orion_chassis` section of the JBeam lists the
chassis nodes. The runner treats them as one rigid body and takes its
speed, side velocity and yaw rate at physics rate. Each CSV row holds the
means over its log interval. The handwheel and road-wheel angles are means
too, so the step timing compares like with like. The accelerations come
from the mean chassis velocity in the two halves of each interval.

The game's yaw rate and accelerometer follow the ref nodes, which weigh
0.5 kg and sit 0.25 m apart. The 16 rays of each tire hit the ground 16
times per wheel turn, which is 189 Hz at 15 m/s. That makes the ref nodes
ring with a yaw rate of 0.11 rad/s. A 100 Hz point sample folds 189 Hz
to 11 Hz. Other vehicles have no chassis section, so the runner uses the
game's values for them.

`top-speed` holds full throttle from rest in a straight line for 25 s.
That is long enough to reach the inverter speed clamp.

### Abuse runs

`abuse` drives the car as a player does, which BobSim's evaluations do
not. Run it after every change to the suspension, steering, brakes or
powertrain of the generator, and put its summary in the PR. It has 22
runs:

- Full brake from 27 m/s and 37 m/s, with a 0.1 s steer step to 0%, 30%
  and 100% of the lock at the same time.
- A 0.1 s steer step to full lock at 22 m/s, at 0% and 100% throttle.
- A steady corner at 22 m/s with 10% of the lock, then full throttle. A
  second run gives half throttle, where the VCU pedal curve matters.
- Full throttle from rest at full lock.
- A tightening turn at 22 m/s and at 27 m/s. The speed holds, and the
  handwheel turns smoothly to half lock in 8 s, past the grip limit.
- A straight run at 5 m/s into a small orange cone 30 m ahead, which
  the backend places on the car's centre line and removes after the run.
  The cone watcher sees the cone once per game frame, so the run is
  slow. At 5 m/s the car moves 1.5 cm in a 3 ms frame and 17 cm in a
  33 ms frame.
- Four of these again through the game's keyboard steering filter, as a
  player on keys has it: the full brake at 27 m/s with full lock, both
  lock steps and the corner with power.
- A corner at 10 m/s and at 15 m/s (36 and 54 km/h) through the game's
  gamepad filter, as Gray drives. The stick goes to 15% of the lock in
  0.2 s. At 3 s the trigger goes to 50% or 100% in 0.15 s. The
  [drive logger](#drive-logger) records each of these runs, and the
  runner copies its two CSVs next to the run.

The game's steering assists act only on the gamepad and keyboard
filters. For those 8 runs the runner sets Gray's settings: the oversteer
and understeer reduction are off. After the run it restores the old
values. `FILTERED_RUN_SETTINGS` in `drive/maneuvers.py` holds them.

Each abuse run logs, for each wheel, the axle angle about the car's
vertical axis, the hub toe, the camber, the highest wheel-centre height
and an upright inversion flag. The flag is set when an upright node
quadruple with at least half the largest volume changes the sign of its
volume. The JSON also has the game's instability count for the run. A
run that breaks the car keeps its rows.

To judge a folder of runs, run `python -m beamng.drive.abuse <folder>`.
It writes `abuse_summary.md` and `abuse_summary.json`. A run passes when:

- No front wheel turns more than the outer lock (33.6 deg) plus the
  steer stop margin plus 1 deg. The 1 deg is the give of the stop under
  the peak kingpin moment, which a generator test holds. At the margin of
  3.0 deg the limit is 37.6 deg. No rear wheel turns more than 3 deg.
- No wheel shakes more than 2 deg about its 0.25 s moving mean while the
  handwheel stays within 2 deg of its own 0.25 s moving mean. A hold and
  a smooth ramp both count. A fast step does not, because the wheel
  follows the step.
- No upright turns inside out, and the game logs no instability.
- No wheel centre rises more than 15 mm above its height before the
  event.
- After the power step in the corner, the yaw-rate swing one cycle later
  is at most 30% of the first swing.
- In the cone run, the car touches the cone before the cone is 0.1 m
  inside the front of the shell. A game engine extension,
  `lua/ge/extensions/lhr_orion/conewatch.lua`, compares the cone and car
  positions in each frame. In the first frame in which the cone has moved
  2 cm, the cone is against the car. The check takes the distance from
  the vehicle position to the cone's axis in that frame, and compares it
  with the shell's reach ahead of the vehicle position. The cone's axis
  is the centre of its bounding box. Its ref node is a base corner, up to
  0.16 m off the axis. The vehicle-side list of
  touching objects (`obj:getObjectCollisionIds`) stayed empty for the
  cone, so the runner does not use it.

### Crash runs

`crash` drives the car into rigid walls, other cars and a ramp, and
swings the steering from lock to lock at walking pace. Run it after every
change to the crash behaviour of the generator (see
[Crash behaviour](#crash-behaviour)), and put its summary in the PR. It
has 17 runs:

| Run | What happens |
| --- | --- |
| `crash-ia-7mps` | Head-on into a rigid wall at 7 m/s, the speed of the FSAE impact attenuator test |
| `crash-wall-10mps`, `-20mps`, `-30mps` | Head-on into a rigid wall at 10, 20 and 30 m/s |
| `crash-wall45-20mps` | Into a rigid wall that is turned 45 deg, at 20 m/s. The front-left corner hits first |
| `crash-offset-left-15mps` | Into a rigid wall whose inner edge stands 0.3 m left of the centre line, at 15 m/s. The left half of the front wing and the left front wheel hit. The nose misses |
| `crash-parked-20mps` | Into the back of a parked stock car (the Ibishu Covet) at 20 m/s |
| `crash-cone-small-15mps` | A small cone on the centre line at 15 m/s. The run shows what a cone strike does to the panels |
| `crash-cone-large-20mps` | A large cone on the centre line at 20 m/s |
| `crash-cones-20mps` | Five cones in a line, 15 m apart, at the centre, the middle of each wing half and each endplate, at 20 m/s. The first and the fourth are large |
| `crash-side-15mps` | Orion stands with its parking brake on, and a stock car drives into its left side at 15 m/s |
| `crash-ramp-20mps` | A ramp 0.8 m high and 3 m long under the left wheels only, at 20 m/s |
| `crash-steer-0mps`, `-0mps-thr50` | From rest, the handwheel swings from lock to lock 3 times at 1 Hz. The second run holds 50% throttle |
| `crash-steer-1mps`, `-2mps` | The same swing while the speed holds at 1 m/s or 2 m/s |
| `crash-steer-2mps-coast` | The same swing while the car coasts down from 2 m/s |

The steer runs have no target. In BeamNG.tech, a player turned the
steering far from rest, and the game reported two instabilities with no
collision. These runs look for that case.

```bash
python -m beamng.drive crash --backend beamngpy --no-launch --port 25252
python -m beamng.drive.crash <folder>
```

- **The targets.** The game engine extension
  `lua/ge/extensions/lhr_orion/crash.lua` places each target at the car's
  pose before the run and removes it after the run, also after a failed
  run. The walls and the ramp are the game's own procedural primitives,
  which are static and rigid. The cars are stock vehicles. A ray cast
  checks that a wall has collision and where it stands.
- **The approach.** In a run with a target, the car drives to its speed,
  holds it and then coasts from `coast_at_m` along its start heading, about 0.25 s before
  the contact. So no throttle pushes it into the target. The run ends
  3 s after the coast starts. The target stands far enough ahead for the
  speed ramp, the settle and 2 s at speed.
- **The other car.** In the side run, the runner starts a maneuver in the
  stock car too. It drives to its speed and coasts into Orion. Its CSV
  goes next to the run as `<run>.striker.csv`. A held foot brake at rest
  selects reverse in the game's arcade gearbox, so a parked car holds its
  parking brake instead.
- **The log.** The runner logs at 1000 Hz. The vehicle extension
  `lua/vehicle/extensions/lhr_orion/crashlog.lua` runs in each physics
  step. It writes `<run>.crashlog.json` with the peak tension and
  compression of each beam, the peak speed of each node against the
  chassis, the beams that broke or deformed, the node positions at the
  start and at the end, and the states of the last 200 steps. These steps
  stop 20 steps after the first node passes 1000 m/s against the chassis.
  So after an instability they show which nodes and beams diverged first.
  `--crash-log` adds the same log to any other maneuver, but without the
  node positions of the last steps (`node_pos`). The abuse runs use it to
  measure the beam loads of normal driving.
- **The check.** `python -m beamng.drive.crash <folder>` writes
  `crash_summary.md` and `crash_summary.json`. The log gives the chassis
  velocity in the car's axes. The check turns it by the heading into the
  ground frame first. In the car's axes, a car that spins at 5 rad/s and
  20 m/s gets a false 100 m/s^2. The log has the heading and the roll,
  but not the pitch, so the check cannot take out pitch and roll. A car
  that pitches or rolls fast, as on the ramp, still gets some false
  acceleration. The check takes the deceleration from
  that velocity, low-passed at 100 Hz, close to the SAE J211 channel
  class 60. The contact starts where it first passes 2 g. The direction
  into the contact is the direction of travel before it, or the heading
  of a car that moved at less than 1 m/s. If the car stops along that
  direction, the pulse ends there, as in the FSAE impact attenuator test.
  A car that still moves across that direction at more than 1 m/s has not
  stopped. The mean is the velocity change over
  the pulse. The rebound is the largest backward speed along that
  direction in the 1 s after the contact, as a share of the speed before
  it. A part has come off when a node of it moved more than 0.3 m against
  the chassis. A log with fewer than 2 samples in the 0.3 s after the
  contact, for example at `--log-hz 2`, gets a note and no pulse. The
  check returns 2 if any run has an instability or did not finish.
- **Crash log errors.** The maneuver status has `crash_log_error` when a
  step of the crash log failed or the game could not write the file. The
  run still ends normally, and the check names the error under the
  table. Before a crash run places its targets, the runner deletes the
  run's old crash log and the other car's files, in the game and here.
  Each start deletes them in the game again. So a run that writes no log,
  or fails before its start, keeps no files of an earlier run.

### Drive logger

The drive logger records what the car does while a person drives. It is
the vehicle controller `lua/vehicle/controller/lhr_orion/logger.lua`, and
it runs in every Orion config.

1. Drive. The logger keeps the last 20 s in memory at 250 Hz.
2. When something strange happens, press Ctrl+F5. A message on the screen
   gives the file name. The log starts with the 20 s before the key press.
3. Press Ctrl+F5 again to stop. A log stops by itself after 120 s.
4. Find the CSV in `lhr_orion/logs/` in the game's user folder, under the
   game version folder (for example `current/`). A game engine extension,
   `lua/ge/extensions/lhr_orion/camlog.lua`, writes a second CSV with the
   same name and `.camera.csv`. It holds the active camera's position and
   direction in each game frame.

Ctrl+F6 to Ctrl+F10 are the cockpit keys, and Ctrl+F11 opens the world
editor in safe mode. So the logger uses Ctrl+F5. The key and the action
are in `vehicles/lhr_orion/inputmaps/keyboard_lhr_logger.json` and
`input_actions_lhr_logger.json`, which the generator writes. The
gamepad corner runs test the logger, because they call the same start
and stop functions as the key. The key press itself is not tested in the
game yet.

Each row holds the means over its 4 ms interval. The columns are:

- The inputs: steering, throttle and brake, raw (as the player gives
  them), with the input filter, and after the game's steering assists
  (`steering_unassisted`, `steering_input`). Also the handwheel angle.
- The VCU torque fraction, the motor torque and speed, and the torque and
  speed of each differential output.
- The chassis motion: speed, side velocity, ax, ay, yaw rate, pitch and
  roll, from the chassis nodes as one rigid body. `yaw_rate_game_radps`
  is the game's own yaw rate, from the ref nodes.
- For each wheel: the road-wheel steer angle, the vertical load, the slip
  angle and the slip ratio, and the wheel speed.
- For each front tie rod: the commanded and actual length ratio of the
  hydro, and its force.
- The camera: the direction of the ref nodes against the chassis
  (`view_yaw_deg`, `view_pitch_deg`), and the driver camera node's
  movement against the chassis in mm. Two columns give the largest value
  in each interval, because the camera reads its nodes in every frame.
- The car's position and heading.

### Playback

`python -m beamng.drive playback --log <drive log> --from <s> --to <s>`
drives the car straight at the logged speed, then plays the raw steering,
throttle and brake of the log between the two times. Each input goes
through the filter that it had in the log. The run copies the window of
inputs into the user folder first. The game's steering assists act on
the inputs again, as they did in the drive, with the settings of the
user folder. A playback run also records a drive log, so the two logs
can be compared. The car does not start in the same place or with the
same yaw rate, so a playback reproduces the inputs, not the drive.

### Replay a drive day

`replay/` plays the measured inputs of a real drive on the model in short
windows and compares the motion with the car. It is the check for whether
the model slides under power as the real car does. The data stays out of
git.

1. Make the aligned table of the drive: one CSV row per sample, on one
   clock, at about 100 Hz.
2. From `simulation/`, run
   `python -m beamng.replay prepare --table <table> --out <folder>`. It
   finds the slides, picks one window before each and writes the inputs of
   each window as a drive log.
3. Run `python -m beamng.drive replay --windows <folder> --backend beamngpy --config <config> --out <run folder>`
   for each case. Each window becomes a `playback` run. For a run that
   starts in the real car's state, use `python -m beamng.replay run`
   instead. See [Start state](#start-state).
4. Run `python -m beamng.replay compare --windows <folder> <name>=<run folder> ...`.
   It prints the table and writes `summary.md` and `summary.json` in the
   window folder.
5. To compare the paths, run
   `python -m beamng.replay gap --viewer-data <viewer>/data --windows <folder> <name>=<run folder> ...`.
   It reads the real path of each window from the replay viewer's data and
   prints the median distance between the model and the car at 1 s, 2 s
   and 3 s. The real path is the path of the GPS antenna, so the tool
   compares it with the model's antenna point, not the ref node. It moves
   and turns the real path onto the model's antenna point and heading at
   the window start first. `--antenna forward,left` (m) overrides the
   antenna of the prepare folder. See [Sensor positions](#sensor-positions).

`prepare` has these options:

- `--decel-per-psi` is the car's braking per psi of front line pressure,
  in m/s^2. The default is 0.013.
- `--model-brake-decel` is the model's braking per unit of brake input, in
  m/s^2. The default comes from the brake torque: 1500 N m on the
  0.2045 m wheel and the model's mass, 28.1 m/s^2. Brake steps on the
  Drive day 12/08 config measured 25.3 m/s^2. See
  [Brakes and drag](#brakes-and-drag).
- `--regen` asks for the car's negative motor torque through the brake.
  The model has no regeneration with one-pedal driving off.
- `--pad-s` is how much input each window log holds before and after the
  window, in s. The default is 0.5 s. A start-state run needs at least its
  warm-up.
- `--sensors` names where the GPS antenna and the speed sensor sat. The
  tool moves the speed and the sideslip to the ref node with them. The
  default is `drive_day_1208_main_hoop`. Use `none` for a table that
  already belongs to the ref node. See [Sensor positions](#sensor-positions).

The table has these columns. Positive is to the left for the yaw rate,
the lateral acceleration and the handwheel angle.

| Column | Unit | On 2026-12-08 it came from |
| --- | --- | --- |
| `t_s` | s | The GoPro clip time |
| `speed_mps` | m/s | GoPro GPS speed, at the GoPro on the main hoop |
| `yaw_rate_radps` | rad/s | GoPro gyro in the car's axes |
| `ay_mps2` | m/s^2 | GoPro accelerometer in the car's axes |
| `handwheel_deg` | deg | Telemetry steering angle, unwrapped, with its zero from a fit to the yaw rate |
| `motor_torque_nm` | N m | Telemetry `torque_feedback` |
| `brake_pressure_psi` | psi | Telemetry `brake_pressure_f` |
| `motor_rpm` | rpm | Telemetry `motor_speed` |
| `sideslip_deg` (optional) | deg | GoPro yaw angle less the course of the car's GPS antenna, heading minus course |

Without `sideslip_deg`, the tool takes heading minus course from the
columns `heading_rad` and `course_rad`. Without those, it integrates
r - ay / v, which drifts. The telemetry clock is 1.265 s from the GoPro
clock on 12/08.

#### Sensor positions

The model's numbers belong to its ref node: the sprung centre of mass of
`vehicle.yml`, on the centreline, 0.92 m behind the front axle. The real
car's sensors sit elsewhere, so their readings belong to other points of
the car. `replay/sensors.py` holds the positions of each drive day and
the move to the ref node. On 2026-12-08:

| Sensor | Telemetry field or file | Gives | Vehicle frame x, y (m) | From the ref node, forward and left (m) |
| --- | --- | --- | --- | --- |
| Car GPS, its reported point near the main hoop (`drive_day_1208_main_hoop`, the default) | `dynamics.gps_precise` latitude and longitude | The real path, and the course in the sideslip | -1.02, 0.11 | -0.10, 0.11 |
| Car GPS antenna puck by the dash (`drive_day_1208_dash_puck`, for comparison only) | The same | The same | -0.04, 0.17 | 0.88, 0.17 |
| GoPro on the main hoop | The GoPro's own GPS speed (GPMF `GPS5`, 2D) | `speed_mps` | -1.012, 0.035 | -0.092, 0.035 |

The replay does not use the telemetry field `dynamics.gps_speed`. The
gyro is the GoPro's.

All the car's GPS fields (`gps`, `gps_speed` and `gps_precise`) are one
LocusLock solution. On 2026-12-12 they behaved as one point in every test,
one of them without the motor: 0.6 m to 0.7 m ahead of the rear axle and
about 0.1 m left. That is the main hoop set, the default:

- A fit of `dynamics.gps_speed` against the motor speed at low torque
  puts the point 0.56 m ahead of the rear axle (95%: -0.54 m to 0.92 m)
  and 0.11 m left. A point 1.50 m ahead of the rear axle would make that
  speed read 7.5% above the motor speed in tight turns at low lateral
  acceleration. The data show 0.4%.
- The puck by the dash was the only antenna on. But the receiver most
  likely reports at its own reference point, the unit in the enclosure
  behind the seat. The main hoop is at x = -1.04 m in the CAD.
- `drive_day_1208_dash_puck` keeps the puck's position for comparison
  only. The data do not behave as that point.

To score with another antenna, give the path gap
`--antenna forward,left`. Only the scoring changes, and the runs stay the
same. Another set in `prepare --sensors` changes more than the scoring.
It changes how `prepare` moves the speed and the sideslip to the ref
node. So `reference.csv` changes: the speed, the sideslip and the rear
slip ratio. The slides that `prepare` finds, the windows and the speed
in each window log can change too. The start-state runs read
`reference.csv`. To compare two sets, run `prepare` with each set. Then
run the replay again on each folder.

The car is a rigid body here: a point p of the car moves at v + r x p,
with v the ref node's velocity and r the yaw rate. The gyro gives the
same yaw rate everywhere on the car. Take a right turn at 6 m/s and
2.2 rad/s with no sideslip at the ref node. An antenna at the main hoop
reads 4.1% more speed and -2.0 deg of sideslip. An antenna at the dash
puck reads 11% more speed and 16.9 deg of sideslip.

- `prepare` takes the direction of the antenna's velocity from the
  sideslip, and the size of the GoPro's velocity from the speed. From the
  two, it solves the ref node's velocity. `reference.csv` then holds the
  ref node's speed and sideslip, and the rear slip ratio from the ref
  node's forward speed. The rear axle centre is on the centreline, so the
  rear wheels roll on the ground at that speed. Where the sideslip is
  unknown (under 6 m/s), the ref node moves along the car. Where the yaw
  rate is unknown (a blank cell), the speed and the sideslip stay as
  measured.
- `reference.csv` keeps the measured sideslip as `sideslip_gps_deg`. The
  car's heading is the antenna's course plus that sideslip. The replay
  viewer uses it for the real heading.
- `windows.json` records the positions from the ref node in
  `sensors_from_ref_node_m`. The path gap, the game capture and the
  replay viewer read the antenna from there. A folder from before the
  sensor positions has none, so the antenna is at the ref node.
- The path gap compares the model's antenna point with the GPS. It puts
  the GPS position at the window start on the model's antenna point, and
  turns the real path by the heading, not by the course. With the ref
  node on the GPS, a perfect model shows a gap of 2 d sin(dpsi / 2)
  after a heading change dpsi, with d the antenna's distance from the
  ref node. After 60 deg that is 0.15 m for the main hoop antenna and
  0.90 m for the dash puck.
- The model's speed in the metrics is the size of its velocity, as for
  the car. `speed_mps` in a playback CSV is the forward speed.

The inputs:

- **Throttle.** The tool asks for the measured motor torque. It inverts
  the VCU deadzone, pedal map and exponent at the motor speed. Do not
  replay `accel_pedal_travel`. It comes after the deadzone, so the
  deadzone would apply twice.
- **Brake.** The front pressure times `--decel-per-psi`, over
  `--model-brake-decel`. Pressure under 5 psi counts as none. The default
  0.013 m/s^2 per psi is the 12/08 deceleration above coasting, binned
  from 0 psi to 600 psi. It is too low: the car gets about 0.0215 m/s^2
  per psi in a straight line. See [Brakes and drag](#brakes-and-drag).
- **Steering.** The handwheel angle over the model's lock of 120.8 deg.
  The car's handwheel reached about 128 deg, so the input clips at full
  lock.

Each window begins at the calmest moment 4 s to 1.2 s before a slide:
the smallest |yaw rate| + 0.004 |handwheel angle in deg|. The model starts
each run driving straight at the car's speed, so it starts near the real
state. The window ends 1.5 s after the slide. A slide is a time where
|sideslip| passes 8 deg at 6 m/s or more, or one from `--events`. The
table reports:

- Spins: the window's |sideslip| passed 45 deg.
- Slides over 10 deg without a spin, and the median of each window's peak
  |sideslip| without the spins.
- The median of each window's peak rear slip ratio. The tool computes it
  for the car and the model the same way, from the motor speed and the
  forward speed of the ref node. It skips the samples past 30 deg of
  sideslip or under 3 m/s, for the car and for the model. There the
  forward speed goes to zero, and the ratio means nothing.
- Sideslip growth at each real slide: how far the sideslip moves in the
  real slide's direction from 0.3 s before the slide to the peak in the
  next 1 s.
- The yaw rate rms in the first 2 s after 0.5 s, and the time until the
  yaw rates differ by more than 0.5 rad/s for 0.2 s.
- The speed error, model less car: its mean over each window and its
  value at 2 s. The table gives the median of the windows without a
  spin, because a spin stops the car.

The model's sideslip is -atan2(vy, vx), with vx the signed forward speed.
`speed_mps` in a playback CSV goes below zero when the car spins, so the
sideslip reaches 180 deg.

The replay is open loop. The driver's countersteer belongs to the real
car's slide. If the model does not slide at the same time, the
countersteer turns it the other way. So a run tells you most until its
first real slide. A spin later in the window shows how close the rear is
to letting go, not that the model is wrong.

#### Start state

A cold replay drives straight at the window's speed and then plays the
inputs. The real car can already turn at the window start. In w0174.62
the car yaws at 2.2 rad/s at full lock, and the cold model starts from
0 rad/s. `python -m beamng.replay run --windows <folder> --warmup-s <s> --config <config> --out <run folder>`
starts each window in the real car's state instead:

1. The run puts the car at its home pose, at rest, and holds it there for
   0.2 s with a throttle input of half the VCU dead zone. This input gives
   no torque. But the arcade gearbox sees a throttle, so it selects drive
   and does not hold the car with its auto brake. That brake (0.3 input
   under 5 rad/s of wheel speed) stopped the spun wheels in the first
   runs.
2. In one physics step at `--warmup-s` before the window start, it sets
   the real speed, sideslip and yaw rate. It puts a force m dv / dt on
   every node, with v = V + w x r about the chassis centre of mass. The
   game's cluster acceleration (`applyClusterLinearAngularAccel`) reached
   only 93% of the speed, because it does not move every node.
3. In the same step it spins each wheel to roll at its hub speed, and the
   rear wheels at 1 plus the real rear slip ratio. The force on each hub
   and tread node is m (w x r) / dt about the axle. It sets the motor
   speed to the rear wheel speed through the gear ratio.
4. Through the warm-up the run plays the recorded inputs. With `--follow`
   it adds a correction toward the real path, which fades out over the
   last 0.5 s. That is a lead-in. Without it, the warm-up is open loop.
5. From the window start it plays the recorded inputs alone, as a cold
   replay does.

The loads (roll, pitch, tire deflection and slip forces) are node
positions, so the run cannot set them. They build up during the warm-up.
`--no-wheel-spin` sets the body motion only. The window logs must hold
the warm-up: prepare them with `--pad-s` at least as long.

`--warmup-s` must be 0 s or more. With `--follow` it must be 0.01 s or
more, one step of the lead-in reference. A shorter warm-up gives a
reference file of one row, and the game cannot read it. `--only <window>`
runs only that window, and you can give it more than once. The command
checks both before it opens the game, and so does
`python -m beamng.replay.capture --start state`. A warm-up that is too
short, an `--only` name that `windows.json` does not have, or a folder
with no windows stops it with one error line and exit code 1. A window
whose run fails, for example one that spins the car, is a result: the
command continues with the next window and ends with exit code 1. A game error in `prepare` or in an
upload stops the command, as in the cold replay.

Session 93 on the Drive day 12/08 config, on smallgrid (runs `t80_*`
and `t81_*`, 2026-12-12). The windows come from
`prepare --decel-per-psi 0.0215 --model-brake-decel 25.3 --pad-s 2`,
except the first row, which has the old brake numbers (runs
`t77_replay_pc`). The speed errors are medians of the windows without a
spin. The path gaps are medians over all 15 windows.

| Start | Spins | Speed error (m/s) | Speed error at 2 s (m/s) | Path gap at 1 s (m) | Path gap at 2 s (m) | Path gap at 3 s (m) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Cold, old brake numbers | 8 | +1.8 | +0.8 | 0.64 | 1.98 | 5.23 |
| Cold | 7 | +1.1 | +0.3 | 0.52 | 1.26 | 3.40 |
| Cold, `--regen` | 9 | +1.0 | +0.1 | 0.58 | 1.12 | 3.06 |
| Start state, 0.25 s open warm-up | 7 | +1.1 | +0.2 | 0.84 | 2.03 | 3.72 |
| Start state, 0.5 s open warm-up | 6 | +1.4 | +0.8 | 0.84 | 2.62 | 5.39 |
| Start state, 1.5 s open warm-up | 10 | +2.3 | +2.0 | 1.58 | 4.07 | 8.15 |
| Start state, 0.5 s lead-in | 6 | +1.4 | +0.4 | 0.86 | 2.09 | 3.89 |
| Start state, 1.5 s lead-in | 6 | +1.4 | +0.8 | 0.80 | 2.00 | 4.85 |

- The new brake numbers cut the path gap at 2 s from 1.98 m to 1.26 m,
  and the speed error at 2 s from +0.8 m/s to +0.3 m/s.
- The start state itself works. 0.07 s after it, the median speed error
  is 0.1 m/s to 0.15 m/s and the median yaw rate error is 0.15 rad/s to
  0.19 rad/s.
- But on these windows the cold start gives the smallest path gap. Each
  window begins at a calm moment, so at the window start the real car is
  near straight. The cold model's median yaw rate error there is
  0.01 rad/s, and its speed error is +0.25 m/s.
- The start state helps in the windows where the cold start does worst:
  the gap at 2 s in w0132.82 goes from 3.48 m to 2.15 m (0.25 s warm-up),
  and in w0174.62 from 4.80 m to 3.59 m (0.5 s warm-up). It hurts in calm
  windows, for example w0197.01, from 0.59 m to 2.07 m. The loads may need
  more time to build than the warm-up gives.
- A longer open warm-up drifts: the model is still fast, so a 1.5 s
  warm-up arrives at the window start 1.84 m/s too fast. The lead-in holds
  the speed until its correction fades.

#### Game video for the replay viewer

`python -m beamng.replay.capture` writes the game side of the replay
viewer (`apps/telemetry/analysis/replay_viewer` on the viewer branch). The
default is a cold start on `smallgrid`, which has no barriers and is the
level of the replay numbers. For each window it:

1. Puts the car at the level's home pose and runs the cold replay of
   `python -m beamng.drive replay`: a straight run-up to the window's
   speed, 1 s of settle at that speed, then the recorded inputs from the
   window start. It takes no frames in the run-up.
2. In the settle, 0.1 s before the window start, it pauses the game. It
   takes the car's pose at the window start from its pose and velocity:
   the settle holds a straight line at a constant speed. It then places the
   course and the real path where the GPS position at the window start
   lies on the car's GPS antenna point, with the real heading on the
   car's heading (`start_placement`). The map goes from metres east and north to
   the course frame with the course YAML's `lhr_georeference` block, then
   to the level with the placement. `replay/geo.py` holds the transforms.
3. Places the course with `course_place.place(..., teleport=False)`, so
   the car stays where it is. The default `--cones visual` gives static
   cones that the car drives through. The course extension counts a hit
   when the car's footprint touches a cone. `--orange` makes every cone
   orange in its own size, as on the drive day.
4. Steps the game at 100 frames per second. After each step it sets a
   static BeamNGpy camera to the `onboard.rollhoop` pose and takes a
   1280x720 frame with a 52 deg vertical field of view. The GE extension
   `lhr_orion/replaycam.lua` computes the pose from the camera row's
   nodes and offset, with the math of the game's onboard camera mode. The
   pose is rigid on the chassis, with no smoothing. The real video has
   HyperSmooth undone, so it needs none either.
5. Finds the clock offset between the frames and the run's window time
   from the car's positions. Then it picks the nearest frame for each frame
   of a 59.94 fps video, with frame 0 at window time 0.
6. Draws the real path on the ground, 0.02 m above the ground height
   under each point. It hides the path on each pixel where the camera's
   annotation image shows a vehicle. It skips the points of the viewer
   data that have no GPS.
7. Burns a label into a band along the bottom of each frame: "BeamNG
   model replay, not real", the window, the clip time, the cones hit so
   far, the config, the start, the brake mapping, the drag, the steer
   stops, the level, the course and its cones, the mod's commit and the
   run date. It reads the motor friction, the hub drag on the front and
   rear wheel shafts, the front steer stop's ranges and the config name
   from the installed mod. The generator of the same commit turns the stop
   ranges into the margin past each lock, in deg. The r15 clips came
   before this and name only the motor friction. The file gets the same
   text as its title and comment.
8. Writes `<viewer>/video/<window>.game.<tag>.mp4` (H.264) and
   `<window>.game.<tag>.camera.csv`, the camera pose and times of each
   video frame. The encode runs at below-normal priority.
9. Adds to the run's JSON the map from the GPS to the level
   (`lhr_level_map`) and a `capture` record: the course, the cones placed
   and hit, the label, and how far the predicted start was off. The replay
   viewer takes the model path through that map, so its map and the video
   agree.
10. Writes `<course>.cones.yaml` to the run folder, the course's cones as
    an fssim file, for the viewer's `--course`.

```bash
python -m beamng.replay.capture --viewer <viewer> --windows <folder> --runs <run folder> \
    --frames <scratch folder> --course <cone map file> --sessions d93 --orange \
    --tag r14_dd1208_cold_smallgrid --mod-commit <commit> --window w0174.62
```

It needs a running BeamNG.tech with the mod and its meshes. The visual
cones also need their shapes in the mod: run
`python -m beamng.mesh cones --out <mod folder>`. Before it films a
window, the tool deletes what an earlier run of that window left:

- In `--frames`, the frame files that it writes: `f_`, `a_` and `out_`
  with a number, such as `f_00000.png`. It keeps other files.
- In `--runs`, the window's run CSV. So the capture cannot use an
  earlier run's CSV for this run. A run that fails but writes its CSV,
  such as one that spins the car, still gives a video. A run that fails
  before it writes its CSV stops the capture.

A camera, ffmpeg, game or input file error stops it with one error line
and exit code 1. So does a `--window` name that `windows.json` does not
have. For an ffmpeg error, the line holds ffmpeg's own error text. When
a lost connection also makes the close fail, the line keeps the first
error. The viewer data must exist before the capture. The tool reads the
GPS antenna position from the prepare folder (see
[Sensor positions](#sensor-positions)). The captures before 2026-12-12 at
20:00 put the ref node on the GPS path.

The settle shows in the step where it starts, so the window time of the
placement is known to within half a step (5 ms). The run's JSON gives how
far the car's pose at window time 0 was from the prediction
(`start_error_m`).

The session 93 videos of 2026-12-12 (runs `r14_capture`, the r14 car with
the 6.0 N m motor friction, the Drive day 12/08 config, windows with
`prepare --decel-per-psi 0.0215 --model-brake-decel 25.3 --regen`, the
orange d93 cones of the unreviewed cone map file):

| Window | Video frames | Start error (m) | Heading error (deg) | Cones hit |
| --- | ---: | ---: | ---: | ---: |
| w0174.62 | 304 | 0.006 | -0.004 | 1 |
| w0127.74 | 242 | 0.019 | -0.002 | 4 |
| w0162.04 | 333 | 0.018 | -0.005 | 7 |

- The frames matched the run's positions with an rms error under
  0.001 m.
- The placement came 0.0955 s to 0.0975 s before the window start.
- A run of the same window gives the same path to the last digit. The
  build without meshes gives the same path as the build with meshes.
- Each respawn of the car with its meshes took about 0.6 GB of memory that
  the game did not give back. Run long headless batches on a build with
  `--no-meshes`, and restart the game when free memory gets low.

`--start state` is the earlier method. The car starts on the real path
before the window with a start state and a warm-up, as `replay run` does,
on a course that the tool places before the run (`--area`, or `--at` on a
level with no areas). If the course does not fit the area, the tool stops
before it opens the game, as `python -m beamng.course` does without
`--force`. A negative `--warmup-s` stops it there too.

The first videos, on 2026-12-12, used `--start state` with a 0.25 s open
warm-up on Hirochi Raceway's drag block, with physics cones and the old
0.5 N m motor friction. The COTA course ends 4.6 m to 5.3 m from a
concrete barrier at the edge of the drag block. In w0201.92 and w0162.04
the model was 5.6 m to 7.1 m off the real path by 3.5 s to 4.0 s and hit
that barrier. The game then reset the car, so the run and its video ended
there. BeamNG.tech took about 2.7 frames per second of wall time, or
about 4 min for a window. In the w0174.62 test the frames matched the
run's positions with an rms error under 0.001 m.

#### Session 93 on 2026-12-08

Session 93 (the GoPro clip) has 18 slides in 15 windows. The median of
the car's peak rear slip ratio in a window is 0.72. Its sideslip grows a
median of 14.4 deg at a slide, and it spins once, at 12 m/s. These
numbers belong to the ref node (see [Sensor positions](#sensor-positions)).
Before that move they were 0.67 and 14.1 deg. The older tables below
keep the old numbers. The runs
used BeamNG.tech with one-pedal driving off (2026-12-12, runs `t75_*`,
9 psi, rear split).

These runs, and every other replay result in this README up to runs
`t81_*`, had no coasting drag besides aero and the driveline. So did
the game videos before the r14 build (see
[Game video for the replay viewer](#game-video-for-the-replay-viewer)).
Every config now has the hub drag, which matches the car's coasting drag
(see the coasting drag item in
[Data questions for vehicle modeling](#data-questions-for-vehicle-modeling)).
On 2026-12-12, runs `r15_cold_m20_g*` ran the replay again on the hub
drag car with the steer stops 2.0 deg past the lock (see
[Front shake at full lock](#front-shake-at-full-lock)), at five grip
scales. The path gap is the distance from the model's GPS antenna point
to the car's GPS path in the replay viewer's data, as a median over the
windows. With the ref node on the GPS path, the gaps were within 0.09 m
of these.

| Grip | Spins | Slides over 10 deg, no spin | Peak rear slip ratio | Sideslip growth at the car's slides (deg) | Yaw rate rms, first 2 s (rad/s) | Time to yaw divergence (s) | Speed error at 2 s (m/s) | Path gap at 1 / 2 / 3 s (m) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Real car | 1 | 13 | 0.72 | 14.4 | - | - | - | - |
| 0.48 | 8 | 3 | 1.00 | 4.9 | 0.42 | 2.7 | -0.1 | 0.74 / 1.60 / 3.32 |
| 0.50 | 7 | 4 | 0.60 | 3.6 | 0.44 | 2.8 | -0.3 | 0.69 / 1.66 / 3.57 |
| 0.52 | 5 | 3 | 0.42 | 3.1 | 0.43 | 3.1 | -0.2 | 0.64 / 1.86 / 4.47 |
| 0.54 | 4 | 2 | 0.33 | 2.5 | 0.43 | 3.1 | -0.1 | 0.61 / 1.83 / 4.67 |
| 0.56 | 4 | 1 | 0.27 | 2.7 | 0.43 | 2.3 | -0.1 | 0.58 / 1.76 / 4.78 |

- No grip matches both the spins and the slides. With less grip the
  rear slips as much as the car's, but the model then spins and does
  not slide. With more grip the model spins less, but its rear slips
  half as much as the car's.
- The Drive day 12/08 config kept a grip of 0.5. Its rear slip ratio,
  0.60, is the nearest to the car's 0.72, and it is in the middle of the
  trade between spins and slides. The move to the ref node changed no
  choice here. Since 2026-12-12 the config uses 0.45, with the rear
  sliding friction (see [Rear sliding friction](#rear-sliding-friction)).

The balance is a share of the way from the `vehicle.yml` aero part to
the team CFD part. A test build blended the lift of each force node, so
the front axle gets -6%, 10%, 27%, 43% and 59% of the downforce. The
damper scale went from 1.13 to 1.35 in proportion. We did not check the
pitch response at the middle balances. Grip 0.5 is a `lhr_grip` of 0.5.

| Balance, grip | Spins | Peak rear slip ratio | Sideslip growth at the car's slides (deg) | Slides followed by more than 5 deg | Yaw rate rms, first 2 s (rad/s) | Time to yaw divergence (s) | Speed error, no spin (m/s) | Speed error at 2 s, no spin (m/s) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Real car | 1 | 0.67 | 14.1 | 18 of 18 | - | - | - | - |
| `vehicle.yml`, raw grip | 0 | 0.28 | 1.9 | 2 | 0.59 | 1.1 | +2.2 | +1.3 |
| `vehicle.yml`, road grip | 0 | 0.21 | 1.5 | 1 | 0.47 | 1.5 | +2.3 | +1.7 |
| 25%, road grip | 1 | 0.23 | 1.4 | 3 | 0.48 | 1.4 | +2.2 | +1.6 |
| 50%, road grip | 6 | 0.30 | 1.9 | 5 | 0.49 | 1.3 | +2.0 | +0.9 |
| 75%, road grip | 9 | 0.53 | 1.8 | 5 | 0.52 | 1.3 | +2.1 | +1.8 |
| CFD, road grip | 10 | 0.68 | 1.6 | 4 | 0.59 | 1.2 | +1.8 | +1.5 |
| CFD, raw grip | 9 | 0.71 | 1.8 | 4 | 0.71 | 1.1 | +2.6 | +2.1 |
| `vehicle.yml`, grip 0.5 | 7 | 0.34 | 3.7 | 6 | 0.46 | 2.3 | +2.1 | +0.9 |
| 25%, grip 0.5 | 8 | 0.66 | 5.5 | 9 | 0.46 | 2.7 | +1.8 | +0.8 |
| 50%, grip 0.5 | 12 | 0.86 | 4.8 | 9 | 0.48 | 2.5 | +1.8 | +0.7 |
| 75%, grip 0.5 | 14 | 0.90 | 15.4 | 11 | 0.59 | 2.5 | +1.6 | -0.4 |
| CFD, grip 0.5 | 15 | 1.07 | 46.1 | 12 | 0.94 | 2.4 | - | - |
| Drive day 12/08 config | 8 | 0.75 | 5.3 | 9 | 0.46 | 2.7 | +1.8 | +0.8 |

- On the road grip, the `vehicle.yml` car does not slide. Its rear slip
  ratio peaks at 0.21, and its sideslip grows 1.5 deg at the car's
  slides.
- More front downforce and less grip both let the rear slip. On the
  road grip, the rear slip ratio stays at 0.53 or less up to 75% of the
  way, and the CFD balance reaches 0.68. On grip 0.5 the ratio passes
  the car's 0.67 between 25% and 50% of the way.
- 25% of the way on grip 0.5 matches the car best. Its rear slip ratio
  is 0.66, and its yaw rate stays with the car's for 2.7 s. It spins in
  8 of 15 windows. 3 of those spins start before the car's slide. The
  other 5 start after it, when the driver's countersteer turns the model.
- Every case runs faster than the car: by a median of 1.6 m/s to
  2.6 m/s over the window, in the windows without a spin. The grip does
  not change that much. See [Brakes and drag](#brakes-and-drag).
- No case follows the car's slides fully. Up to 50% of the way, the
  sideslip grows 1.4 deg to 5.5 deg at the car's slides, against
  14.1 deg. The open-loop method may cause part of this gap, and the
  tire model may cause part of it.

At 25% of the way, closed loop, with one-pedal driving off (runs
`t74_*`):

- Full-throttle scrub corners at a fixed steer: no spins in 9 corners
  on the raw grip, 2 of 9 on the road grip and 4 of 9 on grip 0.5. All
  of these spins are at 20 m/s and 25 m/s. On the road grip the
  `vehicle.yml` car spins in none of 9, and the CFD car in 9 of 9.
- Gamepad corners under full throttle: the yaw ripple is 0.010 and
  0.013 rad/s from 10 and 15 m/s, against 0.009 and 0.014 rad/s with
  the `vehicle.yml` balance.
- Abuse runs: 6 of 22 pass, against 7 of 22 with the `vehicle.yml`
  balance. `tighten-27mps` fails on a front wheel shake of 2.3 deg, and
  its limit is 2.0 deg.

#### Brakes and drag

The model runs faster than the car at the same brake pressure. The
table compares the car's GoPro accelerometer in session 93 with the
replay runs of the Drive day 12/08 config (runs `t77_replay_pc`, the
first 2.5 s of each window, sideslip under 10 deg). All samples have no
motor torque and more than 5 m/s. Straight is |ay| under 2 m/s^2, and a
corner is |ay| over 4 m/s^2.

| Front line pressure | Car, straight (m/s^2) | Model, straight (m/s^2) | Car, corner (m/s^2) | Model, corner (m/s^2) |
| --- | ---: | ---: | ---: | ---: |
| 0 psi (coasting) | 0.88 | 0.65 | 1.86 | 1.54 |
| About 100 psi | 2.85 | 1.29 | 3.66 | 2.77 |
| About 240 psi | 5.94 | 3.32 | 5.12 | 3.80 |
| About 370 psi | 6.79 | 4.84 | 6.48 | 5.52 |

- Above coasting, the car gets about 0.019 m/s^2 for each psi from
  100 psi to 250 psi, and 0.016 m/s^2 at 370 psi. In a straight line with
  |ay| under 3 m/s^2, a fit up to 230 psi gives 0.0215 m/s^2 per psi.
  Above about 230 psi the car's deceleration stays near 6.2 m/s^2 to
  6.9 m/s^2. The tires may limit it there.
- Straight-line brake steps on the Drive day 12/08 config at 12 m/s (runs
  `t79_brake_steps`, 2026-12-12) give 25.3 m/s^2 per unit of brake input
  above coasting, from 0.01 to 0.3. The model has no brake dead zone: a
  line through the steps crosses zero at 0.002. The replay assumed
  28.1 m/s^2, from the brake torque.
- So with the old numbers (0.013 m/s^2 per psi over 28.1 m/s^2), the
  model braked at about 54% of the car's rate. That gave most of the speed
  error.
- The car's motor torque goes below zero in 9% of the samples, by
  10.7 N m on average. That is about 0.66 m/s^2 of deceleration. The
  replay drops it, unless `prepare --regen` asks for it through the brake.
- Coasting, the model loses about 0.25 m/s^2 to 0.3 m/s^2 less than the
  car in a straight line at 7 m/s to 10 m/s. The car's control channels
  rule out regeneration as the cause:
  - The VCU's torque request never goes below 0 N m in the session.
  - The linelock flag stays 0, so the rear brake regeneration was off.
  - The inverter's torque feedback has a median of 0 N m while coasting.

  So the rest is mechanical: rolling resistance, the chain, the
  differential and bearings, the motor's iron and bearing losses, or brake
  pad drag. The data cannot split them. The model's own drag besides aero
  is about 0.24 m/s^2 at 11.6 m/s, and its aero drag 0.38 m/s^2. In
  corners the car and the model both lose about 0.9 m/s^2 to 1.0 m/s^2
  more than in a straight line.

  These numbers are from before the hub drag. The hub drag now gives the
  car's coasting drag. See the coasting drag item in
  [Data questions for vehicle modeling](#data-questions-for-vehicle-modeling).

The straight samples are few: 34 to 239 for the car and 17 to 52 for the
model in each row.

## Compare with BobSim

1. From `simulation/`, run `make car T=standard-eval-steady-state` and
   `make car T=standard-eval-transient`.
2. Run `python -m beamng.compare`. It reads `out/beamng/drive/` and
   `out/car/`.
3. Read `out/beamng/compare/summary.md`. `summary.csv` has the same rows.

The same code computes the understeer gradient, the steer gradients, the
step-steer rise time and overshoot, and the 0 to 60 km/h time for both
simulators. For the sine steer it fits a sine at the steer frequency to
the yaw rate and the lateral acceleration. It skips the first cycle and
uses the next two, as BobSim does. The gain is per radian of handwheel,
and a lag is a negative phase. BobSim's metrics CSV gives its gains at the
peak frequency and its phases at 0.5 Hz and 1 Hz. It uses BobSim's run CSVs when `make car` copied them, and
BobSim's metrics CSV when it did not. The `BobSim source` column says
which. `make car` does not copy a run CSV of 1 MiB or more, so a step-steer
value at 20 m/s may be missing. Plots appear only when matplotlib is
installed.

## Cone courses

`python -m beamng.course` reads a course file as it is, places its cones
in a level, and puts Orion at the start pose. It reads two formats:

- A Gazebo world `.sdf` from
  [`lhr_gazebo/worlds`](../../autonomy/ros2/src/lhr_gazebo/worlds/README.md).
  The start is the `fsae_vehicle` pose, which is the rear-axle centre.
- An AMZ fssim track `.yaml`, as in `worlds/competition/`. The start is
  `starting_pose_front_wing`, which is the front of the nose.

`course/layout.py` holds both readers. An lhr_trackgen track becomes a
world `.sdf` through `generate_world.py`, so the `.sdf` reader also reads
trackgen output. A course file that the reader cannot parse, or that has
a value of the wrong shape, stops the command with a message and exit
code 2. Data and code go one way only: this GPL-3.0 code reads
the MIT files, and the autonomy stack never imports this code.

```bash
cd simulation
python -m beamng.course ../autonomy/ros2/src/lhr_gazebo/worlds/amz_fsg.sdf \
    --level hirochi_raceway --area paddock --dry-run
python -m beamng.course ../autonomy/ros2/src/lhr_gazebo/worlds/amz_fsg.sdf \
    --level hirochi_raceway --area paddock --measure-s 30
python -m beamng.course --clear
```

`--area` names an area of the level in
[`course/data/areas.json`](https://github.com/LonghornRacingElectric/lhre/blob/main/simulation/beamng/course/data/areas.json).
An area is an outline of flat paved ground and keep-out circles for the
props on it. The fit turns the course in 5 degree steps and keeps each
cone and the car 3 m (`--clearance`) from the outline and the keep-outs.
The search puts each point in a 0.5 m grid cell, up to 0.35 m from the
point. A pose fits only when each point itself is clear, not only its cell.
If the course does not fit, the command stops before it starts the game.
`--force` places it anyway. Without `--area`, `--at X Y` and `--yaw-deg`
put the course origin where you say.

The cones are physics props: `lhr_fsae_cone` (default) or the game's
stock `cones` (`--cone-model cones`). The game engine extension
`lua/ge/extensions/lhr_orion/course.lua` keeps their ids, so the next
course or `--clear` deletes them. `--measure-s` reports the frame rate,
the simulated time against real time, and how far the cones moved.

`--cones visual` makes visual-only cones, for replay videos. Each cone is
a static shape (`TSStatic`) with no collision, so the car drives through
it and nothing pushes it. A camera sensor renders it as usual. The shapes
are our cone, one file for each kind, in the mod folder that
`STATIC_DIR` in `mesh/cones.py` names. `python -m beamng.mesh cones`
writes them. A pointer's lying cone
gets its rest pose. The extension counts a hit when the car's footprint
touches a cone's circles, with the same rectangle and circles as
`--ghost-cones` (`ghost.footprint_space()`). It counts each cone once,
like a physics cone. With `--ghost-cones`, visual-only cones still show.

`place.place(..., visual=True, teleport=False)` adds the cones and leaves
the car where it is, so a paused run can get its cones on the way. It
still clears the last course and sets the gate. With the teleport,
`place.place` raises `DriveError` when the game does not put the car at
the start, for example when it answers `no ground` or `no vehicle`. The
command then stops with the game's answer and exit code 1.

Checks on BeamNG.tech, 2026-12-12, with no rendering (`-headless -gfx
null`), and the morning COTA course (`--orange --sessions d93`) as
visual-only cones on `smallgrid` `origin`:

- 147 cones placed in 2.5 s, against 17 s to 29 s for physics cones. The
  lying cone is on its rest pose to 0.1 mm.
- The car drove straight through a large cone at 3.1 m/s to 3.6 m/s. Its
  speed did not drop, and the cone did not move. The extension counted 1
  hit, in the same 0.05 s step in which `ghost.footprint_space()` first
  touched the cone.
- Placing the cones again with `teleport=False` moved the parked car by
  less than 2 cm and set the hits back to 0.

| Area on `hirochi_raceway` | Size | Surface | Fits at 3 m clearance |
| ------------------------- | ---- | ------- | --------------------- |
| `paddock`: concrete paddock east of the pit lane | 10,800 m2 in a 158 m x 115 m box. 7,600 m2 is 3 m clear | z 24.99 m to 25.10 m, slope 0.2 % | FSG (186 cones), FSI |
| `drag_block`: asphalt staging block at the start of the drag strip | 18,000 m2 in a 265 m x 120 m box. 12,600 m2 is 3 m clear | z 52.00 m to 52.02 m, flat | FSI. Not FSG. COTA only at 1 m clearance |

The drag block has a building, gazebos, fences and bollards on its west
half. Its 115 keep-outs hold the course away from them. The level has no
flat paved area for COTA (about 175 m x 75 m) at 3 m clearance.

Checks on BeamNG.tech, 2026-12-11, stepped at 100 graphics steps per
second with 2000 Hz physics:

- FSG on `paddock` (186 cones), FSI on `drag_block` and `paddock` (158
  cones) and COTA on `drag_block` at 1 m clearance (207 cones) spawn with
  no misses, all on the paved surface. A course takes 22 s to 29 s to
  place, because each cone is a vehicle.
- Physics cones are fast enough, so the tool has no static cones. With
  the frame limit off, the game steps at 3.7 times real time with no
  cones, 2.3 times with 93 cones and 1.6 times with 186 cones. With the
  default 100 frames per second limit, 186 `lhr_fsae_cone` cones run at
  real time. 186 stock `cones` ran at 0.92 to 0.99 times real time in two
  runs, so they cost more.
- The cones rest without drift for 20 s. A cone lifted 1 m falls back to
  the ground, and a cone dropped on Orion stays on top of the car.

`course/data/cota_lot_e_2026_12_08.yaml` is the 12/08 COTA Lot E course.
Nobody surveyed it. It is inferred from the GNSS paths of drive days 99
and 100. The comments at the top of the file say how it was made, what it
leaves out, and where it is on the ground. It is in the fssim format, so
`import_world.py --format fssim` makes a Gazebo world from it. Add
`--allow-out-of-envelope`: the course has a 3.1 m turn radius and a
2.9 m clear width, below the FSAE limits that the importer checks.

### Drive day courses from the cone map

The cone map
(`apps/telemetry/analysis/cone_map`, on branch `gray/cone-map`) rebuilds
a drive day's course from the roll hoop GoPro video. It writes an fssim
`.yaml` with one more list, `lhr_cones`. When a file has `lhr_cones`,
the reader takes the cones from that list and not from the fssim keys:

- Each record gives the cone's size (small 12 in or large 18 in), its
  side (where the car passed it), its role (boundary, slalom or single),
  its confidence and the sessions that saw it. The list is in lap order.
  The corridors below need that order.
- A low-confidence cone is likely a copy of a nearby cone. It stays out
  until someone confirms it on the cone map's review page (`review` is
  `confirmed` or `fixed`).
- A pointer gives two cones: the standing cone, and a cone that lies on
  its side with its tip at the edge of the standing cone's base, along
  `yaw_deg`. A pointer with no `yaw_deg` gives only its standing cone.
- A `tipped` record with no standing cone next to it is most likely a
  knocked cone. It stays out, as in the fssim keys.
- `--sessions d93` keeps only the cones that those sessions saw. The
  course changed during the day, so a replay of one session takes the
  cones of that session. The course name then ends in the sessions, so
  its lines and BobSim laps get their own folder.
  `python -m beamng.course.bobsim_lap` takes `--sessions` too.
- `--orange` makes every cone orange in its own size, as on the day. The
  tool has the FSAE cone sizes: 0.325 m high for small and 0.505 m for
  large. Without `--orange`, the cones are blue on the left and yellow on
  the right, as with the fssim keys. Each cone keeps its side, so the
  line and the gate do not change.

The summary lists what the reader left out (`left_out`). The output of
the cone map stays outside the repo, so give the file by its path:

```bash
python -m beamng.course D:/lhr-beamng/cones/out/cota_lot_e_2026_12_08_video.yaml \
    --level hirochi_raceway --area drag_block --clearance 1.5 --orange --sessions d93
```

A lying cone rests on one side face of the cone prop: the tip node and
two base nodes touch the ground, and the axis tips 19 deg (small) or
16 deg (large) down toward the tip. The tool spawns it in that pose
(`geometry.LyingCone`), so it does not fall when the game starts. For
virtual hits and for the line's space to the cones, its plan view is a
row of circles that covers the triangle from its base to its tip
(`geometry.cone_circles`).

The game turns a new vehicle by 180 deg about z, sets it upright on the
ground (`cling`) and moves it clear of other vehicles (`safeSpawn`). It
also puts the vehicle's ref node at the spawn position, and the cone's
ref node is a base corner. So the tool spawns each cone with `cling` and
`safeSpawn` off, and then moves it so that its base centre is on the
course point. Before this, every cone stood 0.16 m (small) or 0.20 m
(large) from its point, and a lying cone stood up.

Checks on BeamNG.tech, 2026-12-12, headless (`-headless -gfx null`),
with the morning COTA course (`--orange --sessions d93`) on `drag_block`
at 1.5 m clearance:

- 147 cones spawn with no misses in 17 s. The base centre of each
  standing cone is on its course point to 1 mm. The tip of the lying cone
  is on the ground (0 mm high) and on its point to 1 mm. Two base nodes
  touch the ground and two stand 0.215 m high.
- No cone moves after the spawn: the drift over 6 s is 0 m and no cone
  counts as hit. Measured from upright, the lying cone would count as hit
  at once.
- A lying cone moved 0.3 m counts as hit. `reset()` puts it back on its
  side, on its point to 1 mm, and the hit count goes back to 0.

COTA Lot E on 2026-12-08 (`cota_lot_e_2026_12_08_video.yaml`, not
reviewed yet):

| Cones | Standing | Lying | Fallback line: least space | Point-mass lap |
| ----- | -------- | ----- | -------------------------- | -------------- |
| All sessions | 153 | 1 | -0.80 m | 36.7 s |
| `--sessions d93` (morning) | 146 | 1 | 0.25 m | 35.5 s |
| `--sessions d99,d100a,d100b,d101` (afternoon) | 142 | 1 | -0.32 m | 34.9 s |

- Use `--sessions d93` for a replay of the morning. On `smallgrid`, the
  open grid with no barriers, `--area origin` fits it at 3 m clearance
  (origin at 80.7 m, -13.0 m, turned 70 deg). It keeps 146 standing
  cones: 11 that only the morning saw, and none of the 7 that only the
  afternoon saw (cones 3, 18, 40, 41, 95, 112 and 145).
- All sessions together are not one course. Afternoon cones stand where
  the morning line ran, so the line cannot keep its space.
- The afternoon has no clean set yet. Cone 40 was seen only on day 99,
  whose GPS was poor, and cone 80 (seen in the morning and on day 99)
  was not seen on days 100 and 101. The review page decides these.
- 28 low-confidence cones stay out. Pointer 115 has no `yaw_deg`, so it
  has no lying cone.

The game engine extension `course.lua` also scores the run and shows it
at the top left of the screen:

- A cone counts as hit once it moves more than 0.1 m from where it
  settled or tips more than 30 deg from the way it settled, as an FSAE
  cone down or out. A lying cone is not a hit for lying there. Each cone
  counts once, also when the cones settle again. `reset()` puts a lying
  cone back on its side.
- The extension counts no physics cone hit for 2 s after it places or
  resets the cones, while they settle. A visual-only cone counts at once.
- A lap runs from one forward crossing of the start gate to the next. The
  gate lies between the big orange cones, or at the car's nose when the
  course has none. The times are simulated time.
- A crossing counts where the car crosses the line between two samples,
  not where the car is after it. That point must be between the gate
  cones or less than 1 m past one of them.
- `python -m beamng.course --reset` puts every cone back and sets the hits
  and the times to 0. In the game console, `extensions.lhr__orion_course.reset()`
  does the same.

[`course/score.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/simulation/beamng/course/score.py)
is the reference model of these rules, and the tests check it. The command
sends its numbers to the extension, so both use the same limits.

### Drive a course in your own game

1. Build the mod from this branch into your user folder, as in
   [Generate the mod](#generate-the-mod). The course extension comes with
   it.
2. Turn on the MCP server once: start the game with
   `BeamNG.drive.exe -lua "settings.setValue('enableMcp', true)"`. The
   setting stays on (see [Control the game from scripts](#control-the-game-from-scripts)).
3. Start the game as usual. Then, from `simulation/`, run:

   ```bash
   python -m beamng.course ../autonomy/ros2/src/lhr_gazebo/worlds/amz_fsg.sdf \
       --level hirochi_raceway --area paddock
   ```

   The command loads Hirochi Raceway, spawns Orion in the base config,
   places the 186 cones and puts the car at the start. This takes about
   1 min. For the COTA course, use
   `beamng/course/data/cota_lot_e_2026_12_08.yaml --area drag_block --clearance 1`.
4. Arm the car: wait 8 s for the HVC boot, press Ctrl+F6 (TS on), wait
   5 s for the precharge, then press Ctrl+F7 (RTD) with the throttle
   released. To skip the sequence, add `--config quick` in step 3.
5. Drive. Use `--reset` between runs and `--clear` at the end.

We checked steps 3 to 5 on BeamNG.drive 0.40.6 with scripted inputs and
the game's AI, not with a wheel. The car rendered, the RTD sequence went
to drive, and 0.3 throttle gave 2.3 m/s in 2 s.

### Knocked cones

On BeamNG.drive on 2026-12-11, the AI drove Orion along the blue cone
line of FSG at 9.9 m/s. It hit 9 cones. They tipped and slid, and one
slid 27 m. The car did not snag or lift: its ref node stayed within
0.153 m of the ground and it did not roll. The game logged no instability.
`--reset` put the cones back within 2 mm.

On BeamNG.tech on 2026-12-11, with the air tires of lhre `0946254c`, Orion
drove straight along the same blue line at 9.7 m/s with direct inputs. It
hit 11 cones and tipped 10. The game logged no instability. The nose pushed
some cones up to 33 m along the line. They piled up where the car stopped,
and their meshes crumpled.

The AI runs were different. In 4 sessions the car became unstable 6 times
when it hit cones. Where we logged the speed, it was 3 m/s to 11 m/s. In 2
of the 6, a cone became unstable first. The game then gave the car an
infinite position, and the car stopped for the rest of the session.

The light, soft cone caused these events, together with Orion's wheels.
The cone had 0.09 kg nodes on beams tuned to 30 Hz. On BeamNG.tech on
2026-12-11, the AI drove Orion (lhre `0946254c`) on the `fallback` line
of FSG on `paddock` for 70 s in each run. The test put the car back after
each event, so a run can have more than one:

| Cone | Lightest node (kg) | Beam rate (kN/m) | Tires | Runs | Runs with an event | Events | Cones hit |
| --- | ---: | ---: | --- | ---: | ---: | ---: | ---: |
| None | - | - | air | 3 | 0 | 0 | 0 |
| FSG mass, 30 Hz (before) | 0.09 | 3.2 | air | 11 | 11 | 18 | 233 |
| FSG mass, 30 Hz (before) | 0.09 | 3.2 | airless | 2 | 2 | 6 | 23 |
| FSG mass, 30 Hz, tread triangles collide | 0.09 | 3.2 | air | 3 | 3 | 4 | 51 |
| FSG mass, 75 Hz | 0.09 | 20.0 | air | 3 | 3 | 3 | 65 |
| 2 times the mass, 30 Hz | 0.18 | 6.4 | air | 3 | 2 | 2 | 140 |
| 3 times the mass, 30 Hz | 0.27 | 9.6 | air | 3 | 2 | 3 | 95 |
| 3 times the mass, 30 Hz | 0.27 | 9.6 | airless | 3 | 1 | 2 | 124 |
| 3 times the mass, 43 Hz (now) | 0.27 | 20.0 | air | 6 | 1 | 1 | 266 |
| 3 times the mass, 43 Hz (now) | 0.27 | 20.0 | airless | 3 | 2 | 2 | 99 |

- With no cones, the AI held its line within 1.7 m and nothing went
  unstable. With cones, the hits pushed the car off the line, and the AI
  often steered to full lock to return to it.
- A ring buffer of node forces in every vehicle shows the order. In the
  events that it could place, a cone was under the floor or in a wheel.
  The hub, tire or ball joint nodes of that wheel, and the cone's nodes,
  passed 250,000 m/s2 in the same 10 ms frame. The car diverged 10 ms to 20 ms later. No
  bodywork shell node went first.
- The cone passes the game's stability rules in every row: c dt / m is
  0.37 or 0.38, and each node rings far below 3540 rad/s. The rules do
  not cover the contact.
- More mass alone or stiffer beams alone cut the events a little.
  Collision on the tire tread triangles did not help.

So the cone now has 3 times the FSG mass (`MASS_SCALE`), with beams at
43.3 Hz and 34% of critical damping. A small cone weighs 1.35 kg and a
large one 3.15 kg. Orion is about 200 times heavier than the new cone,
so a knocked cone leaves at about the same speed and slides about as far.
It cuts the events from 1.8 to 0.3 for each run, and from 1 in 11 cone
hits to 1 in 120. It does not stop them. In the 3 events that are left,
the lower ball joint node of a front wheel went first.
`tests/test_beamng_mesh.py` checks the node mass, the beam rate and the
stability rules. The weight that the vehicle selector shows
(`info_<config>.json`) is the same scaled mass.

This fix is a trade-off. The FSAE cones weigh 0.45 kg (small) and 1.05 kg
(large), so the game's cones are now 3 times heavier than real cones. We
did not measure what that changes in a hit, other than the launch speed
and the slide above. To go back to the real mass, set `MASS_SCALE` to 1 in
`mesh/cones.py`. A tracking test that needs no cone contact can use
`--ghost-cones` (see [AI line following](#ai-line-following)).

### AI line following

The game's AI can drive a line with a speed profile. `--ai-line` takes:

- `bobsim`: the line and speeds from BobSim's Lite lap study. Make them
  first in the simulation container:
  `docker compose run --rm -T sim python -m beamng.course.bobsim_lap <course>`.
  It writes `out/beamng/course/<course>/` with the gates (`boundary.csv`),
  `qss_lap.csv`, the GGV that it used (`ggv.csv`), `summary.json` and
  `identity.json`. It does not run on our car yet, see
  [The Lite tier](../docs/bobsim.md#the-lite-tier).
- `fallback`: a minimum-curvature line through the gates, with cone
  clearance, and a point-mass speed profile (1.2 g lateral, 0.8 g drive,
  1.2 g braking, 30 m/s), made on the host. It needs no BobSim. See
  [Fallback line](#fallback-line).
- A CSV path with the columns of BobSim's `qss_lap.csv`. A file without
  numbers in `x_m`, `y_m` and `speed_mps` stops the command with exit
  code 2. So does a `--ggv` file without its four columns.

```bash
python -m beamng.course ../autonomy/ros2/src/lhr_gazebo/worlds/amz_fsg.sdf \
    --level hirochi_raceway --area paddock --ai-line fallback --laps 3
```

The command calls `ai.driveUsingPath` in the vehicle Lua. That is what
BeamNGpy's `ai.set_line` calls on BeamNG.tech, so the same code runs on
both games.

The AI sends its inputs with the filter `FILTER_AI`, a string, and the
drive logger stopped the vehicle Lua on it. The logger now writes -1 for
it. The game's AI needs `--config quick`: the game resets the car when the
AI puts it on the line, and the base config then waits for the RTD
sequence again. `--speed-scale` multiplies the speeds. `--laps` sets the
laps to drive, 3 by default. It must be 1 or more. The output gives the
line's own lap time and the game's lap times and hits. Before the AI
starts, the command puts the cones back, waits 2 s for them to settle and
takes their rest poses. So the game scores a cone that the car hits at the
start. `--ai-line` needs a course file, so it does not go with `--clear` or
`--reset`. The command disables the AI at the end of the drive, also when
the drive stops on an error. If the AI does not stop, the command reports
the drive's error and says that the AI may still drive the car.

`--ghost-cones` puts no cones in the game. The command records the car's
pose and scores the drive from it in `course/ghost.py`:

- Lap times at the start gate, by the rules of `course/score.py`.
- Virtual hits: a cone counts when its base touches the car's footprint.
  The footprint is a rectangle from the tail to the nose, as wide as the
  outside of the tires (1.40 m). A lying cone counts when any of its
  circles touches it. A cone counts once in each lap.
- The tracking error: the distance from the ref node to the line, as its
  maximum and its RMS (root mean square) over the complete laps.

A test with `--ghost-cones` does not depend on how the game's cones and
car collide. It needs `--backend beamngpy`, because it steps the game
from Python. The game's AI is sampled 20 times each simulated second
(`--sample-hz`). The game steps in whole graphics steps, so the rate must
split `--steps-per-second` into whole steps. At the default 100 steps per
second, 20 Hz is 5 steps, but 60 Hz does not fit. The command refuses
such a rate, and a rate of 0 Hz or less, before it starts the game. The
poses between two samples are interpolated every 0.1 m, so a fast car
does not jump over a cone. A drive stops when the car is 10 m from the
line, and the output then says `"lost": true`.

The command writes the samples to
`out/beamng/course/<course>/drive_<line>.csv`. Each row has the pose, and
the station and signed offset on the line (left is positive). The search
for the station covers 5 m back to 25 m ahead of the last station. When
the car is more than 10 m from the line there, the command searches the
whole line, and the row gets that result.

```bash
python -m beamng.course ../autonomy/ros2/src/lhr_gazebo/worlds/amz_fsg.sdf \
    --level hirochi_raceway --area paddock --backend beamngpy \
    --ai-line fallback --ghost-cones --laps 3
```

`--grip G` gives the line new speeds from a GGV. It scales the GGV's
lateral, braking and traction limits by G, keeps its power limit, and runs
a point-mass profile with a friction ellipse. Corner speeds go with the
square root of the lateral factor. `--grip-lateral`, `--grip-braking` and
`--grip-traction` set one axis each and override `--grip`. The factors
are relative to the GGV in use. Each factor, and `--speed-scale`, must be
finite and above 0. BobSim's GGV for our car brakes at 2.2 g
to 2.9 g in a straight line, so a car that brakes at 1.2 g needs
`--grip-braking` of about 0.5. `--ggv` takes a GGV CSV in BobSim's
columns instead, for example one measured on the BeamNG car, and then the
factors default to 1.

The speed in a corner is the highest speed up to which the GGV's lateral
limit holds the corner at every speed. A lateral limit that dips can hold
a corner again at a higher speed, but the car must pass the lower speeds
first. So the profile does not use that higher speed.

The tire rig puts the base config's Fy peak within 3 % of PAC2002 on
`ASPHALT` (see [Fit results](#fit-results)), and the paddock and the drag
block of Hirochi Raceway use `ASPHALT`. The car's own limits are lower than
BobSim's GGV. We measured them on BeamNG.tech on `smallgrid` (`ASPHALT`),
with the base config of lhre `0946254c` (air tires). The BobSim GGV on this
page is from its old 3 DOF model (BobSim `eed0aba`), which BobSim `f8a35b7`
removed:

| Speed | Lateral | Traction | Braking, pedal 0.7 | BobSim GGV: lateral, traction, braking |
| ----- | ------- | -------- | ------------------ | -------------------------------------- |
| 5 m/s | - | 1.22 g | 1.95 g | 0.74 g, 1.38 g, 2.24 g |
| 10 m/s | 1.94 g | 1.20 g | 1.98 g | 2.06 g, 1.36 g, 2.30 g |
| 15 m/s | 1.75 g | 1.17 g | 2.09 g | 2.18 g, 1.32 g, 2.35 g |
| 20 m/s | 1.67 g | 1.05 g | 2.16 g | 2.22 g, 1.24 g, 2.41 g |
| 25 m/s | - | 0.81 g | 2.12 g | 2.24 g, 1.04 g, 2.48 g |

- Lateral: a controller held the speed within 1 m/s and turned the
  steering up by 0.05 each second. The values are at 9.3 m/s, 14.4 m/s
  and 19.4 m/s.
- Traction: full throttle from rest. Above 20 m/s the motor power sets it.
- Braking: from pedal 0.4 to 0.7, the deceleration rises in proportion to
  the pedal. At pedal 0.85 and 1.0 the wheels lock, and full pedal gives
  only 1.4 g. The 1.1 g to 1.3 g of earlier full-pedal stops may be this
  locked case. We did not try pedal values from 0.7 to 0.85.

Against BobSim's GGV, these are factors of 0.75 to 0.94 lateral, 0.78 to
0.88 traction and 0.85 to 0.90 braking. A GGV file in BobSim's columns with
the measured rows gives 16.7 s on BobSim's FSG line. Below 10 m/s that file
uses the 10 m/s lateral value, so it has no steering limit.

Point-mass lap times on BobSim's line, with the GGV of BobSim `eed0aba`:

| Course | BobSim QSS | `--speed-scale 0.8` | `--grip 1.0` | `--grip 0.8` | `--grip 0.623` |
| ------ | ---------- | ------------------- | ------------ | ------------ | -------------- |
| FSG | 15.6 s | 19.5 s | 15.0 s | 16.7 s | 19.1 s |
| COTA | 19.6 s | 24.5 s | 18.9 s | 21.0 s | 24.0 s |

First results, 2026-12-11, BobSim `eed0aba`, `vehicle.yml` of lhre
`cee27a77`:

- BobSim's QSS lap is 15.6 s on FSG (302 m) and 19.6 s on COTA (395 m).
  Treat these as invalid for now: the aero map clamps at its corner for
  our car (see [BobSim](../docs/bobsim.md)).
- The clamp is not what makes these laps fast. At the clamp the car has
  304 N of downforce at 15 m/s, inside the map's 163 N to 351 N. A
  point-mass lap on BobSim's line with the GGV gives 15.1 s on FSG. With
  the grip held at its 9.3 m/s value, so with no gain from aero, it gives
  15.5 s. The tires set the pace: the GGV has 2.0 g to 2.3 g lateral and
  2.2 g to 2.9 g braking. At the road grip scale of 0.623, the same lap
  takes 19.1 s on FSG and 24.0 s on COTA.
- Its transient lap stops at 1.4 s on FSG, at the first right-hander
  (21.8 m radius) at 20.4 m/s. There the speed controller asks the front
  tires for 1,400 N of braking each on top of nearly full cornering. The
  3 DOF model has no wheel spin states. It solves the wheel slips
  algebraically, so it raises an error when a torque is more than the tire
  can take, instead of locking the wheel. With the QSS speeds scaled by
  0.95, 0.9 and 0.8, the transient lap completes in 17.8 s, 18.4 s and
  20.2 s, and the car is up to 0.98 m, 0.78 m and 0.69 m off the line.
- On BeamNG.drive, the AI on BobSim's FSG line at full speed reached
  21.9 m/s, hit 13 cones, had 1 instability event and finished no lap in
  150 s. Try `--speed-scale` or the fallback line next.
- The fallback line before the cone clearance gave 26.3 s on FSG and
  33.5 s on COTA.
- On BeamNG.tech with lhre `0946254c`, the AI finished no lap of FSG at
  Hirochi. The fallback line at speed scale 1.0 and 0.6 and BobSim's line
  at 0.8 each ran until a cone contact made the car unstable (see
  [Knocked cones](#knocked-cones)). The car then stopped for the rest of
  the session, so the runs at 0.9 and with the measured GGV did not move.
- The AI drove up to 1.3 m off the line in the first corners and hit cones
  there. The fallback line then let the side of the car touch a cone. At
  the tight hairpin, that line had a radius of about 4 m, near Orion's
  steering lock. There the AI ran wide at full lock, also
  at speed scale 0.6, and then lost the line.

### Fallback line

The fallback line keeps the car's side at least 0.25 m (`CONE_GAP_M`) from
the base of every cone. So the car's centre stays half the car's width
(0.70 m), the cone's base radius (0.114 m, or 0.1425 m for a big orange
cone) and 0.25 m from each cone centre. It also keeps the same space from
the gate ends, which lie on the boundary line between two cones. `course/geometry.py` reads these
sizes from the generator's inputs and from the cone sizes of
lhr_trackgen.

The gates run across the corridor between a left and a right boundary.
A cone is on the boundary of the side where the car passes it: blue and
yellow in an fssim file, `side` in a cone map file. A slalom or a single
cone has no cone across the lane, so it also gives a boundary point
3.5 m (`LANE_WIDTH_M`) past it on the other side, at right angles to the
course. A cone on that side within 2 m of the point takes its place. So
a slalom is a corridor that the car weaves through, with each cone on
its own side. `line.side_points()` makes both boundaries. The direction
at a cone comes from the 4 cones before and after it in the file, so
this needs the cones in lap order.

`course/line.py` makes the line in these steps:

1. For each gate, find the stretch of the gate that keeps the space from
   every cone near it.
2. Minimise the curvature with each gate point inside its stretch. A point
   that turns tighter than 5 m radius (`EASE_RADIUS_M`) gets more weight,
   so the turn spreads over more of the course where the cones leave room.
3. Draw a smooth curve through the gate points (centripetal Catmull-Rom),
   in steps of 1 m.
4. Check the space along that line every 0.125 m. Where it is too small,
   widen the space at the two nearest gates and start again from step 1.

The old line came within 0.70 m of a cone centre on FSG, so the side of
the car touched the cone. It also had kinks at the gate points, so its
1 m curvature was noisy and its speeds too low:

| Course | Least space, old | Least space, new | Smallest radius over 4 m, old | New | Point-mass lap, old | New |
| ------ | ---------------- | ---------------- | ----------------------------- | --- | ------------------- | --- |
| FSG | -0.077 m | 0.250 m | 5.1 m | 5.4 m | 26.3 s | 19.7 s |
| FSI | -0.055 m | 0.262 m | 3.4 m | 4.9 m | - | 15.6 s |
| COTA | -0.113 m | 0.255 m | 5.0 m | 5.1 m | 33.5 s | 25.7 s |

The radius is that of the circle through a point and the points 2 m
before and after it. On the 1 m steps, the smallest radius is 4.5 m to
4.8 m. The cones do not leave room for 5 m there.

`tests/test_beamng_course_line.py` checks this space on FSG, FSI and
COTA. It also checks the ghost-cone footprint, laps and tracking error,
and a ghost-cone drive on a stand-in game. It needs no game.
`tests/test_beamng_course_cone_map.py` checks the cone map reader, the
lying cones and a line through a slalom, on courses that it makes.

### Tracking test

On BeamNG.tech on 2026-12-11, the game's AI drove 3 laps of FSG on the
Hirochi paddock with `--ghost-cones`, with the quick config of lhre
`0946254c` (air tires). "BobSim, car GGV" is BobSim's line with speeds
from the GGV measured on the car (`--ggv`, see
[AI line following](#ai-line-following)). The errors cover the 3 laps.
The hits are the virtual hits of the 3 laps.

| Line | Line lap | Laps | Max error | RMS error | Hits |
| ---- | -------- | ---- | --------- | --------- | ---- |
| Fallback | 19.7 s | 20.30 s, 20.26 s, 20.45 s | 1.60 m | 0.60 m | 100 |
| BobSim, car GGV | 16.7 s | 18.59 s, 18.38 s, 18.41 s | 3.54 m | 1.13 m | 130 |

- The fallback line driven exactly hits no cone. So the AI's hits on it
  come from its tracking error, which is up to 1.6 m against 0.25 m of
  space.
- BobSim's line comes 0.15 m into the cones, so driven exactly it hits 14
  in each lap.
- With 20 samples a second, the drive ran at about 0.7 times real time.

## Tire rig

`tirerig/` measures the lateral force Fy and the aligning moment Mz of the
BeamNG tire against slip angle. It compares them with the PAC2002 tire
data that BobSim uses. Use it to fit the pressure-wheel options of the
generator to the tire data.

Every tire round up to round 8 ran with no air pressure in the tire. The
pressure-wheel option `dragCoef` 0 turns the pressure off in the game. See
[Tire air pressure](#tire-air-pressure). From round 9 the rig takes the
pressurized tire part. Until 2026-12-12, `generate --tire airless` put
the legacy airless tire on the rig. That part and the option are gone.

### Run the rig

Run these from `simulation/`:

1. Run `python -m beamng.tirerig reference`. It writes the PAC2002 curves
   and metrics to `out/beamng/tirerig/reference.json`. It needs no game.
2. Run `python -m beamng.generator --out <mod>`, then
   `python -m beamng.tirerig generate --out <mod>`. The second command adds
   the rig vehicle `lhr_tirerig` to the same mod. The first command copies
   the Lua harness `lua/vehicle/extensions/lhr_orion/tirerig.lua`.
3. Start the game with the MCP server on. Run
   `python -m beamng.tirerig run`. The rig spawns again on `smallgrid` for
   each load.
4. Read `out/beamng/tirerig/summary.md`.

Each load writes a raw CSV of 50 Hz means, a points CSV with one row for
each slip angle, and a JSON summary. The points CSV also has the height of
the wheel centre above the skids, which gives the rolling vertical
stiffness. The summary has the four metrics, the
PAC2002 values and the errors.

- `generate --set KEY=VALUE` changes one pressure-wheel option of the rig
  only, for a fit. The key must be an option that the generator writes.
- `run --load`, `--speed` and `--alpha` change the sweep. The defaults are
  300, 650 and 1100 N, the `.tir` test speed of 12 m/s, and 0 to 12 deg.
  The static load on Orion is about 620 N for each front wheel and 660 N
  for each rear wheel.
- `run --control KEY=VALUE` changes one controller parameter.
  `run --dry-run` prints the parameters of each load.
- `run --position X Y Z` places the rig there after each spawn. A spawn
  puts the new vehicle where the old one was. After a failed run that can
  be far off the map. On `smallgrid` use `--position -148 -220 0.3`.
- `run --backend beamngpy` runs the sweeps on BeamNG.tech, paused and
  stepped from Python, with the same flags as the drive scripts (see
  [BeamNG.tech backend](#beamngtech-backend)). The backend puts the rig at
  the level's home pose before each load, so `--position` is for the MCP
  backend only.

### How the rig works

- **Wheel.** The rig has one wheel with the pressure-wheel options of
  Orion's wheels, from `jbeam_doc.wheel_options`. Its upright and axle
  nodes copy Orion's front-left corner: the same positions from the wheel
  centre, the same masses and the same upright beams. A change to the
  generator's tire options or node weights changes the rig in the same
  way.
- **Sled.** Eight 40 kg nodes make a rigid box. The four bottom nodes are
  skids with no friction. The harness pushes the sled with forces on its
  nodes. It holds the speed and the heading, and it turns the direction of
  travel by the slip angle. The wheel stays straight on the sled, so the
  sled slides at an angle to its heading.
- **Vertical slider.** Five level links of 0.6 m join the upright to
  pivots on the sled: an A-arm at each ball joint and a tie rod. They hold
  the upright in every direction except vertical. The upright moves up and
  down as a parallelogram, with no camber change. The harness pushes down
  on the upright nodes, in proportion to their mass, until the tire
  carries the commanded load.
- **Measurement.** In steady state the five link forces balance the
  ground contact on the upright and the wheel. Gravity and the load are
  vertical, so Fy and Mz come from the link forces alone. The harness
  reads each link force with `obj:getBeamStress`. It takes Mz about the
  vertical line through the wheel centre. The vertical link forces correct
  the load, so Fz stays at the command.
- **Camber.** Linear statics give an upright tilt of about 1.85 deg for
  each kN of lateral force. A vertical couple on the two axle nodes holds
  the wheel upright. It has no net force and no moment about the
  vertical, so it does not change Fy or Mz.
- **Slip angle.** The harness measures the slip angle at the axle nodes.
  It is the angle between the wheel plane and the velocity of the wheel
  centre. Linear statics give an upright yaw of about 55 mdeg/(N m), about
  3 deg at 57 N m. An integral loop steers the sled until the measured
  angle equals the command.
- **Averages.** The tread passes the ground at about 300 Hz. At each slip
  angle the harness waits 1 s, then averages every physics step for 1 s.

The sign convention is BobLib's z-up wheel frame: x forward, y left, z up.
The slip angle is `atan2(-vy, vx)` at the wheel centre. A positive slip
angle gives a positive Fy. An aligning moment is a negative Mz. The
metrics are magnitudes.

### Metrics

`tirerig/metrics.py` computes the same four metrics for the reference and
for the game:

- **Fy peak and Mz peak:** the largest value, refined with a parabola
  through the three points around it.
- **Cornering stiffness:** the slope at zero slip of a cubic fit to the
  points from 0 to 2 deg. On the PAC2002 curves it is up to 0.5% above the
  derivative.
- **Pneumatic trail at small slip:** minus the Mz slope over the Fy slope
  at zero slip, from the same fits. An offset in Mz does not change it.
  PAC2002 has a residual torque of -0.8 N m at zero slip and 650 N.

The fit targets at each load are in `TOLERANCE_PCT`: 10% for the Fy peak
and the cornering stiffness, and 15% for the Mz peak and the trail.

### PAC2002 reference

The tire is `vehicle/tires/16x7p5_10_12psi.tir` at 12 m/s, with zero
camber and zero longitudinal slip. BobSim computes it with
`bobsim/vehicle/mf52.py`. The cornering stiffness and the trail are the
derivatives at zero slip.

| Load (N) | Fy peak (N) | Cornering stiffness (N/deg) | Mz peak (N m) | Trail at zero slip (mm) |
| -------- | ----------- | --------------------------- | ------------- | ----------------------- |
| 300 | 776 at 8.9 deg | 226 | 9.1 at 4.3 deg | 16.2 |
| 650 | 1562 at 9.2 deg | 431 | 29.3 at 3.8 deg | 31.0 |
| 1100 | 2381 at 10.3 deg | 570 | 57.4 at 4.0 deg | 43.4 |

The PAC2002 curve is not odd at 300 N and 1100 N. At 1100 N, Fy at
-4 deg is 1.7% larger than at +4 deg. The node tire is symmetric, so the
rig sweeps only positive slip angles.

### Fit results

The rig ran in BeamNG.drive 0.40.6 on `smallgrid`. The tread nodes were
0.1 kg, the hub nodes 0.055 kg and the axle nodes 0.65 kg. "Before" is the
tire before the fit. The percentages are errors against PAC2002, from the
same metrics.

| Load (N) | Metric | Before | After | PAC2002 |
| -------- | ------ | ------ | ----- | ------- |
| 300 | Fy peak (N) | 651 (-16%) | 778 (+0.2%) | 776 |
| 300 | Cornering stiffness (N/rad) | 12121 (-7%) | 12554 (-3%) | 12999 |
| 300 | Mz peak (N m) | 13.4 (+47%) | 14.3 (+57%) | 9.1 |
| 300 | Trail (mm) | 33.1 (+104%) | 35.4 (+118%) | 16.3 |
| 650 | Fy peak (N) | 1132 (-28%) | 1583 (+1.4%) | 1562 |
| 650 | Cornering stiffness (N/rad) | 16444 (-34%) | 16483 (-34%) | 24814 |
| 650 | Mz peak (N m) | 30.7 (+5%) | 44.4 (+52%) | 29.3 |
| 650 | Trail (mm) | 45.4 (+46%) | 45.6 (+46%) | 31.2 |
| 1100 | Fy peak (N) | 1456 (-39%) | 2450 (+2.9%) | 2381 |
| 1100 | Cornering stiffness (N/rad) | 16865 (-49%) | 16852 (-49%) | 32760 |
| 1100 | Mz peak (N m) | 56.3 (-2%) | 81.4 (+42%) | 57.4 |
| 1100 | Trail (mm) | 58.6 (+34%) | 58.7 (+35%) | 43.6 |

The fit changed only the friction. Two constants in `generator/tire.py`
replace two assumptions:

- `PEAK_GROUND_FRICTION` is 0.95, not the static ground friction of 0.98.
  With no load sensitivity, the rig peak was 0.95 times `frictionCoef` at
  300 N and 650 N. The `smallgrid` ground (ASPHALT) has a static friction
  of 0.98, a sliding friction of 0.70 and a Stribeck velocity of 4.5 m/s.
  At the Fy peak the tread slides at about 1.7 m/s, which gives about 0.95.
- `LOAD_SENSITIVITY_SHARE` is 0.79. BeamNG applies the load sensitivity to
  the load of one node. The rig peaks fit a node load of 0.76 to 0.83
  times the wheel load. The old code used a quarter of the wheel load, so
  the friction fell too fast with load.

The vertical stiffness did not change. Rolling at 12 m/s with no slip, the
wheel centre is 0.19856 m, 0.19494 m and 0.19104 m above the skids at
300 N, 650 N and 1100 N. That is 96 kN/m from 300 to 650 N and 115 kN/m
from 650 to 1100 N. Orion at rest has its front wheel centres at
0.19707 m before and after the fit.

The cornering stiffness at 650 N and 1100 N, the trail and the Mz peak are
outside the tolerances. These did not work:

- **Stiffer L-beams.** L-beams 6 times stiffer brought the cornering
  stiffness to within 3% at 650 N and 14% low at 1100 N, and the trail to
  within 9% at both loads. But L-beams 3 and 6 times stiffer failed 9 of
  10 full-throttle starts. The rear hub ring moved about 20 mm off the
  axle, the rear wheels lost their load and the car sat on its body.
  L-beams 6 times stiffer also put the hub nodes at 107% of their budget.
- **Other options.** `softnessCoef` 0.5, softer hub ring beams, and
  softer or stiffer tread and periphery beams moved the cornering
  stiffness and the trail less, or made one of them worse. A pressure of
  16 psi did nothing, because the tire had no air pressure (see
  [Tire air pressure](#tire-air-pressure)).
- **The trail at 300 N.** No setting gave less than 23 mm. PAC2002 gives
  16 mm. The tread nodes are about 80 mm apart, so few of them touch the
  ground at 300 N.

The Mz peak is now 42% to 57% high. The trail is too long, and Fy is now
correct, so Mz is too large. Before the fit, a low Fy hid the long trail
at 650 N and 1100 N.

Which values depend on the node masses:

- `PEAK_GROUND_FRICTION` depends on the ground model and on the slide
  speed at the peak, not on the node masses.
- `LOAD_SENSITIVITY_SHARE` depends on how the tread nodes share the
  contact load. That depends on the ray count and the tread and sidewall
  rates. Measure it again if one of them changes.
- The tread rates do not follow the tread node mass. Below about 0.063 kg
  the tread nodes go over their budget.
- The hub rates follow the hub node mass. The hub nodes have no budget
  left, so a stiffer sidewall or L-beam needs heavier hub nodes. With hub
  nodes of 0.03 kg the hub beams are 34 kN/m, not 62 kN/m. Then the
  rolling vertical stiffness fell to about 78 kN/m, and Orion exploded in
  a full-throttle start from rest.

#### Full-throttle stress runs

Each run starts Orion from rest on `smallgrid` at full throttle for 3 s to
6 s, then holds a quarter throttle and a steering input of 0 or 0.5 for
4 s. A run passes with no instability event, no damage and the car
upright. After the fit, 11 of 11 runs passed. Before the fit, 7 of 9 runs
passed. The two failures were the same as with the stiff L-beams: the car
sat about 40 mm low, with damage. The instability counter does not see
this failure, so also check the damage.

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
   part, cuts the parts of a `halves` rule at the centre line, joins each
   group and exports one Z-up GLB for each group.
4. `python -m beamng.mesh vehicle --input-up z` converts the GLBs to the
   DAE.

`python -m beamng.mesh.blend run --source <scene> --out <scratch folder> --blender <blender.exe> --mod <scratch mod root>`
does all four steps. Run it from `simulation/`.

`python -m beamng.mesh.blend thumbnail --out <scratch folder> --mod <mod root> --blender <blender.exe>`
renders the vehicle selector tiles in the style of the stock tiles. Run it
from `simulation/`. Generate the mod first: the command reads the configs,
the jbeam slots and the skin textures from the mod. Run it again after you
add a config. The tiles stay out of git.

- Each `.pc` config gets a tile with its own skin and its own parts. The
  default config of `info.json` also gives `default.jpg`. Configs that
  look the same share one render. Now `base`, `quick`, `realistic` and
  `drive_day_1208` show the competition skin. `unveiling` adds the side wings. `plain_carbon`
  has no skin and no side wings.
- Blender imports the part GLBs of the run, so the tiles show the meshes
  of the game. The skin uses the UV1 of the mesh build (`mesh/livery.py`)
  and the skin textures of the mod. So the livery is at the same place as
  in the game.
- The GoPro of `drive_day_1208` is not a part GLB of the run, so its
  tile shows no GoPro. It shares the render of `base`.
- The tiles match the stock tiles, for example `vehicles/pickup/default.jpg`
  in the game content. A tile is an 800 x 448 px JPEG. It shows the car
  from the front right and a little above, 50 px from each side edge. The
  backdrop is a dark blue-grey studio with a light band at the horizon.
  Its colours are measured on five stock tiles. A Cycles shadow catcher
  floor gives the soft shadow under the car.
- `mesh/blend/thumbnail_views.json` holds the camera direction, the
  margin, the lights and the backdrop. The command keeps the direction and
  moves the camera until each car is 50 px from the side edges and centred.
- The command writes `<config>.jpg` in `<scratch folder>/thumbnails/` and
  in the mod. The game shows `<config>.png` in place of `<config>.jpg` when
  both exist. So the command deletes a PNG tile of the same name.
- `--config <name> ...` renders only those configs.
- Blender must have 10 GB of free RAM (`--min-free-gb`).

The game can also make the tiles. These tiles show the level behind the
car:

```text
python -m beamng.thumbnails --mod <mod root>
```

It loads `smallgrid`, spawns each `.pc` config of the mod and moves it to
(25, 25) m, off the axes that the level draws at its origin. It turns the
orbit camera to a front three-quarter view 3.3 m from the car and copies a
screenshot to `<config>.png`. The default config of `info.json` also gives
`default.png`. `--config <name>` takes only that config. The game must
run with the MCP server on, and the game lock applies. The game shows
these PNG tiles in place of the JPEG tiles of the Blender command.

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
  the render. Each build makes the PNG again. Do not commit it. The
  converter puts a twill in its place in the game (see
  [Game finish](#game-finish)).
- Closed parts get single-sided materials. The carbon skins are solids
  0.2 mm thick. A double-sided material also draws the inner face of a
  skin, 0.2 mm behind the outer face, and the game lights it with a
  normal that points away from the camera.
- Each CAD part in the scene is one patch for each CAD face. Each patch
  has its own copies of the vertices on its seams. Decimation pulled the
  patches apart, and the seams opened into cracks. The camera saw
  through them, most on the rear parts and the tire sidewalls. So the
  build welds vertices less than 0.01 mm apart before it decimates. The
  build of 2026-12-10 welded 6.1 million seam vertices. A welded tire is
  one closed surface, and it stays closed after decimation.
- A single-sided material hides an inside-out part. So the build turns
  each closed part that has a negative volume outward before it
  decimates. `build_report.json` lists the parts that it turned and the
  open surfaces.
- After the weld, some closed parts still have open islands, for example
  the open ends of the suspension tubes. Through the hole the camera sees
  the back of the island. So the faces of an open island get the
  two-sided copy of their material. The closed islands stay single-sided.
  `build_report.json` gives the count in `open_island_faces`.
- Before it writes the DAE, `run` checks each part GLB. It counts the
  open edges and the winding conflicts on the single-sided materials. A
  winding conflict is an edge that two triangles run in the same
  direction, so one of them faces the wrong way. `run` prints a table and
  stops if a part file has more than 0.2 % of either. The build of
  2026-12-10 had none in its 43 part files.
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
- A rule with `"decimate": false` also keeps all its parts whole. The
  rules `frame` and `tire` use it. The CAD bends of the frame tubes have
  a ring each 11 deg to 15 deg. Decimated to 28 %, the bends of the front
  hoop at the dash and the top of the main hoop showed facets. So did the
  tire sidewalls. Whole, the frame costs about 69,000 triangles and the
  four tires about 43,000 triangles.
- The rear wing ribs and spars once showed through the skins as pale
  patches. The body mesh rode on pickup nodes that move on their mounts,
  so the flexbody moved the wing vertices by some millimetres, and not all
  by the same amount. The body mesh now rides only on the nodes that
  carry the load: the core or the frame (see
  [How the model maps vehicle.yml](#how-the-model-maps-vehicleyml)). On
  the round 2 box, the wing and nose moved less than 0.1 mm against a
  rigid chassis, at rest and at 27 m/s. The rule `rear_wing_internals` still removes the
  hidden parts, because they cost triangles and show nothing.

- The rules file holds everything that depends on the source: the part
  patterns, the frame hints, the exclusions and the material patterns. A
  new source needs its own rules file, given with `--rules`.
- The first rule that matches a part wins, and each rule gives its reason.
- A rule matches on `name` (the object), `chain` (the object or an
  ancestor), `inside` (an ancestor only), `material` or `collection`.
  Each key is a regex, and all the keys of a rule must match.
- The fasteners rule drops screws, nuts, washers and rod ends, about 3.8
  million triangles. Without them the rear wing stays stood 13 mm off
  their brackets. The push rods, tie rods, toe links, droplinks and the
  front and side wing mount rods stood 3.5 mm to 18 mm off their mounts
  (a gap check of 2026-12-11 on the CAD meshes). So the rule
  `visible_fasteners` comes first and keeps the fasteners inside the
  assemblies that show from outside (its `inside` regex): the wing
  mounts and stays, the control arm rod ends, the bell crank and
  anti-roll bar joints, the differential mounts, the frame tabs, the
  steering wheel and the pedal box, which shows in the footwell. Their
  detail is 0.3. The fasteners of closed cases, such as the accumulator
  and the fuse box, stay dropped.
- These fasteners have the group `@attached`. The build puts each in the
  group of the kept part that it touches (3 mm or less), so a rod end
  moves with its arm. A part that moves wins over the body. A fastener
  on a fastener, such as a nut on a bolt, attaches through it. The build
  drops a fastener that touches no kept part. `build_report.json` gives
  the counts in `attached`.
- The electrical rule drops connectors, and the `acu` rule drops the
  accumulator control unit. The rule `hv_connectors` comes before both,
  and it keeps the orange HV connectors at detail 0.1: the MSD plug and
  receptacle (Amphenol MSDXL), the HVSL plugs and headers under the fuse
  box and the HV plug on the rear step of the accumulator. They show in
  IMG_2858, and the HV cables in `mesh/props.json` end at them.
- Then the build finds the groups of kept parts that touch each other.
  `floating` in `build_report.json` lists each group that stands apart
  from the largest one, with its gap. `run` prints them and stops on a
  group that no entry of `floating` in `part_rules.json` allows. Each
  entry gives a regex on the objects and their ancestors, and the reason.
  For example, the wheel bearings are dropped, so each hub stands 3 mm
  off its upright inside the bore, where it does not show.
- A rule with `"halves": true` needs a `{corner}` group. The build cuts
  each of its parts that crosses the centre line. The left half goes to
  the group of the left wheel and the right half to the group of the
  right wheel, at the same end of the car. `plan` writes both groups in
  the mesh specs, also when the scene has no other part on one side.
  `cut_at_centre_line` in `build_report.json` lists the parts that it
  cut. The tongue of each
  half reaches 4 mm past the centre line. `run` stops if a vertex of a
  half group is more than 5 mm on the other side of the centre line.
  Only `front_wing` has `halves`. A suspension part that crosses the
  centre line must move as one part, so do not cut it.
- Four wheel centres fit 8 rotations equally well, so three named hints
  pick one.
- The build turns off the Boolean modifiers that cut with the hidden
  cutaway box `Plane.002`. Without that, half of each wing and of the
  nosecone is missing.
- One Blender run needs about 9 GB of RAM. Each run checks for 10 GB of
  free RAM before it loads the scene. `--min-free-gb` changes the limit.
- BeamNG vehicle DAEs have no LODs, so the build makes none.
- The scene has no driver. The driver entry in `mesh/meshes.json` has
  `"fallback": true`, so the spec of a scene build keeps it and points it
  at the autonomy model's `driver.glb`. The DAE then has every mesh that
  the JBeam names. `python -m beamng.generator --mesh-spec <spec>` writes
  flexbodies for another spec.

The round 9 build of 2026-12-11 with the SVN parts gives 1,480,539
triangles in the part files of the scene. The 468 fasteners that
`visible_fasteners` keeps have about 107,000 of them, and the HV
connectors about 28,000. So the other parts are about 9 % coarser than
in the round 7 build, which kept neither. The car DAE is 185 MB and has 28
materials. It was 270 MB before the weld, which merged the duplicate seam
vertices. The props add 63,948 triangles to the cockpit DAE, most of
them in the cables. The car loads, rests and drives in the game.

The body has 158 open edges, and 156 of them are on the HV connectors at
detail 0.1. The part check allows that. The cracks are small and under
the fuse box. At detail 0.3, the connectors had 33 open edges, but they
cost about 80,000 triangles.

#### Game finish

The part GLBs carry the colours of the render scene. `mesh/finish.py`
changes the look of some materials in the game. It runs in the mesh
converter after the meshes, so a change needs no Blender build. Its data
is `mesh/finish.json`. Only lhr_orion builds take it. A double-sided twin
(`<name>_2s`) takes the entry of its material.

| Material | Finish | Source |
| -------- | ------ | ------ |
| `carbon` | 2x2 twill colour and normal maps, roughness 0.42, clear coat 0.85 with a roughness of 0.06 | IMG_2858 and IMG_2886 |
| `aluminum` | Bare machined aluminium, linear colour 0.62, roughness 0.3 | The rockers and brackets in IMG_2880 |
| `steel` | Plated steel, linear colour 0.5, roughness 0.35 | Bolts, rod ends and rotors |
| `dark_metal` | Hard anodized grey, metallic 0.5, roughness 0.45 | The sprocket and the differential in IMG_2880 |
| `tire` | Matte rubber, roughness 0.62, with the sidewall markings | IMG_2858 |
| `rim` | Satin black paint, metallic 0.3, roughness 0.48, with the rim lip print | Every comp photo |

- The frame keeps the Sable Purple of the scene.
- The twill tile is the 36 mm box-projection tile of the carbon bake in
  `part_rules.json`. It holds 16 tows each way, so a tow is 2.25 mm wide.
  The tows in IMG_2886 are about 2.2 mm wide, as in a 3K tow. A 2x2 twill
  repeats every 4 tows, so the tow count must be a multiple of 4.
- The scene gives the OZ magnesium rims aluminium. The `remap` entry
  moves the aluminium of the four wheel meshes to the `rim` material.
  The uprights and rockers stay bare aluminium.
- `mesh/tire.py` gives the tire and rim faces polar UVs about the axle.
  The angle runs clockwise as seen from outside each wheel. The radius
  gives the row of the texture. The sidewalls on both sides take the
  markings. The tread, the shoulder and the bead take plain rubber. Only
  the outer face of the rim lip takes the rim print.
- `livery/orion_comp/TIRE_RIM_MARKINGS.png` holds the markings,
  unwrapped from IMG_2858. It covers half a turn, at 0.1 deg a column and
  0.25 mm a row from a radius of 205 mm. The real tire has two wordmarks
  half a turn apart, so the texture repeats twice a turn. The Hoosier
  letters get a normal map, because they are moulded. The rim print is
  flat. Its licence notice is in the same folder.
- The handwritten team marks in the photos, such as "comp" and
  "FR-6 C/17", are not on the model.
- `tests/test_beamng_finish.py` checks the twill, the sidewall texture,
  the wheel UVs, the remap and the material JSON. It also checks that no
  material has a roughness below 0.25, and that only the carbon has a
  clear coat.

On 2026-12-11 the finish loaded in the game with no material errors. We
compared the same views before and after, in a high sun (time of day
0.9) and with the right side of the car in its own shade (time of day
0.79). The weave shows on the nose and the side panels under the gloss
clear coat. The rockers are bright silver, the rims black, and the
Hoosier wordmark and the OZ print read the right way round on all four
wheels. Nothing looked like a mirror in either light. The markings
stayed on the sidewall while the car rolled and while it circled at
full lock at 19 m/s. They followed the bulge of the tire with no visible
stretch.

### Livery skins

The competition livery of Orion is a skin. It is the default paint when
the mod has the skin, and the "Plain carbon" config takes it off (see
[Configurations](#configurations)).
The skin uses the game's own skin mechanism:

- The main part has the slot `paint_design`. The part
  `lhr_orion_skin_orion_comp` fits it and sets `globalSkin` to
  `orion_comp`.
- With the skin on, the game uses the material
  `<material>.skin.orion_comp` in place of `<material>`. Each skin
  material keeps the carbon layer and adds a vinyl layer. The vinyl layer
  takes its colour and its opacity from the skin textures through UV set
  1 (UV1).
- The side wings did not run at competition (comp photos IMG_2857 to
  IMG_2859), so the slot `lhr_orion_side_wings` is empty by default. The
  current body mesh still holds the side wings, so they still show. They
  go once the mesh is built again with the `side_wings` rule.
- The skin build also writes two configs. "Plain carbon"
  (`plain_carbon.pc`) takes the skin off. "Unveiling" (`unveiling.pc`)
  puts the side wings on. It uses the competition skin until an unveiling
  skin exists.

#### UV1

`mesh/livery.py` gives UV1 to every face with a livery material
(`carbon` and `carbon_2s`) when it writes the DAE. `livery/panels.json`
lists the panels.

- A panel takes the faces of its materials with their centre in its box
  (vehicle frame, m) and their normal within `acos(min_dot)` of its
  normal. The first panel in the file that takes a face keeps it.
- A panel with `yield` leaves the faces in its yield box to the later
  panels that it names, if they take them.
- A panel projects its faces along its view onto its artwork, at true
  size. `anchor_m` is the position of the top-left artwork pixel. A
  sloped panel, for example a front wing flap, gives its own `axes`.
- A panel with `unwrap` lays its faces flat at true size before the
  projection, as a vinyl decal lies on the part. Each connected surface
  gets a least squares conformal map (LSCM). Then it turns and moves to
  lie on the projection of the view. So the artwork keeps the direction
  of the view, but a curved surface does not compress it. The nose and
  the side panels use it. The side of the nose is about 20 mm longer
  than its side view.
- `stretch` scales the artwork along image x and image y. The rear wing
  endplates use it, so that their artwork reaches the endplate edges.
- The nose underside artwork covers the bottom of the nosecone, from its
  front edge to 324 mm back. The flat pattern of the nosecone
  (`Flat pattern - 26-AER-2100 (Nosecone).DXF`) has the bottom between
  the two sides. The bottom slopes up to the nose tip. So from the front,
  the black shield and its white outline show, as in comp photo IMG_2861.
  At true size the artwork is 196 mm wide at the front edge and 371 mm
  wide at its back edge. The bottom of the model nose is 194 mm and
  392 mm wide at the same places.
- The nose top comes first in `panels.json`, so it keeps the front face
  of the nose and the top corners in front of x = 0.68 m. Behind that
  point it yields the shoulder to the nose sides. The side vinyl wraps over
  the shoulder onto the top face, as the white line does in comp photo
  IMG_2858. The top artwork has no ink on the shoulder behind that point,
  so none of it moves. The band ends in front of the white strip, the first
  sticker on the top face. The nose sides come before
  the underside, so they keep the lower corners.
- A face on no panel samples a clear square in the corner of the atlas,
  so it stays plain carbon.
- The body panels are thin shells in a double-sided material
  (`carbon_2s`), so a double-sided skin showed the livery on the inside
  too, for example to the driver. So a face that a panel takes moves to
  the single-sided `carbon`, and a copy with the other winding and the
  clear square keeps the inside plain carbon. This needs `carbon` in the
  DAE, which the build has. Faces that no panel takes stay double-sided.
- All panels share one 4096 px atlas, at 0.47 atlas px for each artwork
  px. One texel is about 0.75 mm on the car. Every skin uses the same
  UV1, so a second skin, for example the unveiling livery, needs only
  its artwork and its edits.

#### Artwork

The artwork is Diya Jayachandran's set of PNG exports, one for each
panel, from 2026-04-07 (`PNG_TEST.zip` in Slack #livery-committee-25-26).
The exports are at 72 px per inch, so 1 px is 0.3528 mm on the car. For
the nosecone sides and the rear wing endplates, their sizes agree with
the DXF cut files of the same panels to within 2 mm.

`livery/orion_comp/` holds the artwork that the skin build uses: 20
exports, 2 text images and the wheel markings of
[Game finish](#game-finish), with a licence notice. The
exports have lossless PNG compression and no other change. The text
images are in [Competition changes](#competition-changes). The repo has
no other livery files, because the build does not use them. The
reference photos, the print PDFs, the Illustrator files and the DXF cut
files stay out of git. The build makes the skin textures from the
artwork, so the textures are not in git either.

So `python -m beamng.mesh vehicle` writes the skins and the two configs
after the meshes, also in a new checkout.
`python -m beamng.mesh.blend run --mod` runs that step too. To use other
artwork, name its folder in `LHR_LIVERY_ART` or with `--livery-art`. If
the folder lacks a file that the skins use, the mesh build gives a
warning and the car stays plain carbon.

Run the mesh build before the generator. The generator makes the skin
the default paint only when the mod already has
`lhr_orion_skin_orion_comp.jbeam`, `lhr_orion_skin_orion_comp.color.png`
and `lhr_orion_skin_orion_comp_o.data.png`.

To fit or make the skin by hand, run from `simulation/`. `build` reads
`main.materials.json` from the mod, so build the meshes first:

```text
python -m beamng.mesh.livery_art fit --glb <parts>/body.glb [--art <artwork folder>] --out <debug folder> [--write]
python -m beamng.mesh.livery_art build [--art <artwork folder>] --mod <mod root>
```

- `fit` places each panel by its `fit` value. `silhouette` searches for
  the anchor where the artwork's ink covers the most faces. `centre` and
  `bbox` centre the artwork on the faces. `edges` puts the edges of the
  artwork on the edges of the faces, with a `stretch`. `canvas` is for a
  panel with no artwork of its own. `manual` keeps the anchor. Without
  `--art`, `fit` uses `livery/orion_comp/`. `fit` also writes an
  overlay of each artwork on its faces to `--out`. `--write` stores the
  anchors in `panels.json`.
- `build` writes the skin materials, the skin part, the two configs and
  two textures: `<part>.color.png` and the opacity map `<part>_o.data.png`.
- An image edit can give `crop_px` to use one part of an export, for
  example one word.
- An edit with `under` draws only where the canvas has no ink yet.
- An image edit with `knockout` cuts holes in the canvas where the image
  is clear. The colour of the image is not used. This is how cut vinyl
  shows the carbon through its letters.
- An edit can also draw text. Its font comes from `C:/Windows/Fonts`
  or `/usr/share/fonts`, and `--fonts` adds folders. The comp skin uses
  no text edits, so its build needs no fonts.

#### Competition changes

The exports are the April design. The team changed the livery for tech
inspection before competition. The `edits` of the skin draw these
changes on the artwork. Positions and sizes are in mm on the panel.

| Change | Source | Edit |
| ------ | ------ | ---- |
| Car number 150 mm tall, with at least 18 mm of background around it | Tech inspection notes, 2026-05-13 | `text_97.png`, "97" in Impact, 150 mm tall, on a white 330 by 210 mm ellipse. The gap is at least 20 mm. On the nose and both rear wing endplates |
| Stickers on the top front of the nose | Comp photos IMG_2861 and IMG_2895. Gray's review on 2026-12-10 replaced the 250 by 200 mm patch from the tech inspection notes (rules VE.1.1 to VE.1.4) | From back to front: a white 200 by 25 mm strip at the front point of the orange star, the Santander logo, and `SAE_NOSECONE.png` on a white 200 by 126 mm box. The SAE box ends about 25 mm above the black shield |
| School name | Comp photos IMG_2884 to IMG_2888 | `text_ut_austin.png`, "UT AUSTIN" in Impact, 55 mm tall, black on a white band, on the front wing endplates |
| TEXAS on the rear wing | Livery changes, 2026-05-13, and comp photos IMG_2899, IMG_2861 and IMG_2862 | White vinyl covers the whole front face of the top rear wing element, from endplate to endplate. The TEXAS letters of `RW_Panel_1.png` are cut out of it with a `knockout` edit, so the carbon shows through them. The letters are 483 mm wide and 114 mm tall (1.38 times the export size) and are centred across the face. The wing element above hides the top of the face from a front camera, so the letters are centred on the band that a camera 0.75 m high and 6 m ahead sees. The white starts 14 mm under the top of the face, so the top edge does not show as a strip over that element. The dark wedge at the right end of the white in the photos is the shadow of the endplate |
| Front wing flap logos | Comp photos IMG_2861 and IMG_2889 to IMG_2893 | `FW_Panel_1.png` (eControls) on the upper flaps. On the lower flaps, `FW_Panel_2.png` (LocusLock and rapidHARNESS) is centred under it, and `FW_Panel_3.png` is outboard |
| "@ORION ON STRAVA" on the rear wing | Comp photo IMG_2866 | The three words of `RW_Panel_3.png`, cut apart with `crop_px`. They are 1.4 times the export size, so the capitals are 42 mm tall. The gaps are 39 mm and 49 mm. The text spans 87 % of the wing, as in the photo. The words are on one line, with their centres 103 mm under the top of the wing artwork. A photo-matched shot from the camera of IMG_2866 showed them 30 mm too low on 2026-12-10 |

The team picked a condensed bold sans-serif font for the numbers (Slack,
2026-05-19). The downloads do not have its font file. Impact is the
nearest condensed block sans-serif font on the build machine. We drew
the two text images once with Impact, so the build needs no fonts.

The print PDF of the rear wing text (`Panel_3.pdf`) names its font:
Termina Bold. Termina is a commercial font, and the build machine does
not have it. The export `RW_Panel_3.png` already has the text in
Termina Bold, so the skin uses the export and needs no font file.

#### Placement from the photos

Gray compared the first in-game screenshots with the comp photos on
2026-12-10. These placements come from that review:

- Nose sides: the names end in front of the front damper, as in
  IMG_2858 and IMG_2886.
- Side panels: the star is 0.56 m behind the front axle of the mesh (0.55 m
  on the left). The top row of logos is close below the top edge of the
  side, and the purple shape at the rear reaches the top corner of the
  side, as in IMG_2858. A render from the solved camera of IMG_2858 puts
  the logos and the star within 1 cm of the photo (see
  [Photo-matched comparisons](#photo-matched-comparisons)).
- Nose to side panel joint: the white line of the nose ends at the front
  end of the side panel's white line, and the purple band continues. The
  nose artwork has no line and no lower purple band behind that point.
  So each nose panel draws the side panel artwork under its own artwork
  (an `under` edit), where the side panel's anchor puts it. The side panel
  artwork sits 51 mm further rearward than the place where the two white
  lines meet, because the photo-matched view of IMG_2858 puts it there.
  So a second `under` copy at the meeting place fills the 51 mm between
  them. A third edit draws the side panel's line over the nose's purple
  for the first 230 mm. The two lines meet in position and
  width. Their angles differ by 7 deg, because the artwork draws the nose
  line at 10.5 deg and the side panel line at 3.2 deg. The photos show
  about the same angles (IMG_2858, IMG_2884).
- Nose sides: the artwork sits 48 mm higher than in the round 4 build.
  The names, the front star and the orange at the front then agree with the
  photo-matched view of IMG_2858 to 1 cm. The white line at the rear runs
  onto the shoulder (see the nose top bullet in [UV1](#uv1)).
- Nose sides and underside: the orange of the sides meets the orange of
  the underside at the lower corners, as in IMG_2861. The higher artwork
  leaves the lower front corners clear, so two orange rectangles under the
  artwork (`under` edits, in the artwork's orange `#cd5928`) fill them. In
  a front view the side stars are about 2 cm higher than in IMG_2861.
- Rear wing endplates: the outer artwork reaches the endplate edges (the
  `edges` fit). The names on the inside faces sit 30 mm from the bottom
  and rear edges, below the wing elements.

#### Livery approximations

- The nose and the side panels are laid flat at true size, but their
  positions come from the photos, not from the flat pattern. The other
  panels are flat or nearly flat, so they use a projection.
- The white swoosh at the top of each nose side is taller than the side
  of the model nose. Its top part falls on the nose top panel, which
  covers it.
- The silhouette fit gives an intersection over union of 0.26 to 0.53.
  A panel may sit some millimetres away from its place on the car.
- The numbers and the school name are drawn again with a local font. They
  are not the team's decal files.
- `RW_Panel_2.png`, `RW_Panel_4.png` (the longhorn) and the side wing
  artwork are not on the car. No photo shows clearly where the first two
  go, and the side wings did not run.

#### Livery checks in the game

On 2026-12-10 the car loaded in the game with the competition skin on
and no material errors. Every panel reads the right way round. The car numbers,
TEXAS and "@ORION ON STRAVA" are legible, and the layout matches the
competition photos from the front, the side, the rear and above. The
frame looks near black, as in the photos. The side wings still showed,
because the mesh was not built again yet.

Later on 2026-12-10, after the fixes from Gray's photo review, the skin
loaded again with no material errors. The game screenshots agree with
the Blender preview renders of the same UV1. The side wings no longer
show.

- The skin needs the flexbodies. A mod made with `--no-meshes` shows no
  car.
- With the game open, a new skin texture did not show until we deleted
  the cooked textures in `<userpath>/current/temp/vehicles/lhr_orion/`
  and spawned the car again.
- After you swap a DAE, refresh the cooked mesh as
  [Generate the mod](#generate-the-mod) says.

#### Photo-matched comparisons

A game screenshot and a photo agree only when the two cameras have the
same position, direction and lens. With a different camera, near parts
move against far parts. On 2026-12-10 this made the wheels look 6 to 9 cm
forward of the body in a side comparison. The meshes and the JBeam nodes
agree to 0.2 mm.

`photomatch/` puts the game camera where the photo's camera was. Run the
commands from `simulation/`.

1. Make a point file for the photo in `photomatch/points/`. Give the
   photo's file name, the EXIF focal length in mm, the sensor width in mm
   and the photo size in px.
2. Add at least 6 points. Spread them over the car and not on one plane.
   Each point is its pixel in the full photo and its position in the mesh
   frame, in m.
3. Solve the pose with
   `python -m beamng.photomatch solve <points.json> --out <pose.json>`.
   It prints the residual of each point. Check the points with the
   largest residuals again.
4. Spawn the car and hide the game's UI. Put the free camera at the pose
   with `python -m beamng.photomatch camera <pose.json>`. It prints the
   path of the game's screenshot.
5. Check the pose with
   `python -m beamng.photomatch overlay <points.json> <pose.json> <screenshot> <out.png>`.
   It marks the points in the screenshot. Each mark must be on its car
   feature.
6. Compare with
   `python -m beamng.photomatch blend <screenshot> <photo> <out.png>`. It
   crops the screenshot to the photo's frame. It writes the screenshot, a
   50 % blend and an edge overlay side by side.
7. To measure an offset, run
   `python -m beamng.photomatch shift <screenshot> <photo> <x0> <y0> <x1> <y1>`.
   It gives the distance in px from a patch of the screenshot to the same
   patch in the photo.

Say in each comparison how you matched the camera.

How it works, and its limits:

- The solver fits the camera rotation and position to the points with
  SciPy least squares. It starts from many positions around the car, so
  it needs no first guess. With `--free` it also fits the focal length
  and one radial distortion term. Use the EXIF focal length when the photo
  has one.
- The photos are not in git. They are with the other competition stills on
  SharePoint. A point file gives only the photo's name.
- The point positions come from the meshes of the Blender build
  (`mesh/blend/`). Use corners and centres, for example hub centres, wing
  endplate corners and the main hoop top. A silhouette point, for example
  a tyre top, moves with the view. It has about 1 cm of error.
- The game's field of view is vertical. A game screenshot is wider than a
  3:2 photo, so `blend` crops its centre.
- The game's vehicle position is the JBeam `ref` node, 0.92 m behind the
  front axle. It is not the mesh origin. `camera` reads the ref node from
  the mod's JBeam.
- The free camera does not go below a vertical field of view of about
  10 deg.

| Point file | View | Points | RMS error | Use |
| ---------- | ---- | ------ | --------- | --- |
| `IMG_2858.json` | Right side, 27 mm lens, 4.1 m away | 12 | 32 px of 5184 px, about 2 cm at the car | Side panels, nose sides |
| `IMG_2866.json` | Rear, 38 mm lens, 3.2 m from the rear wing | 14 | 39 px, about 1.5 cm | Rear wing |
| `IMG_2895.json` | Nose top from the front, 27 mm lens | 6 | 30 px | Nose stickers. The wings can be off by up to 2 cm |
| `IMG_2884.json` | Left nose close-up, 39 mm lens | 6 | 47 px | Not reliable. The nose was about 50 px off in the game |

Results on 2026-12-10, for the build of commit 3f1deb04 (round 4):

- Side, game screenshot: the side panel artwork is 2 to 4 cm forward of
  the photo, against the nose artwork and the body. Its height agrees to
  1 cm.
- Side, Blender render of the same UV1 from the solved camera, at the
  photo's full resolution: the side panel artwork is 5 cm forward and 4 cm
  low, and the nose artwork is 5 cm low. The render has no ride height or
  screenshot scale error, so it is the better measure. The next build
  moved the artwork to match it (see
  [Placement from the photos](#placement-from-the-photos)).
- Nose top: the strip, the Santander logo and the SAE box are within 1 cm
  of the photo.
- Rear: "@ORION ON STRAVA" was 3 cm too low. It is now 30 mm higher.
- The front of the game car may sit 4 to 6 cm lower than in the photo,
  against the rear. This changed by about 2 cm between two spawns.

#### Frame colour

The frame is powder coated in Prismatic Powders PMB-4253 Sable Purple.
The team picked it in a vote in Slack #general-group on 2026-01-22. The
part number is in #livery-committee-25-26 on 2026-01-23. Prismatic calls
it an ink dark purple metallic polyester with a high gloss finish, 85+
gloss units. Prismatic gives no colour values.

- `livery/frame_colour.json` holds sRGB (28, 28, 35). That is the mean in
  linear light of the panel in Prismatic's own swatch photo.
- Comp photo IMG_2854 shows the main hoop in sun at sRGB (28, 30, 38).
- The materials have no clear coat layer. So metallic 0.3 and roughness
  0.2 stand in for the clear top coat over the metal flake.
- The `frame` target in `mesh/blend/part_rules.json` holds the linear
  value. A test checks that it matches the JSON file. The next Blender
  build uses the new colour. Pranav's scene had linear (0.0037, 0.0015,
  0.0059), fully metallic, which reads more purple than the car.

### Parts from SOLIDWORKS exports

Some cockpit parts come from SOLIDWORKS exports of the comp car, not from
the render scene. `mesh/cad_parts.json` names each export, its transform
to the vehicle frame and the rules that put its bodies in mesh groups with
materials. `python -m beamng.mesh.cad` writes one part GLB for each group.
Run it from `simulation/`:

```text
python -m beamng.mesh.cad --source-dir <export folder> --out <scratch folder>/parts --source 25-BDY-1700-R3
```

The exports are team CAD. Keep them, and every file made from them, out
of git.

- The 3MF files have the component names and no colours. The VRML files
  have only default greys. So the materials come from the comp photos.
- 25-BDY-1700-R3 and 26-DYN-1110 are in the car frame, with no shift to
  positive space. The 26-DYN-1110 export matches computa's GLB within
  0.014 mm with no transform. The R3 export has no steering assembly, so
  that check uses 26-DYN-1110 from the same run.
- _26-BDY-1700-R2 is not in the car frame. Its 26-DYN-1100 steering
  assembly matches computa's at a shift of (-1.61377, -1.35768, -1.81145)
  m, with a median error of 0.011 mm.
- The Roll Hoop Light is in its part frame. A rotation and a shift put
  its 33 bodies on computa's within 0.008 mm. That is the same geometry
  as the light in the scene, so the cockpit keeps the scene's light and
  its LED colours. The `roll_hoop_light` source records the transform.
- A rule with a `cut` takes only the triangles of a body in front of a
  plane. The later rules get the rest of the body. The R3 e-stop is one
  body, so a cut 0.2692 m along the dash normal puts the red cap in the
  group `anim_estop`. The body has no vertices from 0.2678 m to 0.2706 m,
  the gap between the cap and the yellow base. A variant candidate lists
  such extra groups in `groups`.

#### Export again from SOLIDWORKS

`mesh/solidworks/` has the scripts that made the exports. They drive the
SOLIDWORKS session that is open on white-canyon through its COM
interface. Ask Gray for a new export. Do not run the scripts from an
agent.

1. Copy the scripts to C:\lhr-setup\sw on white-canyon.
2. In `batch.ps1`, set the output folder and the job list. Each job is a
   .SLDASM or .SLDPRT path in the SVN checkout.
3. Run `run_batch.ps1`. It starts `batch.ps1` as a scheduled task in the
   desktop session, waits for up to 25 min and prints `export.log`.
4. Copy the output folder to the machine that builds the mod.

- `SwTools.cs` opens each document read-only and silent, resolves the
  lightweight components and saves .3mf, .step and .wrl files. PowerShell
  late binding fails on the SOLIDWORKS type library, so the casts are in
  C#.
- `run_probe.ps1` and `probe.ps1` open one document from `job.txt` and
  list its components, the missing files and the suppressed parts. They
  also try the other export formats.
- `run_batch.ps1` also prints the free RAM and the state of the lsr-web
  virtual machine on white-canyon. Do not let an export starve that
  machine.

### Parts from the photos

`mesh/props.json` holds parts that no CAD source has. `mesh/props.py`
writes them to `props.glb`, and the blend run does this in each run. A
prop with a `part` goes to `props_<part>.glb` instead.
`python -m beamng.mesh.props --out <parts folder>` writes them alone. The
cockpit DAE holds the mesh `lhr_orion_props`, on the chassis nodes, and
one mesh for each part, on the nodes that `cockpit_meshes.json` gives it.

- A prop is a `box`, a `cable` (straight), a `ring`, a `tube` or a
  `strap`. A tube follows a smooth curve (Catmull-Rom) through its
  `points`, with `steps` segments between two points, and it can taper
  to `radius_end_m`. A strap is a flat band with its face toward
  `normal`. Its u coordinate runs from 0 to 1 along it.
- A material with a `texture` gets that picture from `TEXTURES` in
  `props.py`. `cad.write_glb` embeds it as a PNG, with the UVs of the
  props that use it.

- The brake light is a strip 0.22 m wide on the top rear frame member, as
  in comp photos IMG_2865 and IMG_2866. The lens is the lamp
  `lamp_brake_strip`, which the brake light lights. The strip sits on the
  tube, behind the two frame tabs at x = -1.495 m. Its bottom is 1.7 mm
  below the top of the tube (z = 0.3927 m), so no gap shows between them.
- The April scene has a 40 mm brake light board in the place of the strip.
  It stood 48 mm above the strip, and the comp photos do not show it. The
  rule `brake_light_board` drops it.
- Two steel tethers cross from the rear wing endplate brackets to the
  turnbuckles on the opposite top rear frame members (IMG_2876). The rule
  `rear_tethers` keeps the two turnbuckles, which the fasteners rule
  dropped for their McMaster number.
- A red ring marks the GLV master switch (LV) and an orange ring the TS
  master switch (TS) on the right face of the fuse box (IMG_2903). The
  rule `master_switches` keeps the two Hella switches, the MSD and the HV
  test jacks. They are under LV Connectors and HV Connectors, so the
  electrical rule dropped them.
- Each ring lies flat on the box face, 1 mm out from a plane fitted to
  ray hits round the switch. The flange of each switch stands 0.6 mm to
  0.9 mm out of that plane.
- Two glow blocks cover the green and the red LED strips of the TSSI
  board. They are larger than the strips on purpose (see Lights and RTD
  sequence).
- The CAD has the front wing tether cables (26-AER-2300-14), from an eye
  on each side of the nose to the outer endplate. IMG_2884 and IMG_2895
  show a carabiner and a turnbuckle on each cable. The props put the
  carabiner 0.14 m down the cable from the eye, and the turnbuckle from
  0.17 m to 0.26 m.
- The black telemetry antenna stands on a bracket on the outboard face of
  the right rear wing swan neck, about 0.12 m behind the main hoop
  (IMG_2858). It leans back 31 deg and is about 0.4 m long. Both numbers
  come from the scale of the fuse box in the photo.
- The 6-point harness lies 6 mm off the driver mesh, the autonomy
  model's `driver.glb`. The shoulder straps run from the harness bar on
  the main hoop (z = 0.555 m) over the shoulders, with a steel adjuster
  on each. The lap straps run from the lower frame rails through the
  sides of the seat. The anti-submarine straps run from the floor
  through the seat pan. The six straps meet at a cam-lock buckle on the
  belly.
- The straps are black webbing with a yellow label, as in IMG_2854. The
  label text is a pattern of bars, not the real brand text
  (`belt_pixels` in `props.py`).
- Orion has two front calipers (Brembo P2.34) on the uprights and one
  inboard rear caliper on the differential. It has no brakes at the rear
  corners. The brake lines follow that layout:
  - Steel hard lines, 4.8 mm across, leave the two master cylinders
    (Tilton 78-625). The front circuit splits at a tee on the floor. Its
    lines run along the inside of the lower frame rails and up the front
    hoop to a bulkhead fitting on each side. The rear circuit runs along
    the right lower rail and up the rear frame to a bulkhead fitting.
  - Braided hoses, 7.2 mm across, run from the bulkheads to the
    calipers. Each front hose crosses over the upper wishbone to the top
    of its caliper. The rear hose goes over the driven sprocket and down
    behind it to the inlet fitting (5487K47) of the rear caliper.
  - The hard lines and the rear hose are in `props.glb`, on the chassis.
    The front hoses have `"part": "brake_fl"` and `"brake_fr"`. The mesh
    of each binds to the groups of its upright and of the frame
    (`lhr_orion_body`). Each vertex follows its nearest nodes. So the
    caliper end moves with the upright, the frame end stays on the
    frame, and the hose bends between them with the suspension and the
    steering.
- Orange HV cables, 17 mm across, connect the connectors that the rule
  `hv_connectors` keeps:
  - One runs from the HV plug on the rear step of the accumulator back
    along its right side and up into the plug at the rear of the fuse box
    (IMG_2858).
  - One loops from the straight plug under the fuse box up to the DC
    input on top of the inverter (Cascadia CM200DZ).
  - Three phase cables, 15 mm across, run from the rear of the inverter
    down the left side to the terminals on the EMRAX 228 (IMG_2866,
    IMG_2882).
- The photos show only parts of the brake and HV routes. The rest of
  each route is our choice, clear of the parts. A script outside the repo
  pushed each centre line 2 mm clear of the built parts of the round 9
  build. Then it kept the fewest points that give the same curve to
  1 mm. To move a cable, edit its `points` and check the clearance in the
  game.

The R3 dash export has no lid. The tray 26-BDY-1700-01-R3 is open toward
the driver, and the lamps, the RTD switch and the e-stop stand 2 cm to 3 cm
in front of its sloped rim. `mesh/cad.py` adds a solid from the rim to
1 mm behind the display front, from the `covers` entry of the R3 source in
`cad_parts.json`. Comp photo IMG_2882 shows that closed box. Ask for an
export of the lid, then replace the solid.

### Frame graph

`generator/data/orion_frame.json` holds the tube graph of the Orion frame,
part 26-BDY-2100-01. It is the input for a space-frame chassis in the
JBeam. `mesh/frame_graph.py` makes it from computa's GLB of the SVN car.
The GLB stays outside the repo. Run this from `simulation/`:

```text
python -m beamng.mesh.frame_graph --glb <Orion_BeamNG.glb> --renders <folder>
```

The folder of the GLB must also hold computa's `source_provenance.json`
and `source_svn_revisions.csv`. The script writes the SVN revisions into
the file. `--renders` draws the graph over the frame mesh from the side,
the top and the front.

- The GLB keeps the vertices of each CAD face apart, so the script fits a
  cylinder to each face. Faces on one axis line with a radius of 12.7 mm
  are one round tube. Four corner faces with a radius of 2.36 mm are one
  square tube, 25.4 mm across. The wall comes from the bore, or from the
  inner corners of a square tube.
- A joint is where two tube axes pass within 20 mm of each other. Joints
  closer than 10 mm become one node. The script clusters the two sides of
  the car together, so a left node and its right node are mirror images.
  Some tubes at the rear and one diagonal of the front bulkhead are on
  one side only.
- Two straight pieces whose axes cross beyond both ends, at the same
  distance, are one bent tube. The file splits each bend into pieces of
  45 deg or less. Coped tubes at a joint can also meet this test. So a
  bend radius of less than two tube diameters counts as a joint. All 6
  bends in the frame have a radius of 82.6 mm.
- The file gives the suspension pickups of `vehicle.yml`, the mounts of
  the wings, the accumulator, the differential, the motor and the
  headrest, and the top of each hoop. Each mount names its nearest node
  and its nearest tube. The LiDAR goes on the node at the main hoop top.
- The pickups sit between frame tabs, about 30 mm from a tube
  centreline. So all of them are more than 15 mm from a node, and they
  have `"flag": true`.
- The SVN car has no seat, so the file has no seat mounts.
- The tests check that the graph is connected, that no two nodes are
  closer than 10 mm and that each pickup agrees with `vehicle.yml`. When a
  pickup moves in `vehicle.yml`, run the script again.

The graph has 54 nodes and 97 tubes, 30.8 m in total. At 7,850 kg/m3 the
tubes weigh 27.4 kg. That counts the coped ends twice. The whole CAD
part, tabs included, is 28.0 kg.

### Visual backlog

These visual items are still out of the model. Gray chose to track them
and not to build them now (2026-12-11). Each cost is our estimate of the
work, with one Blender build and one check in the game.

| Item | What it needs | Cost |
| ---- | ------------- | ---- |
| LV wire looms | No CAD source has them. Route each loom as a `tube` prop from the photos, with its connectors | 1 to 3 days or more, from how many looms show |
| Coolant hoses | Tube props from the radiator and the pumps to the motor and the inverter, from the photos | Half a day |
| Remaining fasteners | 629 fasteners stay dropped: 288 on the accumulator case, 142 on the fuse box, 113 in the thermals, 46 in the steering, 24 on the inverter, 8 on the headrest and 8 on the LV battery. Add their assemblies to the `inside` regex of `visible_fasteners` | 1 hour. About 1.6 million CAD triangles, so the other parts get coarser |
| Frame tab offsets | Eight frame tabs (`frame_tab_bodies` in `floating`) stand 5 mm to 11 mm off their tubes in the CAD. Ask for a corrected frame export, or move them in the build | 1 hour with a new export |
| Chain links that move, option A | Four chain props that turn by part of a link pitch and jump back, so the links seem to move. Each turns up to 55 deg | Half a day to 1 day |
| Chain links that move, option B | A texture of chain links on the chain UVs that scrolls with the chain speed. The material scroll works (see the round 8 checks in the game), but its speed is fixed, so a Lua controller must change the material speed | About 1 day |

## Cockpit

`generator/cockpit.py` makes the slot part `lhr_orion_cockpit`. It adds
the steering wheel, the dash screen, the roll hoop and brake lights and
the RTD (ready-to-drive) sequence. `cockpit.slots()` gives the slot row
for the main part. `cockpit.files()` gives the files of the part. The
cockpit meshes go in their own DAE, `lhr_orion_cockpit.dae`. The template
is `mesh/cockpit_meshes.json`.

### Steering wheel

- The Blender build puts the 2025 Longhorn wheel (25-BDY-1300-00, under
  26-DYN-1110) in its own mesh, `lhr_orion_steering_wheel`. The carbon
  plate, the black grips, the 4 toggle switches, the 2 push buttons and
  the Longhorn are in it. The Longhorn is white, as in comp photo
  IMG_2882. The scene has it in orange. The REGEN label is not in the CAD.
- The SOLIDWORKS export of 26-DYN-1110 has only the wedge, 3 studs and 3
  screws. 25-BDY-1300-00 is not in SVN at r10391. So the wheel comes from
  the scene.
- The wheel is a BeamNG `steering` prop. It turns about the column axis
  that computa's GLB gives: through (-0.322, 0, 0.508) m in the car frame
  (x forward, y left, z up), 42.2 deg from vertical. The quick disconnect
  and the column sheathes are on the same axis.
- A prop turns about the local z axis of a frame of 3 nodes. No chassis
  nodes are on the column, so the part adds 3 nodes of 0.05 kg on the
  column. Each node hangs on its 3 nearest carrier nodes with beams of
  20 kN/m. The part uses only carrier nodes with room in the stability
  budget. With the `frame` chassis, the nearest frame nodes are full.
  `test_cockpit_nodes_keep_the_car_inside_the_stability_rules` checks the
  node budget and the top frequency with both chassis variants.
- The node frame sets only the axes of the prop. `baseTranslationGlobal`
  puts the mesh on the pivot. Without it, BeamNG.drive 0.40.6 draws the
  wheel at the vehicle origin.
- The prop shows `electrics.values.steering`, the handwheel angle in
  degrees. The lock is the rack travel over the rack travel per turn,
  120.8 deg. At lock the road wheels turn 31.5 deg (29.4 deg inner,
  33.6 deg outer). So the handwheel turns 4.10 times the road wheel near
  centre and 3.83 times at lock. The steering arms turn the road wheels
  faster per rack millimetre near lock. 4.1 x 31.5 deg = 129 deg at lock
  does not agree with the rack. BobSim's steering is also linear in the
  rack.

### Driver camera

- The driver camera is at the eye of the driver model in pose B,
  (-0.795, 0, 0.80) m (`pose.eye_m` in `mesh/driver_meshes.json`). The
  field of view is 65 deg. Before the driver model, the eye was at
  (-0.83, 0, 0.80) m, in the 25-BDY-1200-07 head of computa's GLB.
- The game puts the driver camera on a node of its own, the `cam` node,
  and BeamNG 0.40.6 takes no offset for it in the JBeam. So the eye moves
  only with that node, and the move is a physics change. The camera
  mounts stay the same six nodes. The payload nodes move by up to 0.1 mm
  to keep the centre of mass. See [Physics check](#physics-check) for the
  abuse runs before and after.
- The eye is inside the helmet, and the helmet filled the view.
  `lua/ge/extensions/lhr_orion/driver_view.lua` hides the mannequin
  `lhr_orion_driver` and the head of the driver model,
  `lhr_orion_driver_head`, in the driver camera only. The arms and the
  hands of the driver model stay in view. It uses the per-view flag that
  the game uses for the head of its own seat occupants. The other cameras
  still show the driver. The RTD controller loads the extension.
- Six heavy nodes with spring room carry the camera. `camera_mounts` in
  `generator/build.py` takes the nodes of 1 kg or more behind the eye
  first, then the nearest others. The core variant uses `pay7`, `pay5`,
  `pay8`, `pay6`, `pay3` and `pay1`. The frame variant uses `f18l`,
  `f18r`, `pay7`, `pay5`, `pay8` and `pay6`. The main hoop nodes of the
  core variant weigh 0.1 kg and have no spring or damping room left.
- The camera node weighs 0.25 kg. At 0.5 kg on the eye point, the frame
  variant's payload box was 19 mm wide, below the 20 mm limit of
  `test_payload_box_stays_inside_the_frame`.
- Each camera beam has a spring of 20000 N/m. The damping is 0.2 times
  m / dt, shared by the six beams: 16.7 N s/m each. The stock 250 N s/m
  on the 0.25 kg node gave c dt / m = 3.0, above the limit of 0.4, and the
  car was unstable at spawn.
- Before computa's head, the camera was 0.45 m behind the front axle and
  0.85 m high. It rode on the six nearest carriers, and four of them were
  front payload nodes.
- `tests/test_beamng_camera.py` checks the eye, the mounts, the damping
  step and the names in the driver view extension, with both chassis
  variants. `tests/test_beamng_driver.py` checks that the eye is the eye
  of the driver model.

### Roll hoop and chase cameras

- The onboard camera `onboard.rollhoop` is the team's GoPro on top of the
  main hoop. A PnP fit of 7 car points in the parked frame of the 12/08
  COTA footage (GX010162 at 100 s) gives its pose. PnP
  (perspective-n-point) solves a camera pose from known 3D points and
  their pixels. The points are the 4 dash screen corners, the e-stop knob
  and the two front damper tops. The fit has 3.9 px RMS.
- Use a frame with the car at rest. HyperSmooth stabilises the image
  against the car's motion and lags in a turn. At 150 s the car turned
  right at 0.88 rad/s, and the image moved by about 190 px, about 7 deg.
  A fit of that frame gave 9.7 deg of yaw. The parked frame gives 0.1 deg.
- The GoPro is a HERO10 Black with the Linear lens. Its metadata gives a
  focal length of 1409 px at 2704 x 1520 px. With that focal length, the
  fit put the horizon 14% of the frame height too low in the game.
  HyperSmooth crops the frame. 1550 px, 1.1 times the metadata value,
  puts the horizon where the frame shows it, in the frames at 100 s and
  at 150 s. So the vertical field of view is 52 deg.
- The lens is at (-1.012, 0.035, 1.208) m in the vehicle frame. That is
  35 mm left of the centreline and 112 mm above the hoop top node `f21c`.
  The camera looks 21.5 deg down and straight ahead (0.1 deg), with
  1.8 deg of roll.
- The camera rides on `f21c` with an offset, so it adds no node and
  changes no physics. The game takes the look direction from two nodes
  and the up direction from a third. The closest triple of chassis nodes
  in both chassis variants is the frame tab `ufi_rl` (the upper front
  pickup of the rear left wishbone) to the frame node `f13l`, with the
  spring pickup tab `spr_fl` up. Its errors are 1.2 deg of pitch,
  1.1 deg of yaw and 0.3 deg of roll. All three are chassis nodes with
  stiff beams to the frame, not suspension nodes.
- The game puts "onboard." before the name of each `camerasInternal`
  row, so the row is `rollhoop`. A row with numbers for x, y and z gets
  a new node and beams. This row has none. Its node links go in an
  options row before it, because inline options must come after all the
  header columns.
- The fit assumes that the car was level on level ground. A slope of the
  car park adds about 1 deg of error. Part of the 1.8 deg of roll may be
  a cross slope where the car stood.
- On 2026-12-11 we compared six GoPro frames with `onboard.rollhoop`
  in the Drive day config, at matched speed, ax and ay: parked, a
  straight, a hard left and a hard right at about 10.5 m/s^2, braking at
  about -8 m/s^2 and throttle out of a corner. Parked, the game cockpit
  sits 15 px right of and 21 px above the GoPro cockpit in a 1280 x 720
  frame. That is 1.2 deg and 1.6 deg, about the error of the node triple.
  In the GoPro frames, HyperSmooth moves the cockpit by up to 97 px in the
  corners and under braking. In the game the cockpit does not move,
  because the game camera has no stabilisation.
- The three camera nodes stay fixed to the chassis. A drop of the car
  from 0.3 m turned the look direction by at most 0.09 deg and the up
  direction by 0.16 deg against the ref nodes. A hard turn and a stop
  turned them by 0.03 deg and 0.07 deg.
- The driver camera stays the first onboard camera.
- The `lhr_orion_rollhoop_camera` slot ("Roll Hoop Camera") holds the
  GoPro itself, the part `lhr_orion_gopro`. It is empty by default.
  `mesh/gopro.py` builds a low-poly HERO10 Black from `mesh/gopro.json`:
  the 71.8 x 50.8 x 33.6 mm body, the lens bezel and glass, the front
  screen, two mount fingers, a buckle, and a band clamp on the hoop tube
  with an arm to the buckle. It has 284 triangles. The lens is at the
  camera pose. The main mesh build writes `lhr_orion_gopro.dae` and
  `lhr_orion_gopro.materials.json`. The mount is not from CAD: SVN and
  computa's export have no GoPro mount.
- The GoPro is a flexbody on the `lhr_orion_body` group, which holds the
  hoop nodes in both chassis variants. It has no node and no mass. The
  real camera and mount weigh about 0.15 kg.
- On 2026-12-11 the game showed the GoPro on the hoop in Drive day and
  no GoPro in the default config. The roll hoop camera did not see the
  GoPro body.
- The orbit camera centres 0.3 m ahead of the ref node, 3.2 m away. The
  chase camera follows 3.0 m back, 18 deg down, with a 60 deg field of
  view. In the game it looks over the rear wing at the road ahead. At
  3.6 m and 10 deg down, the car was small in the view. At 2.8 m and
  14 deg, the wing hid the road.
- `tests/test_beamng_gopro.py` checks the GoPro's size, its mount, the
  slot and the configs. It also checks that no GoPro vertex is in the
  view of the roll hoop camera.
- `tests/test_beamng_camera.py` checks that the roll hoop camera adds no
  node, that it is within 1 cm, 1.5 deg of pitch, 1.5 deg of yaw and
  2 deg of the fitted pose, and that the orbit and chase targets sit near
  the middle of the car.

### Dash

- The dash is the variant group `dash` in `part_rules.json`. Each
  candidate has a part number. A `scene` candidate takes its parts from
  the scene. An `svn` candidate imports a GLB and drops the scene dash. A
  `cad` candidate names a source of `mesh/cad_parts.json`. It drops the
  scene dash, and `python -m beamng.mesh.cad` writes `dash.glb` and
  `dash_screen.glb` after the Blender build. `python -m beamng.mesh.blend
  run --dash <part number> --cad-dir <export folder>` selects one.
- The default is 25-BDY-1700-R3, the Dash Respin, from the SOLIDWORKS
  export of r10391. It went into the car on 2026-04-16, and comp photo
  IMG_2882 shows it: the e-stop is to the right of the display, and the
  IMD lamp is at its upper left. 26-BDY-1700-R2 in the April scene has the
  e-stop to the left of the display. `dash_candidates_vs_photo.png` in the
  test data shows the photo and both dashes from about the same view.
- The R3 dash keeps 149,000 of 517,000 triangles. The rules drop the HDMI
  board of the display and the DUI (driver user interface) board, which
  are inside the dash body.
- The screen is one quad on the active area of the RVT50 display, the
  DST body, 110.9 x 65.0 mm. The CAD puts the active area behind the
  glass. The build casts rays along the screen normal from a grid of 9 x 7
  points on the active area. It puts the quad 0.5 mm in front of the
  farthest hit on the dash glass. The RVT50 glass is not parallel to the
  active area: it is 0.1 mm to 2.9 mm in front of it.
- `extract.py closeup` renders close-ups of the scene from cameras in a
  JSON file. `--hide-chain` hides parts, for example the current dash when
  you render a candidate.

### Dash screen

The screen shows the real dash app, `apps/BEVO/dashd/frontend`, through a
BeamNG HTML texture of 800 x 480 px at 30 frames per second. The app is
not changed.

1. Run `npm ci` in `apps/BEVO/dashd/frontend`. It needs no install
   scripts, so `npm ci --ignore-scripts` is sufficient.
2. Run `python -m beamng.dash --build --out <mod>` from `simulation/`. It
   runs `npm run build` with `PUBLIC_URL=.`, copies the build into
   `<mod>/vehicles/lhr_orion/dash/` and adds the shim to `index.html`.
   Without `--build` it copies the last build. It writes the shim, the
   config and `index.html` with LF line ends. Before 2026-12-11 it wrote
   CRLF on Windows, which the browser accepts.

Never commit `node_modules` or the build. The frontend `.gitignore` keeps
both out of git.

- `dash/lhr_dash_shim.js` replaces `window.WebSocket` for the dashd URL
  only. The Lua controller `lua/vehicle/controller/lhr_orion_cockpit/dash.lua`
  sends one frame for each screen frame. A frame has the same keys as the
  dashd message, `{seq, can, mqtt, pacing}`. A value that the game does
  not have is null, as in dashd.
- Speed comes from the motor speed and power from the motor. The state of
  charge comes from the battery. The energy is the integral of the power.
  A lap ends when the car crosses a gate at the spawn point, with the
  same crossing test as dashd. The faults and the contactors come from
  the RTD controller.

### Lights and RTD sequence

`lua/vehicle/controller/lhr_orion_cockpit/rtd.lua` copies the HVC and VCU
firmware in lhre-2026 at b513a5a. `generator/cockpit_logic.py` is the
reference model. It has the firmware numbers and their source files. The
JBeam section `lhr_orion_rtd` holds the transitions, so the Lua and the
model use the same table.

1. LV on (ignition on). The HVC boots for 8 s.
2. TS switch on. After a 0.3 s debounce, precharge takes 5 s.
3. The car is in park. Press the brake to 30 psi or more, keep the
   throttle at 0 and turn on the RTD switch.
4. The car goes to drive. The buzzer sounds for 1.2 s at 991 Hz.

- Only drive has torque. Outside drive, the controller sets
  `electrics.values.throttleFactor` to 0. It never writes `torqueCoef`,
  because the VCU controller `lhr_orion_vcu` owns it.
- TS switch off or an open shutdown circuit goes to TS off. RTD switch
  off goes back to park.
- The TSSI (tractive system status indicator) is green with no BMS or IMD
  fault. With a fault, green goes off and red flashes at 2.5 Hz. The BMS
  and IMD dash lamps are steady. A fault latches until LV goes off.
- The brake light is on at 30 psi or more.
- The buzzer is a WAV that the generator writes: a 991 Hz square wave of
  1.2 s at 95 % of full scale. It is not a downloaded sound.
- In the arcade gearbox mode, the game holds the brake at 0.3 when the
  car stands still. That is 300 psi here, so the RTD switch works with no
  pedal. Do not press the brake pedal at a standstill: arcade mode makes
  it a reverse throttle, and the car stays in park.
- The lamps are `glowMap` entries on custom electrics values. The Blender
  build adds `_2s` to a double-sided material, so the glow map switches
  both names.
- The TSSI LED strips are 42 mm by 6 mm, so in daylight a lit strip does
  not show from outside the car. Glow blocks of 90 mm by 16 mm from
  `mesh/props.json` cover the strips on both faces of the TSSI board, and
  they switch with the strips. The outside lamps glow at 200000 nits, ten
  times a stock tail light, and the dash lamps at 20000 nits. Light props
  on the same electrics values draw the stock brake light lens flare at 6
  to 10 times its stock scale: green in front of the TSSI board, red
  behind it, and three along the brake light. This is on purpose and not
  like the car: Gray asked for lamps that show in full sun.
- The TSSI lights are point lights with a range of 0.4 m, because the
  TSSI must show from all sides. With a range of 2.5 m, the green light
  painted the whole car green. The brake light is three spot lights with
  a range of 1 m. In the game, an unrotated spot light shines toward +y of
  the BeamNG frame, which is the rear of the car.
- The config variable `$lhr_rtd_skip` set to 1 starts the car in drive.
  The `quick` config sets it for scripted runs.

| Key | Action |
| --- | ------ |
| Ctrl+F6 | TS switch on or off |
| Ctrl+F7 | RTD switch on or off |
| Ctrl+F8 | Emergency stop button |
| Ctrl+F9 | Inject an IMD fault |
| Ctrl+F10 | Inject a BMS fault |

### Moving parts

Some parts move with an electrics value. Each is a prop, like the steering
wheel. `mesh/cockpit_meshes.json` gives each one in `animations`: its
pivot, its node frame, its electrics value and its travel.

| Part | Electrics value | Travel |
| ---- | --------------- | ------ |
| Accelerator pedal | `throttle_input` | 18 deg about its shaft at full input |
| Brake pedal | `brake_input` | 8 deg about its shaft at full input |
| LV master switch key | `lhr_lv` | 90 deg from OFF to ON |
| TS master switch key | `lhr_ts_switch` (Ctrl+F6) | 90 deg from OFF to ON |
| E-stop cap | `lhr_estop` (Ctrl+F8) | 6 mm into the dash |
| Motor shaft and drive sprocket | `lhr_spin_motor` | The motor angle |
| Driven sprocket, differential, stub shafts and rear brake rotor | `lhr_spin_diff` | The mean angle of the rear wheels |
| Left and right half-shafts | `lhr_spin_left`, `lhr_spin_right` | The angle of each rear wheel |

- The Blender build puts each moving part in its own group, `anim_<name>`
  (rules `anim_*` in `part_rules.json`). The e-stop cap comes from the R3
  dash export (see Parts from SOLIDWORKS exports).
- A prop turns about the local z axis of a frame of 3 nodes. `frames` in
  `mesh/cockpit_meshes.json` gives one frame for each axis: the pedal
  shafts, the drivetrain, each half-shaft and the right face of the fuse
  box. The e-stop uses the frame of the steering wheel. Each frame adds 3
  nodes of 0.05 kg, which hang on carrier nodes as the steering wheel
  nodes do. `test_cockpit_nodes_keep_the_car_inside_the_stability_rules`
  checks both chassis variants with all frames.
- The converter writes each mesh about its own pivot, in the axes of its
  frame. `baseTranslationGlobal` puts it on the pivot.
- The e-stop slides. Its prop gives the slide in the vehicle frame
  (`translationGlobal`), and BeamNG converts it to the axes of the frame
  nodes.
- `lua/vehicle/controller/lhr_orion_cockpit/spin.lua` adds the angular
  speed of the motor and of each rear wheel over time. It writes each
  angle in degrees, from 0 to 360. A prop turns 1 deg for each unit.
- The keys are OFF in the CAD, with the paddle vertical. In IMG_2903, OFF
  is at the top and ON is toward the front of the car.
- Orion has one inboard rear brake rotor (26-DYN-2210). Its mount bolts
  to the differential, so the rule `anim_rear_rotor` puts the rotor, its
  mount, its buttons and their rings in `anim_diff`. The rear caliper
  stays on the frame. The front rotors are in the hub assemblies, so they
  turn with the wheels. The part 26-PTN-3100-01 (Rotor Side Mount) is the
  motor mount plate on the rotor side of the motor, not a brake part. It
  stays still.
- The chain geometry does not move. Its links are 15.9 mm apart. At 60
  frames per second, a chain speed above about 0.5 m/s moves the chain
  more than half a link in each frame. A moving chain then looks still or
  runs backward, as wheels do in a film. The car is at about 0.9 m/s then.
- So the chain shows motion blur instead. The rule `chain` puts the 52
  links in the cockpit mesh `lhr_orion_chain`, with the materials
  `chain_inner` (steel) and `chain_outer` (brass). `spin.lua` sets
  `lhr_chain_blur` to 1 when the rear wheels roll faster than 1.0 m/s,
  and to 0 below 0.8 m/s. The two limits stop the chain from flickering.
  The glow map then swaps both chain materials for `chain_blur`.
- An even band in place of the links did not read as motion (Gray's drive
  of the round 7 build). So `chain_blur` has a texture,
  `lhr_orion_chain_blur.color.png`: dark streaks along the chain, with
  bright lines where the pin heads and plate edges catch the light. The
  cockpit generator draws it (`chain_blur_pixels`).
- The streaks must run along the chain round both sprockets. So the
  converter gives the chain mesh its own UVs (`"uvs": "chain"` in
  `mesh/cockpit_meshes.json`, `mesh/chain.py`): u is the distance along
  the chain and v the height across the link plates. `chain` in the same
  file gives the two pitch circles, fitted to the link centres of the CAD
  chain. The fitted chain is 0.83 m long, 52 links of 5/8 in. The texture
  repeats 4 times round the chain, with no seam.

### Cockpit approximations

| Item | Model | Car |
| ---- | ----- | --- |
| Brake pressure | Brake input times 1000 psi, an assumption | Pressure sensor |
| Temperatures on the dash | The air temperature | Cell, motor, inverter and coolant sensors |
| Cell voltage | Linear in the state of charge, 2.8 V to 4.2 V | BMS |
| BMS and IMD lamps | On the R3 dash, the upper left lamp is IMD, from the label in IMG_2882, and the lower right lamp is BMS | The CAD does not name them |
| TSSI colours | Green LEDs on the front face and red ones on the rear face, from the scene's roll hoop light | The SOLIDWORKS export has no LED colours |
| Dash colours | Black body, red e-stop cap, yellow e-stop base, metal switch, from IMG_2882 | The exports have only default greys |
| Pedal travel | 18 deg for the accelerator and 8 deg for the brake, assumptions | Not measured |
| E-stop travel | 6 mm, an assumption | Not measured |
| Chain | Still. Above 1.0 m/s, a texture of streaks along the chain | Moves with the sprockets |
| Seat belts | Over the driver model, or over the mannequin, with a pattern for the label text | The team's harness on the real driver |
| Brake lines and HV cables | From the photos where they show, else a route of our choice clear of the parts | Not measured |

### Checks in the game

On 2026-12-10 in BeamNG.drive 0.40.6, with `gridmap_v2`:

- The car rested at the level spawn point with and without the cockpit
  part. It had no damage and no instability.
- With the throttle at 0.4 for 3 s, the car did not move in TS off or in
  park. In drive it reached 3.5 m/s.
- The sequence went TS off, precharge, park, drive. An IMD fault turned
  the TSSI green off and flashed the red.
- The screen showed the dash app with "SYSTEM OK", then "IMD" in the
  active faults.
- The wheel turned about the column, 120 deg at full steering input.

Later on 2026-12-10, with the R3 dash, the competition skin and
`smallgrid`:

- The R3 dash showed the dash app on the RVT50 display. The e-stop is to
  the right of the display, as in IMG_2882.
- An IMD fault lit the IMD lamp at the upper left of the display. The red
  TSSI LEDs on the rear face of the roll hoop light came on.
- `python -m beamng.thumbnails` wrote a tile for each of the 5 configs.
  "Plain carbon" has no skin, and "Unveiling" has the side wings.
- A 2-triangle placeholder plane of the render scene, `Plane.001`, covered
  the top of the screen. The Blender build now excludes it.

In round 6 on 2026-12-10, with `gridmap_v2` at noon:

- Both chassis variants rested at the spawn point with no damage, with the
  camera at the eye on its heavy-node mounts.
- The driver camera showed the closed dash, the wheel and the road, with
  the driver hidden. The free camera still showed the driver.
- The green TSSI glowed from the front at 6 m. With an IMD fault, the red
  TSSI flashed from the rear. The brake light strip glowed from the rear,
  and the tethers and the master switch rings showed.
- In a slalom at 7.7 m/s, with a 1 Hz sine steer of 0.25, the camera node
  moved 0.18 mm RMS in the core variant and 1.4 mm RMS in the frame
  variant, about the ref frame. The front payload nodes moved 0.02 mm and
  1.1 mm. So the camera mounts do not make the view shake.
- The RTD controller went to drive and played its buzzer source for
  1.2 s. With its window in the background, the game played no sound at
  all, not even a stock UI sound, so no one heard the buzzer yet.

In round 7 on 2026-12-10, with `smallgrid` and the game UI hidden:

- The brake light strip sat on the top rear frame member. Before, it
  floated 48 mm above it. The master switch rings lay flat on the fuse
  box. Before, they were 39 mm out, at the end of the switch stems.
- The tire sidewalls, the bends of the front hoop at the dash and the top
  of the main hoop were smooth. The slivers and the dark specks on the
  side panels were gone.
- The LV key turned 90 deg with LV and the TS key with Ctrl+F6, from the
  vertical OFF position to ON. The e-stop cap sank into its yellow base
  on Ctrl+F8. Full throttle and full brake input turned the top of each
  pedal forward.
- When the car rolled forward, the spin angles grew: the rear wheels at
  7.5 rad/s, the motor at 24.9 rad/s. In reverse they fell.
- At rest, the axle nodes were within 1 mm of their design positions
  along x, relative to `ref`.
- The core and frame variants rested with the 15 new frame nodes. On the
  frame variant, the new nodes moved by up to 0.09 m/s, as the nodes of
  the frame itself did.
- Without the 40 mm board, the strip on the tube is the only brake light
  at the rear.
- The chain showed its steel and brass links up to 1 m/s. Under throttle,
  the blurred material came on between 0.79 m/s and 1.16 m/s of car
  speed. The rear wheels slip a little, so it can come on below 1.0 m/s.
  When the car coasted, it went off between 0.92 m/s and 0.71 m/s.
- Round 8 (2026-12-11), against the round 7 build: the rear wing stays,
  the front control arms and the rear links met their brackets through
  their rod ends. Before, they ended 4 mm to 18 mm short.
- At 1.6 m/s to 3 m/s, the rear rotor turned with the diff between two
  frames 0.15 s apart. Before, it stood still. The rear caliper stayed
  still.
- Above 1 m/s, the chain showed dark streaks along its run. Before, it
  was an even gold band that looked like a still chain.
- A test in the test folder gave the chain blur material a texture
  scroll (`"animFlags": 1`, `scrollDir`, `scrollSpeed`). The streaks
  moved between frames, so material version 1.5 supports it. The mod does
  not use it: the scroll speed does not follow the car, and its direction
  was not checked.
- Round 9 (2026-12-11), against the round 8 build: the harness lay on
  the driver with its yellow labels, and the orange HV cables, the
  connectors under the fuse box, the antenna and the front tether
  hardware showed. The phase cables and the rear hose are mostly hidden
  behind the dampers, the frame and the driven sprocket.
- At full lock to each side, the front hoses stayed on their calipers
  and bent smoothly between the caliper and the front hoop.
- The car rested, then drove to 8.7 m/s, with no error in the game log.

Not checked yet: the sound of the buzzer.

On a newly loaded `gridmap_v2`, the MCP `spawn` tool puts the car at the
camera, about 1 m above the origin. The ground there is at 100 m, so the
car is under the level and falls with no damage. Move it to the
`spawn_middle` spawn sphere.

## Driver

`generator/driver.py` makes the slot `lhr_orion_driver` ("Driver") in the
cockpit part. It has two parts:

| Part | What it shows | Default |
| ---- | ------------- | ------- |
| `lhr_orion_driver_suit` | The driver model: a seated driver in the team race suit, hands on the wheel, arms that follow the wheel and a head that leans in corners | When the mod has the driver model's meshes |
| `lhr_orion_driver_mannequin` | The autonomy model's driver, still, as before the slot | When it does not |

With the slot empty, the seat is empty. The generator picks the default
with `driver.in_mod`, as it picks the default paint. A default part whose
meshes are not in the mod shows errors in the game.

The driver adds no node, no beam and no mass. The 65 kg driver stays in
the payload nodes with each of the three choices. The body and the seat
insert are one flexbody on the chassis. The head, the arms and the hands
are props on the node frame of the steering wheel (`lhr_sw_ref`,
`lhr_sw_x`, `lhr_sw_y`).

### Driver meshes

The driver model is built in Blender outside the repo, as the render
scene is. The build is a MakeHuman figure, posed and dressed, with a
helmet (see [Driver credits](#driver-credits)). It writes one GLB with one
scene node for each piece: body, seat insert, head, upper arms, forearms
and hands. Each node gives its pivot in its extras (`lhr_point`).
`mesh/driver_meshes.json` lists the pieces, their pivots and pose B, the
pose of the driver in the seat.

```bash
python -m beamng.mesh driver --driver-glb <driver GLB> --out <mod>
python -m beamng.generator --out <mod>
```

- `--driver-glb` defaults to the environment variable `LHR_DRIVER_GLB`.
  The GLB and its textures are not in the repo. Do not commit them. The
  current GLB is `driver_v3_7.glb` (2026-12-21). Gray has it.
- The DAE is `lhr_orion_driver.dae`, with 8 meshes, about 71,000
  triangles and 15 materials. With its textures it is about 35 MB in the
  mod.
- The converter reads the glTF PBR maps when the spec has `"pbr": true`.
  BeamNG takes roughness, metallic and ambient occlusion as separate grey
  maps (`roughnessMap`, `metallicMap`, `ambientOcclusionMap`). So the
  converter splits the glTF metallic-roughness map (roughness in G,
  metallic in B) and the occlusion map (R) by channel. A channel with one
  value becomes a factor and no map.
- The normal maps are OpenGL maps (+Y up), as BeamNG reads them. The
  converter does not flip them. It cuts 16-bit maps to 8 bits, as the
  stock textures are. Materials that use the same tiling normal map share
  one file.
- The materials are single-sided or double-sided as the GLB says. The
  GLB winds the HANS, its pad and the tethers outward and gives them
  single-sided materials. A double-sided HANS showed speckles in an
  earlier GLB.
- A material with the glTF `alphaMode` `BLEND`, such as a see-through
  visor, becomes sorted glass, as the stock vehicle glass is
  (`etk800_glass`). It is `translucent` with the `PreMulAlpha` blend, so
  its reflections keep full strength. It casts no shadow. Its opacity is
  the alpha of its base colour (`opacityFactor`). Wind its faces outward
  and give it a single-sided material, so the game sorts one layer.
- The converter checks each pivot of the spec against the `lhr_point` of
  its GLB node, to 2 mm. A pivot that does not agree turns the mesh about
  the wrong point.

### Arms

The upper arms, the forearms and the hands are props that the Lua
controller `lua/vehicle/controller/lhr_orion_cockpit/driver.lua` moves in
each frame. It sets the rotation and the translation of each prop from a
table, and sets its value to 1. `generator/driver_pose.py` solves the
table for each 2 deg of the handwheel, from lock to lock, and the
generator writes it in the part. The car is not changed: no node, no beam
and no hydro.

**Grip.** Each fist holds the outer bar of its C grip, at about 9 o'clock
and 3 o'clock. The bar goes through the fist from the little finger to
the index finger. The fist is rolled 5 deg about the bar and turned 20 deg
across it, so the bar lies across the palm. `pose.arms.<side>.grip` in
`mesh/driver_meshes.json` gives the bar centre and axis in wheel axes, and
the fist's hole and axes in the GLB.

| | Grip point | Hold |
| - | ---------- | ---- |
| Before (v3.2) | (-0.326, ±0.089, 0.511) m, the middle of the C | Forearm along the bar, like a joystick |
| Now (v3.3) | The outer bar centre, 0.107 m each side of the column | Bar across the palm, a power grip |

The old grip point was 18 mm inside the bar. A wheel turn became a wrist
bend to the side, and at 120 deg the wrist went 64 mm into the lap.

**Solver.** At each handwheel angle the solver picks three angles:

1. The elbow angle about the line from the shoulder to the wrist.
2. The turn of the fist on its grip about the column axis, up to 30 deg.
   A larger turn makes the fist look off its bar.
3. The roll of the fist about the bar, up to 90 deg. The bar is round, so
   the fist stays on it. A larger roll needs more than the forearm's
   85 deg of twist.

The arm is a two-bone chain with fixed bone lengths. The elbow starts
from the pole of the modelled pose, out and down. The forearm takes the
pronation, up to 85 deg. The wrist takes only flexion, up to 65 deg, and
deviation, up to 30 deg, in an ellipse. The shoulder moves at most 1 mm,
because the shoulder ball covers the torso's arm hole with 2 mm to spare.
The cost adds these terms:

- The wrist bend, and the bend past the ellipse.
- The depth of the arm in the body and the cockpit wall, less what the
  model hides (see below).
- Twist that the forearm cannot take, with a large weight.
- The fist's turn and roll on its grip.
- An elbow higher than 150 mm under the shoulder.
- The change from the step before.

`pose.body` gives the stand-ins for the body and the cockpit:

- A capsule for each thigh.
- 48 spheres on each side for the torso and the seat insert. They are a
  fit to the meshes, with each radius 20 mm less. So a sleeve can press up
  to 20 mm into the torso. The torso hides that overlap.
- The cockpit wall: the distance from the centre line to the first car
  surface, on a 20 mm by 10 mm grid in x and z. Above the rim the grid
  keeps the rim value, so an elbow cannot go out over the rim.
- How far past the wall the arm can go: 25 mm forward of x = -0.60 m and
  below z = 0.44 m, and 0 elsewhere. There the sidepod skin hides the
  overlap from outside, and the arm hides it from above. The grid
  interpolates, so the 25 mm falls to 0 over one grid step. Behind
  x = -0.60 m the seat side leaves a slot to the rear, through which a
  rear camera sees the space behind it.

The cockpit is too narrow for the driver model's elbows. Between the
torso (0.13 m to 0.15 m from the centre line) and the seat side
(0.235 m), 0.10 m is left for an elbow 0.108 m across. A search over every
elbow angle, shoulder offsets of 40 mm and fist rolls of 60 deg found no
pose with the elbow 50 mm under the shoulder and less than 25 mm of
overlap at 0 deg. Arms of 85 % size fit only to 30 deg. The real driver's
elbows sit low beside the torso, against the side structure, in the
onboard video (GX010162, 2026-12-08). So the solver puts them there, and
the overlap goes where the model hides it.

`ARM_LIMITS` in `generator/driver.py` holds the limits and the weights. A
coarse search finds the rest pose. Then the search walks out from 0 deg to
each lock. Each angle moves at most 6 deg in one 2 deg step, so the arm
does not jump. The two GLB arms differ by a few mm. That was enough to
send the solver to a different pose on each side, up to 14 deg apart near
96 deg. So the generator solves the left arm, and the right arm takes the
mirror: its three angles at -θ are the left arm's at θ, negated.

**Joints.** The tables keep the two pivots of each joint together. A
test checks the gap at every 0.5 deg against the margins in
`pose.arms.<side>.joints`: the radius less the rim reach of the v3.3
joint balls, 2 mm. The meshes since v3.5 close each joint in another way,
shaped for the poses that the solver makes:

| Joint | How it stays closed |
| ----- | ------------------- |
| Shoulder | The top of the upper arm is round about the shoulder pivot, under a cap on the torso |
| Elbow | The upper sleeve bends round the elbow into a cuff over the forearm. The round top of the forearm, about the elbow pivot, stays inside the cuff over the elbow range |
| Wrist | The gauntlet on the forearm reaches past the wrist pivot. A plug on the glove, about the wrist pivot, fills its throat |

The v3.7 GLB comes from the v3.2 GLB through build scripts outside the
repo, as the other driver meshes do. It keeps the node names, the pivots
and the extras of v3.2, so the spec does not change:

- New arm and hand meshes (v3.5). The glove is a MakeHuman hand with the
  fingers closed round a 25 mm bar and the thumb over it.
- New textures (v3.6). The sleeves have the orange and white of the torso
  and its 9 cm diamond quilting, with seams and folds in the normal map.
  The gloves are charcoal knit with a suede palm and orange stitching.
- The arm pieces use a copy of the suit material with no baked occlusion
  map, `driver_suit_arm_v3`. The suit's map was baked with the arms still,
  and on a moving arm it painted the old elbow crease black.
- A see-through visor (v3.7). The visor is light smoked glass. Under it
  are a dark lining and a plain head with a face texture. They are part
  of the helmet mesh, so they lean with the head and the driver camera
  hides them.

The table holds a quaternion and a translation for each prop. The Lua
interpolates the rows and makes the Euler angles. It reads the steering
hydro, as `hydros.updateGFX` does after the controllers.

How BeamNG 0.40.6 moves a prop, measured in the game with
`getLiveTransformWorld` (2026-12-20):

- The mesh axes come from the node frame: x along `idX - idRef`, z along
  `idY - idRef` and y as z cross x.
- `rotation` (x, y, z) in radians turns the mesh about its pivot by
  Ry(y) Rz(z) Rx(x) in the mesh axes.
- `translation` (x, y, z) moves it by x times `idX - idRef`, y times
  `idY - idRef` and z times their unit normal. The steering wheel frame
  nodes are 0.1 m apart, so x and y are in units of 0.1 m.

In the game on 2026-12-21, at 7 handwheel angles from -90 deg to 90 deg,
the joint centres of neighbouring pieces met within 0.1 mm. Each prop
turned within 0.13 deg of the reference model.

What is left, from the solver and a mesh check of the v3.6 meshes.
Positive angles turn left. The upper hand is the one that goes over the
top of the wheel, the right hand in a left turn. The two sides mirror. The
ellipse value comes from the solver. It is 0 inside the wrist's range and
1 at twice its range. The depths come from the mesh check: the deepest
point of the arm meshes in the body and the seat insert, and past the
cockpit wall. The upper arm's first 0.14 m from the shoulder is left out,
because the shoulder ball covers it.

| Handwheel | Upper hand: wrist ellipse | Lower hand: wrist ellipse | Upper arms in the torso side and seat insert | Arms past the cockpit wall | Lower forearm and hand in the lap |
| --------- | ------------------------- | ------------------------- | -------------------------------------------- | -------------------------- | --------------------------------- |
| 0 deg | 0.12 | 0.12 | 35 mm | 14 mm | 14 mm |
| 10 deg | 0.32 | 0.16 | 35 mm | 17 mm | 17 mm |
| 20 deg | 0.34 | 0.03 | 36 mm | 26 mm | 16 mm |
| 30 deg | 0.49 | 0.06 | 35 mm | 17 mm | 16 mm |
| 40 deg | 0.59 | 0.11 | 35 mm | 22 mm | 23 mm |
| 60 deg | 0.44 | 0.23 | 34 mm | 29 mm | 30 mm |
| 90 deg | 0.02 | 0.17 | 32 mm | 55 mm | 66 mm |
| 120 deg | 0 | 1.57 | 54 mm | 0 | 92 mm |

The spheres are 20 mm smaller than the fit and miss up to 43 mm of the
torso, so the mesh check finds more depth in the torso than the solver
does. The torso and the seat insert hide that depth: the sleeve shows as
pressed against the side of the suit.

A visibility check posed the v3.6 meshes at 9 angles from -120 deg to
120 deg in the full car (Blender, 800 x 450 px). It coloured each arm
triangle past the cockpit wall, cut 16 times finer, and counted the
pixels that show in 29 views: the chase camera, 8 orbit views at 3.6 m, a
3/4 front and a 3/4 rear view each side, each side, the top, the roll hoop
camera, the driver camera and 3 close views from the nose.

- The roll hoop camera, the driver camera, the side views, the 3/4 front
  views and 5 of the 8 orbit views showed 0 px at every angle. The chase
  camera showed 9 px at 90 deg.
- The 2 orbit views from behind each side and the 3/4 rear views showed
  up to 200 px at 60 deg to 90 deg. There the elbow is in the slot
  between the seat side and the frame, and these views look into that
  slot. It shows as an elbow in a gap, with no cut line.
- The close views from the nose showed up to 198 px, most at 60 deg to
  90 deg, where the forearm passes the rim. The top view showed up to
  56 px.

These limits are left:

- The cockpit is too narrow for the elbows (see Solver). The overlap is
  where the model hides it, but from the top a seam shows where each
  elbow presses into the torso side.
- The upper hand's wrist bends past its range by up to 0.59 at 30 deg to
  60 deg. The walk from 0 deg holds the fist turn at its 30 deg limit and
  the roll at 16 deg to 37 deg. A pose with a 70 deg roll bends the wrist
  less, but the walk does not reach it.
- The lower hand comes down to the bottom of the wheel, where the bar is
  22 mm over the thigh. With a fist that stays on the bar and an elbow at
  least 80 mm under the shoulder, no pose has less than 40 mm of arm in
  the lap at 90 deg, or less than 70 mm at 120 deg. A real driver changes
  grip there.

We also tried plain props on the steering value, with a fixed axis and
gain for each arm piece. The best fit to the solver over 30 deg each way
opened the elbow joint by 33 mm at 30 deg. A fit over 60 deg opened the
elbow by up to 148 mm. So the mod uses the controller.

### Head

The head is a prop that turns about the neck. The Lua controller leans
it out of a corner and turns it to look into the corner:

- Roll: 0.8 deg for each m/s^2 of lateral acceleration, to 12 deg.
- Yaw: 12 deg for each rad/s of yaw rate, to 15 deg.
- Both use the yaw rate. The lateral acceleration is the yaw rate times
  the speed, as in a steady turn. Both pass a first-order filter of
  0.3 s and a soft limit (tanh), so the head lags the car and does not
  hit a stop.
- The gains are our choice, tuned by eye in the game.

In the preview drive (2026-12-20), the head turned up to 8 deg into a
hairpin at 3.6 m/s and leaned up to 2 deg out of it. In a slalom at
10 m/s with up to 25 deg of handwheel, it leaned up to 2.5 deg and turned
up to 3.6 deg.

### Harness

Each driver part has its own seat harness, in its own cockpit mesh:

| Driver part | Harness mesh | Props in `mesh/props.json` |
| ----------- | ------------ | -------------------------- |
| `lhr_orion_driver_suit` | `lhr_orion_harness` | `part: harness` |
| `lhr_orion_driver_mannequin` | `lhr_orion_harness_mannequin` | `part: harness_mannequin`, ids ending in `_mannequin` |

- The harness of the driver model lies over the suit, the HANS and the
  arms. The underside of the webbing is 3 mm over them. The mesh check of
  the driver build found no strap through the driver. The anchors on the
  car are the same. The buckle is 75 mm further out than on the mannequin.
  The shoulder straps go over the top of the HANS arms.
- The harness of the mannequin is the harness from before the driver
  slot. The old harness went through the HANS of the driver model and was
  up to 96 mm inside its suit.
- With the slot empty there is no harness.
- `mesh/cockpit_meshes.json` gives each harness mesh with `driver`. The
  cockpit part leaves those meshes out, and the driver part shows its
  own. After you change the harness, build the cockpit meshes again.

### Driver credits

The generator writes `vehicles/lhr_orion/lhr_orion_driver_CREDITS.txt`
into every mod, from `credits` in `mesh/driver_meshes.json`:

- The helmet is based on "F1 Helmet ZhouGuanyu 24" by Miopass on
  Sketchfab, under CC BY 4.0. CC BY 4.0 asks for the credit wherever the
  helmet goes, with the changes. The file says both.
- The body, the gloves and the boots come from the MakeHuman base mesh,
  targets and system assets, CC0 1.0.
- The knit normal map of the balaclava is ambientCG's Fabric070, CC0 1.0.
- The Axcel marks on the suit are trademarks of Axcel Sports. They are on
  the suit because they are on the team's real suit.

The Blender build used MPFB 2, a GPL-3.0 Blender add-on, to make the
MakeHuman figure. Its output is CC0 asset data. The repo has no MPFB code
and no build script of the driver. The repo reads only the GLB that the
build writes. That is the same line as for the render scene in
`mesh/blend/`.

### Physics check

The eye move of the [Driver camera](#driver-camera) is the only physics
change. On 2026-12-20 we ran the 22 [abuse runs](#abuse-runs) on
BeamNG.tech 0.40.6, in stepped mode with no GPU, with `--no-meshes`. We
ran main at 766b0fd2 and this change. As a noise check, we ran main again
with `--settle-s 0.52` in place of 0.5 s, a 20 ms shift of the start.

| Result | Main | This change | Main, start 20 ms later |
| ------ | ---: | ---: | ---: |
| Runs that pass | 8 of 22 | 7 of 22 | 6 of 22 |
| Instability events | 0 | 0 | 0 |
| Median change from main: front steer max, shake max, wheel lift max | 0 | 0.15 deg, 0.15 deg, 0.2 mm | 0.10 deg, 0.40 deg, 0.3 mm |

- A run in stepped mode gives the same CSV to the byte each time. So the
  noise here is how much a small change moves a result.
- Four runs change between main and this change, and they change the
  same way with the 20 ms shift. The two power corners at 22 m/s fail on
  the yaw swing, 0.04 rad/s one cycle after 0.08 rad/s, against the 30%
  limit. The tightening turn at 22 m/s fails on 2.9 deg of shake against
  2 deg. The gamepad corner at 10 m/s with full trigger passes.
- One run changes with this change only: the lock step at 22 m/s with
  full throttle on keys passes, with 1.3 deg of shake against 13.7 deg.
- The full brake runs with steer are the most sensitive. Their heading
  at the end moves by up to 18 deg with this change and up to 8 deg with
  the 20 ms shift. They fail on main too.

### Driver checks in the game

On 2026-12-21, in BeamNG.tech 0.40.6 on `gridmap_v2`, with the Drive day
12/08 config:

- With the v3.6 GLB, the handwheel went from -120.8 deg to 120.8 deg, the
  full steering input each way, with the car parked. The hands stayed on
  the grips. In a slalom at 8.2 m/s with up to 42 deg of handwheel, the
  arms followed the wheel.
- With the v3.4 GLB, the roll hoop camera `onboard.rollhoop`, compared
  with 6 frames of the onboard video (GX010162 from 125 s to 168 s, with
  the handwheel at about -90 deg, -45 deg, 0, 45 deg, 60 deg and 90 deg):
  in both, the elbows do not show, the forearms rise steeply from below
  near the cockpit sides, and the upper hand is near the top of the
  wheel. v3.6 has the same arm poses.
- The driver camera showed the arms and the hands on the wheel, with no
  helmet in the view. At full lock the upper forearm covers about a
  quarter of the driver camera's view.
- The head leaned and turned in a slalom and in a hairpin.
- The harness lay on the driver model. The mannequin had its own harness,
  and the empty seat had none.
- The game log showed no error for the driver parts.

HyperSmooth shifts the onboard image in a turn, so each pair was aligned
on the nose. The comparison sheet and the videos are not in the repo.

## Drivetrain sound

The part `lhr_orion_sound` (slot "Drivetrain sound", on by default) gives
the car the sound of Orion from the team's GoPro clip GX010162 of the
12/08 COTA test day. `generator/sound.py` builds it, and
`lua/vehicle/controller/lhr_orion/sound.lua` plays it. With the part on,
the stock electric motor sound is silent. With the slot empty, the car
has the stock sound.

The clip's audio was synced to the car's telemetry (see
[Pitch on the real car](#pitch-on-the-real-car)). It has three sources:

| Source | What the clip shows | How the part makes it |
| --- | --- | --- |
| Chain whine | Orders 13, 26 and 39 of motor speed, from the 13-tooth drive sprocket. Orders 26 and 39 are 9.5 dB and 13.3 dB below order 13. No motor electrical order shows | A synthesized 1.2 s loop at 2000 rpm. The pitch follows motor speed. It fades in from 150 to 600 rpm |
| Pumps and fans | A tone series on 914 Hz, to its 7th harmonic. It spins up after ready to drive | A 1.5 s loop cut from the parked car, `sound/orion_1208/pumps.wav` |
| Torque hiss | Broadband noise at 2.5 to 8 kHz that torque adds, strongest at 3 to 4 kHz. It does not change with motor speed | A synthesized 1 s loop with the measured spectrum. While the car rolls, it is 5.2 dB below full at zero torque. Its power rises as 1 - exp(-(torque - 5 N m) / 30 N m) above 5 N m of drive torque. It is silent at rest |

- The levels between the loops come from the clip at 1200 to 1800 rpm.
  At full torque, the hiss is 7 dB above order 13, and the pump lines
  are 6 dB below it.
- `GAME_GAIN_DB` (16 dB) sets the level of the part in the game mix. In
  BeamNG.drive 0.38 a source volume above 1 amplifies the source. With
  this gain, at the driver camera, a full-throttle pull plays at about
  -35 dB FS, and the stock electric motor sound plays at -28 to
  -31 dB FS. The parked pumps play at about -59 dB FS.
- A source that starts to play at volume 0 stays silent in BeamNG.drive
  0.38. So the controller starts each source when its volume first rises
  above 0, and stops it at 0, as the RTD buzzer does.
- Telemetry shows that TS was active for the whole parked part of the
  clip. The pumps start at ready to drive, not at TS active. The buzzer
  starts at 106.85 s. The pump tones start to rise about 1.4 s later, and
  they reach 95% of their speed about 1.9 s after that. The part does the
  same with the cockpit's drive state, `lhr_drive`. The pump pitch and
  level follow a first-order rise with a 0.65 s time constant. The 1.5 s
  coast-down after drive is off is an assumption.
- The whine and the hiss are synthesized, because the clip has wind noise
  under them and the game adds its own wind. In the clip, the orders are
  only 4 to 7 dB above the noise below 2400 rpm and hidden above it.
- The pump loop keeps only the spectral lines of the parked cut, so the
  pit lane noise is not in it. It is the only file from the clip. Its
  licence is in `sound/orion_1208/LICENSE.md`.
- To cut the pump loop again from the clip's audio:
  `python -m beamng.generator.sound <clip audio.wav> sound/orion_1208/pumps.wav`
  from `simulation/`. The clip is not in the repo.
- In the clip, the order-13 level falls by 13 dB from 900 to 3600 rpm,
  while the total level stays at -18 dB FS. The GoPro's gain control
  probably causes that. The part keeps the whine level constant with
  speed.
- The hiss may be inverter noise or rear tire noise under drive torque.
  The clip cannot tell them apart. If it is tire noise, the game's own
  tire sound adds to it.
- The hiss follows the motor's drive torque without its friction. The
  game's `outputTorque1` is the drive torque less the motor friction. A
  parked motor jitters by about 1 rad/s, and the friction flips sign with
  it. With the 6 N m motor friction of the r14 build, the parked car
  hissed on `outputTorque1` alone. So the controller adds the friction
  back, as the game's `electricMotor.lua` takes it off.
- The pump loop keeps more lines below 2 kHz than the clip shows. The
  cut keeps each line 10 dB above the local median, and some of those
  lines may be pit lane noise.

### Record the game's sound

BeamNG.drive 0.38 plays only on the Windows default output device. To
record one game window and nothing else, route only its process to the
VB-Audio Virtual Cable with NirSoft
[svcl](https://www.nirsoft.net/utils/sound_volume_command_line.html), then
record the cable:

1. Start the game, load the level, and find the PID of the main
   `BeamNG.drive.x64.exe` (its parent is `BeamNG.drive.exe`).
2. Run `svcl /SetAppDefault "CABLE Input" all <pid>`.
3. Run `ffmpeg -f dshow -i audio="CABLE Output (VB-Audio Virtual Cable)" out.wav`.
4. Run `svcl /SetAppDefault DefaultRenderDevice all <pid>`, then close the
   game. A new game window then uses the default device again.

Put the camera at the driver (`core_camera.setByName(0, "driver")`). With
the default camera far from the car, the parked car recorded as silence.
For the RTD procedure, set the gearbox mode to `realistic` first. In
`arcade` mode the brake input at rest drives the car backward, so
`electrics.values.brake` stays 0 and RTD does not start.

## Phase 1 results

We ran these checks in BeamNG.drive 0.40.6 on `gridmap_v2` and
`smallgrid`, with the mod from this folder. "Before" is commit `a4389238`.
BobSim is `eed0aba`, with the vehicle bundle `orion-baseline-3`.

| Check | Before | Now | BobSim |
| ----- | ------ | --- | ------ |
| Mean road-wheel angle, 5 deg handwheel at 14 to 15 m/s | 0.43 deg | 0.60 deg | 1.22 deg |
| Road-wheel angle at rest, input 0.25, as a share of the kinematic angle | about 40% | 48% | 100% |
| Step steer at 15 m/s, yaw rate per handwheel angle | 0.79 1/s | 1.06 1/s | 1.72 1/s |
| Step steer at 20 m/s, yaw rate per handwheel angle | 0.76 1/s | 1.13 1/s | 1.94 1/s |
| Step steer at 15 m/s, lateral acceleration per handwheel angle | 12.3 m/s^2 | 15.6 m/s^2 | 25.8 m/s^2 |
| Steady state at 15 m/s, understeer gradient (road wheel) | did not settle | -0.18 deg/g | 0.38 deg/g |
| Steady state at 15 m/s, road-wheel angle gradient | did not settle | 3.66 deg/g | 4.25 deg/g |
| Steady state at 15 m/s, handwheel angle gradient | did not settle | 33.0 deg/g | 17.4 deg/g |
| Steady state at 15 m/s, highest lateral acceleration | did not settle | 10.0 m/s^2 | 9.9 m/s^2 |
| Front steer compliance (linear statics) | 82.6 mdeg/(N m) | 58.5 mdeg/(N m) | - |
| Tie-rod pickup, side movement per kN | 1.27 mm | 0.47 mm | - |
| Chassis torsion (linear statics) | 197 kN m/rad | 206 kN m/rad | 300 kN m/rad |
| Rear toe swing at 5 m/s, throttle and brake switched every physics step | 21 deg | 0.08 deg | - |
| Rear wing against the chassis, at rest and at 27 m/s | some mm | under 0.1 mm | - |
| Hub runout at 30 m/s, side to side | 0.3 mm | 0.2 mm | - |
| Reference node above the ground | 0.145 m | 0.144 m | 0.150 m design |

- The car spawns and stays stable. It passed five stress runs on
  `smallgrid`: 6 s of full throttle from rest, twice, and full throttle
  into turns at 3, 4 and 5 m/s. The committed model failed the same
  wheelspin runs on `smallgrid` about half the time.
- At 53% throttle the car reaches 34 m/s in about 6 s. Steering input +1
  turns right, as in stock BeamNG cars.
- The BobSim step-steer gains are the settled yaw rate and lateral
  acceleration over the handwheel angle, from BobSim's runs. The metrics
  CSV's `yaw_gain_dc` holds a 0.5 Hz sine gain. The BobSim road-wheel
  gradient is a fit of BobSim's settled points.
- BobSim's handwheel to road-wheel ratio is 4.10. The BeamNG handwheel
  gradient is about twice BobSim's because the road wheels turn less than
  the rack commands. The road-wheel gradient is within 14% of BobSim's.

### Why the steering response is low

The tie rod follows its command. The road wheel turns less because the
tire aligning moment bends the steering path, which is soft in a node
model of an FSAE corner.

1. **The tie-rod pickup hung on the box nodes.** Its six mounts pointed
   back along the car, so it moved 1.27 mm per kN across the car. The
   pickups of each axle are now one frame section. The pickup moves
   0.47 mm per kN.
2. **The upright could twist.** The ball joints and the two axle nodes
   lie in one plane, and only the tie-rod end was out of it. The upright
   now has a back node 70 mm behind the axle, and the axle nodes are
   180 mm apart instead of 120 mm. This also removed the rear toe swing.
3. **Light nodes limit every beam.** At 2000 Hz the sum of beam rates at a
   node must stay below `m * 3500^2`. The upright nodes are 0.35 to 0.9 kg,
   so their beams are near 1 MN/m. A real aluminium upright is about 100
   times stiffer. The front steer compliance is still 58 mdeg/(N m).
4. **The node tire makes too much aligning moment.** The tie-rod force
   gives about 6 to 7 N m on each front wheel at 1.1 m/s^2. The PAC2002
   trail of 31 mm plus the 12 mm mechanical trail give about 3 N m. More
   rays would make the tire contact smoother, but the lighter tread nodes
   went unstable at once.

At rest the tire scrub moment is 60 to 75 N m on each front wheel, so the
wheels turn about half the commanded angle. A real car's steering is stiff
enough to hold that moment.

### Yaw after a step steer

In the round 2 runs, the logged yaw rate seemed to rise for seconds after a
5 deg handwheel step. The comparison read 96% yaw overshoot and a peak
3.9 s after the step at 15 m/s. We ran 10 s step steers at 15 m/s and
20 m/s and checked each cause in turn. The model is the round 2 model.

| Possible cause | Finding |
| -------------- | ------- |
| Speed drift | The speed hold keeps the speed within 0.05 m/s of the target for 9 s. |
| Tire heat and tire pressure | The JBeam gives the tire no heat capacity, so the game computes no tire heat. The tread stayed at 288.15 K. No input changes the pressure. |
| Suspension or aero settling | Ride height and roll do not change from 0.4 s after the step. |
| Differential and driveline | Motor torque and wheel slip do not change (22 N m, -0.74%). |
| Aero map clamp | The aero controller applies fixed coefficients times the speed squared, so the clamp cannot change in a run. |
| Logged yaw rate | The cause. A 100 Hz point sample of the game's yaw rate folds the 189 Hz ringing of the ref nodes to 11 Hz. |

We sampled two yaw rates at the 2000 Hz physics rate in one run at
15 m/s. The ref-node pair had a ripple of 0.11 rad/s at 189 Hz, 16 times
the wheel speed. The heavy box nodes had 0.003 rad/s. The runner now logs
the chassis motion as interval means (see [Drive scripts](#drive-scripts)).

| Step steer at 15 m/s | Round 2 log | New log | BobSim |
| -------------------- | ----------- | ------- | ------ |
| Yaw-rate scatter, 1 s to 9 s after the step | 0.056 rad/s | 0.0009 rad/s | - |
| Yaw overshoot | 96% | 43% | 11.7% |
| Yaw peak time | 3.93 s | 0.17 s | 0.093 s |
| Yaw rise time | 0.078 s | 0.063 s | 0.053 s |
| Yaw rate per handwheel angle | 1.06 1/s | 1.04 1/s | 1.70 1/s |

- At 15 m/s the yaw rate stays within 0.5% of its mean from 0.4 s to 9 s
  after the step.
- At 20 m/s it is 6% low from 0.4 s to 1.1 s, while the road-wheel angle
  is low by about the same amount. After that it stays within 5% of its
  mean, with a chassis oscillation near 5 Hz.
- The overshoot that remains is in the model. The road wheels reach
  0.77 deg 30 ms after the step, before the tires make force. Then the
  aligning moment bends the steering back to 0.58 deg at 15 m/s. Causes
  3 and 4 of [Why the steering response is low](#why-the-steering-response-is-low)
  apply.

## Round 3 results

We ran these checks in BeamNG.drive 0.40.6 on `smallgrid`. "Round 2" is
the box model at commit `d61b4e61`, with its step steer from the new log.
BobSim is `eed0aba`, with the vehicle bundle `orion-baseline-3`. The
BobSim ramp steer ran on hil for this round. The flexbodies do not change
the physics, so some runs used `--no-meshes`.

### Changes and their results

| Check | Round 2 | Now | Target |
| ----- | ------- | --- | ------ |
| Yaw overshoot after a 5 deg step at 15 m/s (item 4) | 96%, peak at 3.9 s (log) | 43% to 45%, peak at 0.15 s | No creep |
| Tire Fy peak at 300, 650 and 1100 N (item 1) | -16%, -28%, -39% | +0.2%, +1.4%, +2.9% | Within 10% |
| Tire cornering stiffness at 300, 650 and 1100 N | -7%, -34%, -49% | -3%, -34%, -49% | Within 10% |
| Tire Mz peak at 300, 650 and 1100 N | +47%, +5%, -2% | +57%, +52%, +42% | Within 15% |
| Tire trail at 300, 650 and 1100 N | +104%, +46%, +34% | +118%, +46%, +35% | Within 15% |
| Tire vertical stiffness, rolling, 300 to 650 N | 96 kN/m | 96 kN/m | Near 98.9 kN/m |
| Front steer compliance, linear statics (item 2) | 58.5 mdeg/(N m) | 52.2 mdeg/(N m) | - |
| Road-wheel angle per handwheel angle at 15 m/s, share of the kinematic ratio | 47% | 49% | 90% to 110% |
| The same at 20 m/s | 38% | 39% | 90% to 110% |
| The same at rest, input 0.25 | 48% | 45% | 90% to 110% |
| Wheel spin inertia | 0.16 kg m^2 | 0.16 kg m^2 | 0.12 to 0.17 kg m^2 |
| Unsprung mass of each corner | `vehicle.yml` | `vehicle.yml` | `vehicle.yml` |
| Chassis torsion, linear statics (item 3) | 206 kN m/rad | 193 kN m/rad | 270 to 330 kN m/rad |
| Chassis torsion in the game, 1000 N m couple | - | 194 kN m/rad | 270 to 330 kN m/rad |
| Wing load nodes against the chassis at 27 m/s | under 0.1 mm | 0.03 mm | under 0.5 mm |
| Full-throttle stress runs | 5 of 5 | 5 of 5 | 5 of 5 |
| Heading change in 4 s of full throttle on a straight | - | 1 deg or less, 4 of 4 | No spin |

"Now" is the default `core` chassis. The kinematic ratio is BobSim's 4.10
to 1. The `frame` variant is in [Chassis variants against BobSim](#chassis-variants-against-bobsim).

- A stress run now also fails if the car spins. In the first version of
  this round, the item 2 mass split was on all four uprights. With the
  `core` chassis the car spun on a straight under full throttle in 4 of 4
  runs, with no damage and no instability event. So the old checks passed
  it. The front split made the rear toe move 1.1 deg per kN of side force
  instead of 0.71 deg. With the round 2 masses at the rear, the car ran
  straight in 4 of 4 runs, and a test pins the rear toe.
- The front steer compliance improved by 11%, but the road-wheel angle at
  speed did not change much. Round 2 measured a steering moment of about
  6 to 7 N m on each front wheel at 1.1 m/s^2. At the 1.4 m/s^2 of this
  step and 52 mdeg/(N m), that bends the steering by about 0.4 deg. The
  loss is 0.63 deg. We did not find the rest.

### Frame stiffness

`vehicle.yml` gives a chassis torsional stiffness of 300 kN m/rad. Neither
chassis variant reaches it with the exact mass, CG and inertia. The limit
is BeamNG's fixed 2000 Hz physics step, not the frame geometry.

- With no stability budget, the beams of the `frame` variant give
  1.4 MN m/rad in linear statics. So the tube graph can carry the load.
- The springs at a node may sum to at most `m * 3500^2` N/m. A frame node
  holds about 1 kg of tube, so a tube beam gets about 1 to 3 MN/m. A
  steel tube of the frame is 10 to 100 times stiffer along its axis.
- The frame nodes cannot be heavier. The sprung mass and the driver,
  226 kg, have a lateral second moment of 6.26 kg m^2 in `vehicle.yml`.
  Most frame nodes are 0.19 to 0.30 m from the centreline, so the frame is
  wider than the mass inside it. With twice the tube mass on the frame
  nodes, the payload box is 93 mm wide. At 2.5 times there is no
  solution.
- About 4 times the frame mass would give 300 kN m/rad. Then the roll and
  yaw inertia would be about twice the `vehicle.yml` values. We kept the
  inertia exact.
- The `core` variant puts the mass on 8 nodes inside the frame, as the
  round 2 box did, and its beams can be stiffer. With 0.1 kg frame nodes
  the core is 222 mm wide and gives 193 kN m/rad. With 0.5 kg frame nodes
  it was 186 mm wide and gave 155 kN m/rad.
- In the `frame` variant the payload hangs on light frame nodes. Linear
  statics put its lowest modes at 12 to 17 Hz. In the game, the step
  steer rang no more than with the core.

| Linear statics | `core` (default) | `frame` | Box model at `d61b4e61` |
| -------------- | ---------------- | ------- | ----------------------- |
| Torsional stiffness | 193 kN m/rad | 62 kN m/rad | 206 kN m/rad |
| Front steer compliance | 52.2 mdeg/(N m) | 49.9 mdeg/(N m) | 58.5 mdeg/(N m) |
| Rear steer compliance | 21.6 mdeg/(N m) | 21.6 mdeg/(N m) | 21.6 mdeg/(N m) |
| Rear toe per kN of side force at the axle | 0.71 deg | 0.64 deg | 0.71 deg |
| Tie-rod pickup, side movement per kN | 0.49 mm | 0.33 mm | 0.47 mm |
| Mass on the frame nodes | 4.0 kg | 55.8 kg | none |

The front roll stiffness is 26.8 kN m/rad and the rear 32.2 kN m/rad.
47.7% of the sprung weight is on the front axle, close to the roll
stiffness split. So the frame carries little roll moment in steady state.
A two-spring model of the chassis gives the front share of the elastic
lateral load transfer:

| Torsional stiffness | Front share |
| ------------------- | ----------- |
| Rigid | 45.48% |
| 300 kN m/rad | 45.58% |
| 193 kN m/rad (`core`) | 45.64% |
| 62 kN m/rad (`frame`) | 45.90% |

### Chassis variants against BobSim

Each column is one run. The two `core` runs and the two `frame` runs show
the spread between runs of the same model.

| Metric | Round 2 | `core` | `core` again | `frame` | `frame` again | BobSim |
| ------ | -----: | -----: | -----: | -----: | -----: | -----: |
| Step 15 m/s, yaw rate per handwheel angle (1/s) | 1.04 | 1.05 | 1.05 | 1.05 | 1.06 | 1.7 |
| Step 15 m/s, lateral acceleration per handwheel angle (m/s^2) | 15.3 | 15.8 | 15.5 | 15.8 | 16 | 25.8 |
| Step 15 m/s, yaw rise time (s) | 0.0634 | 0.0656 | 0.0645 | 0.0644 | 0.0658 | 0.0527 |
| Step 15 m/s, lateral acceleration rise time (s) | 0.125 | 0.126 | 0.128 | 0.137 | 0.14 | 0.0359 |
| Step 15 m/s, yaw overshoot (%) | 43.3 | 44.6 | 43.2 | 41 | 44.6 | 11.7 |
| Step 15 m/s, lateral acceleration overshoot (%) | 27.8 | 29.6 | 27.4 | 27.8 | 29.7 | 21.3 |
| Step 15 m/s, yaw peak time (s) | 0.167 | 0.152 | 0.152 | 0.147 | 0.152 | 0.0925 |
| Step 20 m/s, yaw rate per handwheel angle (1/s) | 1.09 | 1.08 | 1.08 | 1.08 | 1.08 | - |
| Step 20 m/s, yaw overshoot (%) | 64.5 | 63.8 | 67 | 43.9 | 46.2 | - |
| Sine 1 Hz, yaw gain (1/s) | - | 1.43 | 1.43 | 1.43 | 1.43 | 1.71 |
| Sine 1 Hz, lateral acceleration gain (m/s^2) | - | 19 | 19 | 19.1 | 19.1 | 27.1 |
| Sine 1 Hz, yaw phase (deg) | - | -10.4 | -10.4 | -9.25 | -9.82 | -8.77 |
| Sine 1 Hz, lateral acceleration phase (deg) | - | -22.8 | -22.9 | -21.6 | -22.1 | -0.185 |
| Sine 0.5 Hz, yaw phase (deg) | - | 0.239 | 0.171 | 0.325 | 0.0442 | -4.52 |
| Sine 0.5 Hz, lateral acceleration phase (deg) | - | -5.54 | -5.81 | -5.44 | -5.92 | 0.445 |
| Steady 15 m/s, understeer gradient (deg/g) | -0.178 | -0.305 | - | -0.72 | - | 0.38 |
| Steady 15 m/s, road-wheel gradient (deg/g) | 3.66 | 3.57 | - | 3.14 | - | 4.25 |
| Steady 15 m/s, handwheel gradient (deg/g) | 33 | 31.7 | - | 31.2 | - | 17.4 |
| Steady 15 m/s, highest lateral acceleration (m/s^2) | 10 | 10 | - | 10 | - | 9.93 |
| Ramp 15 m/s, understeer gradient (deg/g) | - | -0.153 | - | -0.538 | - | 0.423 |
| Ramp 15 m/s, handwheel gradient (deg/g) | - | 33.3 | - | 33.2 | - | 17.9 |
| Ramp 15 m/s, highest lateral acceleration (m/s^2) | - | 16.4 | - | 17 | - | 12.2 |

- The step steer and the sine steer at 15 m/s do not separate the
  variants. The differences between them are smaller than the spread
  between two runs of one model.
- At 20 m/s the `frame` variant overshoots less: 44% and 46% yaw
  overshoot, against 64% and 67% for the core. BobSim has no 20 m/s value
  in its metrics.
- The `core` variant is closer in steady state. Its understeer gradient is
  -0.31 deg/g, against -0.72 deg/g for the frame, and BobSim gives
  +0.38 deg/g.
- The `frame` variant went unstable under full braking from 37 m/s, in
  1 of 1 direct runs. It also went unstable after the full braking at the
  end of a stress run, 3 times in 2 game sessions, and twice the game
  stopped answering. The `core` variant and the round 2 box were stable
  in 2 of 2 direct runs each. We did not find the cause.
- In the game the `frame` variant gave 70 kN m/rad of torsion, and the
  `core` 194 kN m/rad. At 27 m/s the wing mounts of the `frame` variant
  moved 1.2 mm against a rigid fit of the frame. The target is under
  0.5 mm. The `core` carries the wing load and the meshes itself and moved
  0.03 mm.
- So the `core` variant is the default. Use `--chassis frame` only to
  compare.

### Limits of BeamNG

These results reach their limits at two places in BeamNG. The fixed
physics step and the point-based tire set them, not the input data.

- **Fixed physics step (2000 Hz).** The springs at a node may sum to at
  most `m * 3500^2` N/m. The model must keep the `vehicle.yml` mass,
  CG and inertia, so the node masses are fixed. This caps three results:
    - The chassis torsion stays at 193 kN m/rad, not 300 kN m/rad. See
      [Frame stiffness](#frame-stiffness). The effect on the lateral load
      transfer is less than 0.5 percentage points.
    - The front steer compliance stays near 50 mdeg/(N m). The upright
      nodes weigh 0.35 kg to 0.7 kg, so their beams are near 1 MN/m. A
      real upright is about 100 times stiffer.
    - Light hub, tread and frame nodes went unstable: hub nodes of
      0.03 kg, tread nodes of 0.075 kg, stiffer tire L-beams, and the
      first frame chassis at 3849 rad/s.
- **Point-based tire.** The tire is 16 rays of tread nodes about 80 mm
  apart. More rays need lighter tread nodes, which the physics step does
  not allow.
    - The cornering stiffness hardly grows above 650 N, so the outer tire
      in a turn gains little. This may be why the car oversteers slightly
      in steady state: -0.31 deg/g, where BobSim gives +0.38 deg/g.
    - The trail is 35% to 118% too long, so the aligning moment bends the
      soft steering path more. The step-steer gains are about 38% low.
    - The lateral acceleration builds slower than in BobSim: a rise time
      of 0.13 s against 0.036 s, and a lag of 23 deg against 0 deg at
      1 Hz. The yaw rate is close. A long tire relaxation length may
      cause this. We did not measure it.

## Round 4 results

Gray drove the round 3 model (`95133b29`, `core`) on Hirochi Raceway with
a gamepad and keys. Full braking from 27 m/s made the front wheels wobble
until some turned 180 deg. A fast steer at 22 m/s turned the front-left
wheel to face backwards. Power in a steady corner made the nose yaw from
side to side. Full throttle from rest was good. We ran the
[abuse runs](#abuse-runs) on `smallgrid` in BeamNG.drive 0.40.6, before
and after the changes, with `--no-meshes`.

### What was wrong

- **The wishbones were soft fore and aft.** We logged the upright nodes at
  2000 Hz in two full-brake runs. Within 40 ms of the brake, the lower
  ball joints moved 55 mm back and the upper ones 25 mm forward. Later
  they moved up to 83 mm and 50 mm. The front uprights pitched 30 to
  40 deg. The
  inner pickups lie only 80 to 100 mm from the ball joint's foot on the
  pivot line, and the light ball joints limit the links to about
  0.8 MN/m. So the links held the ball joints at about 110 to 150 kN/m
  fore and aft. The wishbone pivot links fix this (see **Wishbones**).
- **The brake reaction steered the front wheels.** The reaction went to
  the tie-rod end, 59 mm inboard of the wheel's centre plane. In linear
  statics, 630 N m of brake torque then turned the front wheel 14.5 deg.
  On the upright back node it turns it 0.06 deg.
- **Regen braked the rear.** The game blends regen into the brake pedal
  on the rear axle. Competition Orion had regen off.
- **No steer stop.** Past the lock, a front wheel could run to the point
  where the steering arm and the tie rod line up.
- **The LSD locked twice as hard as BobSim's**, and the brake torque was
  1634 N m against BobSim's 1500 N m.
- **Uprights turned inside out.** A cage of axial beams has a mirror shape
  with the same beam lengths. With the uprights pitching 30 deg, node
  quadruples with 40% to 70% of the largest volume flipped, and the wheel
  then sat 20 deg off. That was the wheel that faced the wrong way.

### Abuse runs before and after

Each cell is round 3 / round 4. "Front wheel max" is the largest road
wheel angle about the car's vertical axis. The lock is 33.6 deg. "Shake"
is the largest road wheel angle about its 0.25 s moving mean while the
handwheel holds still. The round 3 runs used a looser inversion check,
which also flagged thin quadruples. The round 3 launch run stopped on a
runner error.

| Run | Front wheel max (deg) | Front shake (deg) | Rear wheel max (deg) | Lift max (mm) | Uprights inside out |
| --- | ---: | ---: | ---: | ---: | ---: |
| `brake-27mps-steer0` | 19 / 8 | 19 / 7 | 8 / 5 | 48 / 8 | 2 / 0 |
| `brake-27mps-steer30` | 34 / 11 | 40 / 2 | 9 / 5 | 76 / 9 | 2 / 0 |
| `brake-27mps-steer100` | 94 / 48 | 113 / 31 | 12 / 17 | 293 / 38 | 2 / 0 |
| `brake-37mps-steer0` | 25 / 8 | 19 / 7 | 11 / 1 | 87 / 11 | 2 / 0 |
| `brake-37mps-steer30` | 38 / 9 | 35 / 4 | 19 / 3 | 87 / 10 | 2 / 0 |
| `brake-37mps-steer100` | 88 / 62 | 124 / 31 | 19 / 12 | 767 / 49 | 2 / 0 |
| `lock-22mps-throttle0` | 88 / 53 | 75 / 30 | 10 / 6 | 197 / 34 | 0 / 0 |
| `lock-22mps-throttle100` | 90 / 90 | 130 / 96 | 13 / 39 | 304 / 78 | 1 / 1 |
| `corner-power-22mps` | 2 / 2 | 1 / 0 | 2 / 1 | 0 / 0 | 0 / 0 |
| `launch-lock` | failed / 39 | failed / 14 | failed / 34 | failed / 0 | - / 0 |
| `brake-27mps-steer100-kbd` | 90 / 33 | 107 / 9 | 10 / 7 | 251 / 26 | 1 / 0 |
| `lock-22mps-throttle0-kbd` | 90 / 43 | 14 / 22 | 9 / 5 | 180 / 32 | 0 / 0 |
| `lock-22mps-throttle100-kbd` | 88 / 41 | 0 / 18 | 15 / 7 | 193 / 52 | 1 / 0 |
| `corner-power-22mps-kbd` | 2 / 2 | 0 / 0 | 2 / 1 | 0 / 0 | 0 / 0 |

In the corner with power, the first yaw-rate swing went from 0.22 rad/s
to 0.11 rad/s. One cycle later it was 0.28 to 0.32 rad/s in round 3, so
the swing grew. In round 4 it is 0.04 to 0.06 rad/s, 35% to 55% of the
first swing. The pass limit is 30%.

No run passes all the limits yet:

- Straight braking and braking with 30% steer now keep the wheels within
  11 deg and the wheel lift within 11 mm. The front wheels still shake by
  about 7 deg under full braking. The light upright and the tie rod give
  53 mdeg/(N m) of steer compliance, and the locked wheels chatter.
- A 0.1 s step to full lock at 22 m/s still makes the front wheels flap.
  In a 2000 Hz log before the pivot links, the tie-rod end stayed at the
  stop. But the upright twisted up to 8 deg between the tie-rod end and
  the axle, and the hydro stretched by up to 5 mm. With full throttle, one
  front upright still turned inside out in round 4.
- In the full-lock launch, the spinning rear wheels toe by up to 34 deg.
- The game logged no instability in any round 4 run.

The runner reads node positions that the game updated about every 30 ms
in these runs, not every physics step. So the wheel columns are samples
at about the frame rate, not true interval means.

### Motor limits

| Run | Result |
| --- | ------ |
| `accel-0-60` | 0 to 60 km/h in 1.48 s |
| `top-speed` | 39.35 m/s (88.0 mph) after 8 s. The motor holds 6017 to 6023 rpm and peaks at 6036 rpm. The shaft power peaks at 68 kW. |

At 6000 rpm the wheel speed is 38.8 m/s. The car ran about 0.5 m/s faster
than the game's wheel speed at the top. We did not check why.

### Round 3 checks again

BobSim is `eed0aba`, bundle `orion-baseline-3`, at 15 m/s. Round 3 had
two runs of each check. The steady-state understeer gradient was -0.31
and -0.45 deg/g, and the ramp-steer gradient -0.15 and -0.22 deg/g.

| Check | Round 3 | Round 4 | BobSim |
| ----- | ------: | ------: | -----: |
| Understeer gradient, steady state (deg/g) | -0.31 | -0.88 | 0.38 |
| Understeer gradient, ramp steer (deg/g) | -0.15 | -0.49 | 0.42 |
| Handwheel angle gradient, steady state (deg/g) | 31.7 | 27.6 | 17.4 |
| Maximum lateral acceleration, steady state (m/s^2) | 10.0 | 10.0 | 9.9 |
| Step steer yaw gain (1/s) | 1.05 | 1.03 | 1.70 |
| Step steer yaw overshoot (%) | 45 | 47 | 12 |
| Step steer lateral acceleration rise time (s) | 0.126 | 0.126 | 0.036 |
| Sine steer 1 Hz yaw gain (1/s) | 1.43 | 1.39 | 1.71 |
| Sine steer 1 Hz yaw phase (deg) | -10.4 | -9.5 | -8.8 |

The transient checks did not change beyond the run-to-run spread. The
step steer at 20 m/s now overshoots less (yaw 48% against 64%). The car
has more steady-state oversteer than in round 3: -0.88 deg/g against
-0.31 to -0.45 deg/g. We did not find which change caused it. The rear
steer compliance went from 21.6 to 22.5 mdeg/(N m), and a softer rear toe
gives oversteer.

## Round 5 results

Gray drove the round 4 model and found it much better. Four problems
remained, and Gray approved a bodywork shell:

1. In a tightening turn at 22 to 27 m/s (50 to 60 mph), the inside front
   wheel turned and shook violently first.
2. From rest at full lock and full throttle, all four wheels flapped and
   turned.
3. Power through a turn, even a mild one, made the car yaw from side to
   side.
4. Round 4 gave more steady-state oversteer than round 3.

We ran the [abuse runs](#abuse-runs) on `smallgrid` in BeamNG.drive
0.40.6 with `--no-meshes`. "Before" is the round 4 model (`62c1cae0`),
and the new runs ran on it with the round 5 runner.

### Steering dampers

The new tightening-turn runs showed the problem. At the grip limit the
inside front wheel lifts by 30 mm. With no tire load, only the 5% beam
damping holds its steer mode, which is about 14 Hz in the air. At 22 m/s
the wheel turns at 17 Hz, above that mode. The wheel shook by 12 to 17
deg before the change.

- The damping-only torsion bars about each kingpin (see **Steering
  dampers** above) give that mode a damping ratio of about 0.6.
- 0.4 of m / dt at each arm node is the most that the explicit step
  holds. With 0.6, the game logged an instability in each of 4 runs, and 3
  of them broke the car.
- Moving 1 kg from the sprung body into each upright (Gray's fallback)
  made the steering 15% to 22% stiffer in statics. In the game the abuse
  results moved by about as much as between two runs of one model, in
  both directions. So the model keeps the `vehicle.yml` unsprung mass.
  The knob, `UPRIGHT_EXTRA_KG` in `generator/build.py`, stays at 0. A
  test checks that the knob keeps the total mass and CG.
- The tie-rod hydro keeps its 5% damping. Only 14% of the front steer
  compliance is in the tie rod, so more damping there does not reach the
  steer mode.
- The model has no steering friction. The JBeam beams, hydros and
  torsion bars have damping but no friction setting.
- The inside wheel's toe in statics: side force at the contact patch
  turns a front wheel by 3.1 deg per kN (round 3: 3.0), and a rear wheel
  by 0.39 deg per kN (round 3: 0.58). Drive force at the wheel centre
  toes a front wheel in by 3.0 deg per kN and a rear wheel by 1.2 deg
  per kN. Of the
  front steer compliance, the upright beams hold 56% of the energy, the
  frame section 14%, the tie-rod hydro 14% and the links 12%. The upright
  beams are at the node budget, so the compliance cannot fall without
  heavier upright nodes.

### Power in a corner

The VCU pedal path (see **Pedal** above) is now in the model. A yaw
ripple of about 3 Hz stays under full power. We measured the RMS of the
yaw rate about its 0.5 s mean, from 1 s to 3 s after the power step, in
the 22 m/s corner:

| Variant | Full throttle (rad/s) | Full throttle, keyboard (rad/s) | Half throttle (rad/s) |
| ------- | ---: | ---: | ---: |
| Round 4 | 0.017 | 0.021 | - |
| Round 5, two runs | 0.017, 0.016 | 0.015, 0.017 | 0.003, 0.002 |
| Round 5, open differential | 0.018 | 0.024 | 0.005 |
| Round 5, no VCU pedal path | 0.013 | 0.022 | 0.004 |
| Round 5, no rear steering dampers | 0.014 | 0.016 | 0.003 |
| Round 5, 1 kg more in each upright | 0.013 | 0.018 | - |

- The LSD does not cause the ripple. With an open differential it is the
  same or larger, and the yaw swings by 0.30 rad/s after the power step.
- The VCU pedal path does not cause the ripple. After a full-pedal step,
  the filtered travel passes 74%, which is full torque, in 12 ms. Below
  about half pedal the path gives less torque than the game's own
  throttle, which asks for a fraction of the power. At 30% pedal it gives
  18% of the available torque.
- At half pedal the ripple is a fifth of that at full pedal, and the run
  passes every limit.
- The rear toe moves by 0.65 deg peak to peak under full power. Drive
  force at the axle toes the rear wheel in by 1.2 deg per kN (statics),
  and the steering path is limited by the node budget. We think this rear
  compliance steer, with the rear tires near their combined grip limit,
  makes the ripple. Neither the rear dampers nor 1 kg more in each
  upright changed it. Round 6 found the real cause: see
  [The drive torque reaction](#the-drive-torque-reaction).

### The round 4 oversteer

We ran the steady state at 15 m/s on the round 4 model, then changed one
round 4 change back at a time. The road-wheel understeer gradient has a
large spread from run to run: the same model gave -0.88 and -1.40 deg/g,
with the same handwheel angle and lateral acceleration in each hold. The
handwheel and sideslip gradients repeat within 0.2%, so the table uses
them.

| Variant | Handwheel gradient (deg/g) | Sideslip gradient (deg/g) |
| ------- | ---: | ---: |
| Round 3 | 31.7 | -1.62 |
| Round 4, two runs | 27.6, 27.6 | -1.75, -1.73 |
| Round 4 with the round 3 LSD coefficients | 32.2 | -1.50 |
| Round 4 without the wishbone pivot links | 25.9 | -1.93 |
| Round 4 with the brake and drive arm on the tie-rod end | 27.6 | -1.74 |
| Round 4 with the round 3 upright split | 28.6 | -1.73 |
| BobSim | 17.4 | 0.53 |

- The LSD change caused it. Round 3 had twice BobLib's locking.
- The round 4 LSD is right. BobLib's `Differential1D` puts a clutch of
  capacity `preloadTorque + lockingFraction * |T_in| / 2` between the two
  outputs, after the final drive. The game's LSD puts
  `lsdPreload + lsdLockCoef * |T_in|` there, also after the final drive.
  So the model keeps half the `vehicle.yml` fractions.
- The extra locking hid part of the oversteer that the node tire gives.
  The rear tires carry more load than the front, and the node tire's
  cornering stiffness is 34% low at 650 N and 49% low at 1100 N (see
  [Fit results](#fit-results)). That is the cause that remains.

### Grip level

BeamNG and the BobSim comparison run at the same grip, the raw TTC fit.
See **Grip level** above. The ramp-steer row of 16.4 against 12.2 m/s^2
in round 3 is not a grip difference. BobSim's 15 m/s ramp calls
`terminate()` 7 s into the ramp, from its linearity check (20%
nonlinearity) or its tire-lift check (75 N). Both are on in the config.
The BeamNG ramp runs to 18 m/s^2.

### Bodywork shell

The shell is in **Bodywork shell** above. We ran the cone run twice at
5 m/s, and the game logged no instability. The second run shows that the
nose touched the cone first.

- In the second run, the cone was at rest with its axis 1.84 m ahead of
  the vehicle position. One frame later (33 ms), it had moved 0.11 m and
  was 1.78 m ahead. So the first contact was 1.78 to 1.84 m ahead.
- The nose front is 1.875 m ahead of the vehicle position. The frame's
  front nodes are 1.55 m ahead, so the shell made the contact, not the
  frame.
- The run passes the 0.1 m limit by only 4 mm. The cone and the 5 g shell
  nodes give a little before the cone slides, and a long frame adds to
  the gap.
- The first run logged the cone's ref node, which is a base corner, so
  its gap (1.75 m) does not compare. The watcher now logs the axis.
- The round 4 model also hit the cone, which moved 90 m. Its contact log
  stayed empty, so the run gives no gap. With no shell, the first contact
  can be no further forward than the frame's front nodes.

### Abuse runs before and after

Each cell is round 4 / round 5. The round 4 cells come from the round 4
runs and the round 5 check, so both columns use the same check. The
columns are as in [round 4](#round-4-results), with the rear shake added.
The game logged no instability in any run, before or after.

| Run | Front wheel max (deg) | Front shake (deg) | Rear wheel max (deg) | Rear shake (deg) | Lift max (mm) | Uprights inside out |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `brake-27mps-steer0` | 8 / 5 | 7 / 4 | 5 / 3 | 4 / 1 | 8 / 7 | 0 / 0 |
| `brake-27mps-steer30` | 11 / 11 | 2 / 1 | 5 / 3 | 3 / 2 | 9 / 8 | 0 / 0 |
| `brake-27mps-steer100` | 48 / 36 | 31 / 14 | 17 / 7 | 14 / 3 | 38 / 21 | 0 / 0 |
| `brake-37mps-steer0` | 8 / 7 | 7 / 4 | 1 / 1 | 1 / 1 | 11 / 16 | 0 / 0 |
| `brake-37mps-steer30` | 9 / 9 | 4 / 2 | 3 / 4 | 1 / 1 | 10 / 17 | 0 / 0 |
| `brake-37mps-steer100` | 62 / 35 | 31 / 19 | 12 / 7 | 9 / 3 | 49 / 23 | 0 / 0 |
| `lock-22mps-throttle0` | 53 / 36 | 29 / 6 | 6 / 6 | 5 / 4 | 34 / 16 | 0 / 0 |
| `lock-22mps-throttle100` | 90 / 37 | 96 / 7 | 39 / 5 | 33 / 4 | 78 / 23 | 1 / 0 |
| `tighten-22mps` | 26 / 17 | 16 / 9 | 5 / 4 | 3 / 3 | 35 / 31 | 0 / 0 |
| `tighten-27mps` | 28 / 14 | 17 / 3 | 4 / 3 | 3 / 1 | 35 / 13 | 0 / 0 |
| `corner-power-22mps` | 2 / 2 | 0 / 0 | 1 / 1 | 0 / 1 | - | 0 / 0 |
| `corner-halfpower-22mps` | - / 1 | - / 0 | - / 1 | - / 0 | - | - / 0 |
| `launch-lock` | 39 / 33 | 14 / 12 | 34 / 13 | 33 / 13 | - | 0 / 0 |
| `brake-27mps-steer100-kbd` | 33 / 40 | 12 / 6 | 7 / 6 | 6 / 2 | 26 / 13 | 0 / 0 |
| `lock-22mps-throttle0-kbd` | 43 / 20 | 23 / 8 | 5 / 7 | 4 / 3 | 32 / 19 | 0 / 0 |
| `lock-22mps-throttle100-kbd` | 41 / 16 | 24 / 4 | 7 / 3 | 6 / 2 | 52 / 16 | 0 / 0 |
| `corner-power-22mps-kbd` | 2 / 2 | 0 / 0 | 1 / 1 | 0 / 1 | - | 0 / 0 |

- The fast steps to full lock improved the most. With full throttle, the
  front wheels now stay within 37 deg (was 90 deg) and the rear within 5
  deg (was 39 deg). No upright turns inside out.
- In the tightening turn at 27 m/s, the front shake fell from 17 to 3
  deg. It fails only on 2.7 deg of front-left shake against the 2 deg
  limit. At 22 m/s the outside front wheel still shakes by 9 deg while
  it slides.
- In the full-lock launch, the rear wheels now turn by 13 deg (was 34
  deg). They still shake while the car spins on the spot.
- Braking with full lock still makes the outside front wheel shake by 14
  to 19 deg. Braking with no steer and with 30% steer stays within 11 deg.
- Only the half-throttle corner passes all the limits. The full-throttle
  corner fails on the yaw swing (0.07 to 0.11 rad/s one cycle after the
  first swing). Most other runs fail on 3 to 8 deg of shake, on rear toe
  of 3 to 7 deg against the 3 deg limit, or on 16 to 31 mm of lift against
  the 15 mm limit.

### Round 4 checks again

BobSim is `eed0aba`, bundle `orion-baseline-3`, at 15 m/s.

| Check | Round 4 | Round 5 | BobSim |
| ----- | ------: | ------: | -----: |
| Understeer gradient, steady state (deg/g) | -0.88 | -1.50 | 0.38 |
| Understeer gradient, ramp steer (deg/g) | -0.49 | -1.11 | 0.42 |
| Handwheel angle gradient, steady state (deg/g) | 27.6 | 27.2 | 17.4 |
| Handwheel angle gradient, ramp steer (deg/g) | 30.9 | 30.5 | 17.9 |
| Sideslip gradient, steady state (deg/g) | -1.75 | -1.77 | 0.53 |
| Maximum lateral acceleration, steady state (m/s^2) | 10.0 | 10.0 | 9.9 |
| Step steer yaw gain (1/s) | 1.03 | 1.04 | 1.70 |
| Step steer yaw overshoot (%) | 47 | 45 | 12 |
| Step steer lateral acceleration rise time (s) | 0.126 | 0.119 | 0.036 |
| Sine steer 1 Hz yaw gain (1/s) | 1.39 | 1.41 | 1.71 |
| Sine steer 1 Hz yaw phase (deg) | -9.5 | -6.9 | -8.8 |
| 0 to 60 km/h (s) | 1.48 | 1.49 | - |
| Top speed (m/s) | 39.35 | 39.35 | - |

The handwheel and sideslip gradients and the transient checks did not
change beyond the run-to-run spread. The road-wheel understeer gradients
moved, but they have the large spread that
[The round 4 oversteer](#the-round-4-oversteer) describes.

## Round 6 results

Gray drove the round 5 model with a gamepad. It was "a tad better", but
the front of the car yawed violently under power, and the car was still
hard to drive. Gray thought that the front steering rack skipped or that
the front tires lost contact. Our round 5 runs did not show it: they
steered with no input filter at 22 m/s, and the yaw ripple was only
0.016 rad/s RMS.

### The gamepad corner

The four [gamepad corner runs](#abuse-runs) drive as Gray does. The
[drive logger](#drive-logger) records each of them. At full trigger they
show the problem: after the trigger the yaw rate swung by up to 0.6 rad/s
peak to peak at about 3 Hz for 3 s. The rear wheels toed by up to 3.8
deg, and the rear slip ratio jumped with each swing. At half trigger the
swing was a fifth of that.

- The steering input stayed constant through each run, so the game's
  assists did not cause the swing. With the default assists, the
  oversteer reduction turned the stick by up to 5% of the lock, and the
  swing grew to 0.58 rad/s high-pass peak to peak. The runner now sets
  Gray's settings for each filtered run.
- The steering rack did not skip. The tie-rod hydros held their
  commanded length within 0.3 mm. Their largest force was 670 N. They
  have no force limit and a rate of 18 lengths per second, so they cannot
  saturate.
- The driver camera did not shake. The camera node moved less than 1 mm
  against the chassis. The ref nodes, which give the camera its
  direction, turned by less than 0.03 deg against the chassis. This was
  the same with the old camera, 0.45 m behind the front axle on the front
  payload nodes, and with the new camera on the main hoop.

### The drive torque reaction

The model had no `torqueArm` on the rear wheels. Without it, almost none
of the drive torque reaction reached the car. We compared the axle load
transfer under full power with m ax h / L (261.1 kg, CG 0.28 m high,
wheelbase 1.549 m), after we removed the aero load:

| Time after the trigger | ax (m/s^2) | m ax h / L (N) | Round 5 front / rear (N) | Round 6 front / rear (N) |
| --- | ---: | ---: | ---: | ---: |
| 0.5 to 1 s | 10.0 | 473 | -103 / +161 | -517 / +555 |
| 1 to 2 s | 7.0 | 332 | -50 / +94 | -368 / +414 |
| 2 to 3 s | 4.6 | 218 | -1 / +26 | -268 / +296 |

The values are from the 10 m/s full-trigger run. Round 5 got 0% to 35%
of the load transfer, and round 6 gets 110% to 135%. The rest is the aero
drag high on the car and the pitch motion.

The fix puts the reaction on the chassis, as the stock cars do it.
`REAR_DRIVE_REACTION` in `generator/build.py` selects it:

- A new 0.5 kg node `rdiff` represents the differential. It is on the
  rear axle line at the car's centre line, with beams to the eight
  payload nodes. It is the `torqueCoupling` of both rear wheels.
- The `torqueArm` of each rear wheel is the upper rearmost payload node on
  its side, and the `torqueArm2` the same node on the other side. The
  bolide does the same with its transaxle nodes.
- `"upright"` writes the old rows, for comparison.
- A first try had the `torqueCoupling` on a payload node 0.3 m off the
  axle line. It gave the same results in the gamepad corner and the
  full-lock launch. The model keeps `rdiff`, which copies the stock
  layout.

The gamepad corner before and after. Each cell is the old rows
(`"upright"`) / round 6, with the round 6 runner and settings:

| Run | Yaw ripple (rad/s) | Yaw swing in the first 1 s (rad/s) | Rear toe swing 1 to 3 s after (deg) | Inside front load, lowest (N) | Pitch peak in the first 1 s (deg) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 10 m/s, full trigger | 0.192 / 0.025 | 0.64 / 0.25 | 3.0 / 1.1 | 170 / 40 | 0.6 / 1.8 |
| 15 m/s, full trigger | 0.084 / 0.017 | 0.56 / 0.34 | 1.1 / 0.5 | 176 / 23 | 0.6 / 1.7 |
| 10 m/s, half trigger | 0.008 / 0.007 | 0.06 / 0.07 | 0.2 / 0.2 | 377 / 317 | 0.2 / 0.5 |
| 15 m/s, half trigger | 0.010 / 0.007 | 0.12 / 0.13 | 0.3 / 0.2 | 332 / 299 | 0.2 / 0.4 |

The yaw ripple is the RMS of the yaw rate about its 0.5 s moving mean,
from 1 s to 3 s after the trigger, as in round 5. The sustained swing is
gone. One swing stays at the trigger, and it is
the next problem.

### The front at the trigger

With the correct load transfer, a full trigger in 0.15 s pitches the car
by 1.8 deg in 0.1 s. Both front tires unload for about 0.1 s: the inside
one to 20 to 40 N and the outside one to 140 to 180 N. The car then
turns less for a moment, and the yaw rate swings once.

- The geometric bump steer is small: less than 0.01 deg in 25 mm of front
  wheel travel. So the front wheels do not steer from the travel.
- But the inside front road-wheel angle jumps by 2 to 3 deg with a
  constant stick. That is steer compliance. The front wheel yaws by 0.053
  deg per N m of aligning moment (linear statics), and the aligning
  moment falls to zero when the tire unloads. The node tire's pneumatic
  trail is 33% to 120% too long (see [Tire fit](#tire-fit)), which makes
  the aligning moment and this jump larger.
- The front steer compliance is mostly in the upright beams, which are at
  the node budget. See [Steering dampers](#steering-dampers). Nobody has
  measured the steer compliance of Orion.

Options for Gray:

1. Accept it. The load transfer is correct, and the compliance makes the
   jump larger.
2. Move mass from the sprung body into the uprights, so the upright beams
   can be stiffer. In round 5, 1 kg in each upright made the steering 15%
   to 22% stiffer in statics. Round 7 tried it. It does not help on
   balance. See [Upright mass](#upright-mass).
3. A torque rate limit in the VCU model, if Orion's VCU has one. We did
   not add one, because the real VCU must give its value.

### Tire fit

The [tire rig](#tire-rig) ran the model's tire, which round 6 did not
change, and stiffer L-beams against the PAC2002 `.tir` file, which BobSim
uses. The stiffer L-beams
need heavier hub nodes, so these runs have 0.07 kg hub nodes (was
0.055 kg). The hub nodes are then at 88% to 94% of their budget. The
percentages are errors against PAC2002.

| Load (N) | Metric | Round 6 tire | L-beams x2 | L-beams x3 | L-beams x3, damping x1.7 | L-beams x6 | PAC2002 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 300 | Cornering stiffness (N/rad) | 12576 (-3%) | - | 16580 (+28%) | - | 17790 (+37%) | 12999 |
| 300 | Fy peak (N) | 779 (+0%) | - | 788 (+2%) | - | 788 (+2%) | 776 |
| 300 | Mz peak (N m) | 14.1 (+54%) | - | 12.9 (+41%) | - | 11.9 (+30%) | 9.1 |
| 300 | Trail (mm) | 35.6 (+119%) | - | 29.2 (+80%) | - | 27.6 (+70%) | 16.3 |
| 650 | Cornering stiffness (N/rad) | 17444 (-30%) | - | 22057 (-11%) | - | 24057 (-3%) | 24814 |
| 650 | Fy peak (N) | 1584 (+1%) | - | 1588 (+2%) | - | 1584 (+1%) | 1562 |
| 650 | Mz peak (N m) | 43.2 (+47%) | - | 31.6 (+8%) | - | 27.8 (-5%) | 29.3 |
| 650 | Trail (mm) | 44.1 (+42%) | - | 38.1 (+22%) | - | 32.8 (+5%) | 31.2 |
| 650 | Steady to (deg) | 12, the last point | - | 10 | - | 8 | - |
| 1100 | Cornering stiffness (N/rad) | 16494 (-50%) | 22804 (-30%) | - | 25928 (-21%) | - | 32760 |
| 1100 | Fy peak (N) | 2446 (+3%) | 2411 (+1%) | - | 2396 (+1%) | - | 2381 |
| 1100 | Mz peak (N m) | 82.0 (+43%) | 76.4 (+33%) | - | 71.1 (+24%) | - | 57.4 |
| 1100 | Trail (mm) | 57.9 (+33%) | 46.4 (+6%) | - | 41.5 (-5%) | - | 43.6 |
| 1100 | Steady to (deg) | 12, the last point | 11 | - | 10 | - | - |

"Steady to" is the largest slip angle at which the rig held the slip
angle within 0.2 deg (one standard deviation). Past it, the standard
deviation of Fy was 80 to 250 N, and the rig stopped the load. A dash is a load that did not run:
the rig stops at the first failed load.

- Stiffer L-beams fit the cornering stiffness, the Mz peak and the trail
  at small slip. L-beams 6 times stiffer are within 5% at 650 N.
- But each stiffer tire became unsteady 1 to 2 deg past its Fy peak. The
  PAC2002 curve is flat there: it falls by only 1.5% from the peak to
  12 deg at 650 N. The round 6 tire peaks later and stays steady to the
  last point. A tire that loses grip or shakes just past its peak can
  make the car snap at the limit, so the model keeps the round 6 tire.
- More L-beam damping, 1.7 times the round 6 value so that the damping
  ratio stays the same, did not make the tire steady past its peak.
- At 300 N every stiffer tire is too stiff. The node tire's cornering
  stiffness hardly grows with load, and PAC2002's grows by 2.5 times from
  300 N to 1100 N. No L-beam rate fits all loads.
- The `.tir` file has no relaxation length (PTY1 and PTY2 are 0), so the
  reference has none. In the rig, Fy follows the measured slip angle within
  one 20 ms sample, so the node tire's relaxation length is less than
  0.24 m at 12 m/s.

### Abuse runs before and after

We ran all 22 abuse runs on the final round 6 model. Each cell is round 5
/ round 6, with the same check. The round 5 cells of the gamepad runs come
from the old rows (`"upright"`) on the round 6 tree, because round 5 had no
gamepad runs. The round 5 keyboard runs had the game's default assists,
and round 6 has Gray's settings, so the `-kbd` rows do not compare
directly. The game logged no instability in any run.

| Run | Front wheel max (deg) | Front shake (deg) | Rear wheel max (deg) | Rear shake (deg) | Lift max (mm) | Instability | Yaw ripple (rad/s) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `brake-27mps-steer0` | 5 / 4 | 4 / 3 | 3 / 3 | 1 / 2 | 7 / 12 | 0 / 0 | - / - |
| `brake-27mps-steer100-kbd` | 40 / 36 | 6 / 7 | 6 / 7 | 2 / 3 | 13 / 30 | 0 / 0 | - / - |
| `brake-27mps-steer100` | 36 / 40 | 14 / 17 | 7 / 8 | 3 / 5 | 21 / 30 | 0 / 0 | - / - |
| `brake-27mps-steer30` | 11 / 11 | 1 / 2 | 3 / 4 | 2 / 2 | 8 / 13 | 0 / 0 | - / - |
| `brake-37mps-steer0` | 7 / 7 | 4 / 4 | 1 / 2 | 1 / 1 | 16 / 18 | 0 / 0 | - / - |
| `brake-37mps-steer100` | 35 / 34 | 19 / 16 | 7 / 7 | 3 / 3 | 23 / 37 | 0 / 0 | - / - |
| `brake-37mps-steer30` | 9 / 9 | 2 / 2 | 4 / 4 | 1 / 1 | 17 / 18 | 0 / 0 | - / - |
| `cone-nose` | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 1 / 2 | 0 / 0 | - / - |
| `corner-halfpower-22mps` | 1 / 1 | 0 / 0 | 1 / 1 | 0 / 0 | 0 / 0 | 0 / 0 | 0.002 / 0.002 |
| `corner-power-22mps-kbd` | 2 / 2 | 0 / 1 | 1 / 1 | 1 / 1 | 0 / 0 | 0 / 0 | 0.017 / 0.013 |
| `corner-power-22mps` | 2 / 3 | 0 / 1 | 1 / 1 | 1 / 1 | 0 / 0 | 0 / 0 | 0.016 / 0.010 |
| `gamepad-corner-10mps-thr100` | 3 / 4 | 1 / 1 | 4 / 2 | 2 / 1 | 0 / 0 | 0 / 0 | 0.192 / 0.025 |
| `gamepad-corner-10mps-thr50` | 3 / 3 | 0 / 0 | 2 / 2 | 0 / 0 | 0 / 0 | 0 / 0 | 0.008 / 0.007 |
| `gamepad-corner-15mps-thr100` | 3 / 4 | 1 / 1 | 3 / 2 | 2 / 1 | 0 / 0 | 0 / 0 | 0.084 / 0.017 |
| `gamepad-corner-15mps-thr50` | 3 / 3 | 0 / 0 | 2 / 2 | 1 / 0 | 0 / 0 | 0 / 0 | 0.010 / 0.007 |
| `launch-lock` | 33 / 30 | 12 / 6 | 13 / 5 | 13 / 3 | 0 / 0 | 0 / 0 | - / - |
| `lock-22mps-throttle0-kbd` | 20 / 34 | 8 / 10 | 7 / 7 | 3 / 4 | 19 / 16 | 0 / 0 | - / - |
| `lock-22mps-throttle0` | 36 / 32 | 6 / 6 | 6 / 7 | 4 / 4 | 16 / 17 | 0 / 0 | - / - |
| `lock-22mps-throttle100-kbd` | 16 / 32 | 4 / 7 | 3 / 2 | 2 / 1 | 16 / 14 | 0 / 0 | - / - |
| `lock-22mps-throttle100` | 37 / 33 | 7 / 9 | 5 / 2 | 4 / 2 | 23 / 22 | 0 / 0 | - / - |
| `tighten-22mps` | 17 / 15 | 9 / 4 | 4 / 3 | 3 / 2 | 31 / 12 | 0 / 0 | - / - |
| `tighten-27mps` | 14 / 14 | 3 / 2 | 3 / 3 | 1 / 1 | 13 / 9 | 0 / 0 | - / - |

- 4 runs pass all the limits: the cone run, the half-power corner, the
  half-trigger gamepad corner at 10 m/s and the tightening turn at
  27 m/s. In the round 5 runs only the half-power corner passed.
- The full-lock launch improved the most. The rear wheels turn by 5 deg
  (was 13 deg), and the shake fell from 12 to 6 deg at the front and from
  13 to 3 deg at the rear.
- In the tightening turn at 22 m/s, the front shake fell from 9 to 4 deg
  and the lift from 31 to 12 mm.
- The yaw ripple fell in every full-power run.
- Full braking with full lock lifted a rear wheel by 30 to 37 mm (round 5:
  21 to 23 mm). We ran the two runs again on the same tree, with round 6
  and with the old rows (`"upright"`). Round 6 lifted 29 and 29 mm, and the
  old rows 32 and 24 mm. So the drive reaction does not cause it. It came
  with another change since round 5, or it is the spread between runs.
  The front shake in these runs moved between 9 and 23 deg from run to
  run.

### Round 5 checks again

BobSim is `eed0aba`, bundle `orion-baseline-3`, at 15 m/s. The drive
torque reaction does not change the steady-state and transient checks
beyond the run-to-run spread. The drive force in these runs is small.

| Check | Round 5 | Round 6 | BobSim |
| ----- | ------: | ------: | -----: |
| Understeer gradient, steady state (deg/g) | -1.50 | -1.49 | 0.38 |
| Understeer gradient, ramp steer (deg/g) | -1.11 | -1.10 | 0.42 |
| Handwheel angle gradient, steady state (deg/g) | 27.2 | 26.6 | 17.4 |
| Handwheel angle gradient, ramp steer (deg/g) | 30.5 | 30.6 | 17.9 |
| Sideslip gradient, steady state (deg/g) | -1.77 | -1.76 | 0.53 |
| Maximum lateral acceleration, steady state (m/s^2) | 10.0 | 10.0 | 9.9 |
| Step steer yaw gain (1/s) | 1.04 | 1.02 | 1.70 |
| Step steer yaw overshoot (%) | 45 | 43 | 12 |
| Step steer lateral acceleration rise time (s) | 0.119 | 0.134 | 0.036 |
| Sine steer 1 Hz yaw gain (1/s) | 1.41 | 1.42 | 1.71 |
| Sine steer 1 Hz yaw phase (deg) | -6.9 | -6.8 | -8.8 |
| 0 to 60 km/h (s) | 1.49 | 1.47 | - |
| Top speed (m/s) | 39.35 | 39.23 | - |

### Playback check

`playback` replayed 5 s of the drive log of the 10 m/s full-trigger run.
The yaw rate after the trigger peaked at 0.374 rad/s (drive: 0.372) and
fell to 0.113 rad/s (drive: 0.103). The speed 3 s after the trigger was
31.2 m/s (drive: 31.4), and the inside front load fell to 37 N (drive:
40 N).

## Round 7 results

Round 7 moves the physics checks to BeamNG.tech (see
[BeamNG.tech backend](#beamngtech-backend)) and works on the tire. It
first tried option 2 of [The front at the trigger](#the-front-at-the-trigger).
All runs below are on BeamNG.tech at 100 steps per second, unless a
table says otherwise.

### Upright mass

`UPRIGHT_EXTRA_KG` moves mass from the payload box into the upright nodes
of each corner, so that the stiffness budget lets the upright beams and
the tie-rod hydro be stiffer. The generator now keeps the mass, CG and
inertia of the whole car exact when it moves mass: the box gives up the
moved mass and its second moment.
`test_mass_moved_into_the_uprights_keeps_the_whole_car_inertia` checks
this. The cost is a narrower box:

| Moved mass | Box half-width (m) | Core torsion (kN m/rad) | Front steer compliance (mdeg/(N m)) |
| --- | ---: | ---: | ---: |
| None | 0.105 | 186 | 52.8 |
| 1 kg in each front upright | 0.086 | 174 | 45.1 |
| 1 kg in each upright | 0.061 | 166 | 45.4 |

The `frame` variant cannot take 1 kg in every upright, because its
payload second moment would be negative.

We ran the abuse suite, the steady state and the step steer at 15 m/s on
BeamNG.drive, and the trigger corners again on BeamNG.tech. Three
BeamNG.drive runs of the model without moved mass give the spread.

| Gamepad corner, full trigger, 15 m/s | No moved mass | 1 kg front | 1 kg each corner |
| --- | --- | --- | --- |
| Inside front steer swing (deg), BeamNG.drive | 2.74 to 3.03 | 2.40 | 2.36 |
| Inside front steer swing (deg), BeamNG.tech | 3.26 | 2.30 | - |
| Side velocity 1 to 3 s after the trigger (m/s), BeamNG.drive | -2.72 to -2.73 | -3.52 | -4.39 |
| Side velocity 1 to 3 s after the trigger (m/s), BeamNG.tech | -2.84 | -3.48 | - |
| Yaw ripple 1 to 3 s after the trigger (rad/s), BeamNG.drive | 0.015 to 0.018 | 0.050 | 0.012 |
| Yaw ripple 1 to 3 s after the trigger (rad/s), BeamNG.tech | 0.016 | 0.044 | - |

- At the trigger, the inside front wheel turns 12% to 30% less at
  15 m/s and 24% to 37% less at 10 m/s. This was the target.
- The car slides more under power. With 1 kg in each upright, the
  lateral acceleration 1 to 3 s after the trigger also falls from 7.8 to
  6.7 m/s^2.
- With 1 kg in the front uprights, the yaw ripple under power is about
  three times larger at 15 m/s.
- In the braking abuse runs the front wheels shake more. At 27 m/s with
  30% steer, the shake goes from 1.9 to 5.6 deg and the lift from 12 to
  33 mm. 3 of 22 abuse runs pass, against 4 of 22 without moved mass.

So `UPRIGHT_EXTRA_KG` stays at 0, and the unsprung mass of the model
stays equal to `vehicle.yml`. On BeamNG.drive the game's wheel load
estimate read 17% low with moved mass. On BeamNG.tech it reads the same
with and without moved mass, at rest and while driving. So that reading
was not the cause.

### Tire carcass

The round 6 tire (see [Tire fit](#tire-fit)) has a cornering stiffness
34% low at 650 N and 48% low at 1100 N. Its trail is 40% and 33% long.
Stiffer L-beams fix both at small slip, but the tire then becomes
unsteady 1 to 2 deg past its Fy peak. Round 7 looked for the cause in
four steps on the [tire rig](#tire-rig), with slip angles to 14 deg. The
percentages are errors against PAC2002. "Unsteady from" is the first slip
angle at which the rig held the slip angle only to 0.2 deg or worse (one
standard deviation).

**Step 0, the rig.** The tire with L-beams 3 times stiffer and 0.07 kg hub
nodes became unsteady from 11 deg at 650 N with the default rig
controller. It did about the same with a 10 ms link filter (12 deg), with
the same filter and stiffer speed gains (11 deg), and with a slower slip
angle loop (11 deg). So the rig controller is not the cause.

**Step 1, the friction transition.** Each change is on the same tire:

| Change | Fy peak at 650 N (N) | Peak slip angle at 650 N (deg) | Unsteady from, 650 N / 1100 N (deg) |
| --- | ---: | ---: | --- |
| None | 1588 (+2%) | 8.8 | 11 / 11 |
| Stribeck velocity 3 times longer (`stribeckVelMult` 3) | 1637 (+5%) | 11.0 | 12 / 12 |
| Tire sliding friction 1.4 times higher, which cancels the asphalt drop from 0.98 to 0.70 | 1644 (+5%) | 11.0 | 12 / 12 |
| `softnessCoef` 0.5 | 1588 (+2%) | 8.8 | 11 / 11 |
| PAC2002 | 1562 | 9.2 | - |

A smoother friction transition moves the peak and the onset by 1 deg.
The cornering stiffness does not change.

**Step 2, more rays.** A 24-ray tire with the same wheel mass and the same
sums of tread, sidewall and L-beam rates (16/24 of each rate):

| Load (N) | Metric | 24 rays | 24 rays, L-beams x3 |
| --- | --- | ---: | ---: |
| 650 | Cornering stiffness | -49% | -31% |
| 650 | Trail | +101% | +88% |
| 650 | Unsteady from (deg) | steady to 14 | 10 |
| 1100 | Cornering stiffness | -61% | -42% |
| 1100 | Trail | +66% | +36% |
| 1100 | Unsteady from (deg) | 9 | 12 |

More rays make the tire softer and do not fix the onset.

**Step 3, side reinforcement beams.** `enableTireSideReinfBeams` adds four
beams to each ray of the pressure wheel. They join each hub node to the
tread nodes one and two rays along, on the same side. They ran at
50 kN/m in both directions with 25 N s/m of damping, on 0.07 kg hub
nodes:

| Load (N) | Metric | L-beams x2 | x3 | x4 | x5 | PAC2002 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 650 | Cornering stiffness | -29% | -23% | -18% | -16% | 24814 N/rad |
| 650 | Trail | +22% | +16% | +8% | +8% | 31.2 mm |
| 650 | Mz peak | -15% | -22% | -26% | -29% | 29.3 N m |
| 650 | Fy drop from the peak to 12 deg | 1.0% | 1.2% | 1.1% | 2.2% | 1.5% |
| 1100 | Cornering stiffness | - | -26% | -20% | -16% | 32760 N/rad |
| 1100 | Trail | - | +6% | +1% | -2% | 43.6 mm |
| 1100 | Mz peak | - | -3% | -7% | -10% | 57.4 N m |
| 1100 | Fy drop from the peak to 12 deg | - | 0.3% | 0.9% | 1.7% | 0.5% |
| - | Hub node budget used | 101% | 102% | 103% | 104% | - |

Each of these tires was steady to 14 deg at every load that it ran. The
x2 tire did not run at 1100 N, because the game crashed (see
[Game crash checks](#game-crash-checks)).
The x5 tire falls faster than PAC2002 past its peak.

**The hub node budget.** Each tread node and each hub node ends two side
reinforcement beams (`pressureWheels.lua`). The first count left them out
and gave 93% for the x4 tire. With them, all four tires exceed the hub
node limit. 0.07 kg hub nodes also make the wheel 0.48 kg heavier. The
generator takes that mass from the upright nodes, and that softens the
steering path of the `core` variant:

- The front steer compliance goes from 52.8 to 63.2 mdeg/(N m).
  `test_steer_compliance_is_inside_the_budget_limit` allows 53.
- The rear toe goes from 0.77 to 0.97 deg per kN of side force. The
  round 2 car spun under full throttle at 1.1 deg/kN.
- The mass cannot come from elsewhere. From the axle nodes, the front
  compliance is 78.9 mdeg/(N m). From the sprung body, the payload has no
  lateral second moment left for 1.9 kg at the wheel centres.
- Two rig sweeps of the x4 tire on 0.07 kg hub nodes parted at 10.4 s at
  650 N. Every other tire repeated bit-identically.

**S4r.** S4r is the x4 carcass on 0.055 kg hub nodes. The hub ring beams
(`hubTreadBeamSpring` and `hubPeripheryBeamSpring`, between hub nodes) use
a 1400 rad/s target instead of 2400 rad/s. The hub-to-axle beams
(`hubSideBeamSpring` and `hubReinfBeamSpring`) do not change. The hub
nodes then use 99.7% of their budget, and the tread nodes 74%. The steer
compliance and the rear toe equal the base car, on the `core` and the
`frame` variant. Softer hub-to-axle beams (1800 rad/s) would make the
rear compliance of the `frame` variant 24.6 mdeg/(N m) instead of 22.8.
The test allows 23. S4r is not in the generator.

| Load (N) | Metric | Base tire | S4r | PAC2002 |
| --- | --- | ---: | ---: | ---: |
| 300 | Cornering stiffness (N/rad) | 12483 (-4%) | 15486 (+19%) | 12999 |
| 300 | Trail | +122% | +137% | 16.3 mm |
| 650 | Cornering stiffness (N/rad) | 16494 (-34%) | 17596 (-29%) | 24814 |
| 650 | Trail | +40% | +25% | 31.2 mm |
| 650 | Mz peak | +46% | -29% | 29.3 N m |
| 650 | Peak slip angle (deg) | 10.2 | 8.3 | 9.2 |
| 650 | Fy drop from the peak to 12 deg | 0.4% | 2.4% | 1.5% |
| 1100 | Cornering stiffness (N/rad) | 16981 (-48%) | 24571 (-25%) | 32760 |
| 1100 | Trail | +33% | -1% | 43.6 mm |
| 1100 | Mz peak | +43% | +7% | 57.4 N m |
| 1100 | Peak slip angle (deg) | 12.0 | 11.2 | 10.3 |

The Fy peak of both tires is within 3% of PAC2002 at every load. S4r is
steady to 14 deg at all three loads. Two sweeps in two game sessions gave
bit-identical CSVs. The soft hub ring costs some stiffness: on 0.07 kg hub
nodes the x4 tire was 18% and 20% low.

We ran all 22 abuse runs, the gamepad corners, the steady state, the step
steer and the ramp steer at 15 m/s, 0 to 60 km/h and the top speed. Both
cars were on the same commit. BobSim is `eed0aba`, bundle
`orion-baseline-3`. The three hardest abuse runs and the top speed ran
twice, and each repeat was bit-identical.

| Check | Base | S4r | BobSim |
| --- | ---: | ---: | ---: |
| Abuse runs that pass (of 22) | 4 | 3 | - |
| Front shake, brake at 27 m/s, full lock (deg) | 20 | 13 | - |
| Front shake, brake at 37 m/s, full lock (deg) | 21 | 23 | - |
| Front wheel maximum, brake at 37 m/s, full lock (deg, limit 36.6) | 39 | 43 | - |
| Front shake, `launch-lock` (deg) | 9 | 12 | - |
| Front shake, lock at 22 m/s, no throttle, keyboard (deg) | 9 | 11 | - |
| Front shake, lock at 22 m/s, full throttle (deg) | 11 | 11 | - |
| Front shake, `tighten-22mps` (deg) | 3.4 | 3.9 | - |
| Yaw ripple 1 to 3 s after a full trigger, 10 m/s (rad/s) | 0.023 | 0.112 | - |
| Yaw ripple 1 to 3 s after a full trigger, 15 m/s (rad/s) | 0.016 | 0.117 | - |
| Rear toe swing 1 to 3 s after a full trigger, 15 m/s (deg) | 0.59 | 1.36 | - |
| Understeer gradient, steady state (deg/g) | -1.07 | -0.98 | 0.38 |
| Sideslip gradient, steady state (deg/g) | -1.78 | -1.18 | 0.53 |
| Handwheel angle gradient, steady state (deg/g) | 27.0 | 25.7 | 17.4 |
| Understeer gradient, ramp steer (deg/g) | -0.66 | -0.72 | 0.42 |
| Step steer lateral acceleration rise time (s) | 0.134 | 0.116 | 0.036 |
| Step steer yaw overshoot (%) | 45.6 | 43.0 | 11.7 |
| Step steer yaw gain (1/s) | 1.03 | 0.93 | 1.70 |
| Step steer lateral acceleration gain ((m/s^2)/rad) | 15.4 | 14.1 | 25.8 |
| 0 to 60 km/h (s) | 1.454 | 1.464 | - |

- The steady state and the step timing move toward BobSim. The step
  gains and the ramp gradient move away from it.
- Past the limit, the front shakes more in four runs and less in one.
- Under power in a corner, the yaw ripple is 5 to 7 times larger and the
  rear toe swings twice as far.
- The lost pass is `abuse-cone-nose`: "the cone was 0.80 m inside the
  nose at the first contact". This is probably a contact artifact, not a
  tire effect.

A third car had the base carcass with only the soft hub ring. It ran the
gamepad corners and the hardest abuse runs:

| Check | Base | Soft hub ring only | S4r |
| --- | ---: | ---: | ---: |
| Front shake, brake at 37 m/s, full lock (deg) | 21 | 24 | 23 |
| Front shake, `launch-lock` (deg) | 9 | 11 | 12 |
| Front shake, lock at 22 m/s, no throttle, keyboard (deg) | 9 | 10 | 11 |
| Yaw ripple 1 to 3 s after a full trigger, 10 m/s (rad/s) | 0.023 | 0.016 | 0.112 |
| Yaw ripple 1 to 3 s after a full trigger, 15 m/s (rad/s) | 0.016 | 0.029 | 0.117 |
| Rear toe swing 1 to 3 s after a full trigger, 15 m/s (deg) | 0.59 | 0.68 | 1.36 |

So the soft hub ring makes the front shake more at the limit, and the
stiffer carcass causes the yaw ripple under power. The stiffer tire
probably drives the rear toe compliance harder under power. The model
keeps the base tire. A stiffer carcass probably needs a stiffer rear toe
path or more hub node budget first.

### Game crash checks

BeamNG.tech crashed once in C++, about 40 s into the 650 N sweep of the
x2 tire. At the same time, Windows logged an NVIDIA driver reset: event
153 of `nvlddmkm` three times, then event 4101 of `Display`. The reset
blanked every screen of the PC. The same sweep, which is deterministic,
then ran again with no crash. So the crash probably came from the driver
reset, not from the physics.

After that, we read the Windows System log for those events and counted
the game's crash dumps after each game session. 13 sessions gave no new
events and no new dumps. They include two rig sweeps of S4r, both
car checks above and the second runs of the hardest abuse runs.

Rendering does not change the physics. A step steer gave bit-identical
CSVs at the default graphics, at the Lowest preset in a 640 x 480 window,
and with no rendering (`-headless -gfx null`).

### 0 to 60 km/h against BobSim

BobSim's Orion FMU (BobSim `eed0aba8`, `vehicle.yml` at `06295995`) gives
0 to 60 km/h in 1.379 s with a 0.1 s pedal ramp. With a 0.25 s ramp it
gives 1.451 to 1.457 s. A true pedal step stops the FMU solver at about
80 ms. The model's motor torque reaches 183 N m 0.1 s after a full pedal
step, so the 0.1 s ramp is the closer comparison. The model gives
1.454 s.

The gap comes from the motor limits. The model uses the VCU torque map of
competition Orion (see [How the model maps vehicle.yml](#how-the-model-maps-vehicleyml)):
210 N m to 2400 rpm, then less. `vehicle.yml` gives 220 N m to 3470 rpm,
where its 80 kW limit starts. The logged motor torque is the VCU map less
the motor's friction (then 0.5 N m), within 0.05 N m. No battery, inverter or
pedal limit takes part. A diagnostic run gave the model the `vehicle.yml`
motor instead:

| Time after the pedal step (s) | 0.5 | 1.0 | 1.2 | 1.35 |
| --- | ---: | ---: | ---: | ---: |
| Model, VCU map: ax (m/s^2) | 12.1 | 12.1 | 11.8 | 11.5 |
| Model, VCU map: motor torque (N m) | 209 | 209 | 209 | 204 |
| Model, `vehicle.yml` motor: ax (m/s^2) | 12.7 | 12.6 | 12.5 | 12.1 |
| BobSim: ax (m/s^2) | 12.2 | 12.6 | 12.4 | 12.2 (1.35 to 1.4 s) |

With the `vehicle.yml` motor the model gives 1.385 s, against BobSim's
1.379 s. So the 5% gap is 210 against 220 N m, and the late drop is the
taper of the VCU map above 2400 rpm. The generator keeps the VCU map.

## Round 8 results

Round 8 matched the car's pitch to the real Orion. All runs are on
BeamNG.tech at 100 steps per second, as in round 7.

### Pitch on the real car

The team's GoPro HERO10 clip GX010162 from the 12/08 COTA test day has
the camera's own IMU data in it. The camera sat on the main hoop. The
method:

1. Read the GPMF (GoPro metadata) streams from the MP4: the accelerometer
   and the gyro at 199 Hz, GPS at 10 Hz and the GPS time.
2. Find the camera's axes in the car from the data. The car's up axis is
   the accelerometer at rest with the driver in. Its yaw axis is the main
   axis of the gyro while driving. Its forward axis comes from a fit of
   the accelerometer to the GPS speed change.
3. Sync the clip to the car's telemetry (`drive_day` 93, about 20 Hz).
   The GPS time gives the clip start, 17:28:15.77 UTC. A fit of the motor
   torque and the brake pressure to the camera's forward acceleration
   gives 1.265 s of logging lag, with r = 0.967.
4. Move the acceleration to the CG. The camera is 0.93 m above it:
   ax at the CG = ax at the camera - 0.93 m times the pitch acceleration.
5. Take the pitch rate about the car's axes, with the roll angle from the
   roll rate, high-passed at 0.1 Hz.
6. Estimate the frequency response from ax to pitch over the whole drive,
   120 s to 240 s of the clip: H1 = S(ax, pitch rate) / S(ax, ax) / (j 2
   pi f), with 4 s windows.

The camera pose comes from a photo match of a parked frame (clip 100 s,
7 points, 3.9 px RMS): (-1.012, 0.035, 1.208) m in the vehicle frame,
21.5 deg pitched down, 0.1 deg yaw and -1.8 deg roll. The IMU axes give
the same pitch and less than 2 deg of yaw. A first match used a frame in
a 0.7 g corner and gave 9.7 deg of yaw, because the image stabilisation
lags and had moved that frame by about 7 deg. The CG is 0.28 m high, so
the lever arm is 0.93 m. A regression on the data gave 0.80 m to 0.92 m.
At 0.85 m, 0.90 m and 0.93 m the peak and the low-frequency gain are the
same.

| Real car, ax to pitch | Whole drive | 120 s to 180 s | 180 s to 240 s |
| --- | ---: | ---: | ---: |
| Gain at 0.5 Hz to 1.5 Hz (deg/g) | 1.00 | 0.96 | 1.12 |
| Peak (deg/g) | 1.85 | 1.80 | 1.96 |
| Peak frequency (Hz) | 3.75 | 4.00 | 2.75 |

A second-order fit, weighted by the coherence, gives 1.18 deg/g, 4.2 Hz
and a damping ratio of 0.40. The mean coherence from 0.5 Hz to 8 Hz is
0.36: the drive has few large ax events, and the camera mount shakes.

![Pitch per g of ax: the real car against BeamNG at dampers x1.0 and x1.15 and against BobSim, with the coherence of the real car's estimate](pitch_frf_1208.png)

BobSim with the same damper curve is more damped than the real car. Its
step fits give damping ratios of 0.7 and more, and its response has no
peak. Before round 8, BeamNG was less damped than the real car: a peak of
2.2 deg/g.

### Where the damping goes

A shaker in the game (scratch Lua, not in the repo) pushed one corner's
chassis pickups up and down with 150 N at 1 Hz to 16 Hz. The parked car
stood on `smallgrid`. The Lua logged every 0.5 ms physics step. It read
the damper beam's force with `obj:getBeamStressDamp`.

- The damper beam's velocity flips sign on every physics step. That is a
  1000 Hz alternation of 0.07 m/s at rest and 0.1 m/s to 0.3 m/s while
  the corner moves. It is larger than the beam's real velocity at 2 Hz to
  8 Hz.
- The 60 Hz damping cutoff keeps the alternation bounded. But it also
  cuts the slow damping force. At 2 Hz to 8 Hz the beam gives 37% to 39%
  of the curve's force at the front and 55% to 64% at the rear.
- The alternation also gives a static force: -24 N to -56 N at the
  front damper while the corner moves.
- With a 20 Hz cutoff the front gave 10% to 12%. With 500 Hz the car
  exploded, as in [Stability rules](#stability-rules).
- With the damper end nodes and the spring pickups at 3.5 kg on their
  old beams, the alternation stopped. The beams then gave 90% to 98% of
  the curve at both corners.

The cause is the end nodes. The front damper ends on the lower ball joint
`lo`, 0.59 kg on 9 stiff beams. It alternated even with the dampers at
x0.3, so it is at the limit of the step on its own. The rear damper ends
on `uo`, 0.54 kg. Its rebound rate is 4148 N s/m to 5320 N s/m on the
beam, so one step's damping is up to 6.7 times the reduced mass of its
two end nodes. The rear stopped alternating at x0.3.

A structural fix gives the end nodes more mass and keeps their old beam
rates. Inside the upright, that mass must come from the other upright
nodes. Their beams then get softer in the node budget. That took
the front steer compliance from 52.8 to 84.6 mdeg/(N m) and the rear from
22.5 to 35.6 mdeg/(N m) in linear statics, and the rear still alternated.
More unsprung mass than `vehicle.yml` is the other way, and round 7
rejected it (see [Upright mass](#upright-mass)). So the model keeps the
light end nodes and scales the dampers.

### Damper trim

`DAMPER_SCALE` in `generator/build.py` scales the four damper beams. The
scale was chosen by the pitch response, not by the curve. Five pitch
steps ran at each scale: full throttle from 0, 10 and 15 m/s, and full
brake from 15 and 25 m/s. A second-order fit to each step gives the
gain, the natural frequency and the damping ratio. The table gives the
mean peak of the five fitted responses:

| Damper scale | 1.0 | 1.1 | 1.15 | 1.2 | 1.3 | Real car |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Peak (deg/g) | 2.20 | 1.98 | 1.81 | 1.75 | 1.53 | 1.85 |

The model uses 1.15: a peak of 1.81 deg/g at 3.69 Hz, a gain of
1.10 deg/g and a mean damping ratio of 0.33.
`generator/data/pitch_1208.json` keeps the real car's numbers, the band
that a model must meet and the fits at 1.15.
`tests/test_beamng_damper_trim.py` checks the fits against the band and
checks that the file is for the scale in the generator. A new scale needs
new pitch runs.

What this means for the damper curve (#321): the real car has about half
the pitch damping that the `vehicle.yml` curve gives. Two estimates agree:

- At x1.15 the beams give about 40% (front) and 60% (rear) of the curve,
  times 1.15. That is 0.45 times the curve at the front and 0.7 times at
  the rear.
- A second set of pitch runs had healthy dampers. The damper end nodes
  `lo` and `uo` were 1.29 kg and 1.58 kg, on their old beams. Those beams
  give 87% to 97% of the curve. The mean peak was 2.71 deg/g at x0.4,
  2.06 deg/g at x0.5 and 1.62 deg/g at x0.6. The real car's 1.85 deg/g is
  at about x0.55, which is 0.5 times the curve at the wheels.

These runs are not the model: the heavier nodes add 0.7 kg (front) and
1.0 kg (rear) of unsprung mass to each corner. So the curve in
`vehicle.yml` may be too stiff against the car, or the car has compliance
that the curve does not see. Vehicle modeling should check the damper
settings of 12/08.

### Checks at x1.15

The whole car validation ran again at x1.15: the 22 abuse runs, the
BobSim checks at 15 m/s, 0 to 60 km/h and top speed, and the three
harshest abuse runs and top speed a second time. There was no instability
event and no game crash. Each repeat was bit-identical to its first run.

- Abuse runs: 5 of 22 pass every limit, against 4 at x1.0. The front
  shake rose by up to 3 deg (full lock at 22 m/s and full throttle: 11 to
  14 deg) and fell by up to 2 deg in other runs. Under full braking at
  full lock from 37 m/s, the front wheel lift fell from 32 mm to 22 mm.
- The gamepad corners at full trigger changed in both directions, by up
  to 0.006 rad/s of yaw ripple and 0.2 deg of steer swing:

| Gamepad corner, full trigger | x1.0, 10 m/s | x1.15, 10 m/s | x1.0, 15 m/s | x1.15, 15 m/s |
| --- | ---: | ---: | ---: | ---: |
| Yaw ripple 1 to 3 s after (rad/s) | 0.023 | 0.021 | 0.016 | 0.022 |
| Yaw swing in the first 1 s (rad/s) | 0.26 | 0.24 | 0.38 | 0.36 |
| Inside front road-wheel swing in the first 1 s (deg) | 1.9 | 2.1 | 3.3 | 3.1 |
| Pitch peak in the first 1 s (deg) | 1.83 | 1.78 | 1.76 | 1.71 |

- The BobSim checks moved by 2% or less, except the step steer's lateral
  acceleration peak time: 0.23 s at x1.0 and 0.28 s at x1.15. BobSim gives
  0.12 s.
- 0 to 60 km/h: 1.458 s, against 1.454 s at x1.0. Top speed: 39.2 m/s,
  the same.

### Motion ratio gap

The damper beam's motion ratio in the game is lower than the kinematic
value that the generator uses for the scaling:

| Motion ratio of the damper beam | Front | Rear |
| --- | ---: | ---: |
| Kinematics (`beam_motion_ratio`) | 0.819 | 0.539 |
| Game, shaker at 1 Hz to 10 Hz | 0.77 to 0.79 | 0.45 to 0.50 |
| Linear statics of the model | 0.752 | 0.457 |
| Linear statics, wishbone and upright beams x1000 | 0.789 | 0.506 |

About half of the gap is in the wishbone and upright beams, which are at
the node budget. The rest is between the kinematic model and the beam
model, and we did not find it. The gap takes 10% (front) to 20% (rear)
of the damping and of the wheel rate. The pitch trim absorbs it, because
the scale was fitted to the measured response.

### Tire air pressure

The tires had no air pressure in any round up to round 8. Up to r10 the
generator wrote the pressure-wheel option `dragCoef` 0. With it, the game reads
0 Pa in every tire pressure group (`obj:getGroupPressure`), and
`pressurePSI` does nothing: 9 psi, 12 psi and 15 psi gave bit-identical
car runs and rig sweeps. A stock pickup at 30 psi reads about 298 kPa.
With `dragCoef` 0.01 the front tires read 161 kPa at 9 psi and the rear
tires 179 kPa at 12 psi. The tire triangles then add almost no drag.
Round 7 fitted the tire beams without air. The legacy airless tire part
wrote 0 until we removed it on 2026-12-12.

Round 8 measured air at 12 psi (`dragCoef` 0.01) against the model on
the [tire rig](#tire-rig), at 12 m/s:

| Load (N) | Metric | No air (model) | Air, 12 psi | PAC2002 |
| --- | --- | ---: | ---: | ---: |
| 300 | Cornering stiffness (N/rad) | 12515 (-4%) | 14591 (+12%) | 12999 |
| 300 | Trail (mm) | 36.0 (+121%) | 37.0 (+127%) | 16.3 |
| 650 | Cornering stiffness (N/rad) | 16315 (-34%) | 16967 (-32%) | 24814 |
| 650 | Trail (mm) | 45.0 (+44%) | 44.0 (+41%) | 31.2 |
| 650 | Mz peak (N m) | 40.6 (+38%) | 24.1 (-18%) | 29.3 |
| 650 | Fy drop from the peak to 12 deg | 0.4% | 1.2% | 1.5% |
| 1100 | Cornering stiffness (N/rad) | 16820 (-49%) | 21801 (-33%) | 32760 |
| 1100 | Trail (mm) | 59.4 (+36%) | 45.9 (+5%) | 43.6 |
| 1100 | Mz peak (N m) | 80.4 (+40%) | 74.5 (+30%) | 57.4 |
| 300 to 650 | Vertical stiffness, rolling (kN/m) | 96 | 113 | 98.9 |
| 650 to 1100 | Vertical stiffness, rolling (kN/m) | 115 | 138 | 98.9 |
| 650 | Wheel centre height (mm) | 194.9 | 199.4 | - |
| 650 | Wheel centre rise from 5 to 30 m/s (mm) | 6.8 | 6.3 | - |

- The Fy peak of both tires is within 3% of PAC2002 at every load. Both
  are steady to 14 deg, except the tire with no air at 14 deg and 1100 N.
- Air shortens the trail at 1100 N to within 5% and lifts the cornering
  stiffness at 1100 N. At 650 N it changes the stiffness and the trail
  by 2 to 3 points. So the stiffer carcass (S4r) is still needed for
  650 N.
- The tire grows about the same with speed with and without air. So
  the growth is not an effect of the missing air. At 1100 N the rig did
  not reach 30 m/s.
- Air makes the tire 14% to 40% stiffer than the vertical stiffness of
  the `.tir` file.

The car with air in all four tires and the dampers at x1.15 ran the
whole validation and the pitch steps. There was no instability event and
no game crash, and each repeat was bit-identical.

| Check (dampers x1.15) | No air (model) | Air, 12 psi | BobSim |
| --- | ---: | ---: | ---: |
| Abuse runs that pass (of 22) | 5 | 3 | - |
| Front shake, brake at 27 m/s, full lock (deg) | 19 | 14 | - |
| Front shake, lock at 22 m/s, no throttle, keyboard (deg) | 8 | 13 | - |
| Yaw ripple after a full trigger, 10 m/s (rad/s) | 0.021 | 0.046 | - |
| Yaw ripple after a full trigger, 15 m/s (rad/s) | 0.022 | 0.075 | - |
| Mean deceleration, full brake from 25 m/s (g) | 1.15 | 1.11 | - |
| Mean deceleration, full brake from 37 m/s, abuse run (g) | 1.30 | 1.24 | - |
| Pitch peak, mean of 5 steps (deg/g) | 1.81 | 1.62 | - |
| Understeer gradient, steady state (deg/g) | -1.10 | -0.96 | 0.38 |
| Step steer yaw overshoot (%) | 45.5 | 53.7 | 11.7 |
| Step steer yaw gain (1/s) | 1.03 | 0.87 | 1.70 |
| 0 to 60 km/h (s) | 1.458 | 1.485 | - |

The braking rows are at full pedal, where the front wheels lock first.
They do not give the car's braking limit, which is 2.0 g. See
[Braking against the pedal](#braking-against-the-pedal). Air takes the
pitch peak below the real car's band, and it doubles or triples the yaw
ripple under power, as the stiffer S4r carcass did in round 7. Round 9
fitted the tire again with air on and made it the default. See
[Round 9 results](#round-9-results).

### Throttle scrub sensitivity

Under a full trigger in a gamepad corner, the yaw rate of the trimmed car
ripples at 2.5 Hz to 3 Hz. The ripple moves with the outside rear toe
(correlation -0.4 to -0.6). Five variants changed one candidate each, on
the car with the dampers at x1.15. Linear statics give the compliances.

| Variant (full trigger) | Ripple, 10 m/s (rad/s) | Ripple, 15 m/s (rad/s) | Yaw swing in the first 1 s, 15 m/s (rad/s) | Inside front steer swing, 10 / 15 m/s (deg) | Rear toe swing, 15 m/s (deg) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Model | 0.021 | 0.022 | 0.36 | 2.11 / 3.08 | 0.53 |
| Front upright beams x0.6: front steer compliance 52.8 to 72.4 mdeg/(N m) | 0.012 | 0.013 | 0.29 | 2.34 / 3.31 | 0.54 |
| Rear link beams x0.6: rear toe 0.77 to 0.95 deg/kN | 0.030 | 0.024 | 0.50 | 2.21 / 3.33 | 0.79 |
| Air in the front tires: front trail at 1100 N 59 to 46 mm | 0.025 | 0.027 | 0.39 | 2.13 / 3.35 | 0.52 |
| Front L-beams x3: stiffer front carcass, shorter trail | 0.029 | 0.041 | 0.39 | 2.17 / 3.08 | 0.62 |
| Air in all four tires | 0.046 | 0.075 | 0.49 | 1.95 / 3.39 | 1.09 |

At half trigger the ripple is 0.006 to 0.007 rad/s on the model, 0.019
with the softer rear toe and 0.022 to 0.028 with air in all four tires.

- The ripple is a rear axle effect. It grows with the rear toe
  compliance and with the rear tire stiffness. The most likely cause is
  the rear toe compliance (0.77 deg/kN) under the rear tire's side force.
- The front steer compliance does not cause the ripple. A softer front
  lowers it, partly because the car then corners at 15% less lateral
  acceleration.
- A shorter front trail does not lower the ripple. The stiffer front
  tires raise it, mostly through more lateral acceleration.
- The steer swing of the inside front wheel in the first second changes
  by 10% or less in every variant. That wheel's load falls to 10 N to
  50 N, so the swing comes mostly from the load transfer, not from a
  compliance.

Measurements on Orion that would settle it:

1. The rear toe against side force and against drive force. Put the
   chassis on stands, pull the rear tire sideways at the contact patch
   through a load cell, and read the toe with a laser on the rim. The
   model gives 0.4 deg at 500 N. Then hold the wheel and let the motor
   pull the chain at low torque, and read the toe again.
2. The front steer compliance. Lock the steering wheel, apply a known
   moment about the kingpin at the front tire, and read the road wheel
   angle. The model gives 2 deg at 40 N m.
3. A throttle step in a steady corner, with the yaw rate at 200 Hz and
   the steering angle logged. It shows whether the real car has a 2.5 Hz
   to 3 Hz yaw mode under power. The 12/08 clip has only 3.5 s of
   throttle in corners, and the telemetry extract has no steering angle.
   Its 2 Hz to 4 Hz yaw band is 0.05 to 0.10 rad/s there and 0.03 rad/s
   on the straight, but driver input can cause that.

### Rear toe compliance

The rear toe moved 1.16 deg per kN of side force at the contact patch
and 1.28 deg/kN under drive force (linear statics, 100 mm brake arm).
The team's estimates for the real car are much stiffer. None is a
measurement on Orion:

- Orion's archived rear-assembly FEA gives 0.236 deg of toe and
  0.203 deg of camber in the full combined case (R4), and 0.060 deg of
  toe without the vertical load (R3). That is about 0.12 deg/g. The
  review in #unsprung-minions found its bearing part wrong. See the
  [Notion page](https://app.notion.com/p/28ae26707bba80c78053d5ab56d660cd).
- An alumni measurement on an earlier car gave a rear toe stiffness of
  about 0.1 deg per 1000 N, with the centre-lock joint as the weak point.
- The control-arm FEA of the 2027 car, not Orion, gives +0.031 deg/g of
  front toe and +0.0023 deg/g of rear toe per corner. It takes the
  uprights as near rigid and leaves out the rack and the chassis. See the
  [Notion page](https://app.notion.com/p/42de26707bba8196ae8ed23a248077f8).
- A [steering and compliance test procedure](https://app.notion.com/p/319e26707bba80b58cb3e4d892bf90cf)
  exists, with no results yet.

So the provisional target is 0.1 to 0.15 deg/kN under side force and
under drive force. Every rear upright node already uses 90% to 100% of
its stability budget, so no beam can simply get stiffer.
[`toe_alloc.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/simulation/beamng/generator/toe_alloc.py)
moves rate between the rear upright's beams and the links from the
upright to the chassis: the wishbone legs and the toe link. An adjoint
gives each beam's effect on the toe. The wishbone legs and the toe link
carry most of it. Each node can use its whole budget, less the load of
its other beams, so the inner pickups' headroom goes to their legs. The
wishbone pivot links keep their rates, because they hold the ball
joints fore and aft (see **Wishbones**). The objective also holds the
wheel centre's fore-aft and side compliance and the toe under a pure
aligning moment, so the wheel does not get softer elsewhere.
`build.REAR_UPRIGHT_RATE_SCALE` is its result. Run
`python -m beamng.generator.toe_alloc` again after a change to the rear
corner. The split stiffens the upper and lower wishbone legs, the toe
link and the diagonals from the ball joints to the axle, and it softens
beams that carry little toe, to 0.3 times at the least.

| Rear corner, linear statics | Without the split | Split of r12 | The split | Upper ball joint mass, with its split |
| --- | ---: | ---: | ---: | ---: |
| Toe, side force at the contact patch (deg/kN) | 1.16 | 0.47 | 0.42 | 0.13 |
| Toe, side force at the wheel centre (deg/kN) | 0.78 | 0.52 | 0.42 | 0.32 |
| Toe, drive force (deg/kN) | 1.28 | 0.87 | 0.35 | 0.33 |
| Toe, aligning moment (mdeg/(N m)) | 22.4 | 22.7 | 20.2 | 19.7 |
| Wheel centre, fore-aft under drive force (mm/kN) | 5.4 | 5.3 | 5.3 | 5.0 |
| Rear steer compliance, `core` (mdeg/(N m)) | 22.7 | 22.7 | 20.2 | 19.7 |

The split applies to the default `core` chassis only. On the `frame`
chassis it made the rear steer compliance worse. The ball joints still
move 1.0 mm/kN fore and aft.

The last column moves mass inside the rear upright: the back node's
share drops from 25% to 12%, and the upper ball joint gets most of it
(0.76 kg against 0.54 kg). The unsprung total is the same, and the rear
unsprung CG goes up 7 mm. That reaches the target at the contact patch.
A larger shift breaks the 23 mdeg/(N m) rear steer limit of the `frame`
chassis. On BeamNG.tech with the CFD balance (runs `t70_*`) it gave the
same spins and oscillation in the scrub corners on both grips as the
split alone. The gamepad full-throttle ripple was 0.026 and 0.020 rad/s
from 10 and 15 m/s, against 0.042 and 0.023 rad/s, and one more abuse
run failed. It is not in the model. Gray decides.

The full validation with the split, on the `vehicle.yml` balance (runs
`t67_val_yml_split3`): no spins in the 9 scrub corners on either grip,
a gamepad full-throttle ripple of 0.009 and 0.014 rad/s from 10 and
15 m/s, and 7 abuse runs pass. The split's tool fix (the cap check after
the floor) moves single beams of the table by up to 5% and the toe by
less than 1%.

Full-throttle corners on BeamNG.tech on 2026-12-11 (runs `t54_*`), with
the `vehicle.yml` aero balance and the 70 mm arm. These runs used an
earlier split from the same tool, without the aligning moment term, which
gave 0.45 and 0.71 deg/kN. The car corners at 20, 25 and 30 m/s
with a steer of 0.12, 0.18 and 0.25, then the throttle goes to 100%.
"Osc" is the yaw rate's rms in the 1.5 Hz to 8 Hz band, 0.3 s to 3 s
after the throttle step, averaged over the runs in each lateral
acceleration band:

| Variant | Osc, 6.5 to 9.5 m/s^2 (rad/s) | Osc, 9.5 to 12 m/s^2 (rad/s) | Highest lateral acceleration at a steer of 0.25 without a spin (m/s^2) |
| --- | ---: | ---: | ---: |
| r11 | 0.041 | 0.057 | 12.7 |
| The split | 0.012 | 0.056 | 13.0 |
| +2 kg in each rear upright | 0.017 | 0.035 | 10.4 |
| The split and +2 kg | 0.011 | 0.010 | 10.7 |

- The split cuts the oscillation in mid-speed corners by about 3 times
  and keeps the grip.
- The whole validation with the split, at 9 psi with the `vehicle.yml`
  balance (runs `t60_val_B_yml`), is as good as r11 or better. 7 abuse
  runs pass, against 5. The gamepad full-throttle ripple is 0.007 rad/s
  from 10 and 15 m/s, against 0.013 and 0.021 rad/s. The other abuse
  results are the same to 2 deg and 10 mm. The pitch steps do not
  change.
- 2 kg in each rear upright, moved from the sprung mass, reaches the toe
  target under side force. But it costs about 2 m/s^2 of grip at full
  lock, and it moves mass off the chassis. It is not in the model. Gray
  decides.
- The front stays as it was. No front number is trustworthy enough to
  set a target.

**The rear toe bar.** Since 2026-12-12 each rear kingpin bar from the
tie-rod inner pickup to the outer axle node has a spring of
2354 N m/rad (`REAR_TOE_BAR_RATE` in `generator/build.py`). Gray
approved it. A torsion bar adds rate about the kingpin without a new
beam on the upright, and its share of each node's budget is small. With
it, the busiest node, the lower ball joint, uses 96% of its budget. The
build's frequency cap counts the bar, and it softens the rear upright
beams by about 0.14%. Linear statics, `core` chassis:

| Rear corner | Without the bar | With the bar | Team estimate |
| --- | ---: | ---: | ---: |
| Toe, drive force (deg/kN) | 0.35 | 0.125 | 0.1 to 0.15 |
| Toe, side force at the contact patch (deg/kN) | 0.42 | 0.18 | 0.1 to 0.15 |
| Toe, side force at the wheel centre (deg/kN) | 0.42 | 0.27 | - |
| Rear steer compliance (mdeg/(N m)) | 20.2 | 15.7 | - |

- The toe under drive force is now inside the team's estimate. The
  estimate is not a measurement. The toe under side force at the patch
  is still a little above it. A bar of about 2800 N m/rad puts both at
  the edges of the band (0.10 and 0.15 deg/kN). The checks ran with
  2354 N m/rad.
- Under drive force the rear wheels toe in. Under side force the outer
  rear wheel toes out, which steers the car into oversteer. The bar
  makes both smaller.
- In the game, a throttle step in a straight line at 6 m/s gives
  0.08 deg of toe-in per kN of drive force at each rear wheel, against
  0.18 deg/kN without the bar. The statics put the drive force at the
  wheel centre and the game at the contact patch, so the two differ.
- In the replay (runs `d_*`, see
  [Rear sliding friction](#rear-sliding-friction)), the bar alone
  changes little: 6 spins and 5 slides, as without it. With the rear
  sliding friction at 1.4 on grip 0.45, it gives 1 to 2 spins and 8 to
  9 slides, against 2 spins and 7 slides without it. A bar that takes
  the toe under drive to zero (6086 N m/rad) gives about the same.

## Round 9 results

Round 9 put air in the tires and fitted the tire again with the air on.
The mod has both tires as parts of the "Tires" slot, so the game can
compare them: the pressurized tire (the default) and the legacy airless
tire of r10 (config `base_airless`). All runs are on BeamNG.tech at 100
steps per second, as in round 8.

### Tire refit with air

The air part has the pressure-wheel option `dragCoef` 0.01 and
`pressurePSI` from the `.tir` file's inflation pressure, 82737 Pa
(12.0 psi). The tire held only 10.8 psi of it at rest (see
[Air pressure at rest](#air-pressure-at-rest)), so the fit below is at
10.8 psi. With air the side beams are in tension, so their expansion
rate (`wheelSideBeamSpringExpansion`) sets the vertical stiffness, not
their compression rate. The sidewall rate from 55 kN/m down to 5 kN/m
changed the stiffness by 2 kN/m or less. The fit changes two things on
the air tire:

- The side beam expansion rate is 0.25 of the model's rate, 42.6 kN/m.
  That gives the vertical stiffness of the airless tire again and lifts
  the cornering stiffness at 650 N.
- Side reinforcement beams with 25 N s/m of damping and only 1 kN/m of
  spring. At 0.25 alone the tire went unsteady from 12 deg slip at
  1100 N. So did 0.30 and 0.35. The damping holds it steady to 14 deg:
  1, 5, 7.5, 15 and 50 kN/m with damping all held it, and 5 kN/m with no
  damping did not. The spring raises the car's yaw ripple (see
  [Yaw ripple with air](#yaw-ripple-with-air)), so it is low.

Tire rig, 12 m/s, against PAC2002:

| Load (N) | Metric | Airless (r10) | Air, round 8 (no refit) | Air, expansion x0.25 | Air, x0.25 and reinforcement 50 kN/m | Air, x0.25 and reinforcement 1 kN/m (r11) | PAC2002 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 300 | Cornering stiffness (N/rad) | 12515 (-4%) | 14591 (+12%) | 14371 (+11%) | 13826 (+6%) | 14081 (+8%) | 12999 |
| 300 | Trail (mm) | 36.0 | 37.0 | 37.9 | 40.0 | 38.0 | 16.3 |
| 650 | Cornering stiffness (N/rad) | 16315 (-34%) | 16967 (-32%) | 20126 (-19%) | 15976 (-36%) | 18140 (-27%) | 24814 |
| 650 | Trail (mm) | 45.0 (+44%) | 44.0 (+41%) | 39.8 (+28%) | 44.4 (+42%) | 46.5 (+49%) | 31.2 |
| 650 | Mz peak (N m) | 40.6 (+38%) | 24.1 (-18%) | 37.1 (+27%) | 25.2 (-14%) | 32.0 (+9%) | 29.3 |
| 1100 | Cornering stiffness (N/rad) | 16820 (-49%) | 21801 (-33%) | 21269 (-35%) | 20100 (-39%) | 20859 (-36%) | 32760 |
| 1100 | Trail (mm) | 59.4 (+36%) | 45.9 (+5%) | 48.7 (+12%) | 52.2 (+20%) | 48.1 (+10%) | 43.6 |
| 1100 | Mz peak (N m) | 80.4 (+40%) | 74.5 (+30%) | 79.5 (+38%) | 65.0 (+13%) | 74.7 (+30%) | 57.4 |
| 300 | Steady to (deg) | 14 | 14 | 13 | 14 | 13 | - |
| 1100 | Steady to (deg) | 13 | 14 | 11 | 14 | 14 | - |
| 300 to 650 | Vertical stiffness, rolling (kN/m) | 96 | 113 | 95 | 111 | 94 | 98.9 |
| 650 to 1100 | Vertical stiffness, rolling (kN/m) | 115 | 138 | 119 | 148 | 120 | 98.9 |
| 650 | Wheel centre height (mm) | 194.9 | 199.4 | 199.1 | 198.4 | 199.2 | - |
| 650 | Wheel centre rise from 5 to 30 m/s (mm) | 6.8 | 6.3 | 6.2 | - | 7.3 | - |

"Steady to" is the last slip angle where the slip angle on the rig
varies by less than 0.2 deg. Every tire is steady to 14 deg at 650 N, and
every Fy peak is within 3% of PAC2002.

- The r11 tire is nearer PAC2002 than the airless tire in the cornering
  stiffness at 650 N (-34% to -27%) and at 1100 N (-49% to -36%), the
  trail at 1100 N (+36% to +10%) and the Mz peak at 650 N (+38% to +9%).
  Its trail at 650 N is about the same, 46.5 mm against 45.0 mm. The rig
  repeats the trail to about 2 mm between sweeps. It is steady to 14 deg
  at 650 N and 1100 N. At 300 N it is steady to 13 deg.
- The cornering stiffness at 650 N is still 27% low and the trail 49%
  long. The expansion rate alone gave -19% and +28%, but then the tire is
  unsteady 1 deg past its peak at 1100 N, as the stiffer L-beams were in
  round 7. The side reinforcement takes part of the 650 N gain back:
  -26% to -28% at 1 kN/m to 7.5 kN/m, -36% at 50 kN/m. With L-beams at 4
  times the calibrated rate on top of 50 kN/m of reinforcement, the rig
  gave -19% at 650 N and -23% at 1100 N, steady to 14 deg. But that tire
  is 149 kN/m stiff, and round 7 saw the rear tires fail under wheelspin
  with L-beams at 3 and 6 times.
- The side reinforcement beams load the tread and hub nodes. The lower
  expansion rate frees more than they take, so the air tire stays inside
  the node budget (`tire_node_loads` counts them).
- The loaded radius at 650 N is 4.3 mm larger with air. The airless tire
  deflected 9.6 mm under 650 N, the air tire 5.3 mm. The `.tir` vertical
  stiffness gives 6.6 mm.

### Yaw ripple with air

Round 8 found that air at 12 psi doubled or tripled the yaw ripple under
a full trigger. The question was whether the cause is the rear toe path
or the rear tire. These variants change only the tires and the damper
scale, so the toe path is the same in each:

| Gamepad corner, full trigger | Airless (r10) | Air, round 8 | Air, x0.25 | Air, x0.25, rear tires only | Air, x0.25, reinforcement 5 kN/m | Air, x0.25, reinforcement 50 kN/m | Air, x0.25, reinforcement 1 kN/m (r11) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Damper scale | 1.15 | 1.15 | 1.15 | 1.15 | 1.08 | 1.15 | 1.13 |
| Rear tire vertical stiffness, 650 to 1100 N (kN/m) | 115 | 138 | 119 | 119 | 124 | 148 | 120 |
| Yaw ripple, 10 m/s (rad/s) | 0.021 | 0.046 | 0.012 | 0.013 | 0.029 | 0.045 | 0.009 |
| Yaw ripple, 15 m/s (rad/s) | 0.022 | 0.075 | 0.016 | 0.015 | 0.037 | 0.078 | 0.017 |
| Rear toe swing, 15 m/s (deg) | 0.53 | 1.09 | 0.49 | 0.51 | 0.76 | 1.05 | 0.56 |
| Rear left slip swing (rms), 15 m/s (deg) | 0.12 | 0.41 | 0.09 | 0.07 | 0.19 | 0.43 | 0.09 |

The cause is the stiffness of the rear tire's carcass between the tread
and the hub, not the toe path:

- The round 8 air tire puts its side beams in tension at the full
  expansion rate. Side reinforcement springs of 5 kN/m and 50 kN/m add
  stiffness on the same path. Each of these doubles or triples the
  ripple, the rear toe swing and the rear slip swing.
- The vertical stiffness shows only part of it. 5 kN/m of reinforcement
  adds 5 kN/m of vertical stiffness and still more than doubles the
  ripple.
- Air in the rear tires alone gives the same ripple as air in all four.
- The damper scale has little effect. With no reinforcement, x1.08 gave
  0.011 and 0.015 rad/s, and x1.15 gave 0.012 and 0.016 rad/s.

The rear toe compliance (0.77 deg/kN) lets the rear tire's side force
steer the rear wheels, and a stiffer carcass drives that harder. The r11
tire keeps the carcass soft: its ripple under a full trigger is 57% (10
m/s) and 23% (15 m/s) below the airless tire's. Under a half trigger at
15 m/s it is 0.013 rad/s, against 0.006 rad/s.

### Pitch trim with air

At the airless trim (x1.15) the round 8 air tire took the mean pitch
peak of the five steps down from 1.81 to 1.62 deg/g. The r11 air tire
gives 1.79 deg/g there, near the airless tire. The air part carries its
own damper beams at `DAMPER_SCALE_AIR`. Steps at x1.08 and x1.15 gave
1.96 and 1.79 deg/g, and x1.13 is the interpolation for the real car's
1.85 deg/g:

| Pitch steps, mean of 5 | Gain K (deg/g) | fn (Hz) | Damping ratio | FRF peak (deg/g) | Peak frequency (Hz) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Airless (r10), x1.15 | 1.10 | 4.20 | 0.33 | 1.81 | 3.69 |
| Air (r11), x1.13 | 1.14 | 4.20 | 0.33 | 1.87 | 3.66 |
| Real car, 12/08 GoPro, 0.93 m lever arm | 1.18 | 4.22 | 0.40 | 1.85 (halves 1.80 and 1.96) | 3.75 |

### Air against airless on the car

The A/B is the default config (air, r11) against `base_airless` (the r10
car). The airless part wrote the r10 tire and damper rows exactly. Its
dampers now sit after the cockpit beams, so its runs are not
bit-identical to r10. But its pitch steps (1.83 deg/g) and its gamepad
corners (0.021 and 0.022 rad/s) match the r10 runs. So the airless
column is the round 8 run at x1.15. The air car ran the whole validation
and the pitch steps at x1.13. There was no instability event and no game
crash, and each repeat was bit-identical. There was no GPU driver event
in any round 9 session.

| Check | Airless (r10) | Air (r11) | BobSim | Real car |
| --- | ---: | ---: | ---: | ---: |
| Abuse runs that pass (of 22) | 5 | 5 | - | - |
| Yaw ripple after a full trigger, 10 / 15 m/s (rad/s) | 0.021 / 0.022 | 0.009 / 0.017 | - | - |
| Yaw ripple after a half trigger, 10 / 15 m/s (rad/s) | 0.007 / 0.006 | 0.007 / 0.013 | - | - |
| Rear toe swing after a full trigger, 10 / 15 m/s (deg) | 0.91 / 0.53 | 0.71 / 0.56 | - | - |
| Front shake, brake at 27 m/s, full lock (deg) | 19 | 20 | - | - |
| Front shake, lock at 22 m/s, full throttle (deg) | 14 | 9 | - | - |
| Front wheel lift, brake at 27 m/s, full lock, keyboard (mm) | 26 | 48 | - | - |
| Pitch FRF peak, mean of 5 steps (deg/g) | 1.81 at 3.69 Hz | 1.87 at 3.66 Hz | - | 1.85 at 3.75 Hz |
| Mean deceleration, full pedal from 25 m/s, pitch step (g) | 1.15 | 1.10 | about 1.7 | - |
| Mean deceleration, full pedal from 37 m/s, abuse run (g) | 1.30 | 1.26 | about 1.7 | - |
| Mean deceleration from 20 to 10 m/s, pedal 0.7 (g) | 2.07 | 2.02 | about 1.7 | - |
| Understeer gradient, steady state (deg/g) | -1.10 | -1.07 | 0.38 | - |
| Sideslip gradient, steady state (deg/g) | -1.82 | -1.59 | 0.53 | - |
| Step steer yaw gain (1/s) | 1.03 | 0.96 | 1.70 | - |
| Step steer yaw overshoot (%) | 45.5 | 48.7 | 11.7 | - |
| Step steer lateral acceleration peak time (s) | 0.28 | 0.26 | 0.12 | - |
| 0 to 60 km/h (s) | 1.458 | 1.501 | 1.379 | - |
| Top speed (m/s) | 39.2 | 40.3 | - | - |

BobSim's 0 to 60 km/h uses the `vehicle.yml` motor. See
[0 to 60 km/h against BobSim](#0-to-60-kmh-against-bobsim).

Air beats airless on the tire fit and on the yaw ripple, which were the
reasons for the change. It matches the real car's pitch as closely, and
it moves the sideslip gradient 0.23 deg/g toward BobSim. It loses a
little in a straight line and in the step steer:

- The loaded radius is 4.3 mm (2.2%) larger. That costs 2% to 3% of the
  wheel force: 0 to 60 km/h is 0.043 s slower, and the braking at pedal
  0.7 is 0.05 g lower. The top speed at the motor's speed limit is 1.1 m/s
  higher. The air radius is nearer the `.tir` deflection, so the airless
  car may have been fast for the wrong reason.
- The step steer yaw gain is 7% lower and its overshoot 3 points higher.
  Both were already far from BobSim.
- In the keyboard full-lock braking run, a front wheel lifted 48 mm,
  against 26 mm. The other lift values moved by 3 mm or less.
- The ripple under a half trigger at 15 m/s is higher, 0.013 rad/s
  against 0.006 rad/s. Both are small against the full trigger values.

So the default is air. `base_airless` kept the r10 car for a back to
back drive until we removed it on 2026-12-12.

### Braking against the pedal

The A/B tables give the deceleration at full pedal. That is not the
car's braking limit. A pedal sweep on BeamNG.tech on 2026-12-11 shows
it. Each run brakes in a straight line from 25 m/s. The deceleration is
the mean from 20 to 10 m/s. The brake torque is 1500 N m times the
pedal, for the four wheels together.

| Pedal | Brake torque (N m) | Air (g) | Airless (g) | Air, front wheel slip (%) |
| ---: | ---: | ---: | ---: | ---: |
| 0.6 | 900 | 1.72 | 1.74 | 7 |
| 0.65 | 975 | 1.85 | 1.88 | 8 |
| 0.7 | 1050 | 2.02 | 2.07 | 13 |
| 0.75 | 1125 | 0.48 | 1.05 | 3 |
| 0.8 | 1200 | 1.05 | 1.05 | 6 |
| 0.85 | 1275 | 0.78 | 0.78 | -2 |
| 0.9 | 1350 | 1.16 | 1.17 | 4 |
| 1.0 | 1500 | 1.28 | 1.29 | 4 |

- Up to pedal 0.7 the deceleration follows the brake torque. At 0.7 the
  car brakes at 2.0 g, and the front wheels lock for 0.04 s to 0.08 s
  near the end of the run.
- From pedal 0.75 up, the front wheels lock in the first 0.1 s to 0.3 s.
  After the lock, the game applies the front brake torque with the
  opposite sign (`brakeTorqueApplied` of the wheel), and it stays so. The
  front wheels then roll at 15% slip or less, and the car brakes at only
  0.5 g to 1.3 g. The rear brake torque keeps its sign.
- The gearbox mode does not change this. `arcade` and `realistic` gave
  the same deceleration to 0.01 g. The brake input reaches the wheels:
  `electrics.values.brake` is 1, and the game asks for 630 N m on each
  front wheel and 120 N m on each rear wheel at full pedal.
- The brake torque and the bias are not too high. The bias is the
  `vehicle.yml` value, 0.84, and the torque is BobLib's 1500 N m. With
  the model's static front share of 48.4%, its CG height of 0.280 m and
  its wheelbase of 1.549 m, the ideal front bias is 0.79 at 1.7 g and
  0.84 at 2.0 g. 1500 N m asks for about 2.9 g, more than the tires give.
  A real brake system with this torque also locks the wheels at full
  pedal.
- So below the lock the car brakes harder than BobSim, 2.0 g against
  about 1.7 g. The 1.1 g to 1.3 g of the A/B tables measure the game's
  brake after a front lock, not the car.

The brake spring (`BRAKE_SPRING`, 100 then) causes the collapse. An A/B on the air
car, with the same runs as above, shows it:

| Variant | Pedal 0.7 (g) | Pedal 0.8 (g) | Pedal 1.0 (g) |
| --- | ---: | ---: | ---: |
| `brakeSpring` 100 (model) | 2.02 | 1.05 | 1.28 |
| `brakeSpring` 30 | 2.03 | 2.15 | 1.28 |
| `brakeSpring` 10, the game's default | 2.02 | 1.86 | 1.76 |
| The game's ABS on (`enableABS`) | 0.67 | 0.72 | 0.80 |

- With `brakeSpring` 10, the locked front wheels stay locked and slide,
  at 82% to 89% slip. The car then brakes at 1.76 g to 1.86 g, near
  BobSim's 1.7 g. Below the lock nothing changes. This A/B ran at
  10.8 psi and from 25 m/s only.
- With 30, pedal 0.8 brakes at 2.15 g, but full pedal still falls to
  1.28 g.
- The game's ABS pulses the brakes and halves the deceleration.

A lower brake spring is not safe. A sweep on BeamNG.tech on 2026-12-11
(r12 candidate, 12 psi at rest) braked from 20 m/s and 37 m/s with the
`realistic` gearbox. The deceleration is the mean from 0.9 times the
start speed down to 5 m/s, on the air car:

| `brakeSpring` | Pedal 0.7 (g) | Pedal 0.75 (g) | Pedal 0.8 (g) | Full pedal (g) |
| --- | ---: | ---: | ---: | ---: |
| 100 (model) | 2.03 / 2.05 | - | - | 1.23 / 1.33 |
| 30 | 2.03 / 2.05 | 1.94 / 2.14 | 1.10 / 1.52 | 1.30 / unstable |
| 20 | 2.03 / 2.05 | 1.93 / 1.92 | 1.83 / 1.95 | 1.97 / unstable |
| 15 | 2.03 / 2.05 | 1.93 / 1.91 | 1.81 / 1.93 | unstable / unstable |
| 10 | 2.03 / 2.05 | 1.93 / 1.91 | 1.86 / 1.94 | unstable / unstable |

Each cell is from 20 m/s / from 37 m/s.

- "Unstable" means that the game logged an instability within 0.1 s of
  full pedal, and the run ended. The airless car went unstable in the
  same cells. With 15 and 10, a full stop from 10 m/s in the RTD check
  also reset the car: its RTD state went back to boot.
- With 20 and lower, the locked wheels slide and pedals 0.75 and 0.8
  brake at 1.8 g to 2.0 g. But full pedal makes the car unstable.
- With 100, full pedal brakes at only 1.2 g to 1.3 g, but the car stays
  stable at every pedal and speed. So `brakeSpring` stays 100.

A stopped car holds on its brakes with every spring. On flat ground each
wheel turned 0.005 rad or less in 10 s. For a 10% slope, a test
extension put m g sin(theta) on each node, along the heading of the car
that faced uphill. In 10 s the wheels turned (the largest of the four)
and the car moved:

| `brakeSpring` | Park (P) | Brake 0.3 | Brake 1.0 | Parking brake |
| --- | ---: | ---: | ---: | ---: |
| 100 (model) | 0.024 rad, 5.3 mm | 0.024 rad, 5.3 mm | 0.018 rad, 5.0 mm | 0.024 rad, 5.1 mm |
| 30 | 0.027 rad, 5.9 mm | 0.027 rad, 5.9 mm | 0.022 rad, 5.7 mm | 0.026 rad, 5.7 mm |
| 20 | 0.012 rad, 3.3 mm | 0.012 rad, 3.3 mm | 0.012 rad, 3.3 mm | 0.027 rad, 5.9 mm |
| 15 | 0.013 rad, 3.5 mm | 0.013 rad, 3.5 mm | 0.013 rad, 3.5 mm | 0.030 rad, 6.5 mm |
| 10 | 0.015 rad, 3.9 mm | 0.015 rad, 3.9 mm | 0.014 rad, 3.9 mm | 0.034 rad, 7.3 mm |

In P the game holds the brake at 0.3, so P and brake 0.3 are the same.

### Brake torque below the lock

A lower total brake torque keeps full pedal below the front lock. It is
a proposal only: `vehicle.yml` and BobSim use BobLib's 1500 N m. Same
sweep, air car, `brakeSpring` 100:

| Total brake torque (N m) | Pedal 0.8 (g) | Full pedal (g) | Full pedal: front brake torque flips |
| --- | ---: | ---: | --- |
| 1500 (model) | - | 1.23 / 1.33 | yes |
| 1150 | 1.74 / 1.81 | 0.41 / 1.10 | yes |
| 1050 | 1.58 / 1.66 | 2.02 / 2.05 | no |

Each cell is from 20 m/s / from 37 m/s. The airless car gave the same
pattern. Its full pedal from 20 m/s at 1150 N m gave 0.74 g.

- At 1050 N m, full pedal gives the torque of pedal 0.7 on the model,
  the lock threshold. The car then brakes at 2.0 g at full pedal with no
  instability. From 20 m/s the wheels lock for 0.06 s to 0.12 s near the
  end of the stop, as at pedal 0.7 on the model.
- At 1150 N m, full pedal already locks the fronts, and the car brakes
  at only 0.4 g to 1.1 g.
- The margin is small. On a surface with less grip, 1050 N m locks the
  fronts again. Gray decides whether the game car should have less brake
  torque than `vehicle.yml`.

The usable pedal ends where the front wheels lock. A finer sweep (air
car, 12 psi, `brakeSpring` 100) gives the deceleration at each pedal,
from 20 m/s and from 37 m/s:

| Total brake torque (N m), from | 0.6 | 0.65 | 0.7 | 0.75 | 0.8 | 0.85 | 0.9 | 0.95 | 1.0 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1500 (model), 20 m/s | 1.70 | 1.86 | 2.03 | 0.41 | 0.43 | 0.44 | 1.16 | 1.19 | 1.23 |
| 1500 (model), 37 m/s | 1.77 | 1.91 | 2.05 | 1.09 | 1.13 | 1.20 | 1.21 | 1.27 | 1.33 |
| 1150, 20 m/s | 1.30 | 1.41 | 1.52 | 1.62 | 1.74 | 1.86 | 1.99 | 0.49 | 0.41 |
| 1150, 37 m/s | 1.38 | 1.49 | 1.59 | 1.70 | 1.80 | 1.91 | 2.02 | 2.14 | 1.10 |
| 1050, 20 m/s | 1.19 | 1.29 | 1.39 | 1.48 | 1.58 | 1.68 | 1.79 | 1.90 | 2.02 |
| 1050, 37 m/s | 1.27 | 1.37 | 1.47 | 1.56 | 1.66 | 1.75 | 1.85 | 1.95 | 2.05 |

- On the model, the usable pedal ends at 0.7. From 0.75 up the fronts
  lock and the deceleration falls by half or more.
- At 1150 N m it ends at 0.9 from 20 m/s and at 0.95 from 37 m/s.
- At 1050 N m the whole pedal is usable. The fronts lock only for a
  moment at full pedal from 20 m/s, and the car still brakes at 2.0 g.
- The 10.8 psi model brakes within 0.02 g of these values at pedal 0.6
  and 0.7.

### The front lock: fix attempts

Up to r11 the fronts locked above about 70% pedal, and the car then
braked at only 0.4 g to 1.3 g. Gray chose to fix the front lock if that
is possible, and otherwise to keep 1500 N m and the brake spring. The
first round of tests on BeamNG.tech on 2026-12-11 tried three fixes on
the 70 mm arm. None works at full pedal. The second round found the fix
(see [The front lock: the fix](#the-front-lock-the-fix)).

| Variant | Pedal 0.7 (g) | Pedal 0.8 (g) | Pedal 0.9 (g) | Full pedal (g) |
| --- | ---: | ---: | ---: | ---: |
| `brakeSpring` 100 (model) | 2.03 / 2.06 | 0.43 / 1.13 | - | 1.25 / 1.33 |
| `brakeSpring` 100, `brakeDamp` 30, 100 or 300 | 2.03 / 2.06 | 0.43 / 1.13 | - | 1.24 / 1.33 |
| `brakeSpring` 10, `brakeDamp` 0, 30 or 100 | 2.01 to 2.03 / 2.06 | 1.77 to 1.80 / 1.93 to 1.94 | - | unstable |
| Spring 3 while the car moves, 100 when it stops | 2.03 / 2.06 | 1.72 / 1.93 | 1.67 / unstable | unstable |

Each cell is from 20 m/s / from 37 m/s, on the air car at 12.0 psi set.
The airless car gave the same pattern, but with the third variant it
also went unstable at pedal 0.9 from 20 m/s. "Unstable" means that the
game found an instability within 0.1 s of the pedal and reset the car.
The finer sweep above gives the model at pedal 0.9.

- `brakeDamp` changes nothing. With `brakeSpring` 100 and `brakeDamp`
  100 the airless car also lost its brake at pedal 0.7 from 20 m/s.
- The third variant used a test controller that calls `setBrakeSpring`
  on each wheel when the car starts to move and when it stops. At pedal
  0.8 the locked fronts then slide at a median 73% to 87% slip, and the
  car brakes at 1.7 g to 1.9 g. But at pedal 0.9 and above the car goes
  unstable as the fronts lock.
- The likely cause is the stability budget. The brake spring holds the
  wheel against the arm node `ub`, 70 mm from the axle. On that arm,
  the spring rate of `brakeTorque` times `brakeSpring` is a linear rate
  of 12.9 MN/m at 100 on the front `ub`. That is 3.4 times the node's
  budget of m 3500^2 = 3.8 MN/m, and the beams of `ub` already use
  99.7% of it. The node then rings, and the brake torque may chatter
  about zero. A softer spring loads the node less, but it may not
  hold the light wheel (0.162 kg m^2) when the full brake torque stops
  it.
- A fix may need a heavier arm node or a longer brake arm. The second
  round tried both.

The locked-front deceleration comes from the tire's sliding friction.
The tire sets `slidingFrictionCoef` equal to `frictionCoef`, 2.53: the
`.tir` file's lateral peak friction at 650 N (`PDY1`, 2.403, times
`LMUY` 1) divided by the 0.95 peak ground friction. The load curve then
lowers it with the wheel load. The `.tir` fit is valid only from -0.15
to 0.15 slip ratio (`KPUMIN` and `KPUMAX`), so no test data gives the
friction of a locked tire. When the brake spring holds, the locked
fronts give 1.7 g to 1.9 g. Orion's telemetry cannot check this: it
logs only one wheel speed, the rear left.

### The front lock: the fix

The second round, on BeamNG.tech on 2026-12-11, moved the arm node `ub`
from 70 mm to 100 mm behind the axle and made it heavier. 100 mm is about
the caliper radius and inside the upright: its ball joints are 94 mm to
124 mm from the wheel centre. The heavier arm node took half of the
front upright mass from the other upright nodes:

| Variant | Pedal 0.8 (g) | Pedal 0.9 (g) | Full pedal (g) | Airless, full pedal (g) |
| --- | ---: | ---: | ---: | ---: |
| 100 mm arm | 2.05 / 2.11 | 1.82 / 1.95 | 1.43 / 1.96 | 1.61 / 1.96 |
| Heavier `ub`, 70 mm arm | 2.03 / 1.95 | 1.94 / 1.92 | 1.62 / 1.89 | 1.55 / unstable |
| 100 mm arm and heavier `ub` | 1.96 / 2.01 | 1.81 / 2.05 | 1.83 / 2.06 | 1.80 / 2.05 |
| 100 mm arm, `brakeSpring` 50 on the air part (model) | 1.91 / 1.97 | 1.85 / 2.04 | 1.78 / 2.09 | 1.85 / 2.07 |

Each cell is from 20 m/s / from 37 m/s, on the r11 air car at 12.0 psi
set. Pedal 0.7 gave 2.02 g to 2.06 g on the air car in every variant.

- The heavier `ub` starves the other upright nodes of budget. With the
  100 mm arm it took the front steer compliance from 52.8 to
  72.5 mdeg/(N m), so it is not in the model.
- The 100 mm arm and a brake spring of 50 fix the lock with no mass
  moved. On the front `ub` the locked brake spring is then 3.2 MN/m. With
  every wheel locked the model rings at 3897 rad/s, against 7345 rad/s
  before. The car stayed stable in every run.
- The air part sets `brakeSpring` 50 (`AIR_BRAKE_SPRING`). The airless
  part kept the 100 of r10, so it wrote the wheel rows of r10.
- The 100 mm arm adds 1.3% front steer compliance, from 52.8 to
  53.5 mdeg/(N m). Gray approved this on 2026-12-11, and the test's
  limit went from 53 to 53.6 mdeg/(N m).

On r12 (9 psi, the rear split, the `vehicle.yml` aero balance), runs
`t63_brakes_r12_yml`:

| Tire part | Pedal 0.6 (g) | Pedal 0.7 (g) | Pedal 0.8 (g) | Pedal 0.9 (g) | Full pedal (g) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Air (r12) | 1.71 / 1.77 | 2.03 / 2.06 | 1.90 / 1.98 | 1.82 / 2.04 | 1.78 / 2.08 |
| Airless | 1.73 / 1.79 | 2.01 / 2.08 | 2.09 / 2.13 | 1.90 / 1.89 | 1.45 / 1.97 |
| Air (r11) | - | 2.03 / 2.06 | 0.43 / 1.13 | - | 1.25 / 1.33 |

Each cell is from 20 m/s / from 37 m/s. No run was unstable. The
airless part kept `brakeSpring` 100 and braked at only 1.45 g at full
pedal from 20 m/s. The slope hold is the same as in r11: on a 10% grade the car creeps 4.3 mm in 10 s in park, with the
brake at 0.3 or 1.0 and with the parking brake, against 5.0 mm to
5.3 mm. RTD works as before.

The brakes now hold the car at about 2 g, so a hard stop pitches more.
The pitch-step stop from 25 m/s at full pedal gives 1.83 g, 4.7 deg nose
down and 40 mm of rear lift, against 1.02 g, 2.5 deg and 21 mm in r11.
The straight stop from 27 m/s in the abuse runs lifts the rear wheels
51 mm, against 8 mm. So 4 abuse runs pass, against 5 in r11 and 7 with
the rear split alone. The lost passes are braking runs past the lift and
shake limits (15 mm and 2 deg). None is an instability.

With the team CFD aero balance, a full-pedal stop lifts the rear wheels.
From 25 m/s the pitch step gives 1.96 g, 16.8 deg nose down and 137 mm
of rear lift. From 27 m/s the rear wheels rise about 0.3 m. The fronts
do not lock there: they hold -0.05 to -0.09 slip at their peak friction,
and the car brakes at 2.4 g to 2.5 g. Without aero the rear starts to
lift at about 2.8 g: the model's centre of mass is 0.80 m behind the
front axle and 0.29 m high. The CFD balance puts little aero load on the
rear axle, and the pitch overshoots. The `vehicle.yml` balance puts
about 900 N on the rear axle at 25 m/s and holds it down.

The stoppie needs the raw TTC grip of `lhr_grip` 1.0. On the road grip
config (`lhr_grip` 0.623) the same stop gives 1.30 g, 3.2 deg nose down
and 27 mm of rear lift, near the `vehicle.yml` balance (1.28 g, 3.0 deg,
25 mm).

A lower `slidingFrictionCoef` is not the fix. It scales the ground's
sliding friction, not the tire's peak. On `smallgrid` asphalt that is
0.70, against 0.98 static (see [Fit results](#fit-results)). So at 1.0 a fully
locked tire already slides at about 0.74 of the rig peak. At 0.7 it
slides at about 0.52, and the Stribeck transition drops too, at the 1 m/s
to 2 m/s of tread slide where the tire makes its peak. With the
`vehicle.yml` balance, 0.7 locked the fronts at pedal 0.6 and 0.7 and cut
the braking to 1.3 g to 1.6 g at every pedal from 0.6 up.

### Air pressure at rest

The game sets the tire air pressure as the tire spawns. The tire then
grows, and the pressure falls. On the car at rest, the four tire
pressure groups (`obj:getGroupPressure`) read the absolute pressure:

| `pressurePSI` set | At rest (kPa, absolute) | At rest (psi, gauge) | Rolling at 12 m/s (psi, gauge) |
| ---: | ---: | ---: | ---: |
| 9.5 | 161.6 | 8.74 | 8.56 |
| 9.75 (model) | 163.0 | 8.94 | 8.77 |
| 10.0 | 164.4 | 9.15 | 8.97 |
| 12.0 (r11) | 175.6 | 10.78 | 10.59 |
| 13.0 | 181.1 | 11.57 | 11.38 |
| 13.4 | 183.3 | 11.89 | 11.69 |

So the r11 car ran at 10.8 psi, not at the `.tir` file's 12.0 psi. All
the round 9 results are at 10.8 psi. The gauge pressure at rest rises
0.79 psi for each psi set. So 13.54 psi set (the IP plus 1.54 psi) gives
12.0 psi at rest.

Tire rig at 13.4 psi set (11.9 psi at rest), 12 m/s:

| Load (N) | Metric | r11, 10.8 psi | 11.9 psi | PAC2002 |
| --- | --- | ---: | ---: | ---: |
| 300 | Cornering stiffness (N/rad) | 14081 (+8%) | 14113 (+9%) | 12999 |
| 300 | Trail (mm) | 38.0 | 38.3 | 16.3 |
| 650 | Cornering stiffness (N/rad) | 18140 (-27%) | 18418 (-26%) | 24814 |
| 650 | Trail (mm) | 46.5 (+49%) | 41.6 (+33%) | 31.2 |
| 650 | Mz peak (N m) | 32.0 (+9%) | 37.1 (+27%) | 29.3 |
| 1100 | Cornering stiffness (N/rad) | 20859 (-36%) | 21876 (-33%) | 32760 |
| 1100 | Trail (mm) | 48.1 (+10%) | 43.3 (-1%) | 43.6 |
| 1100 | Mz peak (N m) | 74.7 (+30%) | 82.9 (+44%) | 57.4 |
| 300 to 650 | Vertical stiffness, rolling (kN/m) | 94 | 93 | 98.9 |
| 650 to 1100 | Vertical stiffness, rolling (kN/m) | 120 | 119 | 98.9 |

The higher pressure shortens the trail and raises the Mz peak. The
vertical stiffness stays the same, and every Fy peak is within 2.4% of
PAC2002.

The car at 13.54 psi set ran the whole validation and the pitch steps on
2026-12-11. There was no instability event and no game crash, and each
repeat was bit-identical:

| Check | r11, 10.8 psi | 12 psi (13.54 psi set) | BobSim | Real car |
| --- | ---: | ---: | ---: | ---: |
| Abuse runs that pass (of 22) | 5 | 4 | - | - |
| Yaw ripple after a full trigger, 10 / 15 m/s (rad/s) | 0.009 / 0.017 | 0.017 / 0.019 | - | - |
| Yaw ripple after a half trigger, 10 / 15 m/s (rad/s) | 0.007 / 0.013 | 0.005 / 0.015 | - | - |
| Front shake, brake at 37 m/s, full lock (deg) | 22 | 28 | - | - |
| Front wheel maximum, brake at 37 m/s, full lock (deg, limit 36.6) | 40 | 45 | - | - |
| Pitch FRF peak, mean of 5 steps (deg/g) | 1.87 at 3.66 Hz | 1.83 at 3.64 Hz | - | 1.85 at 3.75 Hz |
| Understeer gradient, steady state (deg/g) | -1.07 | -1.14 | 0.38 | - |
| Sideslip gradient, steady state (deg/g) | -1.59 | -1.59 | 0.53 | - |
| Step steer yaw gain (1/s) | 0.96 | 0.96 | 1.70 | - |
| Step steer yaw overshoot (%) | 48.7 | 49.4 | 11.7 | - |
| 0 to 60 km/h (s) | 1.501 | 1.505 | 1.379 | - |
| Top speed (m/s) | 40.3 | 40.4 | - | - |

The car at 12 psi loses one abuse run. The gamepad corner at 15 m/s with
a half trigger fails, because its yaw swing grew from 0.034 rad/s to
0.040 rad/s in one cycle. The yaw ripple at 10 m/s with a full trigger
doubles, and the front wheel shakes more in the full-lock braking runs.
So 12 psi did not become the model pressure.

### The real car's pressure

The COTA tire log of 2026-12-08 gives 8.0 to 8.7 psi cold and 8.0 to
9.5 psi after runs. The 2026-11-11 drive day ran 10 psi. So the air part
sets 9.75 psi, and the car holds 8.9 psi at rest. Tests on BeamNG.tech
on 2026-12-11 compared it with r11 (10.8 psi) and a true 12 psi
(13.54 psi set).

In the game the pressure hardly changes the tire. The carcass beams
carry the load, and the pressure groups add little. Tire rig, 12 m/s:

| Load (N) | Metric | 8.9 psi | r11, 10.8 psi | 11.9 psi | PAC2002 |
| --- | --- | ---: | ---: | ---: | ---: |
| 300 | Cornering stiffness (N/rad) | 13908 | 14081 | 14113 | 12999 |
| 650 | Cornering stiffness (N/rad) | 17847 | 18140 | 18418 | 24814 |
| 650 | Trail (mm) | 42.5 | 46.5 | 41.6 | 31.2 |
| 1100 | Cornering stiffness (N/rad) | 21104 | 20859 | 21876 | 32760 |
| 1100 | Trail (mm) | 45.3 | 48.1 | 43.3 | 43.6 |
| 300 to 650 | Vertical stiffness, rolling (kN/m) | 94 | 94 | 93 | 98.9 |
| 650 to 1100 | Vertical stiffness, rolling (kN/m) | 120 | 120 | 119 | 98.9 |

The Fy peaks at the three pressures are within 0.2% of each other. At
8.9 psi no load became unsteady to 14 deg. A real tire at 9 psi is about 25% softer than at 12 psi. The
model cannot show that until the carcass is refit for each pressure, and
a fit at that pressure needs TTC data at 8 or 10 psi.

On the car, 8.9 psi is not worse than 12 psi in any check:

- Full-throttle corners at 20, 25 and 30 m/s: the yaw oscillation is
  the same or lower. At the limit from 25 and 30 m/s it is 0.058 and
  0.033 rad/s, against 0.138 and 0.073 rad/s at 12 psi.
- Pitch FRF peak, mean of 5 steps: 1.82 deg/g at 3.58 Hz. 12 psi gives
  1.83 deg/g, r11 1.87 deg/g, and the real car 1.85 deg/g.
- Braking from 20 and 37 m/s: the same deceleration to 0.02 g up to
  pedal 0.7. Above the front lock both pressures have the same low
  deceleration (see [Braking against the pedal](#braking-against-the-pedal)).
- Abuse runs and the gamepad corners, against r11: the same to 2 deg
  and 2 mm. 5 abuse runs pass, as on r11. The repeats are bit-identical.


### Front shake at full lock

In the r14 replay clips w0174.62 and w0162.04, the outer front wheel
shook and the car slid straight on. Runs `r15_*` on BeamNG.tech on
2026-12-12 found the cause. They used the hub drag car and the Drive day
12/08 config.

- Of the 15 windows of session 93, the 5 where the real handwheel
  reaches full lock shake: w0132.82, w0162.04, w0174.62, w0201.92 and
  w0213.62. The outer front wheel bounces at 27 Hz to 29 Hz for 13% to
  23% of the window, and the tie-rod force swings up to 15 kN. The other
  10 windows do not shake. w0157.56 peaks at 115 deg and does not shake.
- In steer-and-hold runs on `smallgrid` at 6, 8 and 10 m/s, at 40 and
  860 deg/s, every hold at full lock shakes. Every hold at 87% and 83%
  of the lock is steady. So the lock causes the shake, not the steer
  rate.
- Without the steer stop, no run shakes. Past its peak, the tire pushes
  the outer wheel outward, and the wheel then stays 0.7 deg to 2.4 deg
  past its lock. A stop 0.5 deg past the lock catches it, and the wheel
  bounces between the stop and the tie rod.
- 13 psi in the front tires changes nothing. Six times the tie-rod
  damping makes the shake worse. Four times the tire carcass damping
  makes the car unstable at spawn.

| Stop past the lock | Holds at full lock that shake | Lock windows that shake | Abuse runs that pass |
| --- | ---: | ---: | ---: |
| 0.5 deg (r14) | 6 of 6 | 5 of 5 | 5 of 22 |
| 1.5 deg | 0 of 6 | 2 of 5 | - |
| 2.0 deg | 0 of 6 | 0 of 5 on black-ridge, 1 of 5 on hil | 5 of 22 on black-ridge and hil, 7 of 22 on red-mesa |
| 3.0 deg (now) | 0 of 6 | 0 of 5 on hil and red-mesa | 5 of 22 on hil, 7 of 22 on red-mesa |
| No stop | 0 of 6 | 0 of 2 | - |

- The abuse runs used the default config. The same 5 runs pass at 0.5
  and 2.0 deg. The full-lock steps at 22 m/s and the full-lock brake runs
  fail at both margins. At 2.0 deg the outer wheel turns up to 2 deg
  further in them, and shakes up to 5.6 deg more.
- At 2.0 deg the lock window w0174.62 still shook on two of the three
  machines that run the replay. On hil it shook for 18% of the window
  with a tie-rod force of up to 15.2 kN, and on red-mesa for 13%. It
  shook in all 21 repeat runs there (12 on hil, 9 on red-mesa), with the
  window inputs of the ratio sweep at the `vehicle.yml` ratio, and on hil
  with the older inputs too. Black-ridge did not shake. Each machine type
  repeats its own result exactly. But the window is chaotic, so the small
  float differences between the machine types change the outcome. The
  cause is the wheel travel of the outer wheel, which moves the stop
  closer (see **Steer stops** in
  [How the model maps `vehicle.yml`](#how-the-model-maps-vehicleyml)).
- So the stop now holds from 3.0 deg past each lock. Gray chose 3.0 deg
  on 2026-12-12. Runs `m30chk_*` on 2026-12-12 checked it on hil and
  red-mesa. No lock window shakes on either machine, with either set of
  inputs. The holds at full lock do not reach the stop, so they are the
  same at both margins.
- The abuse runs at 2.0 and 3.0 deg on the same machines: each machine
  passes the same runs at both margins, and no run logs an instability.
  At 3.0 deg the outer wheel turns 1 deg to 3 deg further in most of the
  full-lock steps and brake runs, and 6.3 deg further in one. It reaches
  up to 42.5 deg, and shakes up to 5 deg more. These runs fail on shake
  at both margins. The verdicts are the same under the old front limit
  of 36.6 deg and the new one of 37.6 deg.
- Under the peak kingpin moment the stop gives 0.76 deg at the worse
  lock, so the wheel stops within 3.8 deg of the lock. Before 2026-12-12
  a test held the margin plus the give below 3 deg. The margin moved by
  decision, so the test now holds the give alone below 1 deg, which is
  the same stiffness check, and holds the margin at 3.0 deg or less. The
  same test keeps the wheel more than 30 deg short of the angle where the
  tie rod lines up with the steering arm: 69.6 deg on the outer side and
  110.4 deg on the inner side.
- In w0174.62 the mean yaw rate in the 1 s after the real handwheel
  reaches 118 deg is 0.63 rad/s with the shake and 0.77 rad/s without
  the stop. The real car reaches 1.22 rad/s. The 12/08 data puts the
  car's yaw-derived wheel angle at lock at about 24 deg. Measured the
  same way at low speed, the model gives about the same, although
  `vehicle.yml` gives 31.5 deg of geometric angle. So the lock angle
  probably does not explain the rest (see
  [orion_steering](../../apps/telemetry/analysis/orion_steering/README.md#what-the-curve-is)).

### Rear sliding friction

The rear tires slide at 1.4 times their peak friction
(`REAR_SLIDING_FRICTION_SCALE` in `generator/build.py`). This is a
deliberate compromise, not a tire measurement. It removes the drop of
the rear tire force past its peak, which made the model spin where the
real car held a slide. Gray approved it on 2026-12-12.

- **Why there is a drop.** The `smallgrid` ground has a static friction
  of 0.98 and a sliding friction of 0.70, with a Stribeck velocity of
  4.5 m/s. The node tire's `slidingFrictionCoef` scales the ground's
  sliding friction, and it was equal to `frictionCoef`. So a tire that
  slides fast loses force. On the tire rig at 660 N and 8 m/s on grip
  0.5, the drive force falls 12% from its peak at a slip ratio of 0.15
  to a slip ratio of 0.5. At slip angles of 4 to 8 deg, the total force
  at a slip ratio of 0.5 is 0.89 to 0.90 times the free-rolling side
  force. With 1.4 it is 1.02 to 1.04 times.
- **The cost.** The `.tir` fit also loses drive force past its peak:
  18% at 660 N from a slip ratio of 0.1 to 0.5, but the fit holds only
  to 0.15. So the rear of the model now keeps more force in deep
  wheelspin than the fit says. That is the compromise: the replay
  matches the car better with it.
- **Why 1.4.** It about cancels the ground's 0.70 against 0.98. In the
  rear-slide round on 2026-12-12, 1.15, 1.3 and 1.4 gave fewer spins in
  that order, and a gentler Stribeck curve (`stribeckVelMult` 3) did
  less than 1.4.
- **Only the rear.** The rear spins came from the rear tires sliding
  under power. The front tires keep the drop. The tire rig builds its
  wheel from the shared tire options, so it shows the front tire.
- **The combined slip is not the cause.** On the rig at grip 0.5 the
  node tire loses side force with slip ratio about as the `.tir`
  combined-slip terms say (RBY1 14.6, RBY2 10.4, RCY1 1.04, all RVY
  zero). The `.tir` fit holds only to a slip ratio of 0.15:

  | Slip angle | Slip ratio 0.05 | Slip ratio 0.10 | Slip ratio 0.15 |
  | --- | --- | --- | --- |
  | 2 deg | 0.85 (`.tir` 0.82) | 0.55 (0.57) | 0.38 (0.41) |
  | 4 deg | 0.85 (0.87) | 0.61 (0.64) | 0.46 (0.47) |
  | 8 deg | 0.95 (0.92) | 0.83 (0.76) | 0.70 (0.61) |

  Each cell is the side force over the free-rolling side force at the
  same slip angle. On the raw grip the node tire keeps more side force
  than the `.tir` does: 0.96 against 0.65 at 4 deg and a slip ratio
  of 0.10.

Runs `d_*` on BeamNG.tech on 2026-12-12, with the steer stops 3.0 deg
past the lock, ran the 15 cold windows of session 93 (inputs of the
ratio sweep at the `vehicle.yml` ratio, scored at the GPS antenna) on
hil and red-mesa. The two machines gave the same counts. The exits are
power-on exits from about a 10 m radius at 6 m/s, with the throttle at
4 s:

| Case | Spins | Slides over 10 deg, no spin | Peak rear slip | Exit at 30% / 45% / 60% / 100% |
| --- | ---: | ---: | ---: | --- |
| Real car | 1 | 13 | 0.72 | - |
| Grip 0.5 | 6 | 5 | 0.60 | grip / spin / spin / spin |
| Grip 0.45, rear sliding friction 1.4 | 2 | 7 | 0.41 | grip / held slide of 30 deg / spin / spin |

- With 1.4 the 45% exit slides and holds the slide to the end of the
  run. Without it the car spins there.
- No case reaches the car's 13 slides, and the slides stay smaller.
  The sideslip grows about 6 deg at the car's slides, against 14 deg.

**Drive day grip.** With the rear sliding friction and the rear toe bar
(see [Rear toe compliance](#rear-toe-compliance)), the Drive day 12/08
config uses a grip scale of 0.45. It is an estimate of that day's track
from the replay, not a measurement. Runs `c17_*`, the same windows and
exits:

| Grip | Spins | Slides over 10 deg, no spin | Peak rear slip | Path gap at 1 / 2 / 3 s (m) | Exit at 30% / 45% / 60% / 100% |
| --- | ---: | ---: | ---: | --- | --- |
| Real car | 1 | 13 | 0.72 | - | - |
| 0.5, before the rear changes | 6 | 5 | 0.60 | 0.69 / 1.66 / 3.57 | grip / spin / spin / spin |
| 0.43 | 6 | 3 | 0.74 | 0.82 / 1.93 / 3.69 | grip / spin / spin / spin |
| 0.45 | 1 | 9 | 0.40 | 0.77 / 1.61 / 3.31 | grip / held slide of 31 deg / spin / spin |
| 0.47 | 1 | 5 | 0.31 | 0.74 / 1.64 / 3.17 | grip / held slide of 15 deg / spin / spin |

- 0.45 gives the fewest spins and the most held slides. Less grip spins
  more, and more grip slides less. hil and red-mesa give the same counts
  at 0.45.
- The path gap at 1 s grows from 0.69 m to 0.77 m, and the gap at 3 s
  falls from 3.57 m to 3.31 m.

**Checks of the rear changes** on BeamNG.tech, 2026-12-12, against the
car with the steer stops at 3.0 deg and without the rear changes:

- **Abuse runs** (default config, hil and red-mesa): no run logs an
  instability. hil passes 6 of 22, against 5. red-mesa passes 5 of 22,
  against 7. The two runs that red-mesa now fails are the power steps
  in a corner at 22 m/s. Their first yaw swing falls from 0.105 to
  0.080 rad/s and the next stays at 0.031 rad/s, so the swing ratio of
  0.39 is above the 0.3 limit. The yaw ripple falls a little. The highest
  rear wheel angle falls by up to 1.5 deg, and the front shake does not
  change by more than 2.6 deg.
- **BobSim comparison** (default config, raw grip, 15 m/s, hil):

  | Metric | Before | After | BobSim |
  | --- | ---: | ---: | ---: |
  | Understeer gradient, steady state (deg/g) | -0.80 | -0.39 | 0.38 |
  | Sideslip gradient, steady state (deg/g) | -1.46 | -1.07 | 0.53 |
  | Handwheel gradient, steady state (deg/g) | 28.2 | 30.0 | 17.4 |
  | Lateral acceleration, steady state maximum (m/s^2) | 9.97 | 9.99 | 9.93 |
  | Understeer gradient, ramp steer (deg/g) | -0.03 | 0.22 | 0.42 |
  | Step steer yaw gain (1/s) | 0.89 | 0.87 | 1.70 |
  | Step steer yaw rise time (s) | 0.068 | 0.067 | 0.053 |
  | Step steer lateral acceleration overshoot (%) | 39 | 43 | 21 |
  | 0 to 60 km/h (s) | 1.533 | 1.534 | - |

  The steady state moves toward BobSim: less oversteer. The rear toe bar
  is the likely cause, because the outer rear wheel toes out less.
- **Rear-lock braking** (hil, wheel speeds from the drive logger). A
  straight stop from 15 m/s on the parking brake alone, a straight stop
  on the foot and parking brakes, and a 10 m/s corner on a 50 deg
  handwheel with the foot brake or the parking brake at 4 s:
  - On the raw grip the parking brake does not lock the rear wheels.
    The straight stops stay within 2.2 deg of heading in both cars.
    With all four wheels locking, the peak sideslip falls from 7.5 deg
    to 1.4 deg.
  - On the Drive day grip the parking brake locks the rear wheels for
    about half of the stop. At 0.45 the car turns 10.8 deg before it
    stops, against 1.4 deg for the car before the changes at 0.5. At
    0.5 with the rear changes it turns 0.6 deg, so the lower grip
    causes this, not the sliding friction. With all four wheels locked
    it turns 1.0 deg, against 6.0 deg.
  - The foot brake in the corner does not spin either car. The parking
    brake in the corner spins both, with a peak yaw rate of 3.3 rad/s
    against 4.2 rad/s.

### Drexler differential

Orion has a Drexler FS2017 adjustable clutch-pack limited-slip
differential (LSD). Since r17 the model uses ramp option 1, 40 deg on
drive and 50 deg on coast, at a 16.5 N m preload (`LSD_OVERRIDE` in
`generator/build.py`). Gray approved it on 2026-12-13. `vehicle.yml`
still holds a 20 N m preload and lock fractions of 0.35 and 0.15.
Vehicle modeling owns `vehicle.yml`, so the generator holds the
override. The drivetrain team says that nobody has measured the bias,
and that the 0.35 and 0.15 have no source.

- **Sources.**
  - Ramp option: Anshul Kanaparthi (drivetrain, 2026-12-13, in the VMS
    steering thread). He last opened the diff in April or May 2026. He
    believes that it was then in the default setting: 40 deg on
    acceleration, 50 deg on braking and regen.
  - Preload: 16.5 N m on 2026-12-08, the drive day (Ava Barnhart).
    Before that, the last value was 20 N m (Will Schmitt).
  - Lock: the table "Ramp angles and belonging theoretical lock-up
    torques in percent" on page 14 of the Drexler manual,
    `ASSEMBLY-DISASSEMBLY_INSTRUCTION_AdjustableFS2017.pdf`. It is on
    SharePoint in LHR Electric, Design, `_PTN_`, Drivetrain,
    Differential Resources, Drexler Differential, Manuals_Instructions.
    The older `Service Manual.pdf` in the same folder has the same
    table.
  - Drive side: Drexler assembles every diff in the basic position,
    40/50 with the drivetrain on the right of the car. In that position
    the 40 deg ramp drives. If you reverse the ramp pack, the drive and
    coast angles change places. Orion's chain is on the right: the
    chain mesh from the team's CAD is 0.097 m right of the centre line.

  | Ramp angle (deg) | 30 | 40 | 45 | 50 | 60 |
  | --- | ---: | ---: | ---: | ---: | ---: |
  | Lock-up torque, Drexler table (%) | 88 | 60 | 51 | 42 | 29 |

- **The convention.** The manual does not define "lock-up torque". The
  model reads it as the locking value
  `S = (T_high - T_low) / (T_high + T_low) = dT / T_in`. T_high and
  T_low are the two output torques, and T_in is the torque into the
  diff case. Two facts support this reading:
  - The table is `S = 0.51 cot(ramp angle)` within 1%. That is the
    ramp law: the ramps convert the input torque into a clutch force in
    proportion to `cot(ramp angle)`.
  - If the table gave the torque of one clutch pack, `dT / T_in` would
    be twice the table. The 30, 40 and 45 deg ramps would then lock the
    axle under drive, and the default option would be a spool.
- **The mapping.**
  - BobLib (`Differential1D`) puts a clutch between the two half
    shafts. It holds `preloadTorque + lockingFraction * |T_in| / 2`. So
    `dT <= 2 * preloadTorque + lockingFraction * |T_in|`, and
    `lockingFraction = S`.
  - The game (`lua/vehicle/powertrain/differential.lua`,
    `LSDUpdateTorque`) gives the outputs `T_in / 2 - L` and
    `T_in / 2 + L`, with `|L| <= lsdPreload + lsdLockCoef * |T_in|`. So
    `dT = 2 * L`, and `lsdLockCoef = S / 2`.
  - In both models T_in is the torque at the case, after the final
    drive. The game uses `lsdRevLockCoef` when T_in is negative, which
    includes regen.
  - So the 40 deg ramp gives `lsdLockCoef` 0.30, and the 50 deg ramp
    gives `lsdRevLockCoef` 0.21.
- **The preload.** In both models the preload is the clutch torque L
  at zero input. Hold one wheel, leave the case free and turn the other
  wheel: the torque is L. The model reads the 16.5 N m as that
  breakaway torque. This is an assumption. The manual does not say how
  to measure the preload, and we do not know how the team measured it.
  If the team held the case and turned one wheel with the other wheel
  free, the reading is 2 L, and `lsdPreload` is 8.25 N m.
- **The replays cannot tell the ramp options apart.** All six options
  and the old lock give the same replay of session 93 (15 cold windows,
  Drive day 12/08 config, 16.5 N m, hil and red-mesa):

  | Diff | Spins | Slides without a spin | Peak rear slip ratio | Power-on exits at 30 / 45 / 60 / 100% |
  | --- | ---: | ---: | ---: | --- |
  | Real car | 1 | 13 | 0.72 | - |
  | r16 (20 N m, 0.35 / 0.15) | 1, 1 | 9, 9 | 0.40 | grip / held 31 deg / spin / spin |
  | 40 / 50 (r17) | 1, 1 | 9, 9 | 0.40 | the same |
  | 45 / 60 | 1, 2 | 9, 8 | 0.40 | the same |
  | 30 / 45 | 1, 1 | 9, 9 | 0.40 | the same |
  | The three options reversed | 1 to 2 | 8 to 9 | 0.40 | the same |
  | Spool (`lsdLockCoef` 1) | 1 | 9 | 0.39 | not run / held 31 deg / spin / spin |
  | Open diff | 1 | 7 | 0.47 | not run / held 13 deg / spin / spin |

  A probe on the diff's torque update counted the steps at the lock
  limit. Under power the diff slips at its limit for about half of the
  steps in every setting, from 0.35 to a spool. The rear slides when
  the total drive force exceeds the grip of both rear tires. The lock
  only splits that force between the two wheels. Only an open diff lets
  the inner wheel spin alone, and only it changes the slides. So the
  replays cannot pick the option. The rear sliding friction is still
  needed: without it every option spins 14 times at grip 0.45, 5 or 6
  times at 0.50 and 4 times at 0.55.
- **What the diff changes is the steady state.** The BobSim standard set
  (hil, default config, raw grip, 15 m/s). BobSim is `eed0aba` with the
  vehicle bundle `orion-baseline-3`, and it still has the `vehicle.yml`
  diff:

  | Metric | r16 | 16.5 N m, old lock | 45 / 60 | 40 / 50 (r17) | 30 / 45 | BobSim |
  | --- | ---: | ---: | ---: | ---: | ---: | ---: |
  | Understeer gradient, steady state (deg/g) | -0.39 | -0.57 | -0.12 | 0.28 | 1.63 | 0.38 |
  | Sideslip gradient, steady state (deg/g) | -1.07 | -1.15 | -0.91 | -0.70 | 0.05 | 0.53 |
  | Handwheel gradient, steady state (deg/g) | 30.0 | 28.6 | 31.7 | 34.3 | 43.3 | 17.4 |
  | Understeer gradient, ramp steer (deg/g) | 0.22 | 0.00 | 0.37 | 0.61 | 1.33 | 0.42 |

  The step steer and 0 to 60 km/h do not change. In the 5 deg step the
  diff does not slip, so its limit does not act. Before you compare the
  balance with BobSim like for like, give BobSim the Drexler values:
  `lockingFraction` 0.60 on drive and 0.42 on coast.
- **Low-speed scrub.** At full lock the yaw-derived road-wheel angle,
  `atan(L r / v)`, falls by 0.3 deg: from 24.8 to 24.5 deg at 2 m/s
  with the 16.5 N m preload. The real car reads about 24 deg.

**Checks of r17** on BeamNG.tech, 2026-12-13, against r16:

- **Replay** (15 cold windows, Drive day 12/08 config, twice on hil and
  twice on red-mesa): 1 spin and 9 slides without a spin in all four
  runs, as r16. The rear slip ratio stays 0.40. The path gap at 3 s
  falls from 3.34 m to 3.30 m on hil and from 3.28 m to 3.25 m on
  red-mesa. The repeats on each machine are identical.
- **Power-on exits** (6 m/s on a 50 deg handwheel): the same as r16.
  30% grips, 45% holds a slide of 31 deg, 60% and 100% spin.
- **Abuse runs** (default config): no run logs an instability. hil
  passes 5 of 22, against 6. red-mesa passes 6 of 22, against 5. Only
  the gamepad corner at 10 m/s and full throttle changes. It flips on
  the yaw-decay ratio (0.03 rad/s after 0.06 rad/s on hil). The front
  shake changes by 3.5 deg at most.
- **Braking** (hil): the rear-lock straight stop does not change. On the
  Drive day grip the car turns 10.9 deg before it stops, against
  10.8 deg. With all four wheels locked it turns 2.8 deg, against
  1.0 deg. The foot brake in the corner gives a peak sideslip of
  22.5 deg on the raw grip, against 17.2 deg, and neither car spins.
  The parking brake in the corner spins both cars on the Drive day grip.
- **BobSim comparison:** the r17 column of the table above. The steady
  state moves toward BobSim's understeer. The handwheel gradient moves
  away from BobSim, from 30.0 to 34.3 deg/g against 17.4 deg/g.

## Open problems for phase 2

- **Tire cornering stiffness and trail** at 650 N. The air tire of round
  9 has the trail at 1100 N within 3% and is steady to 14 deg. But at
  650 N its cornering stiffness is 28% low and its trail 34% long.
  Stiffer L-beams or a softer side expansion rate fit 650 N better, but
  the tire then becomes unsteady 1 deg past its peak at 1100 N. Side
  reinforcement beams make it steady again, and they take back part of
  the gain. See [Tire refit with air](#tire-refit-with-air),
  [Tire fit](#tire-fit) and [Tire carcass](#tire-carcass).
- **Steering gain** is about half the kinematic value: 49% at 15 m/s and
  45% at rest. The causes are 3 and 4 above, and about a third of the
  loss at speed is not explained. Options: heavier upright nodes, if
  vehicle modeling confirms a heavier unsprung mass, or a tire with more
  rays and heavier tread nodes.
- **Torsional stiffness** is 184 kN m/rad, about 2/3 of the `vehicle.yml`
  value. It is a limit of the fixed physics step. See
  [Frame stiffness](#frame-stiffness).
- **Steady-state oversteer.** The sideslip gradient is -1.77 deg/g, and
  BobSim gives +0.53 deg/g. The node tire's cornering stiffness hardly
  grows above 650 N. Round 3 had less oversteer only because its LSD
  locked twice as much as BobLib's. See
  [The round 4 oversteer](#the-round-4-oversteer) and
  [Limits of BeamNG](#limits-of-beamng).
- **Lateral acceleration lag** after a step and in the sine steer. See
  [Limits of BeamNG](#limits-of-beamng).
- **The `frame` variant under full braking.** See
  [Chassis variants against BobSim](#chassis-variants-against-bobsim).
- **Wheel shake at the grip limit.** The steering dampers took the
  flapping down a lot, but a sliding front wheel still shakes by 3 to 19
  deg, and the rear wheels by up to 13 deg in a full-lock launch. Only
  one abuse run passes all the limits. See
  [Round 5 results](#round-5-results). The steering dampers are at the
  limit of the explicit step. 1 kg more in each upright did not help in
  the game. A 24-ray tire with the same wheel mass was softer, not
  stiffer (see [Tire carcass](#tire-carcass)). Options: a tire with more
  rays and heavier tread nodes, or a shorter physics step, which
  BeamNG.drive does not allow.
- **The front at a fast trigger.** The front tires unload for 0.1 s, and
  the front steer compliance turns the inside wheel by 2 to 3 deg. See
  [The front at the trigger](#the-front-at-the-trigger). The 3 Hz yaw
  ripple under power of rounds 4 and 5 is fixed. See
  [The drive torque reaction](#the-drive-torque-reaction).
- **Road-wheel understeer gradient** has a large spread from run to run
  on BeamNG.drive. It depends on the graphics frame rate. See
  [BeamNG.tech backend](#beamngtech-backend). Use the handwheel and
  sideslip gradients, or BeamNG.tech.
- **Yaw after a step steer** did not rise for seconds. The log was wrong.
  See [Yaw after a step steer](#yaw-after-a-step-steer).
- **Sensors.** BeamNG.tech has cameras and LiDAR. They wait until the car
  drives right.
- **Damper beams alternate at 1000 Hz.** Their end nodes are too light for
  the damper rates at the 0.5 ms step. The 60 Hz cutoff holds that, but
  the beams then give only 40% to 60% of the curve and a static force.
  `DAMPER_SCALE` sets the net pitch damping to the real car. Heavier end
  nodes fix it, but the upright mass budget cannot give them that mass.
  See [Where the damping goes](#where-the-damping-goes).

## Diagnostics

`lua/vehicle/extensions/lhr_orion/runout.lua` measures each wheel's hub
runout and the upright camber and toe swing at physics rate. Load it with
the MCP tool `run_lua_vehicle`:
`extensions.load("lhr_orion/runout")`, then
`extensions.lhr__orion_runout.setSpeed(15)`,
`extensions.lhr__orion_runout.start(3)` and, after 3 s,
`return extensions.lhr__orion_runout.summary()`. The summary gives the
peak-to-peak value and a zero-crossing frequency of each signal.

`lua/vehicle/extensions/lhr_orion/chassis.lua` measures the torsional
stiffness of the chassis in the game. Load it with
`extensions.load("lhr_orion/chassis")`. Set the parking brake. Then
`extensions.lhr__orion_chassis.startTorsion(1000, 1, 1.5)` pushes the
front lower pickups up on one side and down on the other, and the rear
pickups the other way. The couple is 1000 N m, it ramps in over 1 s and
it holds for 1.5 s. The forces balance, so the wheel loads do not change.
After 3 s, `return extensions.lhr__orion_chassis.torsionSummary()` gives
the twist between the axle sections and the stiffness.
`extensions.lhr__orion_chassis.shape(names)` returns node positions in
the car's forward, left and up axes. Fit a rigid body to them to find how
far a node moves against the chassis.

## Tests

`make unit` in `simulation/` runs `beamng/tests/` with the other unit
tests. They need no game. To run only these tests on the host, run
`python -m pytest -q beamng/tests` from `simulation/`.

- `test_beamng_generator.py`: mass, CG and axle loads equal
  `vehicle.yml`. The sprung inertia matches. Nodes sit at the pickup
  points in the BeamNG frame. The wheel rates, motion ratios and preload
  are consistent. The JBeam names only nodes and groups that exist. The
  output is byte-identical between runs. Every node is inside the
  stability budget, and the whole model rings below 3540 rad/s, in both
  chassis variants. The tire beams keep the tread and hub nodes inside
  their budget. The load sensitivity is 1 at the nominal load share. The
  damper cutoff and the sidewall cap stay in place. Linear statics
  (`generator/statics.py`) check the steer compliance, the rear toe under
  side force, the tie-rod pickup stiffness and the chassis torsion of both
  variants. The frame nodes are the merged frame graph, with no mechanism.
  The pickups hang on frame nodes on all sides, the wings load the frame
  at their mounts, and the payload box stays inside the frame. The corner
  masses sit where the parts are. The aero split and the Ackermann angles
  equal BobLib's. The body meshes ride only on the nodes that carry the
  load. The chassis section lists the nodes that carry the sprung mass.
  Round 4 adds: the motor curve is the competition VCU map under the 70 kW
  limit, with the inverter clamp past 6000 rpm and no regen. The brake
  torque is BobLib's 1500 N m split by the bias, and the brake reaction
  is a pure couple about the axle. The LSD follows BobLib's clutch law,
  with Orion's Drexler values: ramp option 1 at 16.5 N m.
  The collision triangles have no aero. Each front wheel has a steer stop
  just past each lock, which holds the peak kingpin moment within 3 deg
  of the lock and keeps the model stable when engaged. The uprights are
  fully beamed cages with no flat node quadruple. The wishbone pivot links
  keep the kinematics and hold the ball joints fore and aft.
  Round 5 adds: the VCU pedal data and its fraction (deadzone, map and
  exponent), and the motor reads its throttle from the VCU controller. The
  kingpin dampers stay at 0.4 of m / dt and damp the front steer mode in
  the air to a ratio above 0.4. The bodywork shell covers six regions,
  faces out, has no aero, hangs on the carrier nodes, rings below the cap
  and stays inside the damping limit. The `frame` variant has no shell.
  The default grip is the BobSim comparison grip, the friction follows the
  `.tir` `LMUY`, and the grip is a tuning variable. The rear tires slide at 1.4 times their peak friction, and
  the front tires do not. The rear toe bar keeps the rear toe under drive force inside the team's
  estimate, and the nodes inside their budget. The main part has the cockpit, paint and side wing
  slots, and the side wings are a part of their own, off by default. The
  competition skin is the default paint only when the mod has its part
  and both textures. Mass moved into the
  uprights keeps the total mass and CG.
  Round 6 adds: the rear drive torque reacts on the differential node
  `rdiff` on the axle line and on a payload node on each side, inside the
  stability budget, and `"upright"` writes the old rows. The drive logger
  is a controller with its own key files, and its Lua logs the columns
  that round 6 needs.
- `test_beamng_mesh.py`: the DAE writer, the materials and the wheel spin
  alignment. A missing optional part, such as the side wings, is skipped
  with a warning.
- `test_beamng_blend.py`: the Blender-scene rules, frame fit and budget.
  A `halves` rule gives each side of the car its own group. The plan
  writes a spec for each half group, also where no other part is in it.
  The build check fails on a front wing half group that reaches more than
  5 mm past the centre line.
- `test_beamng_livery.py`: the frame colour in `part_rules.json` matches
  `livery/frame_colour.json`. A panel takes faces by box, normal and
  material. A face on no panel gets the clear square. The DAE has UV1 as
  TEXCOORD set 1 only on meshes with a livery material. The skin
  material names resolve to the base materials. The Plain carbon and
  Unveiling configs use the generator's paint and side wing slots. The
  mesh build writes the skins only when the artwork is there. A text edit has the asked ink
  height, the fit finds a known anchor, and the comp numbers follow the
  tech inspection notes.
- `test_beamng_drive.py` and `test_beamng_compare.py`: the maneuver
  parameters, the MCP client with a fake transport, and the metrics. The
  runner reads the chassis section and logs interval means. The sine steer
  matches the BobSim sweep, the runner knows every steer mode, and the
  sine fit recovers a known gain and lag. The abuse suite has its 22 runs,
  the runner knows their parameters, and the abuse check names each kind
  of failure on synthetic rows. The gamepad corner runs use the gamepad
  filter, a fast trigger and the drive logger. The runner copies the drive
  log and the camera log, and a missing log does not fail the run. The
  filtered runs set Gray's assist settings, and the runner restores the
  old values, also after a failed run. A playback keeps the input
  columns of its window, uploads them and replays them through their
  recorded filters. A failed run keeps its rows and the
  instability count. Shake counts during a smooth ramp. The yaw ripple
  measures a steady oscillation. The cone check wants the nose to touch
  the cone first, and the backend places and removes the cone, also
  after a failed run.
- `test_beamng_crash.py`: the crash behaviour and the crash runs. Every
  yield and break limit stays 2 times above its normal-driving peak in
  `generator/data/orion_crash.json`. Each corner breaks off as one group,
  and its torsion bars and its wheel go with it. The frame yields and the
  core holds. Each bodywork box comes off whole, and only its leading
  corners touch. The panel boxes are heavier, their beams bend before
  their mounts break, and each panel mesh rides on its own box. In the
  `frame` variant the panel meshes ride on the chassis. The Blender rules
  put each front wing half in a group of its own. Every bodywork box,
  the front wing halves too, has its collision faces. The crash suite has
  the three cone runs. The impact attenuator sits ahead of the bulkhead,
  crushes at 45 kN in all, meets the FSAE test on paper and stays inside
  the node budget. The JBeam writes the options, and the `frame` variant
  has none. The crash suite has its 17 runs, and the targets stand past
  the speed ramp. The runner places the targets, starts the other car and
  clears the targets, also after a failed run. `--crash-log` adds the log
  to any run, and the abuse check skips the logs. The crash check
  measures a known pulse, its rebound, a side hit and the parts that came
  off. It ignores the turn of the car's axes, and a car that spins round
  after the hit has no rebound. A side hit does not end where the forward
  speed passes zero, and a car that still slides across its path has not
  stopped. A log at 2 Hz gets a note, not an error. The folder command
  writes both summaries, skips the crash logs, names a crash log error,
  and returns 2 on an instability or a run that did not finish. A run
  that writes no crash log, or whose placement fails, keeps no copy of
  the last one, and each start deletes the old log in the game. The production crash calls of the backend place the targets,
  fail on any target that the game did not place, start the other car
  and clear the targets. The crash suite goes on after a failed run. The
  front anti-roll bar breaks at 0.5 rad of twist at 1x and at 3x. The
  colliding shell corners are the leading ones, all four front corners of
  the nose too.
- `test_beamng_tirerig.py`: the PAC2002 reference values and signs, the
  metrics of synthetic sweeps, and the rig vehicle. The rig has Orion's
  wheel options and front-left upright, and every node is inside the
  stability budget. Linear statics show that the links leave only vertical
  travel free. The harness and the runner agree on the parameters and the
  columns. A fake backend runs the sweeps.
- `test_beamng_tires.py`: the tire part. Against the r10 tire and damper
  rows (`tests/data/r10_airless_tire.json`), the air part changes only
  the air keys and scales the dampers by `DAMPER_SCALE_AIR` over
  `DAMPER_SCALE`. It takes its pressure from the `.tir` file. The slot
  holds only the air part, no config changes it, and the main part has
  no wheels or dampers of its own. The air tire stays inside the node
  budget and below the r10 tire's node loads, with the side
  reinforcement beams counted.
