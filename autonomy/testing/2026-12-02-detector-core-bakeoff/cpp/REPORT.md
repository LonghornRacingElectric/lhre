# C++ bake-off report

(Written by the C++ bake-off agent; saved by the organizer because subagents cannot write report files.)

Start: 2026-12-02T07:54:51Z (from `date -u` before reading the spec).
First ALL_PASS: 2026-12-02T07:57:56Z, **3 min 05 s** after start, on the first check attempt.
Last check: 08:15:55Z (about 21 min total; about 18 min of performance work).

## Results

| | process_ms (d1 + d2) | d1_real | d2_moving_edges |
|---|---|---|---|
| First pass (attempt 1) | 5443.6 | 3666.2 | 1777.4 |
| Final (attempt 12) | 233.1 | 141.7 | 91.4 |

That is about 23x faster than the first pass. The Python reference is about 140 ms per real scan; the final build takes about 0.28 ms per d1 scan. In back-to-back reruns inside one process (warm caches), the same code ran in about 125 + 80 ms. The figures above are from the single cold run that check.sh measures.

Check attempts: **12**. Build failures: **0**. Test failures: **2** (attempts 7 and 8, one bug, explained below). The other 10 were ALL_PASS. Attempts 2 to 11 also contained temporary profiling and benchmark code. That code ran after the timed loop, so it did not affect PROCESS_NS, and it is gone from the final source.

## Approach and data structures

One file, `src/main.cpp`, C++17, compiled by `build.sh` with `g++ -O3 -ffp-contract=off`, plus `-march=native` when the compiler accepts it.

- **Input:** scans.txt is parsed with strtoll and strtod, and points.bin is read whole. All of this is outside the timed loop.
- **Filter (per scan):** each float32 is promoted to double, and the transforms use the same left-to-right expression order as the spec. The height band is tested branch-free in 64-point blocks into a bitmask, and only the set bits are visited (about 80% of points fail the band, in no predictable pattern). The range test compares `dx*dx+dy*dy` against precomputed thresholds: the largest double whose `sqrt` is `<= min_range`, and the largest whose `sqrt` is `< max_range`. Since `sqrt` is correctly rounded and monotonic, this gives exactly the same decisions as `sqrt(...) > min_range` and `< max_range`, without computing the sqrt. Only survivors are transformed to the map frame, and only x and y are kept.
- **Grid:** the cell side is `r/sqrt(2) * (1 - 1e-9)`, so any two points in the same cell are within r and therefore linked. Connectivity can then be computed between cells instead of between points; a pair of neighboring cells needs only one linking point pair, and neighbors lie in a 5x5 window. The grid is global (`floor(x / cell)`), so every frame agrees on cell coordinates.
- **Per-frame grouping (done once per frame, not once per stacked scan):** when a scan arrives, its points are grouped by cell into sub-cells (count, bounding box, coordinate sums), with points stored contiguously per sub-cell. A frame is reused by about 5 stacked scans, so this work is not repeated.
- **Stack:** a deque of frames handles the replay reset, the same-stamp replace, max frames and the time window exactly as in the reference. Retired frames go to a pool so their buffers keep their capacity (this alone cut the filter time about 3x by avoiding malloc and first-touch costs).
- **Clustering per scan:** the stacked frames' sub-cells are merged into stacked cells through a persistent dense grid of cell ids. Only touched entries are reset, so the grid is never cleared or prefix-summed as a whole. Stacked cells are numbered by first appearance in point-index order, so cell order equals the order of each cell's smallest point index. Cells are joined with union-find, always keeping the smaller cell number as root, so a root is its component's first cell and the roots, taken in number order, are the components in smallest-member order: no sort is needed. Neighbor pairs come from the forward half of the 5x5 window, with the adjacent ring processed first so most ring-2 pairs are already joined. A cell pair is accepted or rejected from its bounding boxes when possible. These box tests are exact: rounding is monotonic, so no point pair's computed distance can beat the box bound. Only otherwise are points compared, sub-cell by sub-cell, stopping at the first link. Occupied neighbors are gathered branch-free before processing.
- **Cone check and means:** component sums, counts and bounding boxes come from folding the cells into their roots. The mean is sum/count. The summation order differs from numpy's, and the effect is about 1e-14 m, far inside the 1e-6 tolerance.
- **Fallback:** if the stacked cloud's bounding box needs more than 2^23 grid cells, a point-level union-find over a coarsened grid (any cell side >= r is correct) handles it. It is never triggered on these datasets.
- **Cone map:** a direct port: all (detection, entry) pairs are collected and sorted by (d2, di, ci), then the greedy match and running average are applied. It is under 1% of the time.
- **Output:** `std::to_chars` shortest round-trip doubles, so the digits match Python's `repr`.

