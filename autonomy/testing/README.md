# Tests

Results from bench, field and simulation tests of the autonomy stack: what
was tested, what passed, and the figures that show it. One folder per test
campaign. The raw data stays out of git.

```text
testing/
  <YYYY-MM-DD>-<name>/
    README.md      # question, result, method, provenance
    results.csv    # one row per run: settings and measured numbers
    log.md         # timestamped log kept during the test
    figures/       # the figures the README and slides use
    *.py           # the scripts that made those figures from the raw data
  tools/<name>/    # recording, run and scoring scripts (livox/, gate/, fault_injection/, drives/)
```

## Index

<!-- generated: campaign-index -->
The docs build generates the campaign tables from the front matter of each
campaign README, so they show only on the
[published site](https://docs.lhre.org/autonomy/testing/#index). On GitHub,
open the dated folders here.
<!-- end generated: campaign-index -->

## Simulator validation

These runs use simulated sensors and vehicle geometry, not physical hardware
acceptance. Their failed checks remain visible even when a change retains its
scope and defers the repair.

<!-- generated: simulator-validation-index -->
This table is also on the
[published site](https://docs.lhre.org/autonomy/testing/#simulator-validation).
<!-- end generated: simulator-validation-index -->

## Index fields

Do not edit `mkdocs.yml` or a table to add a campaign. The docs build
([tools/docs](../../tools/docs/README.md)) adds each dated folder to the
site nav and to a table:

- The date comes from the folder name.
- The nav title and the link text come from the first `#` heading. The
  nav cuts the heading at its first colon or semicolon and removes a
  date from it.
- The other columns come from a `campaign:` block of front matter at the
  top of the campaign README. The build fails if the block is missing or
  incomplete.

```yaml
---
campaign:
  question: >-
    Is the donated, dropped Livox Mid-360 good enough for the car, and how
    far does it see a cone?
  status: >-
    Car sensor, provisional: endurance and connector checks not run
  data: "[SharePoint](https://utexas.sharepoint.com/...)"
---
# Mid-360 acceptance test, 2026-10-04
```

| Key | Required | What it holds |
| --- | -------- | ------------- |
| `question` | yes | The question the campaign answers, in one sentence |
| `status` | yes | The result in short. Update it when the result changes. |
| `data` | in the main table | Where the raw data is: a SharePoint link, or a machine and "upload pending" |
| `table` | no | `simulator-validation` puts the row in the [simulator validation](#simulator-validation) table. Without it, the row goes in the main table. |

Write each value as a YAML folded block (`>-`) or a quoted string. A plain
value that holds `: ` is not valid YAML. A README in a subfolder of a
campaign, such as `viewer/README.md`, gets its own nav entry after the
campaign.

## Benchmark tools

Use the [perception transport benchmark](tools/perception_zero_copy/README.md)
to prepare the LiDAR and camera transport comparisons for
[#381](https://github.com/LonghornRacingElectric/lhre/issues/381).

## Rules

- **Raw data is never committed.** Recordings run 50 to 100 MB per minute.
  Upload each campaign's whole data folder (recordings, ROS 2 bags, health
  logs, every figure) to SharePoint under
  [LHR Electric > Design > _VMS_ > Autonomous > Test Data](https://utexas.sharepoint.com/sites/ENGR-LonghornRacing/LHR%20Electric/Design/_VMS_/Autonomous/Test%20Data),
  in a folder named like the campaign folder here, and link it from the
  campaign README and its `data` field. While testing, the tools write to
  `~/lhr-test-data/<campaign>/` on the test laptop, and
  `~/lhr-test-data/current` points at the active campaign.
- **Check the upload.** A browser folder upload can put the contents
  straight into the target instead of inside a new folder, and can skip
  nested subfolders. Compare the file count and total size with the laptop
  before deleting anything. Upload a campaign once, when it is done:
  SharePoint keeps every replaced version.
- **Commit the figures you will present, not every figure.** The tools write
  two figures per run; pick the ones that carry the result. The rest stay
  with the raw data.
- **Write the log while you test.** Setup changes, faults, people walking
  through the scene, weather. A number without its conditions is not
  reusable.
- **Name runs by setting, keep repeats.** A repeat at the same setting gets
  a `_run<N>` suffix. A bad run moves to `raw/discarded/` with the reason in
  its name and a line in the log, instead of being deleted.
- **Record the clock state on the Jetson.** jet-sone runs at stock clocks
  unless someone pins them with
  [`jetperf`](../ros2/src/lhr_jetson/README.md), and pinned and stock
  timings are different measurements. Put `jetperf status` in the log and
  the README; the Orin benchmark scripts record it for you.
- **Measure, then trust the sensor.** If a reference measurement (a tape)
  disagrees with the sensor by a constant offset, say so and report both.
- **The README answers the question first,** in short, simple technical
  English, like the [simulation studies](../../simulation/docs/studies.md).
