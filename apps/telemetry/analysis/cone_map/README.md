# Cone map

This package rebuilds a drive day's cone course from the roll hoop GoPro
video. It finds the orange cones in each frame, puts each sighting on the
ground with the car's GPS pose, and joins many sightings into one position
for each cone. It then sorts the cones into types and writes a course YAML
that the BeamNG course tool can load.

It exists because nobody surveyed the 12/08/2026 COTA Lot E course, and the
team's sketch is wrong. The first course file was inferred from the GPS path
as pairs of boundary cones. The real course had single centre cones for
slaloms, pointer cones and uneven gaps. The GoPro videos are the only record.

Keep all videos, exports and outputs outside the repo.

## Result for 12/08/2026

Five sessions went into the map: day 93 (morning) and days 99, 100 (two
parts) and 101 (afternoon), about 22 laps in all. Day 99 uses the GoPro GPS.

- 185 cones. 139 have high confidence (3 or more sessions saw them), 19
  medium and 27 low (likely copies). 158 go into the fssim keys.
- 86 large cones (0.49 m median height in the video) and 99 small ones
  (0.32 m). 4 pointers. The video shows the 2 in the slalom clearly. The
  other 2, at (-6.0, 99.3) m and (-5.9, 75.3) m, need the review page.
- 165 boundary cones, 17 slalom cones and 3 single cones. One medium cone at
  (1.1, -20.8) m, outside the course, comes from one pass of day 100.
- The course changed during the day. 14 cones show in the morning session
  only, and 2 afternoon cones stand where the morning car drove.
- The passes of one cone agree to 0.15 m median (0.26 m for 90 %) after the
  pose correction, and to 0.92 m with the GPS pose alone. The sessions agree
  to 0.10 m median after the correction. The absolute error has no check: no
  survey exists. It is at least the mean GPS error.
- The first map used the GPS point at (-1.2, 0.1) m. It had 181 cones (137
  high, 16 medium, 28 low), and its passes agreed to 0.16 m after the
  correction. The cones of this map are 0.12 m median (0.26 m for 90 %) from
  the high-confidence cones of the first map.
- On 12/13/2026 the detection ran again after a detector change: a small
  part that a band splits off a cone now stays with the cone. The cones of
  the new map are 0.15 m median from the earlier map, the size of the pass
  agreement. Most other changes are medium and low cones, and some cones
  about 1 m apart merged or split. The numbers above are for the new map.
- A comparison build (out_ant) put the GPS point at the antenna by the dash,
  (-0.04, 0.17) m. It moved the cones by 0.88 m median and made the passes
  agree worse: 0.20 m after the correction and 1.05 m with the GPS pose.
- The old inferred file has 203 cones in even pairs. The real course had
  wider gaps between boundary cones, slalom runs on the long left side and
  pointer cones.

## Pipeline

