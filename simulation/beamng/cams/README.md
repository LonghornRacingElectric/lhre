# Camera rig for promo videos

`python -m beamng.cams` films a take of the human-like driver
([humandriver](../humandriver/README.md)) from many cameras in BeamNG.tech.
It drives the take again in the paused, stepped game and renders each
frame through the game's render views.

Each camera is a function of two inputs: the car pose that the rig polls
at each frame, and the take log. The take log is a record of the same
drive, so a camera can look ahead in it. The chase camera follows the path
tangent with no lag, and the driver's head turns toward where the car goes
next. A 4K frame takes about 2.5 s to render, so the game cannot film in
real time. In stepped mode the game waits for the camera, and the drive
stays the same.

Filming does not touch the car. The rig steps the game in whole graphics
steps and the cameras only render. At the end the rig compares the md5 of
the take CSV of the run with the take log, so a run shows whether its
frames match the edit.

## Requirements

- BeamNG.tech 0.40.6 and BeamNGpy 1.37. We filmed with them on Windows 10
  and on Linux. Start the game first. The rig connects to it on `--port`
  and does not start it. See
  [BeamNG.tech backend](../README.md#beamngtech-backend) for the game, the
  licence and the lock rules for a shared PC.
- The mod from `python -m beamng.generator`, in the user folder of that
  game. It must have the driver extension
  `lua/vehicle/extensions/lhr_orion/humandriver.lua`.
- Pillow. PyYAML for `--edl`.
- ffmpeg only for `encode`. OpenCV only for `--ss-format png16`.

## Film a shot

Run these from `simulation/`, with BeamNG.tech on port 25252:

```bash
python -m beamng.humandriver --port 25252 --tag take
python -m beamng.cams shots --port 25252 --userfolder <user folder> --list <shots.json> --ids A01
```

The first command drives the take and writes its log to
`out/beamng/humandriver/take.csv`, with the bytes of the game's own CSV.
`shots` reads that log by default (`--take-log`), and its md5 is the
reference (`--take-md5` overrides it). Film on the machine that drove the
take (see [Gotchas](#gotchas)).

`shots` always drives the whole take, because the cameras need the drive.
It films each chosen shot (`--ids`) in its own window, in take order.
Shots that overlap in time film in the same steps. After the last shot it
finishes the take and checks the md5. If the driver does not end `done`,
or the md5 is not the take log's md5, `shots` exits with code 1.
`--no-finish` stops after the last shot, with no md5 check.

A preview, then the full pass in 4K supersampled to 1080p:

```bash
python -m beamng.cams shots --port 25252 --userfolder <user folder> --list <shots.json> \
    --edl <edl.yaml> --handle 0.5 --fps 25 --res-all 640x360 --out <preview folder>
python -m beamng.cams shots --port 25252 --userfolder <user folder> --list <shots.json> \
    --edl <edl.yaml> --handle 0.5 --ss 2 --ss-format png8 --resume --out <film folder>
```

- `--handle 0.5` films 0.5 s more on each side of the cut.
- `--ss 2` renders each frame at 3840x2160. A pool thread downscales each
  4K PNG to 1920x1080 in linear light when it lands, then deletes it.
  `--ss-format` is `png8` (about 2.8 MB a frame), `jpg` (about 1.0 MB,
  4:4:4, at `--quality`) or `png16` (about 3 times `png8`). The downscale
  halves the size, so `--ss` takes 1 or 2 only. The camera sensor frames
  of `--capture both` get the same downscale.
- `--resume` skips a shot when two things are true. Each of its capture
  folders has all its frames on disk and in its md5 log. Each `film.json`
  has the settings of this run: the size, the frame rate, the take window,
  the shot entry with its camera, the scene options, `--quality`,
  `--ss-format` and the take md5. It films any other shot again from its
  start.
- Each shot that a run films starts at frame 0. The run first deletes the
  old `f_*.jpg` and `f_*.png` frames and the logs of that shot. A shot
  that `--resume` skips keeps its files.
- A render that fails, or a frame that does not land on disk, stops the
  run with an error. Correct the cause, then run again with `--resume`.
- Two games on one PC film faster. Give each game its own port, user
  folder and `--tag`, give each run a part of `--ids`, and use the same
  `--out`. On an RTX 4070 SUPER with 32 GB of RAM, two games gave 1.9 times
  the frames per second of one game at 1080p and 1.75 times at 4K. A pass
  of 7590 frames at 2.4 to 2.8 s a frame took 2.6 to 3.0 h this way.

## Shot list

A shot list is a JSON file with a `shots` array:

```json
{"shots": [
  {"id": "A01", "mode": "chase", "take_t0": 8.0, "take_t1": 12.0, "fps": 25, "res": "1920x1080",
   "take_in": 8.5, "take_out": 11.5, "camera": {"dist": 4.4, "height": 0.7}},
  {"id": "A02", "mode": "trackside", "take_t0": 20.0, "take_t1": 24.0, "fps": 50,
   "camera": {"tripod_uv_h": [22.47, 94.01, 0.6], "fov_x": 54, "omega": 4.0}},
  {"id": "A03", "mode": "trackside", "take_t0": 44.0, "take_t1": 48.0, "fps": 25,
   "search": {"anchor_t": 45.91, "r": [6, 24], "bearing": [-180, 175], "h": 0.6, "fill": 0.33, "d_pref": 10}},
  {"id": "A04", "mode": "overhead", "take_t0": 30.0, "take_t1": 34.0, "fps": 25, "search": {"height": 32.0}}
]}
```

- `take_t0` and `take_t1` are the window in take time: the `t_s` of the
  take log, in s. The driver launches at 2.5 s. Frame i is at take time
  `take_t0 + i / fps`, rounded to a whole 10 ms step.
- `take_in` and `take_out` are the cut. `--handle` films from
  `take_in - handle` to `take_out + handle`. `--edl` replaces them with the
  windows of an edit decision list (EDL): each clip whose id starts with
  `V` and whose note has `take <t>` gives `take_in = t` and
  `take_out = t + dur * speed`. `--take-in V01=1.8` moves one in point.
- Each camera warms up over the 1.5 s before the plan's own `take_t0`,
  whatever the handles. So the springs of an orbit or a pan are in the
  same state at the cut in every pass.
- `res`, `capture` (`view`, `sensor` or `both`), `motion_blur` and `notes`
  are optional. `--fps` and `--res-all` override the frame rate and size of
  every shot, for a preview.
- `shots` checks the plan before it opens the game. A shot id can have
  only letters, digits, `_` and `-`, because it becomes a folder name and
  a part of the game's file name. Each chosen id must be in the list, and
  each mode must be one of the [cameras](#cameras).

A `camera` block places the camera as it is. There is no search:

- `tripod_uv_h`: the lens in the lot frame (u, v, in m) and its height in
  m above the game's ground under it. A `trackside` or `passby` camera
  block must have it, or a `tripod` in world coordinates.
- `aim_uv_h`: a lock-off point. The lens stays on it and does not pan.
  Only the pass buffet moves it.
- `orbit_deg`: the orbit start angle from the car heading, in deg. It
  replaces `--orbit-deg`.
- Any other camera field, such as `fov_x`, `omega`, `pass_shake`, `dist`,
  `height`, `radius`, `rate` or `side_m`. A vector field, such as
  `up_world` or `aim_fixed`, is a JSON list. The run prints the keys that
  it does not use.

A shot with no `camera` block can have a `search` block. For a `trackside`
shot, `find_tripod()` searches the lot for a tripod:

- `anchor_t` (s) is the centre of the search. `r` (m) and `bearing` (deg,
  left of the car heading at `anchor_t`) give the area, in 1 m and 5 deg
  steps. `h` (m) is the lens height above the car's ground.
- The tripod stays inside the lot outline, `clear` m (default 2.5 m) from
  the line of the take path and 1.5 m from each cone. The search measures
  the distance to the line between the path samples, not only to the
  samples.
- The search runs the operator's pan spring (`omega`, default 4 /s) on the
  take log. It keeps the nose, the tail and the top of the car inside
  85 % of the frame for the whole window, from `check_from` (default
  `take_t0`). A `check_from` after the end of the window is an error. A
  window shorter than one 40 ms search step is checked at `check_from`.
- `fill` sets the FOV: the car length (2.9 m) is this fraction of the frame
  width at the median distance, or at the distance at `anchor_t` with
  `"fill_at": "anchor"`. That distance is the one at `anchor_t`, also when
  `anchor_t` is outside the window. The FOV stays from 6 deg to 75 deg.
- The cost prefers a distance near `d_pref` (m) and a distance that does
  not change much in the window.

A `passby` shot searches with `find_passby()` (optional `anchor_t` and
`h`). A `trackside` shot with neither block stands 24 m outside the
biggest slide of its window, 1.5 m up. Other keys of a `search` block that
are camera fields, such as `height`, go to the camera.

## Cameras

| Mode | What it is |
| ---- | ---------- |
| `chase` | Behind and above, on the path tangent: the chord of the take log's path from 0.4 s before to 0.4 s after now. The chord has no lag, so the camera stays behind the path through a loop, and a slide shows the car turned against its path. Below 2 m/s it blends to the car heading. |
| `gopro` | The team GoPro HERO10 on the main hoop. The lens is at jbeam (0.018, 0.972, 1.205), in front of the GoPro mesh, with a 118 deg horizontal FOV. HyperSmooth emulation: no roll, a 0.06 s yaw low-pass, a 0.35 s pitch low-pass and a 9 deg down tilt. `encode` adds a mild barrel distortion and a 10 % crop. |
| `driver` | The eye is at jbeam (0, 0.695, 0.84), in front of the helmet visor. The head yaws toward the log position 0.7 s ahead (gain 0.6, limit 40 deg). It leans into the turn at 0.5 deg per m/s2 of lateral acceleration (limit 6 deg), cancels half of the car roll, nods under braking and bobs. The helmet vibration grows with speed. `encode` adds a vignette. |
| `trackside` | A tripod. Its lens follows the car with a spring lag (`omega`, 4 /s) and a 0.05 to 0.08 deg shake. `pass_shake` adds a buffet at 5 to 14 Hz when the car passes close and fast. |
| `overhead` | A drone 22 m straight above the car. A soft spring moves it toward the point that the car reaches in 1 s at its velocity. Image up is the lot +v axis. |
| `orbit` | A drone at 15 m radius and 9 m height. It orbits at 0.1 rad/s and looks at the car. |
| `wheel` | A rigid low mount on the left of the chassis, behind the front-left wheel, that looks forward at it. |
| `track` | A camera car 4.5 m beside the car, 0.8 m ahead and 0.6 m up, on the path normal. The cones between the two cross the frame fast. The vibration grows with speed. |
| `passby` | Low (0.3 m) and wide (80 deg), 2 to 4 m off the line where the car is fastest in the middle of the window. It prefers a spot with a cone 0.5 to 2 m in front of the lens. A fast pan (`omega` 7 /s) and a buffet as the car passes. |

- `chase` and `track` widen their FOV with speed (0.6 and 0.5 deg per m/s)
  in render views. The camera sensor keeps a fixed FOV.
- The rigid mounts use the jbeam frame of `lhr_orion`: +x left, +y back,
  +z up, offset from the ref node at (0, 0.92, 0.15). The game reports the
  ref node as the car position.
- The view rotation is `quatFromDir(dir, up)` with the camera's own up
  vector, so the frames show the GoPro horizon and the driver's head roll.
- All shake and bob come from seeded sums of sines. A run gives the same
  camera poses each time.

## Outputs

| File in `--out` | What it has |
| --------------- | ----------- |
| `<id>/f_%05d.jpg` | The frames. With `--ss` and `png8` or `png16` they are `.png`. `--capture both` adds `<id>_sensor/` |
| `<id>/film.json` | The mode, the frame rate, the size, `take_t0` (the take time of frame 0), `take_in`, `take_out`, `in_frame` (the frame of `take_in`) and `config`, the settings that `--resume` compares. Each capture folder has one |
| `<id>.frames.jsonl` | For each frame: the take time, the camera pose and FOV, and the polled car pose |
| `<folder>.md5.jsonl` | The frame, take time, file name and md5 of each frame of one capture folder (`<id>` or `<id>_sensor`), at any `--ss`. `--resume` reads it |
| `manifest.json`, `<tag>.manifest.json` | The run summary (md5 check `identical`, cone hits, pose settle counts) and, for each shot, the mode, the camera fields, the search result and the render time. `manifest.json` keeps the shots of the earlier runs into the folder, with the summary of the last run. `<tag>.manifest.json` has one run only |
| `<tag>.csv` | The take CSV of this run, with the game's bytes |

## Other commands

| Command | What it does |
| ------- | ------------ |
| `still` | One frame of each mode with the car parked at the start pose, for checks such as the dash screen. `--tripod u,v,h` places the trackside and pass-by lens |
| `fovtest` | Measures the FOV that each capture backend really gives. It shoots two frames 4 deg of yaw apart and finds the image shift by phase correlation |
| `sunprobe` | Renders the asphalt at the start, the three slides and the finish, and the sky toward the sun, for each cloud seed in `--seeds`. `probe.json` gives each spot's brightness in % of a clear sky: about 100 is direct sun, about 50 or less is cloud shadow |
| `flicker` | Measures the sky flicker of each shot folder: the mean of the top 15 % of each frame, its frame-to-frame change (p95) and the alternation, the mean of \|s[k] - (s[k-1] + s[k+1]) / 2\|. A smooth pan keeps the alternation near 0 |
| `flicker-test` | Renders one camera pose of a filmed shot again and again. Variants: `still` (no step), `step` (10 ms between renders), `twice` (keep the second of two), or your own Lua with `--lua name=code`. With `--seq` it renders the pose and FOV of each recorded frame in turn |
| `encode` | One MP4 for each camera folder (libx264, CRF 18), with the post look of `gopro` and `driver`, and a contact sheet. The mode and frame rate come from the folder's `film.json`, else from `manifest.json`, else from the folder name and `--fps`. Each row of the sheet picks `--cols` frames (1 or more) inside its own shot and labels them at that shot's frame rate. Needs ffmpeg |
| `downscale` | Downscales `f_*.jpg` frames in linear light with the Lanczos filter of Pillow |

## Gotchas

1. **Fix the cloud seed, or the sun can go.** BeamNG makes a new random
   cloud map at each level load: `onClientStartMission` calls
   `regenerateWeatherMap()` with no seed. With a low sun (8 deg), a cloud
   on the sun's line shades the whole course: flat, cool light and no long
   shadows. The first final pass lost the sun in most runs this way. `shots`
   fixes the map after the sun and before the freeze (`--cloud-seed`,
   default 14). On Hirochi Raceway with the sun at azimuth 300 deg and
   elevation 8 deg, seeds 9, 11, 14 and 16 kept the sun with clouds in the
   sky. Seeds 5, 7, 8, 18, 19, 20 and 24 hid it. For another level or sun,
   run `sunprobe` and pick a seed again.
2. **Render the clouds whole, or the sky flickers.** The volumetric clouds
   render at 1/`vrtDownsampleFactor` size (6 at Normal cloud quality) and
   build the rest over the next frames. A render view makes one frame for
   each shot frame from a moving camera, so the build never settles. The
   sky then alternates by about 10 of 255 levels from frame to frame, and
   the clouds show vertical streaks. `shots` sets
   `CloudLayer.vrtDownsampleFactor` to 1 (`--cloud-vrt`). In a test the
   sky then changed by 0.2 levels, and a 4K frame took 2 % more time.
3. **A headless game cannot draw the dash.** The dash screen is an HTML
   texture, and render views in a headless game show "NO TEXTURE" on it.
   A windowed game draws the live dash with the same light (sky and ground
   means within 0.1 level) and the same take md5. Film the shots that show
   the dash (`driver`, `gopro`) in a windowed game.
4. **Film each take on one machine.** Physics is deterministic on one
   machine but not across CPUs. black-ridge (AMD Ryzen 9 5950X, Windows
   10) and hil (Intel Xeon E5-2650 v4, Linux) gave different takes from
   the same inputs. The first logged row already differed by 0.4 µm, and
   the deviation reached 0.35 m. Film every pass of a take on one machine,
   with the take CSV of that machine as `--take-log`. `--max-dev` (default
   0.05 m) stops a run when the car leaves the log.
5. **The camera sensor drops the dynamic lights.** Render views keep them
   and apply the post effects, so `--capture view` is the default.
   `--capture both` films the two from the same poses, for a side by side.
6. **Render views disable anti-aliasing.** They do this when
   `GraphicAntialias` is 4 and the type is FXAA or SMAA T2x. Render at 4K
   (`--ss 2`) and downscale in linear light (Lanczos, 2 lobes). The filter
   is the one of ffmpeg's zscale with `f=lanczos:param_a=2`. On a test
   frame the two differed by 1 code value at most. A plain Lanczos on sRGB
   values darkens fine bright detail, such as cone stripes.
7. **Time of day does not move the sun in a headless game.** BeamNG 0.40
   moves the sun in `core_celestial.onPreRender`, and a headless game does
   not render its main view. On Hirochi Raceway the sun stays at azimuth
   251.19 deg and elevation 51.3 deg, which looks like midday. `shots` sets
   the `elevation` and `azimuth` fields of the `sunsky` object (`--sun-el`,
   `--sun-az`). The azimuth is a compass bearing toward the sun, clockwise
   from north (+y).
8. **Use a frame rate that divides 100.** The game steps at 100 graphics
   steps a second, and each frame goes to a whole step. Use 10, 20, 25, 50
   or 100 fps. Other rates give uneven frame times. For 30 or 60 fps, film
   at 50 or 100 fps and resample in the edit.

More:

- **Pose settle.** Right after a step, the game can report the pose of one
  graphics step (10 ms) earlier than the car that it renders. In one run
  at 10 m/s that put the hoop camera about 10 cm back, inside the GoPro
  mesh, in 41 of 175 frames. `poll_settled()` polls until two polls 20 ms
  apart agree. The manifest counts the changed polls (`pose_settle`).
- **Clouds and the forest wind run on wall-clock time.** At 2.5 s a frame
  they would move up to 250 times too fast: time-lapse clouds and trees
  that jump from frame to frame. `shots` stops both. `--no-freeze` keeps
  them.
- **Exposure copy.** A render view copies the exposure of the main view
  (`copyMainViewExposure`). Without the copy the frame is white (mean 232
  of 255). That exposure adapts with wall-clock time: in a still test it
  changed the frame mean by 3 % in 15 s. So the renders of two runs are not
  bit-identical, and `--resume` films a part-filmed shot again from its
  start instead of joining frames from two games.
- **Motion blur has no effect in render views.** Frames with
  `PostFxMotionBlur` on and off were the same in stepped capture (mean
  difference 1.6 of 255, the same sharpness). For motion blur, film at
  100 fps and average frame pairs in linear light, a 180 deg shutter at
  50 fps.
- **Render views take a vertical FOV.** `fovtest` measured it: 50 deg
  nominal gave 49.99 deg vertical in both backends, from the image shift
  for a 4 deg yaw. The modes keep a horizontal `fov_x` and convert it.
- **The game lower-cases file names.** Its file system writes the render
  view PNGs in lower case, so the rig asks for lower-case names.
- **Disk space.** The game writes each 4K render to
  `<user folder>/current/screenshots/lhr_cams` first. On one Windows drive
  the free space fell by about 7 MB/s during a pass, although each render
  was deleted at once and no file grew. The space did not come back. Make
  that folder a directory junction to a folder on another drive.
  `--min-free-gb` (default 4 GB) stops a supersampled run before the
  output drive, the game drive or the drive of that junction fills. Free
  space and run again with `--resume`.

## Tests

`beamng/tests/test_beamng_cams.py` runs without the game. It covers the
camera math, the tripod search on a synthetic take, the shot plan and its
frame times, the render view request, supersampling, the flicker metric,
whole `shots` runs and resumes against a fake game, and `encode` against a
fake ffmpeg. From `simulation/`:

```bash
python -m pytest beamng/tests/test_beamng_cams.py -q
```

`make unit` runs it in the container with the other tests.
