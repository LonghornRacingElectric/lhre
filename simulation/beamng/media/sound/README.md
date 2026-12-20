# Showcase sound

`beamng.media.sound` makes the effects track of a video of Orion: every
sound except the music. We made it for the Orion showcase video in
December 2026. It works from a take log of the BeamNG driver, the game's
own recordings of the take if you have them, and the camera poses of
each shot.

| Command | Source in the showcase | What it does |
| ------- | ---------------------- | ------------ |
| `drive` | `drive.py` | Synth stems from a take log: whine, hiss, pumps, tyres, air |
| `game` | `final.py` | The game's recordings on take time, with synth tyres and wind on top. Stems and one mix for each view |
| `garage` | `garage.py` | The garage wake-up and the roller door: stems, one-shots, impulse responses, a demo |
| `edl` | `cut.py edl` | One WAV for each cut of an EDL (edit decision list), in its view, at its speed |
| `shots` | `cut.py shots` | One WAV for each shot of a shot plan, at 1x |
| `window` | `cut.py window` | One window of the take in one view |
| `level` | `cut.py level` | Scales a recording to a loudness, as a stem |

`dsp.py` holds the shared signal code: 24-bit WAV input and output,
filters, shaped noise, modal hits, a room reverb, a BS.1770 loudness
meter and spectrograms.

## Requirements

- Python 3.11 or newer with numpy and SciPy. `edl` also needs PyYAML.
  The spectrogram sheets of `drive --plot` and `garage` need matplotlib.
- The tools do not call ffmpeg. To bring a recording to 48 kHz, 24 bit,
  run `ffmpeg -i in.wav -ar 48000 -c:a pcm_s24le out.wav` with ffmpeg 7
  or later. We tested ffmpeg 9.0.2.
