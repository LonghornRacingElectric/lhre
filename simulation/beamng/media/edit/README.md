# Media edit: an EDL video editor with beat-snapped cuts

The edit engine renders a video from an edit decision list (EDL), a YAML
file that says what goes where. Cut points snap to the beat grid of the
music. The engine renders each shot to a cached clip in parallel, then
joins the clips with their transitions, fades and the audio mix. ffmpeg
does all the video and audio work. The engine made the Orion showcase video
in December 2026. Its colour looks come from
[media finish](../finish/README.md).

| File | What it does |
| ---- | ------------ |
| `cli.py` | `python -m beamng.media.edit`: `render`, `beats`, `placeholders`, `splice` and `sky` |
| `edl.py` | Loads and checks an EDL. Gives the default output file and work folder |
| `grid.py` | The beat grid on the video timeline, and the snap rules |
| `plan.py` | The timeline: shot lengths, speed ramps, transitions and edit points |
| `graph.py` | The ffmpeg filter graphs of each shot clip, of the assembly and of the audio mix |
| `render.py` | Runs ffmpeg: the shot clips in parallel with a RAM floor, the no-music copy and the review copy |
| `footage.py` | Image sequences, film folders (`film.json`) and the cache key of a clip's input files |
| `check.py` | The cut check and the sky flicker check of a render |
| `beats.py` | Estimates the tempo and the beat grid of a music file |
| `splice.py` | Cuts bars out of a song at two downbeats, with its beat grid |
| `placeholders.py` | Makes placeholder music, a buzzer and a garage door sound with numpy, for drafts and tests |
| `wav.py` | Writes and reads 16-bit and 24-bit WAV files |
| `example.yaml` | An example EDL that needs only the placeholder audio |

