# COTA onboard replay

Review the 19 Orion runs at Circuit of the Americas, Lot E, on December 8, 2026.
The [published viewer](https://orion-cota-replay.kumonaldenbridge.chatgpt.site/)
opens on Shreyas's run.

## Run the viewer

Use Node.js 22 or later. Run this command from the repository root.

```sh
node apps/telemetry/analysis/cota_replay/serve.mjs
```

Open <http://127.0.0.1:8615/>. No package install or login is necessary.
The server reads the interface from this folder. It checks each data script
against `checksums.json` before the browser runs it. The public site supplies
the data, video and downloads on demand. Keep the network connection open.
Use the published viewer to share a run. Local links need the local server.

Select a driver and a run. Click a trace to seek. Select its label to
change the channel. Click the sync status to inspect the fit. **Logger**
includes all 34 segments and the stationary checks between runs.

## Follow the clock

1. `align.py` reads the original GoPro metadata. It uses the existing
   [overlay video tools](../overlay_video/README.md) to estimate the start
   time from GPS, match speeds and refine the time with turns.
2. `build.py` pairs each run with a clip in the same logger segment.
   The offset equals the run start in seconds minus `clip_t0_logger_s`.
   For R05 this gives 114.017 s.
3. In `app.js`, `seek` adds the offset to the run time. During playback,
   `frame` subtracts it from the video time. The function `ix` selects
   the last packet at or before that time.

The code fits one offset per clip. It assumes no clock drift. R19 failed the
yaw check and remains approximate. R01, R02, R06 and R07 have no matching
video. Their driver names follow the recorded order. The activity thresholds,
logger segments, driver assignments and 12 s video tails apply to this day.
Review them before you use the code for another session.

## Rebuild the snapshot

Use a separate work directory outside Git. Keep only trusted data there.
Use Python 3.12 with NumPy and pandas. The reference build used NumPy 2.4.6
and pandas 3.0.2. Download the
[day CSV](https://orion-cota-replay.kumonaldenbridge.chatgpt.site/data/orion.csv.gz),
[raw archive](https://orion-cota-replay.kumonaldenbridge.chatgpt.site/data/orion-raw.zip)
and [alignment](https://orion-cota-replay.kumonaldenbridge.chatgpt.site/data/alignment.json).
Keep the files as `orion.csv.gz`, `orion-raw.zip` and `alignment.json`.

Set `SRC` to this folder's absolute path. Run these commands from
the work directory in a virtual environment.

```sh
python -I "$SRC/build.py"
node "$SRC/bundle.mjs" viewer/index-data.js replay.mjs
```

The first command writes the local page, index, data files and `runs.csv`.
For offline playback, put the nine H.264 clips in `viewer/media/` with names
such as `GX010162.mp4`. Keep the original start time and duration.
Open `viewer/index.html` in a browser.

The optional second command bundles the page and index with `worker.mjs`.
The read-only Worker expects an R2 binding named `BUCKET` with keys under
`data/` and `media/`. It supports byte ranges for video seeking.

To repeat the clock fit, install PyAV and put the original GoPro files in
`clips/`. Run `python -I "$SRC/align.py"` before the build. This replaces
`alignment.json`. Inspect the checks before you use the new offsets.
The streamed copies lack the GoPro sensors.

## Test

Run these commands from this folder with the Python dependencies above.

```sh
node --test worker.test.mjs
python -m unittest build_test
```
