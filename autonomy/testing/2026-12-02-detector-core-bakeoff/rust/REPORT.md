# Bake-off report: Rust

(Written by the Rust bake-off agent; saved by the organizer because subagents cannot write report files.)

## Summary

| Item | Value |
| --- | --- |
| Start time | 2026-12-02T07:54:53Z |
| First ALL_PASS | 2026-12-02T07:59:17Z (attempt 1), 4 min 24 s after start |
| Last check attempt | 2026-12-02T08:18:37Z |
| Check attempts | 14, all ALL_PASS. 0 build failures, 0 test failures |
| First-pass process_ms | 7460.3 (d1 5118.7 + d2 2341.7) |
| Final process_ms | 296.2 (d1 182.2 + d2 114.0). The same code re-run at 08:18:37 measured 346.0 |
| Lines written | `src/main.rs` 626 lines (597 non-blank), plus `build.sh` 4, `run.sh` 2, `Cargo.toml` 13 |
| Libraries | none (Rust std only) |

The shared host is noisy: identical builds varied by about +/-15% between runs. That made single-run comparisons of small optimizations unreliable, and is why the last two attempts on the same code differ.

## Approach and data structures

Everything is std-only, in one file (`src/main.rs`).

- **Input.** `points.bin` is read into a `Vec<f32>`. `scans.txt` is parsed with `str::parse`, which is correctly rounded like Python's `float()`. Params go through a `HashMap` into a struct.
- **Transform and filters.** One fused loop per scan. It computes base_link z first and skips the point as soon as the height band fails, then x and y, the car box, the range test, and the map transform. Evaluation order is plain left-to-right multiply and add, with no FMA (Rust never contracts on its own).
  - The range test avoids a sqrt per point. Because sqrt is correctly rounded and monotone, `sqrt(d2) > min_range` is exactly `d2 > t`, where t is the largest double with `sqrt(t) <= min_range`. `sq_floor`/`sq_ceil` find t once by stepping ULPs, so the result is bit-identical to the reference's `sqrt(d2) > min_range`.
