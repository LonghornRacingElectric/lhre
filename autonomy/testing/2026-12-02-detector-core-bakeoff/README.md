# LiDAR detector core ports (C++ and Rust), 2026-12-02

Not integrated. This branch keeps two ports of the `lidar_cone_detector`
core so they are not lost; how they join the stack is still to decide
(a C++ shell/core split is the leading option, see
[#351](https://github.com/LonghornRacingElectric/lhre/issues/351)).

## What it is

A controlled bake-off: two coding agents, same model, same spec, same time,
each ported the detector's processing core to one language against the same
golden outputs. The core is `_process`, `_stack_scan`, `_cluster`, `_is_cone`
and `update_cone_map` from `lhr_perception` (unchanged on `main` since #243),
with ROS removed: transforms come in as matrices and the node defaults apply
(`sensor_transform_source=tf`, `height_filter_frame=base_link`). Side
classification is not ported.

[`kit/reference.py`](kit/reference.py) is that core in Python and defines the
expected output; [`kit/spec.md`](kit/spec.md) is the brief both agents got.
Both ports match the reference on every scan: same detections and cone map,
same order, coordinates within 1e-6 m.

## Results

Per real Mid-360 scan, single-threaded, outputs re-verified each run.

| Build | hil, one x86 core | Orin, one core, MAXN | Orin, one core, 30 W |
| --- | --- | --- | --- |
| C++ (`cpp/`, 779 lines, no dependencies) | 0.258 ms | 0.268 ms | 0.340 ms |
| Rust (`rust/`, 626 lines, std only) | 0.343 ms | 0.310 ms | 0.392 ms |
| Python reference | ~139 ms | 107.5 ms | 128.3 ms |

About 400x from Python. Of that, roughly 15 to 20x came from the first
straight port and 28 to 30x from algorithm changes both agents found on their
own: grid cells small enough (side r/sqrt(2)) that every point in a cell is
connected, union-find over cells, exact bounding-box shortcuts, a sqrt-free
range test and reused buffers. C++ is faster mostly because it caches each
frame's cells across stacked scans; the Rust agent tried that and measured no
gain.

Agent speed was about equal: first full pass in 3:05 (C++) and 4:24 (Rust),
both on the first attempt, about 287k tokens each.
[`notes.md`](notes.md) has the full comparison, and each port's `REPORT.md`
explains its design and what it tried.

## Rerun

Datasets are not committed (77 MB). Rebuild them from the 10/4 Mid-360
recordings (SharePoint, `2026-10-04-mid360-acceptance`) on a machine with the
workspace built:

```bash
python3 kit/extract_bags.py <dir with the three .mcap> <data dir>   # d1_real, d2_moving_edges, params.txt
for d in d1_real d2_moving_edges; do
  python3 kit/reference.py <data dir>/$d <data dir>/params.txt <data dir>/expected/$d.txt
done
(cd cpp && ./build.sh) && (cd rust && ./build.sh)
./cpp/run.sh <data dir>/d1_real <data dir>/params.txt out.txt   # prints PROCESS_NS to stderr
python3 kit/compare.py <data dir>/expected/d1_real.txt out.txt
```

`kit/remeasure_orin.sh` times both builds and the reference on one pinned
core; `kit/check.sh`, `kit/bo.sh` and `kit/Dockerfile` are the harness the
agents used on hil. `d2_moving_edges` replays one recording along a synthetic
path and adds edge cases: a repeated stamp, an empty scan, a two-point scan
and a jump back in time.

## Files

- `cpp/`, `rust/`: the ports, each with `build.sh`, `run.sh` and `REPORT.md`.
- `kit/`: reference, spec, comparator, dataset extractor and timing scripts.
- `results/`: every check attempt (`attempts-*.log`) and the re-measurements
  on hil and the Orin.
- [`notes.md`](notes.md): the organizer's notes and tables.
