# Drive-day overlay videos

This package makes a GoPro video with Orion's telemetry drawn on it: a GPS
map, the unwrapped steering angle, pedals, torque, speed and the clock. A
YAML config file chooses the clip, the panels and the channels. A new video
needs a new config, not new code.

The agent procedure is the
[drive-day-overlay-video skill](../../docs/skills/drive-day-overlay-video/SKILL.md).
[`examples/day93_v2.yaml`](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/telemetry/analysis/overlay_video/examples/day93_v2.yaml)
is the config of the 12/08/2026 COTA steering video (drive day 93).

## Pipeline

Keep every video, export and GoPro file in a work folder outside the repo,
and run the commands from that folder. You need Python 3.12, numpy, Pillow and
PyYAML. The renderer also needs `ffmpeg` and `ffprobe` on `PATH`.

A GoPro clip is a download, so treat it as untrusted data. `py` runs a tool
with `python -I`. Then Python does not load code from the work folder or from
`PYTHONPATH`. Set `A` to `apps/telemetry/analysis` in your clone:

```bash
A=~/lhre/apps/telemetry/analysis
mkdir -p ~/orion-video && cd ~/orion-video
py() { python -I -c "import runpy, sys; sys.path.insert(0, sys.argv.pop(1)); runpy.run_module(sys.argv.pop(1), run_name='__main__', alter_sys=True)" "$A" "$@"; }
```

| Step | Command | Output |
| ---- | ------- | ------ |
| 1. Find the drive day | `py overlay_video.export days --date 2026-12-08 > days.sql`, then run it with `psql` | The day ids and their first and last packet times |
| 2. Export the telemetry | `py overlay_video.export sql --day 93 > day93.sql`, then `psql --csv -f day93.sql > day93.csv` | One CSV row per `dynamics` sample |
| 3. Read the GoPro metadata | `py overlay_video.gopro clips/GX010162.MP4 --out work` | `work/gopro.npz` (GPS5, GPSU, GYRO, ACCL, CORI, IORI) |
| 4. Sync | `py overlay_video.sync work/gopro.npz day93.csv --out work/sync.json --window 115 262` | `clip_t0_logger_s` and checks |
| 5. Configure | `cp "$A/overlay_video/examples/day93_v2.yaml" my.yaml`, then edit it | Your config |
| 6. Preview | `py overlay_video.render my.yaml --preview 160.9 frame.png` | One frame |
| 7. Render | `py overlay_video.render my.yaml` | The full-quality video, then the small copy |

The export tool prints SQL only. It does not connect to a database. `psql`
does not read the `ORION_*` variables that
[`sql_utils`](../sql_utils/README.md) uses. Give it the same host, port and
user with its own options or `PG*` variables, and the database `orion`:
`psql -h <host> -p <port> -U <user> -d orion --csv -f day93.sql > day93.csv`.
The host and port are in `ORION_DB_HOST` and `ORION_DB_PORT`, or in the
targets of
[`net_configs.json`](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/telemetry/net_configs.json).
Put the password in `PGPASSWORD` or `~/.pgpass`, not on the command line.
Ask the telemetry lead for read access. The query reads one drive day only.

The `export`, `gopro` and `sync` tools also run with `bazel run
//apps/telemetry/analysis/overlay_video:<tool> --`. The `render` target is
Linux-only, because Pillow does not load from Bazel's runfiles on Windows.

## Sync

