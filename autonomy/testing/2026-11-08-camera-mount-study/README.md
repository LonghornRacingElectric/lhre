---
campaign:
  question: >-
    Where should the ZED 2i sit relative to the hoop-mounted Mid-360?
  status: >-
    Simulation uses (0.625, 0, 1.150) m at 5° nose down. The housing bottom
    clears the hoop top, but its top sits about 52 mm above it, outside the
    DT.2.3 envelope. Envelope review, bracket and helmet clearance remain
    open.
  data: Original Notion study and revised working viewer
---
# Stereo camera mount study, 2026-11-08

## Question

Where should Orion's ZED 2i sit relative to the Mid-360 on the main hoop?
Companion to the [LiDAR mount study](../2026-11-08-lidar-mount-study/README.md)
and follow-up to [#242](https://github.com/LonghornRacingElectric/lhre/issues/242).

## Selected simulation mount — 2026-11-29

**Orion demo only.** The camera housing extends 52 mm above the hoop top
and violates the study's DT.2.3.a primary-structure envelope. The 2028
competition car needs a mount inside that envelope.

Place the ZED 2i rig centre at **(0.625, 0, 1.150) m in `base_link`**,
with zero roll and yaw and **5° nose-down pitch** (+0.087266 rad).
Use the centreline shared-bracket location, 16 mm forward and 90 mm above
the fixed Mid-360 centre. The earlier 1.125 m rig centre put the lower
edge of the pitched housing about 7 mm below the hoop top.

Assuming the rig origin is the housing centre, the 30.3 mm height and
43.1 mm depth give a vertical half-height of 16.97 mm at 5°. The housing
spans 1.133–1.167 m, putting its bottom **18 mm above the 1.115 m hoop
top**. Even at 10° down the bottom clears the hoop top by 16 mm. At nominal
camera pitch the minimum vertical gap to the LiDAR housing is about 38 mm
over the LiDAR's 4–10° adjustment range.

At the nearest left track-edge sample (level with the nose tip, 1.5 m left
of centreline), rays from both lenses to all five cone slices clear the
study's Orion mesh and project inside the image. Repeating the viewer's
five-slice calculation at 4, 8 and 12 m past the nose gives left-image
cone outline areas of 255, 90 and 45 px. These geometric estimates omit
the driver, bracket and lighting.

On 11/29 a rendered A/B on hil at this pose passed 6 of 6 gate runs (rules
autocross seeds 1 to 5 and acceleration, Gazebo plant, fusion on). The camera
labelled 742 of 956 mapped cones correctly (77.6%), against 685 (71.7%) at
the old level nose mount, with none wrong at the end of any run and none
wrong at any point. The stereo target gave 11.0 px disparity against
10.80 px predicted, with zero vertical disparity.

## Earlier above-LiDAR comparison — 2026-11-14

The following pitch and housing-clearance tables use the earlier 1.125 m
rig centre. Ultron independently reproduced both calculations, as recorded
in [Gray's review](https://github.com/LonghornRacingElectric/lhre/pull/246#pullrequestreview-5987306970).

### Fixed LiDAR, camera pitch recommendation

The committed LiDAR centre **(0.609, 0, 1.060) m is fixed**. Retain its
upside-down orientation, nominal 7° down and 4–10° bracket adjustment.
The previous proposal to lower it to 1.030 m is withdrawn: changing the
LiDAR height is outside this study's scope.

Recommend **5° nose-down camera pitch**, with 0–10° adjustment. For the
above-LiDAR comparison, use camera `base_link` **(0.625, 0, 1.125) m**:
65 mm above and 16 mm ahead of the LiDAR centre. Height is a provisional
housing/bracket allowance; the camera's actual optical origin and bracket
thickness still need measurement. The pitch recommendation does not depend
on accepting a lower LiDAR mount.

Calculated on 2026-11-14 using the existing viewer's ideal rectified optics
(1280 × 720, 110° horizontal FOV, fx = fy = 448.13 px) and five-slice
325 mm cone approximation. The camera is at 1.125 m, the left lens is
60 mm left of centre, and cones are 1.5 m left of the track centreline.
Distances below are **past the nose**, not from the camera. These are
unoccluded pinhole calculations, not a mesh-raycast or Gazebo run.

| Camera pitch | Cone outline pixels at 4 / 8 / 12 m | Ideal sky fraction | Bottom centre ray ground distance ahead of camera |
| --- | --- | --- | --- |
| 0° | 264 / 91 / 46 | 50.0% | 1.40 m |
| **5°** | **256 / 90 / 45** | **44.6%** | **1.17 m** |
| 10° | 253 / 90 / 46 | 39.0% | 0.99 m |
| 15° | 256 / 93 / 48 | 33.3% | 0.82 m |
| 20° | 266 / 98 / 51 | 27.3% | 0.68 m |

For reproduction: rotate each cone slice into the camera frame, with
`depth = dx cos(pitch) - dz sin(pitch)`. Sum the viewer's slice-area estimate
`width * slice_height * range * fx * fy / depth^3` over five slices.
Sky fraction is `(360 - fy tan(pitch)) / 720`; bottom-ray ground distance
is `height / tan(pitch + atan(360 / fy))`. Neither metric includes car
occlusion; cone outlines are an upper bound on usable HSV patches.

**Why 5°:** it trims sky while retaining essentially the same far-cone
outline size as 0° or 10°. More downward pitch moves the lower view farther
onto the car without a meaningful 8–12 m pixel gain. The original study
reported that car-in-image tradeoff, but it has not been rerun against the
mesh at this new height. Treat 5° as the recommended starting angle, not a
numerically proven optimum; compare 5° and 10° in rendered images before
final acceptance.

### Above-LiDAR housing clearance

Using manufacturer bounding dimensions
([Mid-360](https://www.livoxtech.com/mid-360/specs): 65 × 65 × 60 mm;
[ZED 2i](https://docs.stereolabs.com/docs/products/cameras/zed/specifications):
175.3 × 30.3 × 43.1 mm), and assuming origins at housing centres, the
LiDAR vertical half-extent is at most 35.19 mm over its 4–10° adjustment.
The camera half-extent is `(30.3 cos(p) + 43.1 sin(p)) / 2` mm.
At the 65 mm centre separation:

| Camera pitch | Minimum vertical housing gap over LiDAR 4–10° | Camera top |
| --- | --- | --- |
| 0° | 14.66 mm | 1.14015 m |
| **5°** | **12.84 mm** | **1.14197 m** |
| 10° | 11.15 mm | 1.14366 m |

This gap must accommodate the bracket, clearance and tolerances. It does
not validate optical-origin offsets, connectors, cable routing or mutual
sensor occlusion. At 5° the camera top is about **27 mm above the study's
1.115 m hoop top**. Record that envelope conflict for CAD review; do not
resolve it by silently changing the fixed LiDAR height. Helmet interference
remains deferred. The working viewer draws neither LiDAR nor bracket.

On 2026-11-15 the above-LiDAR camera pose was selected for simulation:
(0.625, 0, 1.125) m, 5° down. `vehicle.yaml`, the generated stereo model and
stationary target fixture used that pose until the 11/29 height change.

### Render and fusion gate at 1.125 m

Gray ran the default gate at the old level nose mount and at the 1.125 m
mount on `c3866340` merged with `9a250481`. Both passed 18/18 runs.
Correct end-of-run labels rose from 2,063/2,868 (71.9%) to 2,101/2,868
(73.3%). Both finished with zero wrong labels. One blue cone briefly
turned orange at the hoop mount. The median distance ahead at first label
went from 6.0 to 6.6 m. Cross-track error, stopping distance and EKF error
matched run for run. [Gray's review](https://github.com/LonghornRacingElectric/lhre/pull/246#pullrequestreview-5987306970).

At 1.125 m and 5° down, the rendered nose and front wheels occupied
about the bottom 18% of the left image at its centre. The simplified
Gazebo body omits cockpit detail. The real front hoop, steering wheel and
driver could obscure more of the near track. On the stationary fixture
Gray measured 11.0 px horizontal disparity against 10.80 px predicted,
with zero vertical disparity. The 1.150 m pose has since had its own
render and fusion gate run (the 11/29 A/B above).

## Original recommendation — superseded

**Below the LiDAR, on the same stiff bracket, on the centreline, about 5°
nose down.** Leave about 12 cm from the LiDAR's optical centre to the
camera's top face, so the camera sits below the LiDAR's field rather than
blocking it. This puts the proposed camera centre near 0.92 m above ground:
approximately `base_link` (0.609, 0, 0.92) m, `rpy_rad: [0, 0.087, 0]`.

- Make camera pitch adjustable from 0 to 10°. Pitch mainly trades sky and
  glare for car in the image, with little change in cone visibility.
- Keep the camera front face at or ahead of the LiDAR front face, so neither
  sensor appears in the other's view.
- Above the LiDAR does not fit inside the primary-structure envelope
  (DT.2.3.a) without lowering the LiDAR and revisiting its study.
- **The mesh has no driver.** The proposed position is behind the driver's
  head; a seated driver may block most of the forward image. Packaging and
  driver visibility remain unresolved, not demonstrated by the viewer.

This records the design study, not a measured mount or acceptance test.
The 0.92 m proposal has no gate A/B or field test. It was proposed as the
design mount ([#242](https://github.com/LonghornRacingElectric/lhre/issues/242))
but never landed on main: `vehicle.yaml` and the generated Gazebo models kept
the level nose mount, (1.8, 0, 0.65) m, until the above-hoop pose replaced it.

## Viewer

[Orion Camera Placement](https://claude.ai/artifact/ATy1MdmPQi7G36eYykjWZd)
places the ZED 2i on Orion's `orion.stl` geometry. It shows the left-image
view, ground where camera–LiDAR fusion can colour a cone, edge-cone pixel
counts, and matching `vehicle.yaml` values for different mounts and pitches.
It uses the stack's assumed 1280 × 720, 110° horizontal pinhole model.

The tables below are the viewer results recorded in the source study on
11/8 at the historical comparison heights. The
working viewer is in [viewer/](viewer/README.md); rebuild
it with Python 3 and NumPy:

```bash
cd autonomy/testing/2026-11-08-camera-mount-study/viewer
python3 build.py ../../../ros2/src/lhr_vehicle/meshes/orion.stl \
    template.html orion-camera-placement.html
```

Open the generated page in a browser with internet access for its pinned
Three.js/BVH dependencies and fonts. The shared car mesh is embedded. The
generated HTML is ignored by git. The working viewer opens at the selected above-hoop pose. See [viewer provenance](viewer/README.md).

## Above or below the LiDAR

The 11/8 table compares a 1.105 m above-LiDAR option. The subsequent
1.125 m and 1.150 m mounts put the housing top 27 mm and 52 mm above the
hoop respectively at 5° down.

The LiDAR centre is at 1.06 m, upside down, with its top 25 mm below the
1.115 m hoop top. The ZED 2i housing is approximately 175 × 30 × 43 mm.

| | Above LiDAR | Below, about 4 cm gap | Below, about 12 cm gap |
| --- | --- | --- | --- |
| Camera centre height | 1.105 m | 1.005 m | 0.92 m |
| Fits DT.2.3.a envelope | No; top about 5 mm over hoop with zero clearance | Yes | Yes |
| Blocks LiDAR beams | No | Yes, steep side beams | No in the study's field-edge estimate |
| Edge cone pixels at 8 / 12 m, level | 91 / 46 | 91 / 46 | 91 / 46 |
| Estimated colour range | To 16.8 m | To 16.8 m | To 16.8 m |
| Car in level image | 8% | 10% | 14% |

Within this height range, the viewer reports nearly identical cone pixels,
colour range and ground coverage. Lowering the camera puts more car in the
bottom of the image. The choice is driven by packaging and LiDAR shadowing.

**Above:** the camera is 30.3 mm tall but only 25 mm remains under the hoop
top. Even with no bracket clearance it protrudes about 5 mm. Lowering the
LiDAR about 20 mm could make room for camera and plate, but reopens the
LiDAR geometry decision. The upside-down LiDAR sees no higher than about
+7° to its sides and +14° behind, so a camera above it is outside that field.

**Close below:** at about 4 cm drop, the camera shadows steep side rays,
roughly 25–52° down and within about ±15–30° of straight left/right. Those
rays cover ground about 0.8–2.3 m beside the hoop. An obstruction inside the
Mid-360's 0.1 m minimum range still prevents returns from behind it.

**About 12 cm below:** the top corners are about 88–90 mm from the LiDAR
axis. Clearing the field's bottom edge, 52° down at the sides and roughly
54–59° toward the front corners, needs about 113–122 mm of drop. Measure
from the optical centre, not the housing; verify with the bracket, ZED STEP
and Livox field-of-view model in SOLIDWORKS. This is an approximate clearance,
not a mechanical tolerance or a beam-table occlusion test.

## Why about 5° down

Reported sweep at camera centre height 1.005 m:

| Nose-down pitch | Edge cone pixels at 4 / 8 / 12 m | Estimated colour range | Car in image | Ground ahead colourable, to 15 m |
| --- | --- | --- | --- | --- |
| Level | 262 / 91 / 46 | 0–16.8 m | 10–14% | 73% |
| 5° | 255 / 90 / 45 | 0–16.8 m | 14% | 73% |
| 10° | 254 / 91 / 46 | 0–17.0 m | 17% | 73% |
| 20° | 269 / 99 / 51 | 0–18.0 m | 21% | 74% |

The source reports that the 0.92 m position matches within a pixel and adds
about four percentage points of car in the image. The level row's 10–14%
range is retained from the source rather than treated as a new measurement.

A few degrees down reduces sky and the chance of sun in frame. Beyond about
10°, the car occupies more image for little range benefit. The study's
projected cone outline falls below 25 pixels near 17 m at the recommended
pitches, before the 20 m fusion range gate binds. **Outline area is an upper
bound on the HSV colour patch**, not proof that the colour classifier passes
its 25-pixel region threshold.

## Calibration and bracket

Put both sensors on one stiff bracket and measure their relative pose after
installation and whenever either mounting interface is disturbed. The
fusion's 6 px matching margin at the assumed 448 px focal length corresponds
to about 0.8°, or 21 cm laterally at 15 m. The study flags roughly half a
degree of relative flex/slip as a concern; this is not a validated allowable
deflection or a complete association-error budget.

Use the actual rectified camera calibration. The sim's 110° horizontal
pinhole produces about 77.5° vertical coverage; Stereolabs lists a maximum
110° × 70° for the wide lens. The source expects the real rectified image to
be narrower. Read the SDK's intrinsics rather than treating advertised lens
coverage as calibrated image coverage.

## ZED 2i hardware

The source identifies the team's 2.1 mm lens (confirmed 10/11), with fixed
built-in circular polarizer, part `ZED2i21MMP`. Selected specifications from
the datasheet linked in the source:

| Item | Specification reported in the study |
| --- | --- |
| Focal length / aperture | 2.12 mm / f/2.0 |
| Maximum field of view | 110° H × 70° V × 120° diagonal |
| Stereo baseline | 120 mm |
| Depth range | 0.3–20 m; ideal 0.3–12 m |
| Depth accuracy | <1% to 3 m, <5% to 15 m |
| Sensors / shutter | Dual 1/3-inch CMOS, synchronized electronic rolling shutter |
| Per-eye modes | 2208 × 1242 at 15 Hz; 1920 × 1080 at 15/30 Hz; 1280 × 720 at 15/30/60 Hz; 672 × 376 at 15–100 Hz |
| Output / dynamic range | YUV 4:2:2, 8 bit / 64.6 dB |
| IMU | 400 Hz, ±8 g accelerometer, ±1000°/s gyro |
| Interface / power | USB 3.0 Type-C with screw locks / 5 V, 380 mA |
| Dimensions / mass | 175.3 × 30.3 × 43.1 mm / 229 g |
| Environment | IP66; −10 to +45°C in the source datasheet (source notes website says +50°C) |
| Mounting | 1/4-inch-20 UNC, two bottom M3, four back M3 (website) |
| Host | NVIDIA Pascal or newer; Jetson supported |

The stack models 1280 × 720 at 30 Hz. Rolling shutter can skew cones under
fast yaw. Colour-only fusion still needs alignment; it is not exempt from
exposure timing or motion blur. LiDAR remains the range source. Shade the
camera from sun and hot structure, check exposure with its fixed polarizer,
and tune HSV thresholds on footage from this actual camera under different
lighting conditions.

## Cockpit occupancy

The retrofit roadmap targets an empty cockpit for the autonomous demo.
The Orion requirements also allow manual driving with autonomy hardware
inert. Neither document settles occupancy for teleop or commissioning.
[Retrofit roadmap](../../docs/plans/retrofit-roadmap-2026-27.md) ·
[Orion requirements](https://app.notion.com/p/Autonomous-Orion-Requirements-3e8e26707bba81a4b29fc20bbd09d477).

At the selected 1.150 m rig centre, the study's assumed 1.060 m helmet
top is only 90 mm below the camera. The camera looks forward from behind
the driver. A helmet or head restraint can therefore hide the near track
in the lower middle of the image. Both are absent from the mesh. Before
building the bracket, confirm which tests need camera coverage with a
person seated. For those tests, check both lens sightlines to the nearest
track-edge cones with the actual seat, helmet and head restraint installed.

## Original below-LiDAR follow-up — historical

1. Check the approximately 12 cm drop against the Livox FOV model, ZED STEP,
   bracket and driver/head-restraint geometry in SOLIDWORKS.
2. Design the shared stiff bracket with camera pitch adjustable 0–10°.
3. Static field test at 0.92 m with blue/yellow small cones at 5, 10, 15 and
   20 m. Measure HSV patch area against the 25 px minimum and check glare,
   polarizer response and exposure across sun angles.
4. Measure camera–LiDAR extrinsics and use the real rectified intrinsics.
5. Apply the accepted mount to `stereo_camera` in `vehicle.yaml`, regenerate
   both Gazebo vehicle models, and rerun the fusion gate. A passing LiDAR
   mount campaign does not validate this camera mount.

## Method, provenance and limits

- **Source:** [Stereo Camera Mount Study in Notion](https://app.notion.com/p/413e26707bba8146b5cac8cd5166a296),
  created/updated 2026-11-08, imported 2026-11-09. Notion remains the live
  design source; this page preserves its recommendation and reported results.
- **Artifact:** [Orion Camera Placement](https://claude.ai/artifact/ATy1MdmPQi7G36eYykjWZd),
  published version of the 11/8 viewer. The HTML attachment on the Notion
  study is the sole original. The repo builds the revised viewer. No browser-based
  sweep or raw sim/field campaign was performed for this import.
- **Car geometry:** the shared `orion.stl` mesh described in the
  [LiDAR study](../2026-11-08-lidar-mount-study/README.md#method-and-provenance).
  No driver, helmet, head restraint, bracket or cables are included.
- **Optics:** ideal sim pinhole; real rectified calibration and lighting are
  unverified. Whole-cone pixel counts overestimate usable colour pixels.
- **LiDAR shadow:** field-edge geometry, not scan-table counts; assumes the
  LiDAR optical centre coincides with its housing centre.
- **Rules:** DT.2.3.a packaging conclusions are reported from the source
  study, not a fresh rules compliance approval.
- **Vendor references:** [ZED 2i datasheet/CAD/docs](https://www.stereolabs.com/zed-2i)
  and [Mid-360 CAD/FOV downloads](https://www.livoxtech.com/mid-360/downloads).
  The specification table preserves the study's values; vendor revisions
  were not independently reconciled in this import.
