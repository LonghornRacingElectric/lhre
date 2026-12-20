# Media tools

`media/` holds the tools that turned BeamNG takes into the Orion showcase
video of December 2026. We keep them so that the team can make more videos.
The [human-like driver](../humandriver/README.md) drives a take, and the
[camera rig](../cams/README.md) films it. These tools do the rest:

| Folder | Command | What it does |
| ------ | ------- | ------------ |
| [`overlay/`](overlay/README.md) | `python -m beamng.media.overlay` | The telemetry HUD (heads-up display) from a run log, as transparent frames. A column map lets it read any log, real car telemetry included |
| [`sound/`](sound/README.md) | `python -m beamng.media.sound` | The effects track: synth stems from the log, the game's recordings on take time, a bed for each cut with the distance and Doppler shift of its camera |
| [`edit/`](edit/README.md) | `python -m beamng.media.edit` | The edit engine: an EDL (edit decision list) in YAML to a video, with cuts on the beat, titles, transitions, a grade and motion blur for each shot |
| [`finish/`](finish/README.md) | `python -m beamng.media.finish` | The look: grade LUTs built by math, the presets, the linear-light downscale and the flow blur |

Run each command from `simulation/`. Outputs go to `out/beamng/media/`.

## Requirements

- Python 3.11 or newer with `numpy`, `scipy`, `Pillow` and `PyYAML`.
- ffmpeg 7 or later on `PATH`, for the renders. The edit engine gives its
  graphs to ffmpeg with the `-/filter_complex` option of ffmpeg 7. The
  finish chains need `zscale`, `lut3d`, `cas`, `minterpolate` and `tmix`.
  The edit also uses `xfade`, `dblur`, `drawtext`, `geq`, `dilation` and
  `alimiter`. We tested with ffmpeg 9.0.2, the gyan.dev full build.
- No BeamNG. These tools read logs, frames and WAV files.

## What is not here

- No assets. The repo has no music, no audio made from the music, no game
  recordings, no video, no frames, no LUT files and no fonts. The finish
  builds its LUTs from math. `python -m beamng.media.edit placeholders`
  makes synthetic music, a buzzer and a door sound to try the example EDL.
  The edit and the overlay take font files as arguments, and they use the
  built-in font of Pillow by default. The READMEs name the open (OFL) fonts
  of the video.
- No beat grid of the video's song. The song is a bought track, so its grid
  stays out too. `python -m beamng.media.edit beats` makes a grid from any
  music file.
- No capture of the game's sound. It needs a virtual cable on Windows
  (VB-Audio and NirSoft `svcl`) or PipeWire on Linux, so it is machine
  specific. See [sound](sound/README.md#requirements).
- The plans, the EDLs and the masters of the video stay on SharePoint, with
  the full project.

## Gotchas

Each tool's README has the details and the numbers.

- **The flow blur combs trees.** On a fast pan over trees, the motion blur
  left a comb on the foliage, so shot V14 has no blur
  ([edit](edit/README.md#gotchas)).
- **Near cones need a 90 deg shutter.** A near object that moves about
  100 px or more in a 10 ms frame leaves 2 to 4 copies at 180 deg. Those
  shots use `flow90x16s160` ([edit](edit/README.md#motion-blur)).
- **The red brake light glows.** Its floor pool is hot in the render, so less
  glow alone does not tame it. Use a quarter of the night glow and the spill
  roll-off ([finish](finish/README.md#red-spill-roll-off)).
- **Downscale before the motion blur, and never sharpen grain**
  ([finish](finish/README.md#where-each-step-goes)).
- **The HUD reads only the log.** The video must show the same take. Lap 1
  starts at the first row with `phase` 1 or more
  ([overlay](overlay/README.md#the-lap-timer)).
- **The game's sound has nothing above 8.2 kHz.** The sound tools add the
  top end ([sound](sound/README.md#game-recordings)).
- **The WAV writer of `sound` refuses a peak above -1 dB FS.**
- **Slow motion lowers the pitch, as tape does** ([sound](sound/README.md#gotchas)).

## Tests

`beamng/tests/test_beamng_media_overlay.py`, `test_beamng_media_sound.py`,
`test_beamng_media_edit.py` and `test_beamng_media_finish.py` run in
`make unit`. They need no ffmpeg and no assets. They make synthetic logs,
signals and images in the test. No test renders a video.
