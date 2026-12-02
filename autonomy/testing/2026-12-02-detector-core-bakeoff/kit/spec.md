# Bake-off: port the LiDAR cone detector core

You are one of two agents porting the same algorithm, each in a different language (one Rust, one C++), under identical conditions. The organizer measures development speed and the resulting performance. Work independently: do not read the other language's directory.

## The task

Implement a command-line program, in your assigned language only, that reproduces `reference.py` (in this kit folder) exactly. `reference.py` is the normative definition; this spec explains it.

CLI contract (your `run.sh` wraps your program):

    ./run.sh DATASET_DIR PARAMS_TXT OUT_TXT

- Read the dataset and parameters, process every scan in order with one detector state, write OUT_TXT, and print `PROCESS_NS <n>` to stderr, where n is the wall time of the processing loop only (file reading and writing excluded), in nanoseconds.
- `build.sh` builds your program in release mode (no arguments). Both scripts live at the top of your work dir and must be executable bash scripts.

## Inputs

- `DATASET_DIR/scans.txt`: one line per scan, whitespace separated: `stamp_ns n_points` then 16 numbers (row-major 4x4 sensor->base_link transform) then 16 numbers (row-major 4x4 base_link->map transform). Numbers are decimal floats; read them as float64. stamp_ns is a 64-bit integer.
- `DATASET_DIR/points.bin`: all scans' points back to back, little-endian float32, x y z per point, in scans.txt order (scan i owns the next n_points points). A scan may have 0 points.
- `PARAMS_TXT`: lines of `key value` (float64): car_x_min car_x_max car_half_width ground_z_min ground_z_max min_range max_range stack_window_sec stack_max_frames cluster_radius min_cluster_points max_cluster_points max_cluster_extent dedup_radius. Integer-valued ones (stack_max_frames, min/max_cluster_points) are written like `10`.

## Per-scan processing (state persists across scans)

All arithmetic in float64; promote each float32 input coordinate to float64 first.

1. Transform points to base_link: p_b = R_s2b * p + t_s2b (R = upper-left 3x3, t = last column of the 4x4).
2. Height band: keep points with ground_z_min < z < ground_z_max (strict).
3. Vehicle exclusion: drop points with car_x_min < x < car_x_max AND -car_half_width < y < car_half_width (all strict).
4. Range: r = sqrt((x - t_s2b.x)^2 + (y - t_s2b.y)^2); keep min_range < r < max_range (strict).
5. Transform the survivors to map: p_m = R_b2m * p_b + t_b2m. Keep their order.
6. Stack (scan history, oldest first, at most stack_max_frames entries):
   - if a previous stamp exists and this stamp < previous stamp: clear the history AND the cone map (a replay restart);
   - else if this stamp == previous stamp: remove the newest history entry (it gets replaced);
   - append (stamp, this scan's map points); if more than stack_max_frames entries, drop the oldest;
   - oldest_allowed = stamp - int(stack_window_sec * 1e9) (integer nanoseconds); while more than one entry remains and the oldest entry's stamp <= oldest_allowed, drop the oldest;
   - the stacked cloud is the concatenation of all history entries' points, oldest entry first, each in its own order. Index points 0..N-1 in this order.
7. Cluster in 2D (x, y only): if N < min_cluster_points, there are no clusters. Otherwise build the undirected graph linking every pair of points whose Euclidean distance is <= cluster_radius (inclusive), take its connected components (single points are components too), and discard components with fewer than min_cluster_points points. Order components by their smallest member index; inside a component, members are in increasing index order.
8. Cone check per component, in that order: reject if it has more than max_cluster_points points; reject if (max x - min x) > max_cluster_extent or (max y - min y) > max_cluster_extent. For each accepted component, the detection is the mean of its members' x and y (float64). Detections keep the component order.
9. Cone map update (map entries are [x, y, count], in insertion order; association radius = dedup_radius):
   - collect all (detection, entry) pairs with squared distance < dedup_radius^2 (strict);
   - visit them sorted by (squared distance, detection index, entry index) ascending; skip a pair if its detection or its entry is already matched; otherwise update the entry to the running average: x = (x*count + dx)/(count+1), y likewise, count += 1, and mark both matched;
   - append every unmatched detection, in detection order, as [dx, dy, 1].
10. Output for this scan: the detections and a snapshot of the whole cone map after the update.

## Output format (OUT_TXT)

For scan i (0-based) with D detections and M map entries:

    scan i D M
    d x y            (D lines, detection order)
    m x y count      (M lines, map order; count as an integer)

Print floats with enough precision (17 significant digits is safest). The checker accepts coordinates within 1e-6 m and requires identical counts and ordering.

## Datasets (read-only, at /data inside the container)

- `d1_real`: 503 real Livox Mid-360 scans (about 9.3k points each, 4.7M total), stationary sensor.
- `d2_moving_edges`: 244 scans: one recording driven along a synthetic path, plus edge cases (a repeated stamp, an empty scan, a 2-point scan, and a jump back in time that resets state).
- `params.txt`, and `expected/<dataset>.txt` (the reference output; you may read it to debug).
- The Python reference takes about 140 ms per real scan on this machine.

## Environment and workflow

- You work from Git Bash on a Windows machine. Your local work dir is `C:/Users/Gray/lhr-planning/2026-12-02-bakeoff/<lang>/` (lang = rust or cpp). Create and edit ALL your files there with your file tools. It is mirrored to `/work` in a Linux container on the shared server `hil` (Ubuntu 24.04 image with build-essential, cmake, ninja, git, curl, python3 + numpy/scipy, and the Rust stable toolchain; it has network access for crates.io / apt / official upstream repos; it is pinned to 8 CPU cores).
- Helper: `bash C:/Users/Gray/lhr-planning/2026-12-02-bakeoff/kit/bo.sh <lang> check` syncs your local dir to /work, then runs `/kit/check.sh`, which builds (via your build.sh), runs both datasets, compares, and logs the attempt. `bo.sh <lang> exec '<cmd>'` runs a non-build command in the container (e.g. `ls`, `apt-cache search`, `cargo search`, `apt-get install -y libfoo-dev` if you need a system package; if you install system packages, also add the install line to build.sh so it's reproducible).
- Rules: every build and every test run goes through `bo.sh <lang> check` (that is how attempts are counted; do not run cargo/cmake builds via exec). Edit files only locally (sync overwrites /work). Never call Python or reference.py from your program. Use only your assigned language for the implementation (build scripts in bash are fine). Libraries: anything from your language's normal official sources (crates.io for Rust; Ubuntu apt packages, header-only libraries or CMake FetchContent from official upstream repos for C++). Single-threaded only (no threads, no rayon/OpenMP), so the comparison is fair. Do not touch other containers or processes on hil. Do not use any external AI model tools.

## Phases

1. Correctness: get to ALL_PASS as directly as you can.
2. Performance: after the first ALL_PASS, optimize the single-threaded processing time for up to about 45 more minutes of work (stop earlier if gains flatten), keeping ALL_PASS on every attempt you keep. The organizer will re-measure the final build on an idle machine and on the car's Jetson Orin, so do not tune for anything but real speed.
3. Write `REPORT.md` in your local work dir: approach and data structures, libraries used and why, lines of code you wrote (excluding dependencies), number of check attempts and how many were build failures, wall-clock time from your start to first ALL_PASS (from the attempts log timestamps, plus your start time), first-pass and final process_ms, what was hard, and anything in this spec that was unclear.