You need Python 3.12, numpy, PyYAML and Pillow, and `ffmpeg` on `PATH`. Run
the commands from a work folder outside the repo with `py`, as the
[overlay_video README](../overlay_video/README.md#pipeline) shows. `py` runs
Python with `-I`, because the clips are downloads. Steps 1 to 3 are the
overlay_video steps.

| Step | Command | Output |
| ---- | ------- | ------ |
| 1. Export the drive day | `py overlay_video.export sql --day 100 > day100.sql`, then `psql --csv -f day100.sql > day100.csv` | `day100.csv` |
| 2. Read the GoPro metadata | `py overlay_video.gopro GX020169.MP4 --out work/GX020169` | `gopro.npz` with IORI and GRAV |
| 3. Sync | `py overlay_video.sync work/GX020169/gopro.npz day100.csv --out work/GX020169/sync.json --window 204 411` | `clip_t0_logger_s` |
| 4. Find the cones | `py cone_map.process GX020169.MP4 --gopro ... --export day100.csv --sync ... --allow-failed-sync --window 200 415 --origin 30.1391189 -97.6345131 --out work/d100.det.npz` | Sightings, track and heading |
| 5. Join the clips | `py cone_map.build --session d100=work/d100.det.npz --session d99=work/d99.det.npz:gopro --old-course cota_lot_e_2026_12_08.yaml --out out` | `cones.json`, the course YAML |
| 6. Review | `py cone_map.review --build out --session d100=GX020169.MP4,work/d100.det.npz,work/GX020169/gopro.npz --out out/review` | `out/review/index.html` |
| 7. Apply the review | `py cone_map.build --review review.json --old-course ... --out out` | The reviewed course YAML |

- Give `--origin` the course origin, so that all clips share one frame.
  `build` stops on a `.det.npz` whose origin differs from the course
  georeference.
- `process` refuses a `sync.json` whose checks failed, unless you give
  `--allow-failed-sync`. Two of the three clips needed it. GX020169's GoPro
  track was 3.43 m RMS from the car's track (limit 3 m). GX010170's yaw
  correlation was 0.827 (limit 0.85). Their speed correlations were 0.998
  and 0.997.
- Give `:gopro` and `process --gps gopro` for a session whose car GPS was
  poor (day 99 had 13 m sigma). The build moves such a session onto the
  cones of the sessions with good GPS. Nearest-neighbour steps find the
  shift. They start from no shift and from the 5 best shifts within 8 m in a
  vote of all cone pairs, and the result that matches the most cones wins.
  From one start alone, a session more than about 1 m off locks onto the
  wrong cones, because the cones are 1 m to 2 m apart. `build` stops if
  fewer than a third of the session's cones match. On 12/08/2026 day 99
  matched 146 of 355 cones and moved 0.18 m east and 0.14 m north.
  `process` records its `--gps` in the `.det.npz`, and `build` stops when
  the session suffix does not agree.
- Step 4 takes about 2 s of wall time for each 1 s of clip on a desktop CPU,
  at every fourth frame. Run it at below-normal priority on a shared PC.
- Write the paths in `--session` of `review` with a drive letter on
  Windows. Git Bash does not convert paths inside a comma list.

## How a sighting gets on the ground

1. **Detect.** [`detect.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/telemetry/analysis/cone_map/detect.py)
   thresholds traffic-cone orange (hue 5 deg to 35 deg, saturation 0.55 or
   more) in every fourth frame at 1352 x 760 px. It joins the pixel runs into
   blobs and gives each blob's lowest row as the cone's base. The car's own
   copper livery falls outside the threshold. The red lines painted on the
   lot pass it, so each blob also gets its median hue and value. The build
   leaves out blobs darker than 0.70 or redder than 7.5 deg (`paint_like`).
   A reflective band across a far cone can split off a tip that is smaller
   than the area limit. The detector keeps such a part only when it joins a
   larger blob just above or below it, and then drops what is still small.
2. **Car-fixed view.** Each blob point goes through the inverse of the IORI
   map ([Car-fixed view](../overlay_video/README.md#car-fixed-view)). A
   polygon drops the car's own parts.
3. **Nose registration.** With IORI undone, the nose still moved about
   1.3 deg RMS on day 93 (up to 3 deg). [`register.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/telemetry/analysis/cone_map/register.py)
   finds the nose's shift from a parked frame by normalized
   cross-correlation and subtracts it from every point. Frames that match
   worse than 0.5 are left out.
4. **Camera.** [`camera.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/telemetry/analysis/cone_map/camera.py)
   holds the mount. The up direction comes from the GoPro GRAV vector while
   parked. The lens is at (-1.012, 0.035, 1.208) m from the front-axle centre
   on the ground (the BeamNG PnP fit). The car's GPS reports a point (the
   GPS point) at (-0.99, 0.11) m: 0.56 m ahead of the rear axle and 0.11 m
   left. The motor against GPS speed fit in
   [orion_steering](../orion_steering/README.md) gives that position. It is
   the reference point that the LocusLock receiver reports, not the antenna
   by the dash. The code calls it the antenna (`ANTENNA_XY_M`). The first
   value, (-1.2, 0.1) m, came from the telemetry GG config. A session on the
   GoPro GPS (`:gopro`) uses the lens position as its GPS point, in
   `process` and in `build`, and leaves out GPS5 samples from before GPS
   lock. The focal length is 1550 px at 2704 px width.
5. **Pose.** [`pose.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/telemetry/analysis/cone_map/pose.py)
   takes the GPS track of the GPS point and a heading from the GoPro gyro. A slow
   offset ties the heading to the GPS course on calm samples, so a slide does
   not turn the heading with the course.
6. **Ground.** The base ray meets the plane that the car stands on. The
   blob's top over the base gives the cone's height, and its base corners
   give its width.

GRAV is not usable while driving. It swung the camera pitch by +/-7 deg on
day 93, much more than the body pitch can be. So the mount stays at its
parked angle, and the fit below adds the body pitch.

## Fit

[`calibrate.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/telemetry/analysis/cone_map/calibrate.py)
fits a constant pitch, roll and yaw, body pitch and roll per m/s^2 of
acceleration and a time shift for each session. A cone does not move, so its
sightings should land on one point. The fit makes the cloud of sightings as
sharp as it can. The weights come from the start values and stay fixed, so
the fit cannot gain by pushing far sightings out of the range window.

The lens height and the focal length stay fixed (`FIXED_IN_BUILD`). A
smaller scale also makes the cloud sharper, so a fit pushes both down. A
free fit gave range scales 6 % apart between sessions, and many cones split
in two.

## Pose correction

The car GPS moved by 0.5 m to 1 m from lap to lap on 12/08/2026, more than
its 0.28 m sigma says. Sometimes a whole lap sat 1.7 m off. The gyro heading
can also be wrong by a few degrees in a long corner. Then the passes of one
cone land apart, and one cone splits into two. Each frame sees several
cones, so its error shows: all its sightings sit off the joint cones by one
shift and one turn about the car.

[`refine.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/telemetry/analysis/cone_map/refine.py)
finds that shift and turn for each 0.25 s window:

1. Find the joint cones. The first rounds use a wide density kernel
   (0.6 m), which joins copies of one cone up to 2 m apart, and keep only
   the cones that 3 or more passes see. So one bad lap or one offset session
   cannot hold its own copies. The later rounds use the fine kernel (0.2 m).
2. Match each sighting to its nearest joint cone, within 3 m in the first
   round and 0.5 m in the last.
3. Solve each window for the shift and turn that move its sightings onto
   their cones. Smooth the solution over 0.75 s and pull it toward zero, so
   the map stays where the mean of all laps put it.

The car path that gives each cone its side moves with the shift.
`--no-refine` turns the correction off.

The correction makes each cone's pass-to-pass spread small, so that spread
no longer measures the error. `spread_raw_m` in `cones.json` is the spread
of the same passes before the correction.

## Join and classify

[`cluster.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/telemetry/analysis/cone_map/cluster.py)
finds the density peaks of the sightings from 2.5 m to 9 m away, weighted
by 1 / range^2 past 4 m. Peaks closer than 0.8 m are one cone. Each cone is
the weighted median of its sightings. Its spread is the RMS distance of its
per-pass medians from it.

[`classify.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/telemetry/analysis/cone_map/classify.py)
gives each cone:

- A size and a shape from its median height and base width from 2.5 m to
  7 m away. The 12/08 course had small cones (about 0.32 m in the video) and
  large ones (about 0.48 m). A cone lower than 0.24 m is tipped. A standing
  cone 1.7 times wider than its size is a pointer, because a tipped cone
  lies against it. A separate tipped cone within 1 m of a standing cone
  also makes a pointer. A wide-base pointer stays one when a separate tipped
  cone also pairs with it, so a review that rejects that tipped cone keeps it
  a pointer. A cone with fewer than 3 sightings in that range has no size, and
  the course YAML gives it the type standing.
- A side: where the car passed it, from all laps. The direction of the car
  at each pass comes from its own session's track only.
- A role. A slalom is three or more cones in a row near the car's path that
  the car passes on alternate sides. Neighbours are 3 m to 20 m apart along
  the lap and at most 2.8 m apart across it. A boundary cone has a partner
  across the lane, or is in a line of cones on one side: its neighbour on that
  side is 6 m or less away along the lap, whatever stands on the other side
  between them. Any other cone is single.

- A confidence. High: 3 or more sessions saw it, or all of them in a build of
  fewer than 3 sessions. Otherwise no cone could be high, and the check for
  copies would never run. Low: fewer did, and a high cone is within 2 m, so it
  is likely a copy of that cone from a pose that the correction did not fix.
  Medium: any other cone, for example one that stood on the course for one
  session only.

The pointer direction is a guess from the blob's shape. Check it on the
review page.

## Review page

[`review.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/telemetry/analysis/cone_map/review.py)
writes `index.html` and one picture for each cone. Each picture is a
car-fixed frame with the cone 3.5 m to 6.5 m away, from a session that
`--session` gives a video for. All joint cones are drawn
on it with that frame's pose correction, so a dot should sit on the base of
a real cone. A white ring marks the cone of the card.

1. Open `index.html` in a browser. It needs no server.
2. Check the cones that need a look first: likely copies, pointers, tipped
   cones, slaloms and cones seen in few sessions or passes.
3. Set the type, side, role and pointer of a wrong cone. Mark a dot with no
   cone under it as "not a cone". Tick "checked" on each cone you looked at.
   The page keeps the answers in the browser, for this build only. It also
   keeps the answers of a `review.json` that you load.
4. Click "Save review.json", then apply it with step 7.

A rebuild renumbers the cones. So `cones.json`, the page and `review.json`
carry a `build_id`, made from the cone ids and positions. `build --review`
refuses a `review.json` of another build. A `review.json` from an older page
has no `build_id`, and `build` only warns. The answers follow the reviewed
type:

- A tipped cone keeps no role. A cone that becomes standing or a pointer
  takes the role from the page.
- Only a pointer takes a direction from the page, and only when the reviewer
  changes the side. The page shows the side nearest to the measured
  direction. The four sides are 90 deg apart, so an unchanged side keeps the
  measured direction. A standing cone keeps no direction.
- A tipped cone keeps its `pointer_of` and its direction only while its
  standing cone is still a pointer. If that cone is "not a cone" or is no
  longer a pointer, or the tipped cone becomes standing, it loses both.

## Course YAML

[`course.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/telemetry/analysis/cone_map/course.py)
writes the frame and georeference of the old file, so the two overlay.

- `cones_left` and `cones_right` hold the standing cones by the side on
  which the car passed them, less the low-confidence cones that nobody has
  confirmed. The course tool reads only these fssim keys today. It draws
  them blue and yellow.
- `lhr_cones` holds every cone: `id`, `x`, `y`, `type` (standing, pointer or
  tipped), `tipped`, `size` (small or large), `side`, `role`, `sigma_m`,
  `passes`, `sessions`, `confidence` and `review`. A pointer record stands for two cones:
  the standing cone at `x`, `y`, and a tipped cone with its tip at the
  standing cone's base. `yaw_deg` is the direction of that tip,
  counterclockwise from the course x axis.

### What the course tool needs for pointer cones

The course tool (`simulation/beamng/course`) reads cones as a kind and a
position only. For the real course it needs:

1. A reader for `lhr_cones`, and an option to spawn every cone orange in its
   own size (12 in or 18 in), as on the day.
2. A tipped spawn for each pointer: a second cone on its side, its tip at
   the standing cone's base, its axis along `yaw_deg`, resting on the ground.
3. A hit rule for a cone that starts on its side. Today a cone counts as hit
   when it moves more than 0.1 m or tips more than 30 deg from upright.
   Measure the tip from the settled pose instead.
4. A footprint for a lying cone in the ghost-cone and line code, not the
   upright base circle.
5. Lines and corridors from single cones with a pass side. The line code
   expects a left and a right boundary. A slalom has one cone at a time,
   and the car passes each one close.

## Gotchas

- **The camera points about 2 deg left.** The fit gives a yaw of 1.4 deg to
  2.4 deg in every session. The nose agrees: in the car-fixed view its
  centre line is about 34 px right of the image centre at 1352 px width.
  The 0.1 deg yaw of the BeamNG camera fit is wrong for this purpose.
- **IORI is not the whole story.** The nose moves in the car-fixed view by
  more than the de-rotation error that 10 hand-picked frames showed. The
  cause may be the GoPro mount flexing or a HyperSmooth step that IORI does
  not record. Nose registration takes it out.
- **The red ground paint.** Its edges pass the orange threshold. Without
  `paint_like`, each painted line makes a row of false tipped cones.
- **The GPS point comes from the speed fit.** An error moves every
  cone along the car's heading. In turns it also smears the cone. The speed
  fit's 95 % interval on x is wide: -2.09 m to -0.63 m. The cone sightings
  alone do not pin x either:
  1. With yaw and time offset refitted, the sightings of each session are
     sharpest with the GPS point at x = -0.8 m to 0 m. At -1.2 m they are 3 %
     to 9 % less sharp.
  2. The pass spread with the GPS pose is 0.93 m at x = -1.2 m, 0.92 m at
     -0.99 m and 1.05 m at -0.04 m.
- **Day 99's car GPS had 13 m sigma.** That session uses GoPro GPS5 and a
  shift onto the other sessions.
- **Cones that moved.** A cone hit and put back in another place shows as
  two cones, each seen in fewer sessions. `sessions` lists where each cone
  was seen.

## Tests

```bash
bazel test //apps/telemetry/analysis/cone_map:all
```

The tests are hermetic: no video, telemetry or ffmpeg. They cover the
projection and its inverse, the GPS point for each GPS source and the split
that a wrong GPS point gives a cone seen both ways, the GoPro track and speed
without the samples from before GPS lock, the refusal of a failed sync, the
video seek that keeps the first frame, the decoder stand-in (end of the clip,
an error and an early stop), the cone detector and the paint rule on drawn
images (also a band that splits a small cone), the nose registration, a drawn
frame through IORI and the nose shift to the ground, `process.main` with
stand-ins for the decoder and the detector, the parked reference and up
direction, the measured height, width and base offset of a known cone, the
clustering of close cones, the shape, side and role rules (also lines on both
sides and a tangent at the end of a track), the confidence of a two-session
build, the fit on a synthetic drive with a known pitch, yaw or height error,
the acceleration terms and the time shift, a short track, the pose correction
on synthetic laps with a GPS jump and with no weighted sighting, the alignment
of a session that is 5 m off and the refusal of a weak match, the review
answers when the type or the pointer side changes, a failed sync with no clip
time, a clip with no sightings, the default frame step, the YAML and the
review page (`review.main` with stand-ins, a picture only from a session with
video, and a loaded review kept in the browser), and a review applied without
`review.py` or Pillow. `review` and `review_test` are Linux-only under Bazel,
because Pillow does not load from Bazel's runfiles on Windows.
`build --review` needs neither, so step 7 runs everywhere.
