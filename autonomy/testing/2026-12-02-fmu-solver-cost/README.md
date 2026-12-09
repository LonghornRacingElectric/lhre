---
campaign:
  question: >-
    Where does the FMU plant's solve time go: input jumps, CVODE's Jacobian,
    compile flags, the CPU?
  status: >-
    Commands that change every step make CVODE crawl (88 internal steps per 20
    ms step); holding them cuts the solve 4.3x, about half of it the jumps.
    The Jacobian is hard-coded dense in OpenModelica 1.27.1, compile flags
    change nothing, and half the CPU goes to one linear system. Same solver
    work on x86 and ARM; the solve is instruction-fetch bound
  table: simulator-validation
---
# FMU solver cost, 2026-12-02

## Question

The [hil speed test](../2026-12-02-fmu-speed-hil/README.md) found that the
FMU plant's solve is 177 of the 205 ms in each 20 ms gate step on hil, and
about 6x slower than on a Mac. Arjun's read (12/2, in
#vehicle-modeling-and-software) was that the pedal and steering inputs jump
every 20 ms, so the solver crawls through the motor torque lag and steering
filter in tiny steps (about 4x more work); that the exporter's Jacobian flag
does nothing because OpenModelica ignores it; and that unchecked compile
flags could explain the x86 against Mac gap. Which of that holds, and where
does the solve time go?

## Answer

- **The jumps make CVODE crawl, as Arjun said.** With new commands every
  step, as the gate sends them, CVODE takes about 88 internal steps and
  rejects about 8 per 20 ms step: 207 model evaluations, including 1.7
  rebuilds of its 49-state Jacobian. Holding the commands for good cut the
  solve from 198 to 46 ms per step, 4.3x, his estimate. About half of that
  is the jumps themselves: inside the same slalom, a step without a jump
  costs about 95 evaluations against 207. The rest is the maneuver.
- **The FMU's input interpolation cannot smooth them.** It declares
  `canInterpolateInputs`, but OpenModelica 1.27.1 applies input derivatives
  only at the edges of each integration interval, so CVODE still sees a held
  input. Passing a ramp matched the one-step-delayed commands to 1.9 mm and
  cost the same.
