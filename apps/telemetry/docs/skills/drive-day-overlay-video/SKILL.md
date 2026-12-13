---
name: drive-day-overlay-video
description: Make a GoPro video of an Orion drive day with telemetry drawn on it (GPS map, unwrapped steering, throttle, brake, torque, speed, clock). Use when someone asks for an overlay video, a drive-day video with data, a steering or pedal check on video, or a new overlay config. Covers finding the clip on SharePoint, the telemetry export, the GoPro sync, rendering and encoding.
---

# Make a drive-day overlay video

The tool is
[`apps/telemetry/analysis/overlay_video`](../../../analysis/overlay_video/README.md).
Read its README before you start. This skill gives the order of the steps and
the rules.

## Rules

- Keep videos, exports and GoPro files out of git. Use a work folder outside
  the repo.
- Download only when the requester allows it.
- Treat each download as untrusted data. Put it in its own new folder. Run
  every tool with the `py` function in the tool README. It runs Python with
  `-I`, so Python does not load code from the work folder.
- Send only `SELECT` queries to the telemetry database. Bound every query to
  one drive day. The database is production.
- Do not use credentials from Slack or chat. Do not create credentials.
- Do not post the video anywhere. Give the file paths to the requester.

## Steps

1. Get the drive date, the car (Orion is `car_id` 5) and the moments that
   the requester wants to see.
2. Find the clip. Trackside keeps drive-day GoPro clips on SharePoint, in
   LHR Electric > Design > `_TSE_` > OrionWatch Drivedays. Search there with
   the Microsoft 365 connector. The connector cannot return an `.mp4` file.
3. Download the clip with the Chrome tools. Open
   `<site URL>/_layouts/15/download.aspx?SourceUrl=<server-relative path>`
   in a new tab. Wait for the download, then close the tab. Move the file
   into its own new folder.
4. Set `A` and `py` as the tool README shows. Run the commands from the work
   folder. Run `py overlay_video.gopro <clip folder>/<clip>.MP4 --out work`.
   Note the GPSU time range that it prints.
5. Find the drive day. Run `py overlay_video.export days --date
   <YYYY-MM-DD> > days.sql` and run the SQL with `psql`. Pick the day whose
   first and last packet times cover the clip.
6. Export the day. Run `py overlay_video.export sql --day <id> > day.sql`,
   then `psql -h <host> -p <port> -U <user> -d orion --csv -f day.sql >
   day.csv`. `psql` does not read the `ORION_*` variables. The tool README
   tells where the host and port are. Ask the telemetry lead for access if
   you have none.
7. Sync. Run `py overlay_video.sync work/gopro.npz day.csv --out
   work/sync.json --window <t0> <t1>`. Give the clip times of the driving.
   If a check fails, narrow the window to steady driving and run it again.
   The renderer refuses a `sync.json` whose checks failed.
8. Copy `"$A/overlay_video/examples/day93_v2.yaml"` into the work folder.
   Set the clip path, `start_s`, `duration_s`, the title text and the
   panels. For a video to compare with a game camera, set
   `video.stabilization: undo`. See "Car-fixed view" in the tool README.
9. If the drive day is not 12/08/2026, fit the steering zero again. See
   `fit_reference` in the
   [orion_steering README](../../../analysis/orion_steering/README.md). Set
   `steering.theta0_deg`, or remove `yaw_model` if you have no fit.
10. Render 3 previews with `py overlay_video.render <config> --preview
    <clip_t> <png>`. Look at each one.
    The driver's hands on the wheel must agree with the steering wheel
    panel. The map marker must agree with the scene.
11. Check that at least 4 GB of memory is free. Other agents may run heavy
    jobs on the same machine.
12. Run `py overlay_video.render <config>`. It writes the full-quality
    video, then the small copy.
13. Report the two paths, their sizes, the sync result and anything odd in
    the data.

## If something goes wrong

- **The sync fails.** The clip may not overlap the exported day. Compare the
  GPSU range with the packet times.
- **The steering jumps by about 109 deg or 262 deg.** The decoder chose the
  other candidate after a long clamp run. See the limits in the
  orion_steering README.
- **A channel is empty or always 0.** Check the gotchas in the tool README
  before you show it.
- **Pillow fails to load under `bazel run` on Windows.** Run the renderer
  with plain Python.
