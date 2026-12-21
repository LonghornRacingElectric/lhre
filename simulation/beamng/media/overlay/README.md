# Telemetry overlay

`beamng.media.overlay` draws the telemetry HUD (heads-up display) of a
video from a run log. It writes transparent RGBA frames for each time
window that you give, and the video edit puts them over the picture. We
made it for the Orion showcase video in December 2026. It reads the
BeamNG driver log by default. A column map lets it read any other log,
real car telemetry included.

The HUD has three panels on a dark, semi-transparent background:

- Left, lower third: speed in km/h, throttle and brake bars, a steering
  wheel glyph that turns with the handwheel, and the handwheel angle in
  deg, L or R.
- Right, lower third: the slide angle (sideslip, deg) with a top-view car
  glyph against a travel arrow and a 0 to 25 deg meter. Next to it, a
  g-g plot with rings at 0.5 g and 1 g, a 1.5 s trail and the combined g.
  While the car slides, the panel gets an orange outline and an orange
  "SLIDE ANGLE" chip.
- Top right corner: the lap number and the lap timer, the last lap time
  from lap 2, and a mini map with the course line, the cones, an 8 s
  trail and the car dot. `--caption` adds a line of text under the map.

Each panel enters with a 0.3 s slide and fade at the start of a window,
and leaves the same way at its end. The panels start 0.03 s apart.

## Requirements

- Python 3.11 or newer with numpy, SciPy, Pillow 10.1 or newer, and
  PyYAML.
- ffmpeg 7 or later on the PATH, only for `preview`. We tested ffmpeg
  9.0.2. The other commands do not need it.
