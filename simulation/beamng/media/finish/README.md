# Media finish: grade, texture, downscale and motion blur

These tools give BeamNG renders their final look: a colour grade, film
texture, a linear-light downscale and a synthetic shutter (motion blur).
They made the Orion showcase video in December 2026. Each tool gives an
ffmpeg filter chain. The [edit engine](../edit/README.md) puts these chains
in its shot graphs. You can also apply a preset to one still or clip from
the command line.

| File | What it does |
| ---- | ------------ |
| `chains.py` | The presets and the chain builders: `chain`, `grade`, `downscale_chain`, `motion_blur_chain`, `prep_chain` and `spill_rolloff` |
| `luts.py` | Computes the 3D LUTs (lookup tables) from a tone curve, a split tone and a saturation model. No downloaded LUTs |
| `cli.py` | `python -m beamng.media.finish`: build the LUTs, or apply a preset |

## Requirements

- Python 3.11 or newer with numpy and SciPy.
- ffmpeg 7 or later on `PATH`, with `zscale`, `lut3d`, `cas`,
  `minterpolate` and `tmix`. We tested with ffmpeg 9.0.2, the gyan.dev
  full build, which has all of them.

The tests do not need ffmpeg.

## Run

Run these from `simulation/`:

```bash
python -m beamng.media.finish luts                                  # every LUT, 65 points, into out/beamng/media/luts
python -m beamng.media.finish luts lhr_golden --size 33             # one smaller LUT, for a quick look
python -m beamng.media.finish apply course in.png out.jpg           # one still
python -m beamng.media.finish apply course in.mp4 out.mp4 --prep    # a 100 fps clip: motion blur, then the look
python -m beamng.media.finish apply course in.mp4 out.mp4 --prep --src-size 3840x2160  # a 4K clip: downscale, blur, look
python -m beamng.media.finish apply gopro in.png out.jpg --dry-run  # print the ffmpeg command only
```

`luts` prints a check of each LUT: a grey ramp, the brand swatches at three
exposures and the largest second difference along the axes. `apply` builds
a missing or stale LUT in `--lut-dir` first. The second line of each
`.cube` holds a hash of its recipe and size. A LUT is stale when that hash
changes. The tools write a LUT to a temporary file next to it and rename
it when it is complete. So a stopped build leaves no partial LUT that
looks current. A LUT with fewer than 3 points on each axis has no second
difference, so `luts` does not print one for it. A clip encodes as x264
CRF 14 with `-tune grain`.

`apply --prep` puts `prep_chain()` before the look. Give `--src-size` when
the clip is larger than `--size`. The clip is then downscaled in linear
light before the motion blur. Without `--src-size`, the command takes the
clip to be `--size` already. A larger clip is then blurred at its own size,
which costs more, and a Lanczos scale follows.

The LUTs are generated files of about 7 MB each. Do not commit them.

## Where each step goes

```text
render (100 fps, 3840x2160)
  -> prep_chain(): linear-light downscale, then motion blur      once per shot, before the edit
  -> edit engine: retime, crop, scale (no change at 1920x1080)
  -> chain(preset): LUT, sharpen, glow, CA, vignette, grain     the engine's grade slot
  -> overlay, titles, encode
```

Downscale before motion blur, because motion estimation at 1080p costs a
quarter of 4K. Sharpen after the downscale, and never sharpen grain. The
grade slot of the edit engine comes after its scale, so `chain()` obeys
both rules.

## Presets

`chain(preset, w, h, lut_dir=..., tag="fx", seed=1)` gives one filtergraph
fragment. It takes w x h RGB frames and gives gbrp. It has `split` and
`blend` steps with labels that start with `tag`. If one graph uses a chain
twice, give each use its own `tag`. A preset is a name or a dict of
settings. `grade(preset, lut_dir)` gives the LUT alone, as a plain chain
with no labels.

| Preset | LUT | Sharpen (`cas`) | Glow (threshold, opacity) | Vignette angle | Grain (strength, size) | Other |
| ------ | --- | --------------- | ------------------------- | -------------- | ---------------------- | ----- |
| `course` | `lhr_golden` | 0.30 | 0.78, 0.14, warm | 0.25 rad | 13, 0.65 px | |
| `garage_night` | `lhr_night` | 0.20 | 0.70, 0.20, warm | 0.32 rad | 15, 0.70 px | |
| `gopro` | `lhr_golden` | 0.35 | 0.82, 0.08 | 0.22 rad | 9, 0.55 px | Radial CA, 1.2 px at the edge |
| `title` | None | Off | Off | 0.25 rad | 11, 0.65 px | Brand colours stay exact |