- **Stack.** A `VecDeque` of frames holding the stamp, the frame's map xy points (`Vec<[f64; 2]>`) and its bbox. Dropped frames' buffers are recycled. The replay-reset, same-stamp, maxlen and window rules mirror the reference line by line.
- **Clustering (the hot part).**
  - Grid cells have side `r/sqrt(2) * (1 - 1e-9)`. Any two points in the same cell are therefore strictly within r, so each cell is a clique and connectivity can be computed between cells instead of between points.
  - The grid is dense, sized from the stacked bbox, with a 2-cell empty border so neighbor probes need no bounds checks. A `HashMap` takes over if the extent would be huge.
  - Points are counting-sorted by cell, and each cell gets its own bbox.
  - Union-find over cells probes the 12 forward cells of the 5x5 neighborhood (reach is at most 2 cells). The 4 adjacent offsets go in a first pass, then parents are flattened, then the 8 far offsets go in a second pass. Most far pairs are already joined by then and cost one `find`.
  - Each unjoined cell pair is decided in three steps. If the bbox gap is greater than r, reject. If the bbox max extent is at most r, accept. Otherwise scan point pairs with early exit, pruning points whose distance to the other cell's bbox exceeds r. Floating-point rounding is monotone, so these bbox bounds hold for the reference's computed `dx*dx + dy*dy <= r*r` (the same squared comparison scipy's cKDTree uses). The shortcuts are exact, not approximate.
- **Component order.** Cell ids are handed out in order of each cell's first (smallest) point index, and union always keeps the smaller id as root. Walking roots in id order therefore gives exactly the reference's order by smallest member index.
- **Cone check.** Component size and extent come exactly from the per-cell counts and bboxes. Only accepted components need their points: one pass sums x and y in stacked index order (sequential summation), and the mean is sum / count.
- **Cone map.** All (detection, entry) pairs with d2 < r^2 are collected, sorted by (d2, detection, entry), and greedily matched with the same running-average arithmetic as the Python.
- **Timing and output.** The timed loop includes copying each scan's detections and the cone-map snapshot into flat output buffers, as the reference's loop does. Formatting and writing happen after the timer stops. Floats are printed with Rust's shortest round-trip format, equivalent to Python's `repr`.

## Libraries

None. A grid plus union-find specialized to this problem (clique cells, bbox-decided cell pairs) beats a generic kd-tree, so a crate would only have added build-time network access. The build runs `cargo build --release --offline` with `opt-level=3`, fat LTO, `codegen-units=1` and `panic=abort`. There is no `target-cpu=native`: it gave no clear gain, slowed one loop, and would tie the binary to the build machine.

## Performance work (per check attempt, total process_ms)

| Attempt | process_ms | Change |
| --- | --- | --- |
| 1 | 7460 | First version: cells of side r, point-level union-find, all point pairs in the 3x3 neighborhood. Correct, but quadratic in the dense stacked Livox cells |
| 2 | 488 | Clique cells of side r/sqrt(2), union-find over cells, bbox gap/extent tests |
| 3 | 438 | Component size and extent from cells; sums only for accepted components |
| 4-5 | 418, 369 | Profiling; squared range thresholds; reverted a branchless transform (slower, because most points fail the height band early) |
| 6 | 351 | Bordered grid, generic link pass, cell root reused per cell, parents flattened between passes |
| 7 | 326 | Cell bboxes computed in registers from the sorted arrays (they had been ~35 ms) |
| 8 | 329 | Tried `target-cpu=native`: no clear win, reverted |
| 9-10 | 334, 320 | Tried caching each frame's cells on an absolute grid and merging frame-cells per scan: a wash, because frames are sparse (~2 points per frame-cell), so the merge cost about as much as the per-point work it replaced. Reverted |
| 11 | 345 | Tried skipping far-offset probes with per-cell reach flags: no measurable gain, reverted |
| 12 | 296 | Profiling stripped: final code |
| 13 | 317 | Tried a branch-free height-band compaction pass: no gain, reverted |
| 14 | 346 | Final code re-run, to confirm the kept build |

Last profile (d1, ~185 ms in the instrumented build):

| Phase | ms |
| --- | --- |
| Transform | ~30 |
| Cell assign | ~37 |
| Counting sort | ~26 |
| Cell bboxes | ~11 |
| Cell union | ~60 |
| Component stats | ~14 |
| Cone map + snapshot | ~3 |

The d1 stacked cloud averages ~9.5k points in ~850 cells per scan. For scale, the Python reference takes ~140 ms per real scan, about 70 s for d1; this build takes ~0.36 ms per scan.

I stopped after about 19 of the allowed 45 minutes because the last four ideas gave nothing measurable through the noise. The remaining cost is spread fairly evenly over per-point passes and per-cell neighbor probes.

## What was hard

- The first, obviously correct version was 7.5 s. With 5 frames stacked from a stationary Livox, a cell of side r holds dozens of points, so per-cell pair loops go quadratic. The fix (clique cells and cell-level union-find) needed careful reasoning to stay exactly equivalent to the reference:
  - margins on the cell diagonal and the reach;
  - monotone rounding for the bbox bounds;
  - the sqrt-free range thresholds;
  - component ordering without per-point roots.
- Timing noise on the shared host (+/-15% for identical builds) made it hard to tell small gains from noise with one run per attempt.
- Per-frame caching looked like a clear 30% win on paper but measured as a wash, because of how sparse a single frame's cells are.

## Unclear points in the spec

- **Evaluation order of the transforms.** The spec says float64 but not the order of operations. The reference's `points @ R.T` goes through BLAS (OpenBLAS may use FMA and a different summation order). I used plain left-to-right multiply and add. Results only differ at 1 ULP, which never mattered here, but strict thresholds could in principle flip.
- **The cluster mean.** numpy's reductions may use pairwise summation. I summed sequentially in index order. Again 1e-16-level differences.
- **The distance comparison.** "Euclidean distance <= cluster_radius" could mean `sqrt(d2) <= r` or `d2 <= r*r`, which can differ at the boundary. scipy's `query_pairs` compares the squared distance to `r*r`, so I matched that.
- **What `PROCESS_NS` covers.** It was not stated whether copying each scan's output snapshot counts as processing. I counted it, as the reference's loop does, and excluded formatting and writing.