- To record the game's sound, see
  [Record the game's sound](../../README.md#record-the-games-sound). The
  capture is machine specific (a VB-Audio virtual cable and NirSoft svcl
  on Windows, PipeWire on Linux), so it is not in these tools.

Every WAV is 48 kHz, 24 bit. `dsp.write_wav` refuses a file with a sample
peak above -1 dB FS, or with a NaN or infinite sample. The cut commands
scale a cut down to -1 dB FS if they must, and say so (`limited` in
`cuts.json`).

The JSON files and the printed reports give the loudness of each stem.
A stem with no sound above the -70 LUFS gate has no loudness, so its
`lufs_i` and `lufs_st_max` are `null`.

## Run

Run these from `simulation/`:

```bash
python -m beamng.media.sound drive <take.csv> --plot 4,14
python -m beamng.media.sound game --log <take.csv> --onboard <onboard.wav> --ext <ext.wav> \
    --align <alignment.json> --slide 9.4:10.4 --views
python -m beamng.media.sound garage --log <garage_log.json>
python -m beamng.media.sound edl <edl.yaml> --stems <stems folder> --shots <shot plan.json> \
    --poses <film folder> [--plan <render>.plan.json]
python -m beamng.media.sound shots <shot plan.json> --stems <stems folder> --poses <film folder>
python -m beamng.media.sound window --stems <stems folder> --view trackside --t0 4.9 --t1 14.9 \
    --cam=-456,-260.7,1.5 -o <out.wav>
python -m beamng.media.sound level <in.wav> --lufs -22 -o <out.wav>
```

`window` and `level` write one file, and they need `-o <file>`. They do
not take `--out`. The other commands write to
`simulation/out/beamng/media/sound/` unless you give `--out`:

- `drive`: `<name>/` with `whine.wav`, `hiss.wav`, `pumps.wav`,
  `tyres.wav`, `air.wav` and `meta.json`. `<name>` defaults to the log
  file name.
- `game`: `<name>/stems/` with `game_onboard`, `game_ext`, `tyres_on`,
  `tyres_ext`, `air_on`, `air_ext` and `take.json`. With `--views`, also
  `<name>/views/<view>.wav` and `views.json`.
- `garage`: `garage/` (stems, `oneshots/`, `ir_*.wav`, a spectrogram
  sheet), `garage_main/garage_maincut.wav` and `garage_wakeup_demo.wav`.
- `edl`: `cuts/<shot id>.wav` and `cuts.json`. With `--plan`, also
  `cuts/bed.wav`, the whole effects track on video time.
- `shots`: `shots/<id>_<view>.wav` and `shots.json`.

Every stem is on take time: sample 0 is `t_s` = 0 s.

## The take log

`drive` and `game` read the BeamNG driver log. They need the columns
`t_s`, `speed_mps`, `wheelspeed_mps`, `throttle`, `rear_slip`, `beta_deg`
and `ay_mps2`. `front_slip` is optional: with it, the front tyres scrub
when they push. The cut commands read `x_m` and `y_m` for the distance to
a fixed camera. They find the log from `--log`, or from the `csv` entry of
`take.json` or `meta.json` in the stems folder.

These tools have no column map. The overlay has one (see
[Telemetry overlay](../overlay/README.md#logs-and-the-column-map)).

## Synth stems

`drive` synthesizes five stems from the log. Their sum is a plausible
onboard mix from the roll hoop GoPro.

| Stem | Source |
| ---- | ------ |
| `whine` | Chain orders 13, 26 and 39 of motor speed, louder and brighter with load. Motor electrical orders 20, 60 and 120 and the inverter PWM lines |
| `hiss` | The torque hiss of the real car, 2.25 to 8.25 kHz, 10 dB under its measured level so the whine leads |
| `pumps` | The coolant pumps and fans at full speed, from the measured lines |
| `tyres` | Rolling roar in v^1.4 and v^2, scrub from `rear_slip` (0.06 to 0.55) and \|`beta_deg`\| (4 to 16 deg), a light squeal at 1.25 to 1.55 kHz only at the peak of a slide, front scrub from `front_slip` (0.05 to 0.35) and from \|`ay_mps2`\| (11.5 to 16.5 m/s^2) |
| `air` | Wind rush in v^2, with slow buffeting and a brighter layer at speed |

- The car numbers: wheel radius 0.2045 m, final drive 3.31 (a chain with
  a 13-tooth drive sprocket), an EMRAX 228 motor with 10 pole pairs, a
  Cascadia CM200DZ inverter.
- The team measured the chain orders, the torque hiss and the pump lines
  on the real car, in the 12/08 COTA GoPro clip GX010162 (see
  [Drivetrain sound](../../README.md#drivetrain-sound)). The electrical
  orders and the 12 kHz PWM frequency are assumed.
- One gain of +6 dB applies to every take, so the stems of different
  takes share one scale. If the sum would exceed -1 dB FS with it, the
  tool lowers the gain to keep the sum at -1 dB FS.

## Game recordings

The final take of the showcase used the game's own recordings as the base:
an onboard recording from the driver camera and an exterior recording
from an orbit camera at 5 m. The game bed holds the drivetrain sound of
the car's sound part, so `game` adds no whine. It adds two things that
the bed lacks:

- The bed has nothing above 8.2 kHz. A light exciter makes harmonics above
  8.5 kHz from the bed's own 4 to 8 kHz band, 24 dB under its 2 to 8 kHz
  band, so the top follows the car. The synth tyres and wind add more.
- Slides barely change the game's sound. The synth tyres follow the log.

`game` cuts the game's torque hiss by 4 dB at 3.6 kHz (Q 0.8), so the
whine leads. It sets each bed to -22 LUFS from the launch on. The launch
is the first row with `phase` >= 1, or 0 s. A recording with no sound
from the launch on has no loudness to set, so `game` stops and names
the recording. Check the recording and its `--align` entry.

`--align` gives each recording's time map as JSON:
`{"files": {"<wav name>": {"offset_s": 1.7865, "ratio": 1.000089}}}`.
The tool reads the recording at wav_s = offset_s + ratio x take_s, with
cubic interpolation. Without `--align`, the offset is 0 s and the ratio
is 1.

`game` sets the synth against the game bed in the window that shows it
best, and writes the gains to `take.json`:

| Stem | Window | Against the game bed |
| ---- | ------ | -------------------- |
| `tyres_on` | `--slide` | -3 LU |
| `air_on` | 0.6 s each side of the top speed | -7 LU |
| `tyres_ext` | `--slide` | -1 LU: outside, a slide is mostly tyre |
| `air_ext` | 0.6 s each side of the top speed | -20 LU: no wind on the car's microphone |

`--slide` defaults to 0.5 s each side of the peak \|sideslip\| from the
launch row on. If the sideslip stays at 0 after the launch, the window
centres on the launch row. The showcase used the S1 exit slide,
`--slide 9.4:10.4`. Its largest slide was at 78.2 s. A window must hold
at least one sample of the take. A window that is partly before 0 s or
after the end uses the samples that it holds.

## Views and distance

A view gives each stem a gain in dB, or leaves it out. The game views use
the `game` stems. The same view names give the `drive` stems their own
gains.

| View | Base | Synth (dB) | Distance |
| ---- | ---- | ---------- | -------- |
| `gopro` (also `onboard`) | game onboard | tyres 0, wind 0 | |
| `driver` | game onboard, 13 kHz low-pass for the helmet | tyres -2, wind -6 | |
| `wheel` | game onboard -3 | tyres +4, wind -1 | |
| `chase` | game exterior | tyres 0, wind 0 | 7 m |
| `passby` | game exterior | tyres 0, wind 0 | 8 m, or the camera |
| `track` | game exterior | tyres 0, wind 0 | 12 m, or the camera |
| `orbit` | game exterior | tyres 0, wind 0 | 15 m |
| `trackside` | game exterior | tyres 0, wind 0 | 20 m, or the camera |
| `overhead` | game exterior | tyres -1, wind 0 | 22 m |

The distance model moves the exterior bed from its 5 m recording to the
distance r:

- A gain of 0.6 x 20 log10(5 m / r) dB. That is softer than 1/r, so a far
  car stays in the mix. Below 2 m the gain stays at its 2 m value.
- A low-pass that blends to 9 kHz from 7 m to 20 m, and to 3.8 kHz from
  20 m to 60 m.
- Outside reflections (`garage.exterior_ir`) from -16 dB to -9 dB as r
  grows.

## Cameras and Doppler

With a camera, the `trackside`, `track` and `passby` cuts follow the
range r(t) from the camera to the car. The cut reads the take at
t - (r(t) - r_min) / c, with c = 343 m/s. So the sound is in sync with
the picture at the closest point, and the pitch moves with the range
rate: by the factor 1 - (dr/dt) / c, about 5% at 18 m/s. The gain and
the filter follow r(t). The other exterior views use r(t) with no
Doppler.

The cut commands find the camera in this order:

1. A frames file `<id>.frames.jsonl` from the film tool: one JSON line
   per frame with `i` (the frame file number), `t` (take time, s), `cam`
   and `car` (each a position, a forward vector and an up vector, in m).
   r is the distance from the camera position to the car position. `edl`
   looks in `--poses <folder>` for `<source folder name>.frames.jsonl`
   and `<shot id>.frames.jsonl`, then next to the source frames folder.
2. A shot plan entry with a fixed camera (`cam_xyz`, `camera_xyz`,
   `cam_pos`, `camera_pos`, `tripod`, or `camera.xyz`, `camera.pos`,
   `camera.position`, `camera.tripod`) or a camera path (`cam_path`,
   `poses`, `camera.path`, `camera.poses` as `[[t, x, y, ...], ...]` or
   `[{"t": t, "pos": [x, y, ...]}, ...]`). It uses world x and y and the
   take log. The camera height over the ground is `cam_h` (or `camera.h`,
   `camera.height`), 1.5 m if absent.
3. `window --cam X,Y,H`: a fixed camera at world x and y, H m over the
   ground. `window --poses <file>` reads a frames file.

## Cuts for the edit

`edl` writes one WAV for each cut. Each file starts at the cut and runs
0.3 s (`--tail`) past its end, with a cosine fade, for crossfades. Add
each one to the EDL as an effect on its shot. With `--plan`, the cuts use
the render's snapped lengths and speeds, and `bed.wav` is the whole
effects track on video time.

`edl` reads each shot as the [edit engine](../edit/README.md) does:

- Each shot gets the EDL's `defaults` under its own keys, a `source`
  included.
- A shot with no `id` gets `s00`, `s01` and so on.
- The source folder is `source.film`, or the folder of `source.pattern`.
  A relative path starts at the folder of the EDL file.

The plan JSON of `--plan` has no sources, so `edl` always reads them from
the EDL. A shot id names the shot's WAV file, so it must be a plain file
name. An id with `/`, `\`, a drive or `..` stops `edl` and `shots` before
they write a file.

`edl` finds the take time at the cut in this order:

| Source | Take time at the cut |
| ------ | -------------------- |
| A shot with `freeze` | No file. The picture holds one frame, so no take time matches it. `edl` says so |
| A frames file | `t` of frame `start_number` + `in` x `fps` of the EDL source |
| A shot plan entry for the source folder or the shot id | `take_t0` + `in` |
| A note with `take N` | N |
| Anything else (a card or a slate) | No file. `edl` says so |

The view is the shot plan's `mode`, else the first view name in the note,
else `chase`. A view name in a note is a whole word, `onboard` included.
So `wheelspin` does not select `wheel`. The speed (a number, or keyframes
`[[t, speed], ...]` in any order) changes the read rate. `edl` sorts the
keyframes with the edit engine's own parser, so the sound follows the
picture. Slow motion lowers the pitch like tape: a 0.5x shot drops an
octave.

## Garage set

`garage` synthesizes the car's wake-up in the garage and the roller door.
The garage take log (`garage_log.json`) gives the event times: the
`timeline` holds `T_LV`, `T_DOOR`, `T_END`, `door_s` and the `main` edit
spans, and `events` may hold `lv_on` and `rtd`. The rest follows the
firmware timing after LV on:

| After LV on | Sound |
| ----------- | ----- |
| -0.05 s | LV toggle switch |
| 0 s | LV relay click. A small 12 V fan in the LV box starts (time constant 0.9 s, 3300 rpm, 7 blades: 385 Hz) |
| 8.18 s | TS switch |
| 8.3 s | AIR- contactor clunk, and the precharge relay click 35 ms later |
| 13.3 s | PARK: AIR+ contactor clunk, the loudest, and the precharge relay opens 60 ms later |
| 13.6 s | The RTD button, then the buzzer for 1.2 s |
| RTD + 1.4 s | Pumps and fans start and reach speed with a time constant of 0.65 s, as on the real car |

- Buzzer: 991.1 Hz (DUI TIM3, 144 MHz / 145 / 501 / 2) for 1.2 s (VCU
  `buzzer_duration_ms`), with the harmonics of the real buzzer in the
  clip: h3 -14.3 dB, h5 -17.2 dB, h6 -12.5 dB, even harmonics low.
- Pumps: the real car's lines from the clip, a series on 915.3 Hz to
  6.4 kHz and a pair on 523.5 Hz and 777 Hz, 23 dB under the buzzer.
- Contactors and relays: modal synthesis with a contact noise burst and
  one bounce. The modes are estimates.
- Roller door: a 1725 rpm gearmotor (120 Hz hum, 805 Hz rotor whine),
  76 mm slats on the barrel, rattle, a rolling rumble, and start and stop
  clunks. It lifts 3.0 m in `door_s`.
- Views: inside, a camera 3 m off the car's right side. After the `ext`
  cut of the `main` edit, outside, 9 m in front of the door. The shut door
  passes the car only below 450 Hz, 22 dB down.
- Room reverb (`dsp.room_ir`): image sources of a 16 m x 13 m x 6.6 m box
  to order 8 (90 ms), then an octave-band noise tail. RT60 is 1.9 s at
  63 Hz, 1.45 s at 1 kHz and 0.35 s at 16 kHz (estimates).

The garage stems are on garage time. The showcase edit placed them in the
EDL as effects.

- `garage_maincut.wav` joins the `main` spans with 30 ms crossfades. It
  ends at the end of the last span.
- `garage_wakeup_demo.wav` runs from 2 s before LV on to 1.5 s after
  `T_END`. If LV on is less than 2 s into the garage take, silence fills
  the start, so LV on stays at 2 s into the demo.

## Mix under the music

The showcase delivered at -14 LUFS with the master true peak under
-1 dBTP. While the car drove, the music played at about -14 LUFS and the
effects 10 to 18 dB under it: onboard about -24 LUFS, chase -24 to
-26 LUFS, far views -29 to -32 LUFS. In the garage, the music was low, and
the clunks and the buzzer were louder than it.

## Tests

From `simulation/`:

```bash
python -m pytest beamng/tests/test_beamng_media_sound.py -q
```

`make -C simulation unit` runs them in the container. The tests make
synthetic tones, noise and logs. They check the 24-bit round trip, the
-1 dB FS guard, the BS.1770 meter and its gate, the synth orders and
noise bands, the distance gain law, the Doppler delay and pitch, slow
motion, the views, the camera readers, the `edl`, `window`, `level`,
`drive` and `game` commands, the exciter, the buzzer pitch, the garage
timing, the main cut and the demo start. They do not check how the stems
sound, the full garage build or the look of the spectrogram sheets. They
run `shots` only to check that it refuses a bad shot id.

## Gotchas

- The game recordings of the showcase start at about 1.78 s of their own
  time. Take time before the start of a recording is silent.
- The game bed has nothing above 8.2 kHz. Without the exciter and the
  synth, exterior shots sound dull.
- `dsp.write_wav` refuses a peak above -1 dB FS. Scale the signal first.
- `level` stops on a recording with no sound above the -70 LUFS gate,
  because it has no loudness to scale. `game` does the same for a
  recording.
- The writer scales by 2^23 - 1 and the reader by 2^23, so a round trip
  can differ by 1.5 steps of 2^-23.
- `edl` without a shot plan and without frames files has no cameras, so
  no Doppler. It says so.
- The take log has no ground height. Shot plan cameras use world x and y
  and a height over the ground. Frames files give the full 3D range.
- The read time uses the range at the picture time. So the pitch factor
  is 1 + v / c for an approach at v, not the moving-source c / (c - v).
  At 18 m/s the pitch is 0.3% low, about 5 cents.
- Slow motion lowers the pitch like tape. That is on purpose.
- Write `--cam=-456,-260.7,1.5` with `=`. Without it, argparse reads a
  negative number as an option.
- `--slide` sets the tyre balance. Pick a slide that the video shows. The
  default may pick another slide than the one on screen.
- The machine-specific capture of the game's sound is out of scope.