Sizes are for 1080p. They scale with the frame height. The `course` chain
at 1080p:

```text
format=gbrp, lut3d=lhr_golden.cube (tetrahedral), cas=0.30,
split -> [highlights: quarter size, soft-knee threshold, gblur 2 px + 12 px averaged,
          back to full size, warm tint] -> blend screen 0.14,
vignette angle 0.25,
to yuv444p (full range BT.709) -> grain on Y only (gaussian noise, gblur 0.65 px,
          blend overlay) -> back to gbrp
```

- **Grain** goes on luma only, in overlay mode. It is strongest in the
  mid-tones and falls to zero at black and at white, like print film. So
  the night blacks stay black and clean. The YUV (luma and chroma) trip is
  full-range BT.709 in 16 bits both ways. It moves the mean by about
  0.5 code value. An 8-bit trip gave a green bias: R -0.8, G +0.6 and
  B -0.9 code values on average. Each frame gets new grain (`c0f=t`).
  `seed` changes the pattern.
- **Glow** is halation and bloom in one pass. A tight blur (2 px) gives the
  red-orange fringe of halation. A wide blur (12 px at quarter size, about
  48 px at 1080p) gives the bloom. It screens back at 0.08 to 0.20, so
  only sun glints, lamps, the hoop light and the brake light glow.
- **Vignette** is ffmpeg's `vignette` (cos^4 falloff). At angle 0.25 rad
  the corners lose about 12%.
- **CA** (chromatic aberration) is radial, not a flat `rgbashift`. Red is
  magnified by 0.12% and blue is shrunk by 0.12%. The shift is zero at the
  centre and about 1.2 px at the left and right edges.
- **Title cards** get no LUT, so the brand colours stay exact. They get the
  same grain as the footage, so a cut to a card does not look flat.

## The LUTs

`luts.apply()` is the model. It works on display sRGB code values:

1. Decode sRGB to linear light.
2. Map the luminance through a monotone tone curve (PCHIP through control
   points). Scale R, G and B by the same ratio, so the hue stays fixed. The
   ratio is capped where the largest channel would pass 1, so an in-gamut
   colour never clips. A full-intensity `#FF9404` keeps its chroma.
3. In OKLab (a perceptual colour space), change chroma only. Saturation
   rises with chroma, so greys and near-greys do not change. It falls near
   white (the film shoulder) and in the deepest shadows.
4. Add a split tone: an a/b offset that depends on the toned luminance.
   Strong colours get less of it.
5. Fade the saturation change and the tint to zero near the brand hues. These
   are orange `#FF9404` (OKLab hue 62 deg, skin is inside this window),
   LHR blue `#005F86` (hue 235 deg) and the livery purple (hue 300 deg to
   325 deg). `lhr_night` also protects the green hoop light (hue 150 deg).
   The contrast still applies.
6. Move out-of-gamut colours toward the grey of the same lightness, with a
   soft knee at 92% of the gamut edge.

Even a neutral recipe (a straight tone curve, no tint, no saturation
change) is not an exact identity. The ratio cap pulls white down by about
0.6%, and the knee compresses colours at the gamut edge.

`lhr_golden` is for the course. The renders are warm everywhere. On
the asphalt in shadow R/B is about 1.12/0.88. Real golden-hour shadows get
their light from the blue sky. So the grade is a split tone: cool only
below a toned luminance of 0.30, warm from 0.38 up. Sunlit asphalt, the
sky near the sun and the rim light stay at least as warm as the render. The
tint fades to zero above OKLab chroma 0.06, so foliage keeps its colour. A
small saturation lift in the shadows (chromatic pixels only) offsets the
chroma that the S-curve toe takes from dark foliage. White lands at 0.985,
so clipped sky gets a soft shoulder.

This is v2. v1 (`lhr_golden_v1`, kept for comparison) made the sunlit
asphalt too cool and grey, and the course lost its golden hour. Mean OKLab
chroma on four course frames:

| Region | v1 | v2 |
| ------ | -- | -- |
| Asphalt in sun | -1% to -14% | +5% to +11%, warmer than the render |
| Dark foliage (C01, C04) | -21%, -26% | -12%, -15% |
| Sky near the sun (C04) | -7% | -2% |
| Asphalt in shadow | -20% to -35%, cooler | -26% to -29%, cooler |

`lhr_night` is for the garage. Blacks go deeper, but the toe slope stays
above 0.5, so shadow detail stays. Shadows go neutral to cool, and
practical whites go warm. Strong colours keep their chroma in the dark, so
the black and purple livery holds.