The showcase also had rough cut scripts (v0 to v7). Each wrote one EDL
from a hardcoded shot list and hardcoded paths, so they are not here.
Their reusable parts are here: the film folder lookup (`footage.py`), the
red-spill roll-off (`spill_rolloff()` in the finish chains, the `spill`
grade key here), the sky flicker check (`check.py`) and the motion blur
settings in [Motion blur](#motion-blur).

## Requirements

- Python 3.11 or newer with numpy, SciPy, PyYAML and Pillow. matplotlib
  only for the beat grid plot and the splice plot. No librosa.
- ffmpeg 7 or later, and ffprobe, on `PATH`. The engine gives each graph
  to ffmpeg as a file, with the `-/filter_complex` option of ffmpeg 7. The
  graphs use `zscale`, `lut3d`, `cas`, `minterpolate`, `tmix`, `xfade`,
  `dblur`, `drawtext`, `geq`, `dilation` and `alimiter`. We tested with
  ffmpeg 9.0.2, the gyan.dev full build, which has all of them.

The tests do not need ffmpeg.

## Run the example

Run these from `simulation/`:

```bash
python -m beamng.media.edit placeholders                                     # the placeholder audio, once
python -m beamng.media.edit render beamng/media/edit/example.yaml --plan     # print the timeline only
python -m beamng.media.edit render beamng/media/edit/example.yaml --check    # render, then check the cuts
```

The example is 16 s at 30 fps: a title card, two slates and three colour
cards, with every transition type and the placeholder music and effects.
It writes `out/beamng/media/edit/example.mp4`, its plan JSON and the cut
contact sheet `out/beamng/media/edit/check/example_cuts.jpg`. It took
about 15 s on a desktop PC.

`render` options:

| Option | What it does |
| ------ | ------------ |
| `--plan` | Print the timeline, write `<out>.plan.json` and stop |
| `--draft` | Half size, fast presets, no motion blur. Writes `<name>_draft.mp4` |
| `--check` | Render, then check the cuts (see [Check](#check)) |
| `--check-only` | Check an existing render |
| `--jobs N` | Shot clips rendered at the same time (default 6) |
| `--no-cache` | Render every shot clip again |
| `--nomusic` | Also write `<out>_nomusic.mp4`: the same video with the effects only |
| `--review` | Also write `<out>_review720.mp4`: grain removed, 720p, two-pass below 30 MB |
| `--prune` | Delete the cached shot clips that this EDL does not use. `.part.mp4` clips and `.graph.txt` files stay, because another render may still use them. Do not prune while another EDL renders in the same work folder, because its finished clips go too |
| `--ram-floor GB` | RAM to keep free before a clip starts (default 3 GB) |
| `--nice` | Run ffmpeg below normal priority. Windows only |
| `-o FILE` | Override `output.file` |
| `--lut-dir DIR` | The LUT folder of the finish presets. Default: `<work_dir>/luts` |
| `--font FILE` | The default font of titles and slates |

The other commands:

```bash
python -m beamng.media.edit beats song.wav --plot song.beats.png      # beat grid -> song.beats.json
python -m beamng.media.edit beats song.wav --bpm 128 --offset 0.81    # a manual grid, no estimate
python -m beamng.media.edit splice song.m4a song.beats.json --out-bar 33 --in-bar 89
python -m beamng.media.edit sky master.mp4 --shots V05,V06,V07,V12    # sky flicker of these shots
```

`render`, `splice` and `placeholders` write under `out/beamng/media/` by
default. `beats` writes its JSON next to the audio file. An EDL with no
`output.file` writes `out/beamng/media/edit/<edl name>.mp4`. An EDL with no
`work_dir` caches its clips in `out/beamng/media/edit/_work/<edl name>/`.

## How the timeline works

Each shot has an edit point: the frame where it starts. The first shot
starts at 0. For each shot, the engine adds the wanted length to the edit
point, then moves the end to the nearest beat (or bar). The next shot
starts there. The source in point stays fixed, so a snapped cut moves the
source out point.

- The `snap` of a shot controls the cut into that shot. `beats.snap_end`
  controls the last frame of the video.
- A snapped cut never makes a shot shorter than 0.25 s. A tie between two
  beats goes to the earlier beat.
- Edit points are whole frames. At 30 fps a cut can be up to 17 ms from the
  beat. 120 bpm lands exactly.
- Crossfades and whips are centred on the edit point. Each clip gets
  handles of half the transition before and after, so the shot needs
  source footage there. If the source runs out, the engine holds the first
  or last frame and prints a warning. The hold of the last frame lasts to
  the end of the clip.
- A transition length becomes an even number of frames, at least 2.
  Python rounds half to even, so a 0.5 s fade at 50 fps is 24 frames.
- A dip to black does not overlap. The old shot fades to black before the
  cut, and the new shot fades in from black after it. The first black frame
  is on the beat.
- The grid continues at its period past both ends of the song.

The engine writes `<output>.plan.json` with the final shot times: start
and end frame, source in point, speed and the song bar. Other tools read
it, for example to time an overlay or a sound bed.

## EDL format

Paths are relative to the EDL file, or absolute. All pixel values (font
sizes, positions, bar size) are for 1080p. `--draft` scales them.

```yaml
output:
  file: cut.mp4         # default: out/beamng/media/edit/<edl name>.mp4
  width: 1920
  height: 1080
  fps: 30               # 30, 50 or 60
  crf: 18
  preset: medium        # x264 preset of the final encode
  tune: grain           # optional x264 tune. Grain needs it, or it becomes blotches
  audio_bitrate: 256k
  limiter: true         # peak limiter at -1 dBFS on the mix (default on)
  fade_in: 0.5          # from black at the start, s
  fade_out: 1.0         # to black at the end, s

work_dir: _work         # default: out/beamng/media/edit/_work/<edl name>
work_crf: 12            # x264 CRF of the cached shot clips (they use -tune grain)
font: fonts/Montserrat-SemiBold.ttf   # optional default font of titles and slates
grade: course           # the default grade. See "Grade"

beats:
  grid: song.beats.json # from beats or splice. Its downbeats and downbeat_bars are used when present
  # or a manual grid:  bpm: 120, offset: 0.37, beats_per_bar: 4, downbeat: 0
  snap: beat            # default for every cut: beat | bar | half | none
  snap_end: bar

music:
  file: song.wav
  start: 12.0           # song time at video t = 0. Negative: the music starts later
  gain_db: -2
  fade_in: 0
  fade_out: 2.0
  fade_out_at: 85.6     # optional: the video time where the fade starts (default: end - fade_out)
  gain_points: [[0, -8], [17.2, -8], [19.2, 0]]   # optional gain curve, dB over video time

sfx:                    # mixed on top of the music
  - file: buzzer.wav
    at: 0.0             # s. Absolute, or after shot, beat or bar
    shot: go            # optional: relative to the cut into this shot
    # beat: 16          # optional: relative to beat 16 of the grid
    # bar: 8            # optional: relative to the downbeat of song bar 8
    gain_db: -4
    duck_db: -6         # optional: lower the music by this much
    duck_len: 1.2       # for this long, with 60 ms ramps
    in: 19.55           # optional: start this far into the file (a slice)
    dur: 2.3            # optional: play this long
    fade_in: 0.0        # optional fades of the slice, s
    fade_out: 0.4

defaults:               # merged into every shot
  source: {pattern: frames/chase/f_%05d.jpg, fps: 100}

shots:
  - id: slide1          # default: s00, s01 ...
    source:             # one of:
      pattern: frames/chase/f_%05d.jpg   # an image sequence
      fps: 100
      start_number: 0   # optional, found from the folder
      # film: film/V05                   # a film folder with a film.json (see "Footage")
      # video: clips/chase.mp4           # a video (fps from ffprobe)
      # color: "#000000"                 # a solid colour (title cards)
      # slate: "PLACEHOLDER: C12 trackside"  # a grey card with one label (grade: title)
    in: 12.4            # source s at the edit point
    dur: 2.0            # length on the output, s. Or: beats: 4 | bars: 1 | out: 14.0
    speed: 0.4          # or keyframes [[t, speed], ...], t in shot s
    interp: auto        # auto | none | blend | mci
    freeze: 5.3         # optional: hold this source second for the whole shot
    grade: gopro        # optional: this shot's grade
    mblur: flow180      # optional optical-flow shutter. See "Motion blur"
    transition: {type: fade, dur: 0.5}   # cut | fade | dip | whip | white, or {xfade: <name>}
    snap: beat          # overrides beats.snap for the cut into this shot
    crop: [x, y, w, h]  # optional, source pixels
    hflip: false
    no_grade: false
    overlay:
      pattern: overlay/telem_%05d.png    # an RGBA PNG sequence
      fps: 30
      start: 0.0        # s into the overlay sequence
      at: 0.5           # s after the edit point
      dur: 3.0          # optional
      fade: 0.25
    title:
      at: 0.4           # s after the edit point
      dur: 3.3          # default: to the end of the shot
      fade: 0.6
      shade: 0.4        # darken the frame behind the text, 0 to 1
      font: fonts/Montserrat-SemiBold.ttf
      bar: {color: "#FF9404", width: 760, height: 6, y: 4}   # accent line: top y from the centre, x center or px
      images:                                  # stills such as the logo, faded with the text
        - {file: assets/lhr_logo_white.png, width: 560, y: -110}   # y of the image centre
      lines:
        - {text: "LONGHORN RACING ELECTRIC", size: 80, color: "#FFFFFF", y: -50}
        - {text: "Orion", size: 64, color: "#FF9404", y: 58, font: fonts/Urbanist-Medium.ttf}
```

Line `y` is the offset of the text centre from the frame centre. Line `x`
is `center` or a left edge in pixels.

`defaults` merges into each shot, key by key. A shot `source` of another
kind replaces the default `source`. The kinds are an image sequence
(`pattern`), a film folder (`film`), a video (`video`) and a card (`color`
or `slate`). A shot `source` with no kind key, for example `{fps: 50}`,
changes only its own keys. A slate is a card, so it takes its background
from a default `color`.

The engine checks the EDL before it renders anything. A bad key gives an
error that names the shot, for example
`render: shot s01: unknown transition 'spin'`, and the command exits 2.

### Fonts

A title line uses its own `font`, else the title's `font`, else
`--font`, else the EDL's `font`, else Pillow's built-in font (Aileron
Regular). Slates use the slate's `font` and the same defaults. The engine
copies each font into `<work_dir>/fonts/`, with a hash of the font file in
its name. So a changed font with the same name renders its clips again,
and two fonts with the same name do not overwrite each other. Do not
commit fonts. The
showcase used the LHR brand fonts, Montserrat SemiBold for headings and
Urbanist for the body. Both are SIL Open Font License fonts from
[Google Fonts](https://fonts.google.com/specimen/Montserrat) and
[Google Fonts](https://fonts.google.com/specimen/Urbanist).

### Speed and interpolation

`speed` is a number or a list of keyframes. Between keyframes the speed
changes linearly. Outside them it holds the end value. The engine converts
the curve to one `setpts` expression, so a ramp is exact to the frame.

With `interp: auto`, a shot is interpolated only when it is slow motion
and the source has too few frames: source fps x slowest speed < output
fps. Then it uses `minterpolate` (motion compensated). Render the cameras
at 100 fps, and slow motion down to 0.3x needs no interpolation. `blend`
uses the `framerate` filter (fast, with ghosts). `none` repeats frames. A
25 fps source at 1x repeats frames.

### Grade

The grade runs on every shot after the scale, and before the overlay and
the titles, so the graphics keep their true colours. A shot's own `grade`
wins over the global one. Each shot clip is its own graph, so the labels
of the finish chains never clash.

| `grade` | What it does |
| ------- | ------------ |
| `course`, `garage_night`, `gopro`, `title` | A [finish preset](../finish/README.md#presets): LUT, sharpen, glow, CA, vignette and grain |
| `{preset: garage_night, glow: [0.70, 0.05, [1.0, 0.72, 0.5]]}` | A finish preset with some settings changed. An unknown setting is an error |
| `{preset: garage_night, spill: true}` | The preset after the [red-spill roll-off](../finish/README.md#red-spill-roll-off), at the frame size. `spill: {t_off: 1.0, fade: 0.4}` ends the roll-off at 1.0 s with a 0.4 s fade |
| `{pre: "<chain>", preset: ...}` | Any filters before the grade |
| `golden`, `golden_strong` | The first grades of the showcase: warm highlights, slightly cool shadows, a gentle S-curve, +8% (or +12%) saturation and a light vignette |
| `{filter: "<chain>"}` | Any other ffmpeg chain |
| `none` | No grade |

The engine builds a missing or stale LUT of a finish preset before the
first clip renders. Slates default to `title`.

The interior garage shots of the showcase used
`{preset: garage_night, glow: [0.70, 0.05, [1.0, 0.72, 0.5]], spill: true}`.
The shot where the door light arrives used `spill: {t_off: 1.0, fade: 0.4}`.

### Transitions

| `type` | Default `dur` | What it does |
| ------ | ------------- | ------------ |
| `cut` | 0 | Hard cut |
| `fade` | 0.5 s | Crossfade (`xfade=fade`) |
| `dip` | 0.5 s | Fade to black and back. The black frame is on the edit point |
| `whip` | 0.3 s | Slide (`dir: left`, `right`, `up` or `down`) with a directional blur that peaks mid-way (`blur: 60` px) |
| `white` | 0.4 s | Flash through white (`xfade=fadewhite`) |
| `{xfade: name}` | 0.5 s | Any other `xfade` transition |

A transition mapping with no `type` and no `xfade`, for example `{}`, is a
cut.

### Motion blur

`mblur: flow<shutter>[x<mult>][s<search>]` adds the optical-flow shutter of
`motion_blur_chain()`. `shutter` is in deg (default 180). `mult` sets the
in-betweens per source frame (default: up to about 400 fps). `search` is
`minterpolate`'s search radius in px (default 32). `mblur: none` adds no
blur. Drafts never blur. A slow-motion shot keeps the source frame rate
for the retime and shortens the exposure with the speed. Its exposure is a
share of a frame at the project fps, as for a 1x shot.

What the final 100 fps shots of the showcase needed (checked on 2026-12-17):

- With the defaults (400 fps in-betweens, a 32 px search), the fast pan of
  a pass-by (shot V05) showed double images: two yield signs, two blue
  cones and a ghosted grandstand. The pan moves more than 32 px in 10 ms,
  so `minterpolate` finds no match and blends. A foreground cone also
  showed blocky ghost copies.
- `flow180x8s96` (800 fps, a 96 px search) made the doubles one smooth
  streak, at about 1.7 times the cost. It is the default for final
  100 fps shots.
- Near objects that move about 100 px or more in 10 ms still showed 2 to 4
  copies at 180 deg, and foliage and the car livery showed a comb pattern.
  Shots V02, V05, V07, V10, V18 and V22 use `flow90x16s160` (90 deg,
  1600 fps, a 160 px search), at about twice the cost of `x8`.
- Shot V14 (a fast pan over trees) has no blur. See
  [Gotchas](#gotchas).

Cost, with 2 shots at a time below normal priority and a BeamNG render on
the same machine: `flow180x8s96` takes about 6 min for each second of
100 fps footage, `flow90x16s160` about 12 min. A shot with no blur takes
seconds. A blurred clip uses about 2 GB of RAM and one CPU core, because
`minterpolate` does not use threads. So `--jobs` scales well on a free
machine.

### Footage

A film folder holds one shot's frames and a `film.json`:

| Key | What it is |
| --- | ---------- |
| `fps` | The frame rate |
| `format` | `jpg`, or `png8` (any value with `png` gives PNG) |
| `naming` | `<prefix>_<n>`, for example `V05_<n>`. Default: `f` if `f_*` frames exist, else the folder name |
| `take_t0`, `take_t1` | The window, in take time: frame n is at `take_t0 + n / fps`. A garage folder uses `log_t0` and `log_t1` |
| `frames` | Optional: the frame count. Default: `(t1 - t0) * fps` |

`source: {film: <folder>}` reads it. The shot's `in` stays in seconds from
frame 0. A script that writes an EDL can call `footage.find_film(id, in,
out, roots, notes)`. It gives the first folder in `roots` that holds all
its frames and covers the cut, in take time. A folder whose path has
`film_bad` is never read.

## Audio

`beats` estimates a constant-tempo grid, because music for a video is
usually made at a steady tempo:

1. Decode with ffmpeg to mono 22050 Hz.
2. Onset envelope: log-magnitude STFT, positive spectral flux (11.6 ms hop).
3. Tempo: autocorrelation of the envelope, weighted toward 120 bpm inside
   `--min-bpm` to `--max-bpm`. Then a refinement on the autocorrelation
   peaks at 2, 4, 8 ... beats, which pins the period to a small fraction of
   a frame.
4. Phase: a comb search over the envelope, then a weighted least-squares
   fit of the grid to the envelope peaks near each beat.
5. Fine timing: a second fit to attack times from a 1.5 ms energy-rise
   function (23 ms window, stamped at its leading edge). The flux peaks
   lag or lead the real attack by up to half a frame. The attack times do
   not.
6. Downbeat: the bar phase with the strongest low-band (kick and bass)
   accent, or `--downbeat`.

A dynamic-programming tracker (Ellis 2007) also runs. Its beats go in
`tracked_beats`, as a cross-check for a song that drifts. `--bpm` with
`--offset` skips steps 3 to 5. `--bpm` alone fixes the tempo and still
finds the phase. On the placeholder music at 128 bpm, every estimated beat
is within 1 ms of the true beat.

Silent audio has no onsets, so `beats` stops with an error unless you give
`--bpm` and `--offset`. `beats` also stops, and writes no JSON, when no
beat of the grid is inside the audio or when the downbeat is past the last
beat.

A fast track (174 bpm, for example) can give half the tempo, because
both levels fit. Narrow `--min-bpm` and `--max-bpm`, and check the
`--plot`. If bar 1 is wrong, give `--downbeat N` (an index in `beats`).

`splice` plays the song from 0 to the downbeat of `--out-bar`, then from
the downbeat of `--in-bar` to the end. The join is an equal-power
crossfade (40 ms by default) centred on the two downbeats, so the in-bar
downbeat lands where the out-bar downbeat was. `--xfade-ms 0` gives a hard
splice. A negative crossfade is an error. It writes a 24-bit WAV, a
grid JSON and a check plot. A decoded AAC master can peak above 0 dBFS,
so the WAV is scaled to -1 dBFS when it does. The spliced grid keeps
`downbeat_bars`, the song bar number of each downbeat, so the EDL can name
bars in song terms (`sfx: {bar: 89}`). A second splice keeps the song bar
numbers of the first. `--out-bar` and `--in-bar` still count the downbeats
of the input grid from 1.

`placeholders` writes `music_120bpm.wav` (40 s, exactly 120 bpm, first
beat and bar 1 at 0.370 s, so a beat finder must find the phase),
`buzzer.wav` (1.2 s) and `garage_door.wav` (4 s). All are 48 kHz stereo
16-bit. The random parts are seeded, so each run writes the same files.
`make_music()` makes other tempos and phases for tests.

## Check

`--check` (or `--check-only`) prints a table for each cut:

- The planned time and the nearest beat of the EDL grid.
- The cut that it finds in the rendered video. For a hard cut, it finds
  the frame difference spike within 3 frames of the plan (`x5` is five
  times the local motion). Below 2.5 times it says `weak`. For a dip, it
  finds the centre of the darkest frames. A cut past the end of the
  render, for example in a partial render, shows `unavailable`.
- The nearest beat that `beats` finds in the render's own audio. This
  checks the music sync from end to end. If `beats` finds no grid, for
  example in a silent render, the table has no audio beats.

It also writes `check/<name>_cuts.jpg` next to the render: the last frame
before and the first frame after each cut. Two adjacent cuts share the
frame between them.

`sky` measures a sky flicker. Per frame, it takes the mean luma (Y, 8-bit)
of the bright pixels (Y > 110, sky and cloud, not trees) in the top 15% of
the frame. `odd_even` is the alternating part of the frame-to-frame jump,
which motion averages out of. `median_abs_e`, the median absolute second
difference, includes motion. It skips 2 frames at each end of a shot. A
frame with too little bright sky has no value, and the alternation keeps
the frame order across it. A value that `sky` cannot measure is `null` in
the JSON and `unavailable` on the console. The showcase target was about 2
levels or less. Its flicker came from low-resolution clouds in the render.

## Caching

Pass 1 renders each shot to an intermediate clip (x264 CRF 12, `veryfast`)
in parallel, up to `--jobs` at a time. A clip's name has a hash of its
ffmpeg command and of the name, size and write time of every input file
(every frame of an image sequence). It also has the recipe of each grade
LUT that the clip uses. So after an edit, after a change to a LUT recipe,
or after frames are rendered again in place, only the changed shots render
again. Delete the
work folder to clear the cache. `--prune` deletes the clips that the EDL
does not use.

Two renders can share a work folder. Each clip encodes to its own
`<clip>.<process id>.part.mp4`, and the engine renames it when ffmpeg
succeeds. A failed encode deletes its own part file only. The assembly
and no-music graph files have a hash of their text in the name. A graph
file is written to its own part file first and then renamed, so another
render's ffmpeg never reads half a graph. The log of the two-pass review
copy has a hash of the output path and the process id in its name. The
engine deletes that log when the review copy ends.

Before each clip starts, the engine waits until the RAM floor plus 1.5 GB
is free (4.5 GB by default). On Linux, free means `MemAvailable` in
`/proc/meminfo`, which counts the page cache that the frame reads fill.
`MemFree` leaves it out, so a long render could wait and never start the
next clip. While a clip of the render runs, the wait has no limit, because
the end of that clip frees RAM. With no clip running, the render stops with
an error after 120 s of waiting. Then close other programs or lower
`--ram-floor`.

Pass 2 joins the clips, adds the fades and the audio, and encodes the final
x264 file.

## Tests

From `simulation/`:

```bash
python -m pytest beamng/tests/test_beamng_media_edit.py -q
```

The tests cover the beat grid and the snap rules, the beat estimate on
synthetic music and a click track, the splice, EDL errors, the timeline
arithmetic, the shot and assembly graphs, the audio mix, the film folder
lookup and the check arithmetic. They plan and build every graph of
`example.yaml`. They make their audio with numpy and do not run ffmpeg.
Fakes take the place of ffmpeg in the tests of the render file names,
`--prune`, the contact sheet and `sky`. So the ffmpeg commands themselves
have no test.

## Gotchas

- **The flow blur combs trees.** On shot V14 (a fast pan over trees) the
  blur at 90 deg left a comb on the foliage. A 256 px search, 45 deg, 8 px
  blocks with the `umh` search and plain OBMC all left it too, and 8 px
  blocks also ghosted the livery. V14 has no blur (`mblur: none`).
- **Near cones need a 90 deg shutter.** Near objects that move about
  100 px or more in 10 ms left 2 to 4 separate copies at 180 deg. That
  happened to the near cone on V02, V05, V07 and V18, and to the car body
  on V10. Those shots and V22 use `flow90x16s160`. V14 used it too, until
  its trees showed the comb.
- **The default search misses fast pans.** `minterpolate`'s default search
  (32 px) leaves double images when a pan moves more than 32 px in 10 ms.
  Use `s96` or more.
- **The red brake light glows.** Its floor pool is hot in the render
  itself, so less glow alone did not tame it. Use a quarter of
  `garage_night`'s glow and the `spill` grade. See
  [the finish gotchas](../finish/README.md#gotchas).
- **Downscale before motion blur, and never sharpen grain.** See
  [Where each step goes](../finish/README.md#where-each-step-goes).
- `drawtext` breaks on a drive colon in `fontfile`. The engine copies each
  font to the work folder and runs ffmpeg there with a relative path.
  Title text goes through `textfile=` with `expansion=none`, so `:`, `'`
  and `%` are safe.
- The `fade` filter uses a black level of 16 on planar RGB, so the dip
  fades run after the conversion to yuv420p.
- `xfade` starts at the first frame at or after `offset`. An offset that
  rounds up slips a whole frame, so the engine sets it 0.1 ms early.
- The overlay plays at its own fps at 1x, also in a slow-motion shot.
  Render the overlay for the shot's output timing.
- In the showcase, `{xfade: name}` with no `type` crashed the plan. Here it
  works, with a default length of 0.5 s.
