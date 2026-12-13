# Replay viewer

The replay viewer shows a drive-day window of the real car next to the
BeamNG model that got the same steering, brake and torque. Both videos run
on one clock with a scrubber. A top-down map shows both paths, and charts
show steering, torque, brake, speed, yaw rate, sideslip, rear slip ratio and the
gap between the paths. Use it to pick a short segment and see where the
model leaves the real car.

The page is one HTML file. It needs no server and no network, so you can
open it from a folder or a zip. Keep the data and the videos outside git.

## What it needs

| Input | From | Holds |
| ----- | ---- | ----- |
| Windows folder | `python -m beamng.replay prepare` (`simulation/beamng`) | `windows.json`, `reference.csv`, and the path of the aligned table |
| Run folders | `python -m beamng.drive replay`, one for each model variant | `playback-<window>.csv` with the car's position, heading and motion |
| Export CSV and `sync.json` | [overlay_video](../overlay_video/README.md) steps 2 to 4 | The car's GPS fixes, pedal and the clip clock |
| Course YAML (optional) | The BeamNG course tool, for example `cota_lot_e_2026_12_08.yaml` | Cones, with an `lhr_georeference` block |
| Videos | You, see [Videos](#videos) | One real and one game video for each window |

## Build the viewer

Run it from the work folder with `py`, as the
[overlay video README](../overlay_video/README.md#pipeline) shows. `py` runs
Python with `-I`, because the videos and GoPro data come from downloads.

```bash
py replay_viewer.build --windows <windows folder> --export day93.csv --sync work/sync.json \
    --run t77=<run folder> --label "t77=Drive day 12/08 config" --run t75=<run folder> \
    --course cota_lot_e_2026_12_08.yaml --out <viewer folder>
```

Give `--run` once for each variant. The first two show at the start. The
builder refuses a `sync.json` whose checks failed. Give `--clip-t0` to set
the clip time by hand. The command writes:

- `index.html`, a copy of
  [`viewer.html`](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/telemetry/analysis/replay_viewer/viewer.html).
- `data/<window>.json`, one file for each window, about 100 kB with 13
  variants at 25 samples per second.
- `data/replay_data.js`, all windows in one script. A browser does not let a
  page read a JSON file from `file://`, but it runs a script from there.
- A table of the gap between the paths at 1 s, 2 s and 3 s.

Open `index.html`. Add `#<window>` to the address to open one window,
`?t=<s>` to start at a time and `?play=1` to play at once. A hash that is
not a window, or that is not valid URL encoding, opens the first window. You
can also drop window `.json` files on the page. The page refuses a file that
does not have the fields it reads, says why, and keeps the windows it has.

## Videos

Put the videos in `<viewer folder>/video/` and build again, or drop a video
file on its pane.

- `<window>.real.mp4`: the GoPro clip from 1 s before the window start. Make
  it with [overlay_video](../overlay_video/README.md), with
  `video.stabilization: undo` and `fps: 60000/1001`. The car-fixed view
  matches a game camera that is fixed to the car. Its first frame is at
  window time -1 s (`videos.real.t0_s`).
- `<window>.game.mp4`: the game's roll hoop camera from the window start
  (window time 0), at 59.94 fps. See [What the game side needs](#what-the-game-side-needs).
  The game capture names its videos `<window>.game.<tag>.mp4`, so that the
  name says what made them. Give the same tag to the builder with
  `--game-tag <tag>`.

With one `--run`, the title of the game pane shows that run's `--label`.
Give the label the config, the start, the brake mapping, the motor
friction, the level and the cones.

Each video carries its own label at the bottom of its frames, so that it
says what it shows when someone opens it alone. The game capture burns in
its label as a band across the frame. Label a real video with the command
below. Its band is only as wide as the text and sits at the bottom centre,
clear of the overlay panels in the corners.

```bash
py replay_viewer.label --video <window>.real.mp4 --out labeled/<window>.real.mp4 \
    --text "Real car, GoPro, day 93, HyperSmooth undone" --text "<window>, clip <from> s to <to> s"
```

The first `--text` also becomes the file's title, and the others its
comment.

The real video is the clock. The page moves the game video to the same time
when it drifts by more than 1.5 frames. A paused page shows the frame that
holds the cursor time. The arrow keys step one frame.

## How the paths line up

1. The car's path is its GPS fixes (`gps_precise`, 0.28 m sigma and about
   20 fixes per second on day 93) in metres east and north of the car's
   position at the window start.
2. The car's heading is its gyro heading: the GPS course plus the
   measured sideslip (`sideslip_gps_deg` in `reference.csv`, or
   `sideslip_deg` in an older folder). Sideslip is heading minus course.
   Under 6 m/s the sideslip is unknown. There the integrated yaw rate
   fills the gap, with its offset taken linearly from the known samples
   on each side, so the gyro bias does not build up. While the car is
   stopped, the GPS course follows noise and can gain whole turns. The
   offset is unwrapped over the known samples, so the heading does not spin
   across a stop. The sideslip stays unknown over a stop: the builder does
   not interpolate it across the gap (`paths.resample_known`).
3. The GPS fixes are the path of the point that the GPS reports (the GPS
   point), not of the model's ref node. On 12/08/2026 that point was about
   0.56 m ahead of Orion's rear axle and 0.11 m left. It is the reference
   point of the LocusLock receiver, not the antenna (see the
   [orion_steering README](../orion_steering/README.md#zero-and-ratio-optional)).
   `windows.json` gives the GPS point's place from the ref node
   (`sensors_from_ref_node_m`, see "Sensor positions" in the BeamNG
   README on the BeamNG branch). The model's path
   is the path of its GPS point, so the map and the gap compare the
   same point of the car. An older folder has no GPS point, and the model's
   path is its ref node. `--antenna forward,left` (m) sets another
   GPS point without a new prepare folder.
4. The model's path is its game position, turned and moved so that its
   GPS point starts at the car's start position and heading. Without
   `x_m`, `y_m` and `heading_rad`, the builder integrates the forward
   speed, the side speed and the yaw rate. On day 93 the two agree within
   0.14 m at 3 s.
   A run of the game capture is different. Its `playback-<window>.json`
   keeps the map that put the course and the real path in the game
   (`lhr_level_map`: the course YAML's georeference and the course
   placement). The builder takes the model path back through that map, so
   the map and the game video show the same thing. Its `path_source` says
   so.
5. The gap is the distance between the car and the model at the same
   window time. `gap_at_s` gives it at 1 s, 2 s and 3 s, and `leaves_1m_s`
   gives the first time it passes 1 m.

The model starts each window driving straight at the car's speed. The car
can already turn at the window start. So part of the early gap comes from
the start, not from the model.

## The viewer

| Control | Action |
| ------- | ------ |
| Space, Play | Play or pause |
| Left and right arrows | One frame back or forward. Shift: 10 frames |
| Drag across the charts | Pick a segment (A to B) |
| `[` and `]`, A and B | Set the segment start or end at the cursor |
| L, Loop | Loop the segment. With only A or only B set, the window edge is the other end |
| Speed list | 0.1x to 1x |

The variant boxes at the top choose the model runs on the map and the
charts. The first ticked variant gets the gap line on the map and the
numbers under the charts. Dashed orange lines mark the real car's slides.

## What the game side needs

The viewer works without a game video. The map and the charts come from
the playback runs. For the game video:

1. Record the roll hoop camera (`onboard.rollhoop`) with no smoothing, at
   59.94 fps, from window time 0. In stepped mode BeamNG.tech runs 2000
   physics steps per second, which 59.94 fps does not divide. Capture at
   100 fps (20 physics steps for each frame), then make 59.94 fps with
   ffmpeg.
2. Write the camera pose for each frame. The `.camera.csv` of `camlog.lua`
   does this for the active camera.
3. To show the game car on the real course, put the course and the car's
   GPS path down where they line up with the game car. The course YAML's
   `lhr_georeference` and the course placement give the map from GPS to
   level coordinates. `python -m beamng.replay.capture` in
   `simulation/beamng` does all of this.

The playback logs already hold the position and the heading (`x_m`, `y_m`,
`heading_rad`), so the logger needs no new columns for the map.

A game camera with a HyperSmooth filter only imitates the real camera (see
[Car-fixed view](../overlay_video/README.md#car-fixed-view)). Undo
HyperSmooth in the real video instead.

## Data format

Each window file holds:

- `name`, `start_clip_s`, `end_clip_s`, `lead_s`, `events_s` (slides, in
  window time) and `origin` (the latitude and longitude of the map origin).
- `start_pose`: the car's `x`, `y`, `heading` (rad, counterclockwise from
  east) and `sideslip_deg` at the window start. Like every other value, an
  unknown one is `null`, for example the sideslip under 6 m/s.
- `real` and each entry of `models`: `t` (s from the window start), `x`, `y`
  (m east and north), `heading_deg`, `speed_mps`, `steer_deg` (handwheel,
  + = left), `torque_nm`, `brake_psi`, `throttle_pct`, `yaw_rate_radps`,
  `sideslip_deg` and `rear_slip`. A model's `brake_psi` is its brake pedal
  as front line pressure, through the replay's deceleration per psi. A
  model also has `label`, `path_source`, `gap_m`, `gap_at_s` and
  `leaves_1m_s`.
- `context`: the car's GPS path 15 s before and after the window, for the
  map.
- `cones`: `left`, `right` and `orange`, in m east and north, if you gave
  `--course`.
- `videos`: the `path`, `t0_s` and `exists` of the real and the game video.

`null` marks a missing sample. Between two samples the page shows a value
only when both are known, and it shows a `null` sample as unknown.

## Gotchas

- **Dropped data is text.** The page shows labels and names from a dropped
  JSON as text, never as HTML.
- **No JavaScript tests yet.** The Bazel and Python jobs have no JavaScript
  engine, so the page logic is not under test in CI. `build_test` checks only
  that the builder writes every field that the page checks in a dropped
  window. The plan: move the pure functions (interpolation, window choice,
  the dropped-window check, segment order and escaping) into a script next
  to the page, and test them with `node --test` in a small CI job.
- **Forward speed is signed.** `speed_mps` in a playback CSV is the forward
  speed. It goes below zero in a spin. The builder takes sideslip as
  -atan2(vy, vx), so it reaches 180 deg in a spin. The model's
  `speed_mps` in the viewer data is the size of its velocity, with the
  sign of the forward speed, as the car's speed is a size.
- **The aligned table path.** `windows.json` holds the absolute path of the
  aligned table on the machine that ran `prepare`. Give `--table` on another
  machine.
- **Cones.** The COTA Lot E course is inferred from GNSS paths. The real
  course may differ.

## Tests

```bash
bazel test //apps/telemetry/analysis/replay_viewer:all
```

The tests build a small synthetic drive: the car drives east at 10 m/s, and
the model drives in its own game frame. They check the path alignment, the
gap of a model that slides, the dead reckoning, the cones and the video
flags. They also check that the page loads nothing from the network, that
an unknown sideslip stays unknown across a stop, that each window has the
fields that the page checks, and that the label tool does not write over its
input through a hard link and passes ffmpeg an output name that starts with
a hyphen as a path. `label_test` is Linux-only under Bazel, because Pillow does not load from
Bazel's runfiles on Windows. Run it with plain Python there.

## Why it lives here

The builder reads the overlay_video export, clip clock and GPS code, and the
real video comes from overlay_video. It reads the BeamNG replay files by
their columns only, so it does not import `simulation/`. The telemetry
analysis tree already has Python with numpy and PyYAML on Linux and Windows.