At exposures of 1.0, 0.5 and 0.25 (linear), the brand colours move by at
most:

| Colour | `lhr_golden` hue, saturation | `lhr_night` hue, saturation |
| ------ | ---------------------------- | --------------------------- |
| Orange `#FF9404` | 0.5 deg, -3% | 0.5 deg, -2% |
| LHR blue `#005F86` | 1.3 deg, -2% | 1.1 deg, -2% |
| Purple `#5B2C8F` | 0.0 deg, -4% | 0.0 deg, 0% |

Both grey ramps are monotone.

## Downscale: 3840x2160 to 1920x1080

`downscale_chain(1920, 1080)`:

```text
zscale=tin=iec61966-2-1:t=linear:min=gbr:m=gbr:rin=full:r=full,format=gbrpf32le,
zscale=w=1920:h=1080:f=lanczos:param_a=2,
zscale=tin=linear:t=iec61966-2-1,format=gbrp
```

It decodes sRGB to linear light in 32-bit float, resamples and encodes
sRGB again. A downscale of sRGB values darkens small bright detail such as
sun glints, cone stripes and livery edges. The filter is Lanczos with 2
lobes, not 3. In linear light, 3 lobes ring dark around bright edges, for
example on treetops against the sun.

Test: shot C04, frame 120 (sun through trees), a 2:1 downscale (the same
ratio as 4K to 1080p). The reference is a box average in linear light.

| Method | Error against the reference (RMS, linear) | Dark-ringing pixels | Sharpness (mean abs Laplacian) |
| ------ | ----------------------------------------- | ------------------- | ------------------------------ |
| `scale` Lanczos on sRGB values | 0.0063 | 819 | 16.1 |
| Linear Lanczos, 3 lobes | 0.0053 | 5864 | 16.9 |
| Linear Lanczos, 2 lobes (chosen) | 0.0047 | 2381 | 14.7 |
| Linear spline36 | 0.0052 | 4982 | 16.2 |
| Linear Mitchell | 0.0067 | 301 | 11.9 |

A dark-ringing pixel is more than 3 code values below the darkest source
pixel under it. `cas` in the grade restores the small loss of sharpness.

## Motion blur

The renders have no motion blur. Use optical-flow blur with a 180 deg
shutter:

```text
motion_blur_chain(100, 50)
minterpolate=fps=400:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1,tmix=frames=4,fps=50
```

`minterpolate` makes motion-compensated in-betweens from 100 fps to
400 fps. `tmix` averages the 4 frames of a 10 ms open shutter (180 deg at
50 fps). `fps` keeps one frame in 8. `tmix` averages a trailing window, so
the blur centre is 3.75 ms before the frame time at 100 fps x4 and 180 deg.
That offset is the same for every shot.

Shutter blending alone (average 100 fps frames into 50 fps) does not work.
A 50 fps frame holds only 2 frames at 100 fps. So the shutter is 0 deg
(1 frame, no blur) or 360 deg (2 frames, a double image). The game steps
at 100 Hz, so BeamNG cannot give finer subframes.

Test against 2-frame averaging (`blend2`, the same as
`motion_blur_chain(100, 50, 360, 1)`):

| Source | `blend2` | `flow180` (flow, 180 deg) |
| ------ | -------- | ------------------------- |
| `chase25`: a chase camera at 25 fps, 720p (4 times the motion per frame of a 100 fps render) | Cones, lines and tyres doubled | Smooth blur on the asphalt and the cones. The car, which the camera tracks, stays sharp. At 2.1 s a cone seen past the hoop splits into 3 fragments: an occlusion error |
| `track50`: shot C07 trackside at 50 fps, 1080p (2 times the motion) | Two copies of the car and of each cone | A natural pan blur on the car, the wheels and the cones. A small cone fragment behind the rear wheel |