- **The Jacobian is fixed in OpenModelica's runtime.** Its CVODE always uses
  CVODE's own dense difference-quotient Jacobian, ignores any Jacobian flag
  with a warning, and marks the colored one "Not implemented yet!"
  ([below](#where-the-jacobian-comes-from)). Each rebuild costs 49 model
  evaluations, about 82 of the 207 per step, and the jumps drive how often
  it happens.
- **Compile flags are not the cause.** Every file already compiles at `-O3
  -DNDEBUG` (CMake Release, clang 14). Rebuilt as is, at `-O2` and at `-O3
  -march=native`, the FMU runs within 5% of the shipped one, run-to-run
  noise. Compiling for size (`-Os`) shrank the machine code only 4%, from
  23.0 to 22.1 MB, and ran 6 to 14% slower than the shipped build timed
  just before it.
- **x86 and ARM do the same work at the same speed.** hil and jet-sone take
  the same 88 CVODE steps, 206 evaluations and 38 reinits on the same 30 s
  drive, and jet-sone is 3% faster per step. So the Mac's 6.5x on the same
  course (27 against 177 ms) is speed per evaluation. jet-sone's counters
  point at instruction fetch: 47% of cycles stall in the front end and 10.4%
  of instruction-cache accesses miss, against 1.4% for data. The model is 23
  MB of machine code (from 84 MB of generated C), far more than the caches
  close to the core hold, and Apple's cores have 3 to 6 times larger
  instruction caches and a much larger L2. That is inferred, not measured on
  a Mac.
- **Half the CPU goes to one linear system.** On jet-sone, 55% of the run
  is linear system 101 (equation 19553), solved inside every model
  evaluation; evaluating its Jacobian column by column is 49%. Zero-crossing
  checks are 26%, CVODE's Jacobian 22%, nonlinear systems 15% (mostly
  OpenModelica's homotopy fallback), and Python about 10%. These overlap,
  since the Jacobian and the zero crossings run the same equations.

What that leaves, biggest first: linear system 101 and the zero-crossing
equations are model structure, upstream in BobLib. Smoothing the commands
inside the model (a rate limit or lag on the pedal and handwheel inputs)
could be worth up to about 2x but changes the plant, so it is a DYN call.
No compiler flag shrinks the code enough to matter, so beyond less model
code upstream, the remaining lever for the instruction-fetch bound is cores
with bigger caches.

## Results

### Input variants, hil

Six ways of feeding the same 30 s request to the FMU, all running at once on
hil (same load), on the counter build. Counts do not depend on load; wall
times compare only within this table.

| Variant | Steps with a jump | Wall ms per step | CVODE steps per step | Model evaluations per step | Jacobians per step | Error-test fails | Reinits |
| --- | --- | --- | --- | --- | --- | --- | --- |
| zoh | 1499/1499 | 198.0 | 88.51 | 207.0 | 1.677 | 11723 | 38 |
| zoh_lag | 1498/1499 | 199.0 | 88.31 | 206.1 | 1.679 | 11586 | 38 |
| foh | 0/1499 | 206.3 | 89.34 | 208.3 | 1.692 | 11707 | 38 |
| hold5 | 299/1499 | 128.5 | 56.08 | 128.3 | 1.099 | 4856 | 55 |
| hold25 | 59/1499 | 112.6 | 47.05 | 108.1 | 0.957 | 3205 | 207 |
| const | 249/1499 | 45.7 | 17.58 | 41.1 | 0.354 | 1435 | 6 |

- **zoh** is the gate: new commands each step, held over it. **zoh_lag**
  holds the previous step's. **foh** starts each step at the previous
  commands and passes the change as input derivatives. **hold5** and
  **hold25** send new commands every 5th and 25th step. **const** is zoh
  until 5 s, then the 5 s commands for good, which also ends the slalom.
- A jump is any input differing from the last step's at the start of a step;
  foh never jumps by that test, which is why it shows 0.
- Model evaluations are CVODE's right-hand side evaluations plus those its
  Jacobian rebuilds cost. Zero-crossing checks and the event iteration at
  the start of each step are not counted.

| Variant | Evaluations, steps with a jump | Evaluations, held steps | Wall ms, jump | Wall ms, held |
| --- | --- | --- | --- | --- |
| zoh_lag | 206.2 | 144.0 | 199.1 | 139.6 |
| hold5 | 267.9 | 93.6 | 254.3 | 97.2 |
| hold25 | 404.3 | 96.0 | 388.5 | 101.3 |
| const | 141.4 | 21.1 | 148.0 | 25.4 |

- Held steps in the slalom cost about 95 evaluations; zoh, which never
  holds, costs 207. That is the jumps' share: about 2.2x.
- A bigger jump costs more: 268 evaluations after 100 ms of change, 404 after
  0.5 s, and hold25's jumps set off far more events (207 reinits).
- const's held steps (21 evaluations) are a steady circle, so the drop from
  95 to 21 is the maneuver, not the jumps.

| foh against | Max position difference | Max yaw difference | Max wheel speed difference |
| --- | --- | --- | --- |
| zoh_lag | 1.885 mm | 2.22e-04 rad | 0.093 rad/s |
| zoh | 407.901 mm | 2.08e-02 rad | 0.554 rad/s |

foh drives like zoh_lag, the commands one step late, because the FMU applies
the ramp only at the ends of each integration interval. The small difference
comes from steps that an event splits.

### Builds, hil

zoh alone, 10 s, one build at a time, from the same sources inside the FMU.

| Build | Wall ms per step, mean | p50 | p95 | Against shipped |
| --- | --- | --- | --- | --- |
| shipped (as exported) | 160.8 | 176.9 | 229.3 | 1.00x |
| rel (rebuilt as is) | 166.4 | 182.9 | 238.6 | 0.97x |
| stats (rebuilt with counters) | 162.5 | 179.2 | 233.0 | 0.99x |
| o2 (`-O2 -DNDEBUG`) | 169.2 | 186.9 | 241.4 | 0.95x |
| native (`-O3 -march=native -DNDEBUG`) | 156.9 | 172.2 | 214.1 | 1.03x |

A follow-up ([`run_os.sh`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-02-fmu-solver-cost/run_os.sh))
compiled for size, then alternated the two builds so drift would show:

| Run | Machine code (text) | Wall ms per step, mean | p50 | p95 |
| --- | --- | --- | --- | --- |
| shipped, first | 22,972,921 bytes | 165.0 | 182.3 | 236.6 |
| os (`-Os -DNDEBUG`), first | 22,123,644 bytes | 187.7 | 206.2 | 267.4 |
| shipped, second | | 167.1 | 184.7 | 238.3 |
| os, second | | 177.5 | 195.5 | 250.5 |

### x86 against ARM

The same 30 s zoh drive on each machine's counter build, alone.

| Machine | CVODE steps per step | Model evaluations per step | Jacobians per step | Error-test fails | Reinits | Wall ms per step |
| --- | --- | --- | --- | --- | --- | --- |
| hil (Xeon E5-2650 v4, x86) | 88.51 | 207.0 | 1.677 | 11723 | 38 | 198.0 (with five other runs) |
| jet-sone (Orin, Cortex-A78AE) | 88.15 | 205.7 | 1.666 | 11805 | 38 | 189.0 |

Alone, on the 10 s drive and the FMU as built: hil 160.8 ms per step,
jet-sone 156.6. The Mac's 27 ms is from the
[`lhr_sim_fmu` README](../../ros2/src/lhr_sim_fmu/README.md) (11/28,
autocross seed 1 at 4 to 5 m/s); hil's 177 ms on the same course is from the
[hil speed test](../2026-12-02-fmu-speed-hil/README.md).

jet-sone's hardware counters over 6 s of the zoh drive
([`perfstat-jet-sone.csv`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-02-fmu-solver-cost/perfstat-jet-sone.csv)):

| Counter | Value |
| --- | --- |
| Instructions per cycle | 1.50 |
| Cycles stalled in the front end (instruction fetch) | 47.3% |
| Cycles stalled in the back end (data, execution) | 5.7% |
| L1 instruction cache misses | 10.4% of accesses |
| L1 data cache misses | 1.4% of accesses |
| Instruction TLB misses | 2.5 per 1,000 instructions |

### Where the time goes, jet-sone

`perf record` over 5 s of the zoh drive on the aarch64 FMU as built
([`profile-jet-sone.txt`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-02-fmu-solver-cost/profile-jet-sone.txt)).
Inclusive shares, so they overlap:

| Part | Share of samples |
| --- | --- |
| Inside the FMU's step (`fmi2DoStep`) | 89% |
| Model right-hand side (`functionODE`) | 60% |
| Linear system 101 (`eqFunction_19553`) | 55% |
| Its Jacobian, column by column (`JacLSJac101_column`) | 49% |
| Zero-crossing checks (`ZeroCrossingsEquations`) | 26% |
| CVODE's dense Jacobian (`cvLsDenseDQJac`) | 22% |
| Nonlinear systems (`solve_nonlinear_system`) | 15% |
| OpenModelica's homotopy fallback (`solveHomotopy`) | 12% |
| Python and fmpy | about 10% |

## Where the Jacobian comes from

BobLib's exporter runs OpenModelica with `--generateDynamicJacobian=none`
and `--fmiFlags=s:cvode`. That flag would not matter: in OpenModelica
1.27.1's `simulation/solver/cvode_solver.c` (shipped in the FMU's sources),
`cvodeGetConfig` warns "Ignoring user supplied flag" for any Jacobian flag
and sets `INTERNALNUMJAC` unconditionally, with `COLOREDNUMJAC` commented
out as not implemented. CVODE then builds a dense 49 by 49 Jacobian by
finite differences, one model evaluation per state. Changing that needs a
runtime patch like the ones the exporter already applies, or a newer
OpenModelica.

Two more facts from the same sources, both checked by the runs above:
`cvode_solver_fmi_step` reinitializes CVODE only after an event, not every
communication step; and `fmi2DoStep` sets the interpolated inputs before and
after each CVODE call, never inside it.

## Method

- [`solver_bench.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-02-fmu-solver-cost/solver_bench.py)
  drives `lhr_sim_fmu`'s `FmuPlant` (from the `1bda4219` workspace the hil
  gate used) without ROS or Gazebo: speed up to 6 m/s at 1.5 m/s², then a
  slalom of +-0.25 rad road-wheel angle every 3 s from 3 s. `FmuPlant` turns
  that into handwheel and pedal commands each 20 ms step as in the gate (a
  rate-limited handwheel and a P controller on the plant's own speed). The
  variants change only how the commands reach the FMU. Tolerance 1e-6, as
  shipped.
- [`stats_patch.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-02-fmu-solver-cost/stats_patch.py)
  adds per-call CVODE counters to the runtime sources inside the FMU, and
  [`rebuild_fmu.sh`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-02-fmu-solver-cost/rebuild_fmu.sh)
  rebuilds the binary from those sources the way BobLib's exporter does
  (its CMake project, clang, in the simulation image).
- [`run_hil.sh`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-02-fmu-solver-cost/run_hil.sh)
  builds the variants, runs the six input variants at once on the counter
  build, then times zoh on each build alone.
  [`run_jet.sh`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-02-fmu-solver-cost/run_jet.sh)
  does the counter run, timing and profile on jet-sone.
  [`report.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-02-fmu-solver-cost/report.py)
  makes the tables.

## Setup

- hil: 2x Xeon E5-2650 v4, Ubuntu, `lhr-autonomy-dev` for the harness,
  `lhre-simulation:hil-999dc84` (OpenModelica 1.27.1, clang 14, CMake 3.22)
  for builds. Nothing else ran.
- jet-sone: Jetson AGX Orin 64 GB, MAXN, clocks at stock
  ([`jetperf status`](../../ros2/src/lhr_jetson/README.md)), native ROS 2
  Jazzy, `lhre-simulation:local` for the aarch64 build, perf 6.8.12.
- FMUs from `make -C simulation fmu` at BobSim `999dc84`, BobLib `2935955`:
  x86 `c684cd352036`, aarch64 `4628ad6a`.

## Caveats

- One request, open loop. The gate's closed-loop commands differ in detail,
  and per-step cost depends on the maneuver: the harness's 161 ms per step
  alone is not the gate's 177 ms.
- const also ends the slalom, so its 4.3x mixes the jumps and the maneuver;
  the held steps inside hold5 and hold25 separate the two.
- Smoothing by splitting each step into smaller ones was not tried.
- The profile and hardware counters are from jet-sone only: hil does not let
  a regular user run `perf`. The solver work is identical on both, but the
  instruction-cache explanation for the Mac is inferred, not measured there.
- Times include Python and fmpy, about 10% of the run.

## Data

Per-step CSVs, CVODE counter CSVs, the rebuilt FMUs and their build logs are
on hil and jet-sone under `~/fmucost-data/` (jet-sone also has `perf.data`).
SharePoint upload pending.

## Files

- [`results.csv`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-02-fmu-solver-cost/results.csv): one row per input variant on hil (`report.py --csv`).
- [`results-jet-sone.csv`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-02-fmu-solver-cost/results-jet-sone.csv): the zoh row on jet-sone.
- [`timing.csv`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-02-fmu-solver-cost/timing.csv): the build timings on hil.
- [`perfstat-jet-sone.csv`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-02-fmu-solver-cost/perfstat-jet-sone.csv), [`profile-jet-sone.txt`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-02-fmu-solver-cost/profile-jet-sone.txt): jet-sone's counters and profile.
- [`log.md`](log.md): what ran when.
- `solver_bench.py`, `stats_patch.py`, `rebuild_fmu.sh`, `run_hil.sh`, `run_os.sh`, `run_jet.sh`, `report.py`: the scripts above.