## Libraries

None beyond the C++17 standard library and GCC builtins (`__builtin_ctzll`). Nothing was installed. The problem is small and the hot path is custom (grid connectivity), so a KD-tree or graph library would only have been slower and added a dependency.

## Lines of code

`src/main.cpp`: 779 lines (737 non-blank, 694 non-blank non-comment). About 125 of those are the generic fallback path. `build.sh` is 13 lines and `run.sh` 3.

## Performance history (process_ms from the attempts log)

- Attempt 1, 5443.6: point-level union-find, with every point pair in cells of side r tested.
- Attempt 2, 336.7: grid with cell side r/sqrt(2), cell-level union-find, bounding-box shortcuts.
- Attempt 3, 359.4: profiling only (the machine's noise is about +/-5%).
- Attempt 4, 341.3: persistent grid with touched-only reset and cells numbered by first appearance; branch-free filter tried.
- Attempt 5, 346.3: A/B run showed the branch-free filter was 2x slower than early-out branches, so it was reverted.
- Attempt 6, 281.9: per-frame grouping cached across stacked scans.
- Attempts 7 and 8: TEST_FAIL (frame-pool bug, below).
- Attempt 9, 247.1: pool bug fixed; frame pool and cached root inside the neighbor loop kept.
- Attempt 10, 246.0: branch-free neighbor gather became the default (it cut linking time about 20%).
- Attempt 11, 244.4: bitmask height filter became the default (about 10% off the filter).
- Attempt 12, 233.1: final code with all profiling removed.

Tried and dropped because they gave no measurable gain: point-to-bbox pruning inside the sub-cell pair loop, and full path compression between the two link passes.

The final profile (warm, d1, per scan): filter about 48 us, per-frame grouping about 40 us, sub-cell merge about 40 us, neighbor linking about 105 us, folding about 8 us, cone map about 5 us. Linking is still the largest phase; its cost looks dominated by branch mispredictions (removing the empty-neighbor branch alone saved about 20%).

## What was hard

- Nothing in getting correctness; it passed on the first attempt. Most of the thought went into proving that the speed tricks cannot change any decision: the squared range thresholds, the r/sqrt(2) cell side with a 1e-9 margin, the exact bounding-box shortcuts, and keeping component order without a sort.
- The one bug came from the frame pool. A pooled frame that filtered down to zero points kept its previous scan's sub-cells, and the merge loop picked them up. It cost two failing attempts (7 and 8). I found it by running each new option in the same binary with it on and off and comparing detections, then fixed it by clearing sub-cells at the start of grouping.
- The Bash tool on this Windows machine choked on heredocs containing Python, so edits went through the file tools instead.

## Unclear points in the spec

- How exactly the reference's float64 transform is evaluated is not pinned down (numpy matmul may go through BLAS with FMA, in an unknown order). The 1e-6 tolerance covers coordinates, but a point exactly on a strict filter boundary could flip. I compiled with `-ffp-contract=off` so x86 and the Orin produce bit-identical results.
- The mean's summation order is unspecified. The tolerance makes it irrelevant, but an exact-match checker would care.
- Whether "the processing loop" includes snapshotting the cone map for output. The reference does it inside `process()`, so mine copies the snapshot inside the timed loop too.
- The spec does not say whether the stack-max-frames drop happens before the time-window drop. Both prune the oldest frames, so the order does not matter, but I followed the reference (the deque maxlen drop at append) to be safe.
