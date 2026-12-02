# Bake-off organizer notes

Both agents: same model (session default, Opus 5.5), same spec and kit, launched together at 07:54-07:55 UTC on 2 Dec 2026, separate hil containers (rust: cores 16-23, cpp: cores 24-31), single-threaded rule.

## C++ (verified against hil:~/bakeoff/cpp/attempts/attempts.log)
- Start 07:54:51Z. First ALL_PASS 07:57:56Z (3 min 05 s), attempt 1. Last check 08:15:55Z.
- 12 attempts: 0 build failures, 2 test failures (frame-pool bug), 10 ALL_PASS.
- process_ms d1+d2: first pass 5443.6, final 233.1 (d1 141.7 = 0.28 ms/scan; Python reference ~140 ms/scan, so ~500x).
- 779 lines (694 code), no libraries, g++ -O3 -ffp-contract=off -march=native. Build ~3 s.
- Agent usage (harness): 287,377 tokens, 88 tool uses, 1,369 s wall.

## Rust (verified against hil:~/bakeoff/rust/attempts/attempts.log)
- Start 07:54:53Z. First ALL_PASS 07:59:17Z (4 min 24 s), attempt 1. Last check 08:18:37Z.
- 14 attempts: 0 build failures, 0 test failures, all ALL_PASS.
- process_ms d1+d2 (agent's own single runs): first pass 7460.3, final 296.2 (re-run 346.0; +/-15% host noise).
- 626 lines (597 non-blank), no crates (std only), release + fat LTO + codegen-units=1 + panic=abort, no target-cpu=native. Build ~5.3 s.
- Agent usage (harness): 286,528 tokens, 82 tool uses, 1,514 s wall.

## Organizer re-measurement on hil (x86), 2 Dec 08:21 UTC
One fresh container pinned to a single idle core (44), final builds run alternately, 7 reps each, outputs re-checked (all PASS). Raw: hil:~/bakeoff/hil_remeasure.csv.

| Build | d1_real median (ms) | per real scan | d2 median (ms) |
| --- | --- | --- | --- |
| Rust | 172.5 (min 171.1) | 0.343 ms | 107.3 |
| C++ | 129.6 (min 129.3) | 0.258 ms | 87.7 |
| Python reference (8-core container, single run) | 70,122 | ~139 ms | 22,581 |

C++ is ~25% faster on d1 and ~18% on d2. Both are ~400-540x faster than the Python reference. Differences are partly algorithmic (C++ cached per-frame grouping across stacked scans, which the Rust agent tried and measured as a wash) and partly flags (C++ used -march=native, Rust chose not to use target-cpu=native).

## Dev-speed comparison (same model, same spec, same time)
| | Rust | C++ |
| --- | --- | --- |
| Time to first ALL_PASS | 4 min 24 s | 3 min 05 s |
| Attempts to first pass | 1 | 1 |
| Total attempts | 14 | 12 |
| Build failures | 0 | 0 |
| Test failures | 0 | 2 (one buffer-reuse bug during optimization) |
| Clean release build | ~5.3 s | ~3 s |
| Session wall time | 25.2 min | 22.8 min |
| Tokens | 286.5k | 287.4k |
| Lines | 626 | 779 |

## Organizer re-measurement on the Jetson AGX Orin (jet-sone), 2 Dec 09:58 UTC
Native builds on the Orin (g++ 13.3 with -march=native, Rust 1.100.1 release + fat LTO), MAXN, no jetson_clocks, pinned to core 6 with taskset, 7 alternating reps, all outputs re-verified (PASS). Python reference: one run per dataset, same core. Raw: jet-sone:~/bakeoff-orin/orin_maxn.csv.

| Build | d1_real median (ms) | per real scan | d2 median (ms) |
| --- | --- | --- | --- |
| Rust | 156.0 (min 154.6) | 0.310 ms | 100.3 |
| C++ | 134.7 (min 134.1) | 0.268 ms | 88.5 |
| Python reference | 54,085 | 107.5 ms | 18,873 |

On the Orin the gap narrows: C++ is ~14% faster on d1 and ~12% on d2. Both ports are ~350-400x faster than the Python core. The Python figure (107.5 ms per scan on one Orin core) matches the ~100 ms per tick measured for the live node on 11/29, which cross-checks the reference.

## Orin at 30 W (MODE_30W verified applied: cpus 0-7 @ 1.728 GHz), 2 Dec 12:15 UTC
Same method as the MAXN run (core 6, 7 alternating reps, all outputs PASS). Raw: jet-sone:~/bakeoff-orin/orin_30w.csv.

| Build | d1 per real scan, MAXN | d1 per real scan, 30 W | d2 median, 30 W (ms) |
| --- | --- | --- | --- |
| Rust | 0.310 ms | 0.392 ms | 123.7 |
| C++ | 0.268 ms | 0.340 ms | 109.0 |
| Python reference | 107.5 ms | 128.3 ms | 22,309 |

At 30 W everything slows by about 1.2-1.27x (CPU clock 2.2 -> 1.73 GHz). The ports stay ~380x faster than Python. At 30 W the live Python detector replayed at 1x real time processes only ~70% of 10 Hz scans (~107-110 ms CPU per tick, ~65% of one core).