- Fonts are optional. `--font-head` sets the font of numbers and labels,
  and `--font-body` the font of units and small text. Without them the
  HUD uses Pillow's own font. The showcase used Montserrat SemiBold and
  Urbanist Regular, both under the SIL Open Font License. Download them
  from [Google Fonts: Montserrat](https://fonts.google.com/specimen/Montserrat)
  and [Google Fonts: Urbanist](https://fonts.google.com/specimen/Urbanist).
  Do not commit font files.

## Run

Run these from `simulation/`:

```bash
python -m beamng.media.overlay --log <log.csv> laps
python -m beamng.media.overlay --log <log.csv> --cones <course.yaml> --line <line.npy> \
    --frame <ANG,U0,V0> render --windows 3:11,21.5:24.5 --fps 50
python -m beamng.media.overlay --log <log.csv> --frames <frames folder> \
    preview --start 2 --end 12 --windows 3:11
python -m beamng.media.overlay --log <log.csv> still --t 7.14 --tag slide1
```

| Option | What it does |
| ------ | ------------ |
| `--log` | The run log, a CSV with a header row. Required |
| `--columns` | A column map for a log with other names or units. See [Logs and the column map](#logs-and-the-column-map) |
| `--frame ANG,U0,V0` | The map frame. See [The mini map](#the-mini-map) |
| `--cones`, `--line` | The cones and the course line of the mini map |
| `--frames` | Background frames for `preview` and `still` |
| `--font-head`, `--font-body` | TTF or OTF font files |
| `--anim` | The in and out animation, in s. Default 0.3 s. 0 shows the panels for the whole window with no animation |
| `--caption` | Text under the mini map. Default: none |
| `--lap-times` | The game's own lap times in s, as a comma list, for the LAST readout |
| `--scale` | The output size as a multiple of 1920x1080. Default 1 |

The common options go before the command. The commands are:

- `render --windows T0:T1,... --fps N` writes an RGBA PNG sequence for
  each window. `--fps` takes 25, 30, 50 or 60. The showcase master is
  50 fps.
- `preview --start T0 --end T1` writes an H.264 MP4 of the HUD over the
  `--frames` frames at 25 fps. Without `--windows`, the HUD shows from
  `--start` + 1 s to `--end` - 1 s.
- `still --t T` writes the HUD at one time. With `--frames`, it also
  writes the HUD over the background frame.
- `laps` prints each lap's start, its line crossing and its LAST readout.
  Use it to check a log before you render.

Every time is log time, the `t_s` column, in s.

## Outputs

The outputs go to `simulation/out/beamng/media/overlay/` unless you give
`--out`:

- `seq/w<NN>_<t0>-<t1>_<fps>fps/f_<k>.png`: frame k shows log time
  t0 + k / fps. The pixels outside the panels are fully transparent
  (0, 0, 0, 0). `seq/manifest.json` lists the windows.
- `preview_overlay.mp4`: H.264 at 25 fps.
- `still_<tag>_overlay.png` and `still_<tag>_composite.png`.

A frame takes about 70 ms to render at 1920x1080. `preview` sends raw
frames to ffmpeg through a pipe and keeps one frame in memory.

## Logs and the column map

The HUD reads these fields. The default column name of each field is the
field name, as in the BeamNG driver log.

| Field | Unit and sign | Without it |
| ----- | ------------- | ---------- |
| `t_s` | s, increasing | Required |
| `x_m`, `y_m` | m, a flat world frame | Required |
| `heading_rad` | rad, counterclockwise positive | Required |
| `speed_mps` | m/s | Required |
| `throttle`, `brake` | 0 to 1 | The bar stays empty |
| `handwheel_deg` | deg, positive turns left | The wheel stays straight |
| `beta_deg` | deg, the velocity direction minus the heading, so positive puts the nose right of the path | The slide panel reads 0 and never turns orange |
| `phase` | Lap 1 starts at the first row with `phase` >= 1 | Lap 1 starts at the first row |
| `lap` | A lap counter. A change marks a lap end near that row | The whole log is one lap |

For a log with other columns, write a column map in YAML or JSON and pass
it with `--columns`. Each entry maps a field to a column name, or to a
column with a `scale` and an `offset`. The tool reads
value = raw x scale + offset. A field that the map does not name keeps
its default column. `null` drops an optional field. This map reads a car
data logger CSV:

```yaml
t_s: {column: "Time [ms]", scale: 0.001, offset: -1520.0}
x_m: East
y_m: North
heading_rad: {column: "Yaw (deg)", scale: 0.017453292519943295}
speed_mps: {column: "GPS Speed (km/h)", scale: 0.2777777777777778}
throttle: {column: "APPS (%)", scale: 0.01}
brake: {column: "Brake (%)", scale: 0.01}
handwheel_deg: {column: "Steer right (deg)", scale: -1}
beta_deg: null
phase: null
lap: null
```

- The tool resamples the log to a 100 Hz grid from its first `t_s`, so a
  log in Unix seconds works as it is. The HUD windows use the log's own
  time. Use `offset` on `t_s` if you want the log time to start near 0 s.
- Use a negative `scale` to flip a sign.
- `x_m` and `y_m` must be in metres in a flat frame. Convert GNSS
  latitude and longitude to a local frame first. The tool does not do it.
- A blank or non-numeric cell gets a value by linear interpolation from
  its neighbours. For `heading_rad`, the tool unwraps the known values
  first. So a gap where the heading wraps at pi rad (180 deg) fills
  along the shorter arc, not through 0 rad.
- A required field with no column, or a mapped column that the log does
  not have, stops the tool with a message.

## The mini map

The mini map draws the map frame, with u to the right and v up.
`--frame ANG,U0,V0` relates the log's world frame to the map frame:
world = R(ANG) ([u, v] + [U0, V0]). ANG is in rad, U0 and V0 in m. The
default 0,0,0 draws the log's own frame. For the showcase, `frame.npz` of
the course design holds the lot frame as `ang`, `u0` and `v0`.

- `--cones` reads a YAML in the map frame: `lhr_cones` as a list of `x`
  and `y`, or the fssim lists `cones_left`, `cones_right`,
  `cones_orange` and `cones_orange_big`.
- `--line` reads the course line in the map frame: a `.npy` with the
  columns station, x, y, or a CSV with `x_m` and `y_m` (or `x` and `y`).
  Without `--line`, the map draws the logged path.

## The lap timer

- Lap 1 starts at the first row with `phase` >= 1. Before that row, the
  clock shows 0:00.00. The lap time never goes negative. A log with no
  `phase` column starts lap 1 at its first row. A log with a `phase`
  column that never reaches 1 keeps the clock at 0:00.00 to its end.
- A lap ends where the car crosses the lap line. The lap line is the
  plane through the lap 1 start position, normal to the heading there.
  For each change of the `lap` column, the tool takes the crossing
  nearest to that row, within 50 rows of it and after the previous lap
  end. It interpolates the crossing between two rows. So a log at a low
  rate, with more than one lap in 50 rows, also works. A change of the
  `lap` column at or before the start of lap 1 does not end a lap.
- The last lap ends at the last row. If the log stops less than 0.25 s
  short of the line, the tool extrapolates to the line at the last speed.
- The LAST readout shows from lap 2. `--lap-times` replaces the measured
  times with the game's own times. It needs one time for each lap.

## Display signals

- The tool resamples the log to a 100 Hz grid.
- The display smoothing is a second-order Butterworth low-pass, run
  forward and backward (zero phase). The cutoffs are 1.5 Hz for speed,
  6 Hz for throttle and brake, 3 Hz for handwheel and sideslip, and
  2.5 Hz for the accelerations.
- The text readouts use hysteresis quantization: the shown value changes
  only when the signal is 0.8 of a step away from it.
- The slide highlight goes from 0 at 6 deg to full at 12 deg of smoothed
  |sideslip|.

## Style

- Panels are `#343434` at 86% alpha. Text is white and `#B8B8B8`. Data
  marks use dark-surface steps of the brand colours: blue `#2496CF` for
  throttle and the trails, orange `#E27F00` for brake and the slide
  highlight. The brand blue `#005F86` fills the lap chip. `STYLE` in
  [hud.py](https://github.com/LonghornRacingElectric/lhre/blob/main/simulation/beamng/media/overlay/hud.py)
  holds all of them.
- The layout constants `Hud.LEFT`, `Hud.RIGHT` and `Hud.CORNER_W` are in
  pixels on a 1920x1080 canvas, with a 48 px margin. `--scale` scales the
  whole canvas. At `--scale 1` the frames are the same, pixel for pixel,
  as the frames of the showcase tool.
- The panels draw at twice the output size and then downsample, so the
  shapes get smooth edges.

## Tests

From `simulation/`:

```bash
python -m pytest beamng/tests/test_beamng_media_overlay.py -q
```

`make -C simulation unit` runs them in the container. The tests make
synthetic logs: a car that waits 1 s, then drives a 20 m circle at
10 m/s. They check the lap rules (also on a 1 Hz log), the column map,
zero-phase smoothing, the hysteresis, the map frame, the g-g
acceleration, the input files, the mini map size, a small rendered frame
and the commands. They do not run `preview`
(no ffmpeg in CI), and they do not check the look of the HUD.

## Gotchas

- The BeamNG driver log has no longitudinal acceleration. So the g-g
  plot gets both axes from the path: a Savitzky-Golay second derivative
  of x and y (0.25 s window), rotated to the car frame by the heading.
  On the showcase take its lateral part matched `ay_mps2` with r = 0.94
  and less noise.
- The display smoothing must be zero phase. A causal filter at 1.5 Hz
  lags the picture by about 0.15 s.
- Without the hysteresis, a value at a rounding edge flickers between two
  digits.
- The BeamNG driver settles on the parking brake before the launch. That
  is why lap 1 starts at the first `phase` >= 1 row and not at t = 0 s.
- The game's lap timer starts about 0.02 s after the launch row. From the
  log alone, lap 1 of the showcase take is 42.515 s, and the game says
  42.4915 s. Laps 2 and 3 agree with the game to 0.5 ms. Give
  `--lap-times` to show the game's own times.
- The HUD reads the log only. The video must show the same take as the
  log.
- Orange means two things: the brake bar and the slide highlight. In the
  showcase take the slides were power-on exits, so the brake was 0 in
  every slide.
- `--frames` holds `f_NNNNN.jpg` at 25 fps, and frame f shows
  (f + 1) / 25 s. The showcase preview capture polled the camera after
  each 1/25 s step, so its first frame shows 0.04 s.
- The mini map scales to the width of the corner panel, 356 px. A course
  that is taller than it is wide makes a tall corner panel. The map is at
  most 638 px tall (`Hud.MAP_MAX_H`), so the corner panel stays 48 px
  above the right panel. A course that would be taller scales to that
  height, and the map is centred in the width.
- At a small `--scale`, thin lines become 1 px wide.

### Check: the showcase take

The showcase files are on SharePoint, not in git. With the final take's
log and `--lap-times 42.491502018238,40.921501943667,40.976001946256`,
`laps` must print:

```text
lap 1: start    2.500  crossing   45.015  measured  42.515  shown LAST 0:42.49
lap 2: start   45.015  crossing   85.937  measured  40.922  shown LAST 0:40.92
lap 3: start   85.937  crossing  126.913  measured  40.976  shown LAST 0:40.98
```