Flow errors grow with the motion per frame. At 100 fps the motion per
frame is half of `track50` and a quarter of `chase25`, so the errors should
get smaller. We did not have 100 fps frames to check this when we wrote
the chain. The edit engine's README has what the final 100 fps shots
needed: [Motion blur](../edit/README.md#motion-blur).

- **Shutter.** 180 deg (10 ms at 50 fps) is the film norm. Change it per
  shot if a pan strobes (go higher) or the livery text smears (go lower).
- **Slow motion.** Give the shot's speed, for example
  `motion_blur_chain(100, 100, speed=0.4)`. The exposure then shrinks with
  the speed, like a high-speed camera, and all 100 fps frames stay for the
  retime. The exposure is a share of an output frame at `shutter_fps`
  (default 50). The edit engine passes the project fps, so a slow shot gets
  the same shutter angle as a 1x shot.
- **Cost.** `minterpolate` is slow. Shot C07 (`track50`) took about 5 min
  for 2 s of 1080p output, so about 2.5 min for each output second. The
  100 fps x4 case makes the same 400 fps, so the cost is the same. A 90 s
  video is about 3.75 h for one job. Shots run in parallel.
- If `minterpolate` warps a shot, render it with `mult=1` (no blur), or
  use `motion_blur_chain(100, 50, 360, 1)` (the 2-frame average) only on
  slow shots.

## Red-spill roll-off

`spill_rolloff(w, h, t_off=None, fade=0.4)` is a highlight roll-off for red
and orange light only. It goes before the LUT, as the grade `pre` of a
shot. The edit engine adds it for `grade: {..., spill: ...}`.

- The render clips the brake light's floor pool and the lit endplate to
  white. A pixel's own hue cannot find them. So the mask is the red area
  around them: a red/orange key at quarter size, grown (10 dilations) and
  blurred, less a grown green key (the hoop light), times a not-green gate.
- Inside the mask, it compresses each channel above a knee: red above 100
  by 0.55, green above 60 by 0.85, blue above 50 by 0.9. Red changes least
  and blue most. So clipped white becomes a dimmer red wash
  (255, 255, 255 becomes about 170, 89, 71), and saturated red stays red.
- Neutral light, such as the white key light, is outside the mask.
- `t_off` fades the mask to zero from `t_off - fade` to `t_off` seconds
  into the clip, for a shot where the brake light goes off.

The sizes scale with `w` and `h`. In the showcase the function had fixed
1080p sizes, so a draft render (960x540) with it failed.

## Encode

Grain needs bits. For the final x264 encode use CRF 16 or lower with
`-tune grain`, or the grain becomes blotches. The cost is high: a 5 s demo
at CRF 14 with `-tune grain` was 127 MB (about 200 Mbit/s). Try CRF 16 to
18 for the master and check the grain by eye. YouTube compresses again, so
the grain is at the visible limit on a 1080p monitor and no higher. Check
the upload before you add more.

## Tests

From `simulation/`:

```bash
python -m pytest beamng/tests/test_beamng_media_finish.py -q
```

The tests build the chains and check their order, sizes and labels. They
decode a LUT path at both ffmpeg levels. They check the LUT model:
monotone grey ramps, the brand hues, the split tone, the `.cube` format,
the stale-LUT rebuild and a stopped LUT write. They do not run ffmpeg, so
they do not check how a chain looks.

## Gotchas

- **Downscale before motion blur.** Motion estimation at 1080p costs a
  quarter of 4K. `prep_chain()` downscales first.
- **Never sharpen grain.** Sharpen after the downscale and before the
  grain. `chain()` runs `cas` before `noise`.
- **Glow on the red brake light.** In the garage, the brake light's floor
  pool is hot in the render itself, so less glow alone (threshold 0.85,
  opacity 0.08) did not tame it. Rough cut v4 added a highlight roll-off on
  all colours ahead of the LUT
  (`curves=all='0/0 0.45/0.45 0.7/0.58 1/0.66'`). v5 replaced it with the
  red-spill roll-off, which leaves neutral light alone, and a quarter of
  `garage_night`'s glow (opacity 0.05 instead of 0.20, threshold 0.70).
- **The LUTs change the brand dark grey.** `#343434` is a grey, so no hue
  window protects it. The split tone cools it and the toe darkens it: it
  becomes about (42, 45, 50) in both LUTs. Put brand graphics on the
  `title` preset, which has no LUT.
- `lutrgb` with `pow((val-T)/..., 2)` makes values under the threshold
  bright, because a negative number squared is positive. Use
  `if(gt(val,T), ..., 0)`.
- `mergeplanes` fails when an input has a non-square SAR (sample aspect
  ratio). Image sequences have SAR 0:1, and odd scale factors give one.
  Put `setsar=1` before it.
- A filter path on Windows needs the drive colon escaped and quoted:
  `file='C\:/...'`. `ff_path()` does it. ffmpeg reads a filter path at
  two levels, the filter option and the whole graph. So `ff_path()` also
  escapes an apostrophe for each level: `Jo's renders` becomes
  `'Jo\'\''s renders'`.
- `vignette` multiplies display values, so blown sky in a corner goes grey.
  Keep the angle at 0.32 rad or less.
- `libplacebo` (GPU scaling with anti-ringing) did not start on our Windows
  machine with `-init_hw_device vulkan`. We did not debug it. `zscale` is
  enough.