`clip_t0_logger_s` is the packet-clock time (Unix s) of clip time 0. A
telemetry sample at packet time T shows at clip time T - `clip_t0_logger_s`.
[`sync.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/telemetry/analysis/overlay_video/sync.py)
finds it in three steps:

1. GPSU, the GoPro's GPS time, gives a start value.
2. The GoPro GPS5 speed is matched to the car's GPS speed within 3 s of
   that value.
3. The GoPro yaw rate is matched to the car's GPS course rate within 0.5 s of
   the speed result. The yaw rate is the gyro rate about the mean
   accelerometer direction, so the camera mount angle does not matter.

The tool fails unless all four checks pass: speed correlation at least
0.9, yaw correlation at least 0.85, the two lags within 0.3 s, and the
GoPro track within 3 m RMS (root mean square) of the car's track. On day 93 it
gave a value 0.014 s from an earlier, independent measurement (+/-0.03 s).
Give `--window` the clip times of the driving.

The tool writes `sync.json` even when a check fails, so that you can read the
checks. It marks `--out` as failed before it starts, and it writes a failed
`sync.json` when it cannot sync at all, for example with no GPS time in the
clip, a missing column or a `--window` outside the data. So an older
`sync.json` at the same path cannot pass for a failed run. The renderer
refuses a `sync.json` whose checks failed. To render anyway, remove
`sync_json` from the config and set `clip_t0_logger_s` by hand.

The sync leaves out GPS5 samples from before GPS lock (`GPSF` below 2), and
the map does too. Before lock, the HERO held its last position with zero
speed. On 12/08/2026, 4 of 9 clips started with 9 s to 18 s of these samples.
Where the car's log covers them, they were 1 m to 29 m from the car. Some
GoPro models may log 0, 0 instead, and the tool leaves those out too.

The sync also records `yaw_sign`, the sign of the GoPro yaw rate. Step 3
tries both signs and keeps the higher correlation peak. A test for a peak
below 0 is not sufficient: with the wrong sign and steady weaving faster than
0.5 Hz, the peak is above 0 at a wrong lag. Of the 12/08/2026 clips, all 4 that
we ran again still gave +1. The yaw model uses `yaw_sign` unless the config
sets `steering.yaw_model.sign`.

## Channels

[`channels.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/telemetry/analysis/overlay_video/channels.py)
maps each export column to its table, column, unit and quirks.
`py overlay_video.export list` prints the map. The units come from
the [CAN matrix](../../../../docs/can-matrix.md) and from the 12/08/2026 data.

| Column | Source | Unit | Note |
| ------ | ------ | ---- | ---- |
| `steer_col_angle` | `dynamics.steer_col_angle` | deg | Wrapped and clamp-coded. The renderer decodes it with [orion_steering](../orion_steering/README.md). |
| `throttle_frac` | `dynamics.accel_pedal_travel` | 0 to 1 | A fraction, although the CAN matrix says %. Exactly 0 at rest. |
| `brake_front_psi` | `controls.brake_pressure_f` | psi | Exactly 0 off the pedal. |
| `brake_rear_psi` | `controls.brake_pressure_rbll` | psi | Rear circuit before the line lock. About 1.13 times the front plus 5 psi. |
| `motor_torque_nm` | `controls.torque_feedback` | Nm | Negative is regen. |
| `gps_speed_kn` | `dynamics.gps_speed` | kn | |
| `lat`, `lon`, `gps_sigma_h_m`, `gps_fix_time_s` | `dynamics.gps_precise[1, 2, 4, 6]` | deg, m, s | |

The renderer adds these channels:

- `throttle_pct`, `speed_mps` and `speed_kmh`.
- `steer_column_deg`: the unwrapped, zeroed column angle (+ = left).
- `steer_clamp`: 1 where the steering sample is the clamp code.
- `steer_yaw_model_deg`: the column angle that the GoPro yaw rate predicts
  if the tyres grip. It needs `steering.yaw_model` and the GoPro gyro.

## Config

All keys are in the example. The main ones:

- `video`: the clip, `start_s`, `duration_s`, `fps` and `size`. Also
  `stabilization` (`keep` or `undo`), and for `undo` the `focal_px` and
  `source_width`, both finite and above 0. See [Car-fixed view](#car-fixed-view).
- `inputs`: the export CSV, `gopro.npz`, and `sync_json` or
  `clip_t0_logger_s`.
- `clock`: `utc_offset_h` and `label`. The clock shows packet time.
- `steering`: `theta0_deg` (the zero) and the optional `yaw_model`. Set
  `yaw_model.sign` only if you set `clip_t0_logger_s` by hand and the gyro is
  flipped. Otherwise the yaw model takes `yaw_sign` from `sync.json`.
- `outputs`: `full` and `small`. `small` is made from `full`. An output may
  not name the source video, even through a link, because a failed render
  deletes its master.
- `panels`: drawn in order. `pos` is the top-left pixel. A negative `x` or
  `y` counts from the right or bottom edge.

| Panel | What it draws | Main keys |
| ----- | ------------- | --------- |
| `strip` | Rows of time traces over the last `window_s` | `rows`: `height`, `range`, `ticks`, `ref_lines`, `series` (`channel`, `style`: `line`, `dots` or `fill`, `color`, `x_where`) |
| `map` | The GPS tracks and the current position | `tracks` (`source`: `telemetry` or `gopro`), `trail_s`, `scale_m` |
| `bars` | Horizontal bars and number readouts | `bars` (`channel`, `range`, `format`), `readouts`, `caption` |
| `text` | Lines from templates | `lines` (`text`, `font`, `size`). Fields: `{clock:%H:%M:%S}`, `{clock_ds}`, `{clock_label}`, `{clip_t}`, `{steer_logged}`, `{steer_zero_logged}` and any channel |
| `wheel` | A steering wheel that turns with a channel | `channel`, `title`, `note` |

## Car-fixed view

`video.stabilization: undo` turns each frame back by the GoPro IORI stream.
The car's nose then stays at one place in the frame, as in a camera with no
stabilization. Use it to compare the video with a game camera that is fixed
to the car, as the [replay viewer](../replay_viewer/README.md) does.

GoPro writes two quaternion streams, one sample per video frame:

- CORI is the camera orientation. It is the gyro, integrated from the start
  of the clip, so it drifts. It drifted about 0.16 deg/s on 12/08/2026 while
  the car was parked.
- IORI is the image orientation against the camera body: the rotation that
  HyperSmooth applied to the frame. It is the identity when the camera is
  still.

[`stabilize.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/telemetry/analysis/overlay_video/stabilize.py)
maps each pixel of the car-fixed view to the stabilized frame with a pinhole
model. The model fits the Linear lens only. Set `focal_px` at `source_width`:

```yaml
video:
  stabilization: undo
  focal_px: 1550        # HERO10 Black, Linear lens, 2.7K. See below
  source_width: 2704
```

On 12/08/2026 the metadata gave a diagonal field of view of 95.4 deg, so
1409 px. The BeamNG roll hoop camera fit used 1550 px, 1.1 times that value,
because HyperSmooth crops the frame. Both values gave about the same residual. With
IORI undone, the nose moved about 2 deg RMS in 10 frames with 12 deg to
19 deg of correction. Without it, the nose moved up to 20 deg. The parts that
HyperSmooth cropped away come out black, up to about a quarter of the width
in hard corners.

IORI never passed 20.0 deg in the 6 min clip. A first-order low-pass of the
camera yaw with a 0.78 s time constant and 0.5 s of look-ahead models the
yaw correction to 5.6 deg RMS, against 12.2 deg RMS for the correction. So a
filter only imitates HyperSmooth. Undo it with IORI where the stream exists.

## Encoding

[`encode.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/telemetry/analysis/overlay_video/encode.py)
has two presets:

- `full`: H.264 at CRF 17 with AAC at 160 kbit/s. A 90 s 1080p clip was about
  500 MB.
- `small`: two-pass H.264 sized for `max_mb` (default 30 MB) with AAC at
  96 kbit/s. It uses 85% of the budget. 90 s gave 2.1 Mbit/s and 25 MB.

Rendering 90 s at 1080p took about 4 min on the machine that made the
example. Check that 4 GB of memory is free before you start. The encoder
used about 2 GB. The renderer makes the folders of both outputs before it
starts, so a bad path fails at once. If the render stops on an error or on
Ctrl-C, the tool stops the ffmpeg processes that started and deletes the
partial master. It also deletes the master when either ffmpeg process exits
with an error, for example on a cut clip. The two-pass encode deletes its
pass logs, also when a pass fails.

A map panel with no GPS position in its window (blank `lat` and `lon` and no
GoPro lock) shows "no GPS position". When only the export has no position,
the GoPro track sets the map origin.

## Gotchas

- **The clamp code.** The steering logs -115.416 deg whenever the sensor is
  outside its voltage window. That includes most passes through the centre,
  so the steering trace has short gaps.
- **Two GPS clocks.** GoPro GPSU time was 1.26 s ahead of the car's packet
  clock on 12/08/2026, and the car's GPS fix time was within 0.03 s of the
  packet clock. We do not know which of the two is closer to true UTC. Do not
  sync on GPSU alone.
- **GoPro GPS lags.** GPS5 speed lagged the gyro by about 0.25 s and GPS5
  position by about 0.1 s. The sync uses the gyro for the final value for that
  reason.
- **HyperSmooth.** On 12/08/2026 HyperSmooth was on and horizon leveling was
  off (`EISA` "HS EIS" and `HLVL` N in the MP4's settings). So the car body
  moves up to 20 deg in the frame. Keep panels at the edges, or undo the
  stabilization (see [Car-fixed view](#car-fixed-view)). We did not measure
  the delay between a frame and its GPMF samples.
  At more than 10 moments on 12/08/2026, the driver's hands on the wheel matched the
  unwrapped angle at 30 fps. That check resolves about 0.1 s only.
- **Channels with no data.** `brake_pressure_rall` (rear after the line
  lock) was 0 for all of 12/08/2026, and the line lock was never on. Front
  wheel speeds were never logged. The rear wheel speeds were non-zero in only
  10% to 14% of the day 93 samples. `torque_command` and `bpps1/2_travel` were
  always 0. `bse3` reads 7 to 30 psi off the pedal. The export refuses the
  channels that hold no data.
- **GPS quality varies.** `gps_sigma_h_m` was about 0.3 m on most days and
  13.8 m on day 99. A yaw reference from the course rate is noisy on such a
  day.
- **Pedal overlap.** Day 93 had 19 throttle and brake overlaps of 0.2 s or
  less. They are in the data, not a sync error.

## Tests

```bash
bazel test //apps/telemetry/analysis/overlay_video:all
```

The tests are hermetic and need no video, telemetry or ffmpeg:

- GPMF parsing of a tiny payload that the test builds, with and without
  CORI.
- The map that turns a stabilized frame back by IORI, and its sign. The undo
  through a preview and a render, with the IORI sample of each frame's time
  and the panels drawn after the turn. A `gopro.npz` without IORI fails in
  undo mode and renders in keep mode.
- The GoPro metadata extraction, with stand-ins for `ffprobe` and `ffmpeg`.
- The sync math on a synthetic drive with a known offset, a tilted camera,
  a flipped gyro (also in steady weaving) and GPS5 samples from before lock. A window outside the data
  fails the checks, and a sync that cannot run still writes a failed result.
- The GPS lock mask, with and without `GPSF`.
- The channel map and its SQL.
- Config parsing and errors, including the shipped example.
- The encoding budget and arguments, and the two passes with a stand-in for
  `ffmpeg`.
- A renderer smoke test that draws every panel type from synthetic data,
  with Pillow's own font, not the fonts of the host. A preview of one frame.
- The renderer refuses a failed sync, takes the gyro sign from the sync and
  leaves GPS5 samples from before lock off the map. A map with no position
  still draws. A render that fails, an encoder that does not start and
  Ctrl-C each stop the processes and delete the partial master.
