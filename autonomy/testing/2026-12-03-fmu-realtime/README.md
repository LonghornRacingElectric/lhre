---
campaign:
  question: >-
    What makes the FMU plant run at real time on x86 with no loss of fidelity?
  status: >-
    Two runtime edits in BobLib's exporter (LU reuse, Jacobian age 500) make
    it 3.25x faster within the solver's own error: 140.9 to 43.3 ms per 20 ms
    step, 0.46x real time. Tolerance 1e-5 gives 3.94x at a cost, so a person
    decides. The steering ramp buys no speed. BobLib #80 and #81 are slower
    with the same output
  table: simulator-validation
---
# FMU real time, 2026-12-03

## Question

The [hil speed test](../2026-12-02-fmu-speed-hil/README.md) found that the
gate's FMU plant runs at about 0.1x real time on hil. Of the 205 ms of wall
time in each 20 ms step, the FMU solve takes about 177 ms. The bench rig
needs the plant at real time or faster, because real hardware cannot wait
for it. The [solver cost test](../2026-12-02-fmu-solver-cost/README.md)
found where the solve time goes: command jumps every 20 ms, a dense
Jacobian, and one linear system of 20 unknowns that takes about half of the
CPU.

What makes `OrionFMI`, driven by `lhr_sim_fmu`'s `FmuPlant` at 20 ms steps,
run at real time on x86, with no loss of fidelity to the car? In
particular:

1. Is a ramp on the commands acceptable for what this sim does? Test this
   per channel. A slew-limited steering actuator moves continuously, but the
   VCU (vehicle control unit) and the inverter get stepped torque requests.
2. If a ramp is not acceptable, where must the speed come from: the
   multibody linear system, the CVODE runtime, the model, or the tolerance?
3. Do BobLib #80 and #81 make the FMU 1.4x and 2.7x slower with the same
   output, as reported?

## Answer

The plant does not reach real time at full fidelity with the changes
that this test found. Two edits to OpenModelica's runtime in BobLib's FMU
exporter make it 3.25x faster on x86, from 140.9 to 43.3 ms of CPU per
20 ms step. That is 0.46x real time, so the plant is still 2.2x too slow.
The edits change the pose, wheel speeds and acceleration only within the
solver's own error. These numbers cover the FMU plant only.

1. **No ramp for speed.** The steering carries 73% to 95% of the cost of
   the command jumps, and the pedals 5% to 27%. Only a ramp over the whole
   20 ms step makes the plant faster (1.8x for the steering, 2.5x for both
   channels by model evaluations), and it acts like 10 ms of extra delay:
   211 to 261 mm of pose error on the slalom. A causal steering ramp at
   the rate limit gives no speed. But where the rate limit binds, it is
   much more faithful than the gate's staircase: 0.064 mm against 119 mm
   on a 0.3 rad steering step. The pedals stay a zero-order hold.
2. **The speed comes from the runtime and the multibody linear system.**
   - LU reuse in the torn linear systems: 2.70x. It solves each system
     to rounding.
   - CVODE's Jacobian kept for up to 500 steps instead of 51: 1.21x to
     1.28x on top. CVODE's error test still sets the accuracy.
   - Tolerance 1e-5: 1.19x to 1.27x on top of both (3.94x in all), for
     about 10 times the reference's wheel speed and acceleration error. A
     human decision.
   - The model: a slower motor torque lag buys 1.01x to 1.02x. A 20 Hz
     steering filter buys 1.29x and adds 6.5 ms of steering lag. Neither
     is worth it.
3. **BobLib #80 and #81 are slower, with the same output, by more than
   reported.** #80 is 1.7x to 1.9x slower than #79 (reported 1.4x),
   because of 3,062 clutch state events in 30 s instead of 48. #81 is
   2.1x to 2.4x slower than #80, and 4.0x to 4.1x slower than #79
   (reported 2.7x), because its two large linear systems grow to 133 and
   145 unknowns. With BobLib#89's edits, #81 costs no more than #80, but
   #80 stays 2.0x slower than #79.

The two runtime edits are on a BobLib branch
([BobDyn/BobLib#89](https://github.com/BobDyn/BobLib/pull/89)). lhre gets them when
`FMU_BOBLIB_SHA` and BobSim's BobLib pin move to a commit with them.

If the ratio transfers to hil, the solve there takes about 54 ms instead
of 177 ms, and a gate step about 83 ms instead of 205 ms. A 21-run gate
then takes about 1.2 h instead of about 3 h. Gray should confirm this on
hil.

What is left for real time:

- After both edits, CVODE still takes about 88 steps and 133 model
  evaluations per 20 ms step. The command jumps cause about 60% of the
  evaluations, and only a ramp that delays the commands removes them.
- The [solver cost test](../2026-12-02-fmu-solver-cost/README.md) found
  26% of the CPU in the zero-crossing checks, before these edits. The
  edits do not touch that part, so it is the next place to look. We did
  not measure it.

## Results

### Headline

`campaign.sh final` compares the FMU as built with the FMUs that the BobLib
branch's two commits build. It ran on CPU 0 of the second CPU model (see
[Setup](#setup)) with nothing else on the machine, three interleaved runs
each, on the 30 s slalom. Accuracy is the difference from the FMU as
built at tolerance 1e-6. Real time is 20 ms divided by the CPU time per
step.

| Rank | Change | Where | Runs | CPU ms per step | Spread | Speedup | Real time | Pose vs ref | Wheel p99 vs ref | Accel p99 vs ref | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| - | FMU as built, tolerance 1e-6 | - | 3 | 140.9 | 4.2% | 1.00x | 0.14x | 0 | 0 | 0 | - |
| 1 | LU reuse in the torn linear systems | BobLib exporter | 3 | 52.2 | 5.7% | 2.70x | 0.38x | 0.16 mm | 0.0059 rad/s | 0.00046 m/s² | [BobLib#89](https://github.com/BobDyn/BobLib/pull/89) |
| 2 | Rank 1, and CVODE's Jacobian kept for up to 500 steps | BobLib exporter | 3 | 43.3 | 17% | 3.25x | 0.46x | 0.059 mm | 0.0027 rad/s | 0.00046 m/s² | [BobLib#89](https://github.com/BobDyn/BobLib/pull/89) |
| 3 | Rank 2, and tolerance 1e-5 | lhre `FmiSession` | 3 | 35.8 | 7.1% | 3.94x | 0.56x | 0.45 mm | 0.127 rad/s | 0.010 m/s² | Human decision |

- The reference itself is 0.062 mm, 0.014 rad/s and 0.0012 m/s² from the
  1e-7 truth. Ranks 1 and 2 stay below that for wheel speed and
  acceleration. Their pose differences are rounding noise (see
  [Caveats](#caveats)). Rank 3 adds about 10 times the reference's wheel
  speed and acceleration error.
- The same phase ran once more on CPU 0 of the first CPU model, while
  three other lanes ran (`final-loaded/`): 158.5, 58.4, 47.3 and 37.1 ms
  per step, or 2.71x, 3.35x and 4.27x. The ratios agree within the noise
  across the two CPU models.
- The rank 2 runs spread 17% (39.6, 43.2 and 47.0 ms). The other variants
  in the same passes did not drift the same way. We do not know why.
- Rank 2 alone is 1.28x on top of rank 1 in the Jacobian age sweep, and
  1.21x here. Rank 3 is 1.21x on top of rank 2.

These were measured and are not recommended:

| Change | Where | Speedup | Pose vs ref | Why not |
| --- | --- | --- | --- | --- |
| Causal steering ramp at the rate limit | lhre `FmuPlant` and a runtime edit | 0.95x | 11.2 mm on the slalom | No speed. It is more faithful on a steering step (0.064 mm against 119 mm from the 1 ms reference), so it is a fidelity decision. |
| Ramp over the whole step, steering or both channels | lhre `FmuPlant` and a runtime edit | 1.8x to 2.5x by evaluations | 211 to 261 mm | It acts like 10 ms of command delay. |
| Steering filter at 20 Hz instead of 50 Hz | model | 1.29x by evaluations | 166 mm | Physics: it adds 6.5 ms of steering lag. |
| Motor torque lag of 5 or 10 ms instead of 2 ms | model | 1.01x to 1.02x by evaluations | 15 to 41 mm | Physics, and it buys nothing. |
| CVODE restart at each input change | runtime | 0.87x on top of rank 2 | 0.060 mm | Each restart throws the Jacobian away. |
| Stability limit detection, maximum order 3 | runtime | 0.97x, 0.67x | 0.016 mm, 0.074 mm | No gain. |

### Per-channel jump cost

Each row changes only how the commands reach the FMU. Model evaluations
and CVODE steps per 20 ms step do not depend on the CPU. CPU time is from
one CPU for the rows marked so. The ramps that span the whole step and the
causal steering ramp need the lab runtime switch `LHR_INPUT_RAMP`, because
the stock runtime applies input derivatives only at the ends of each CVODE
call ([solver cost test](../2026-12-02-fmu-solver-cost/README.md)).

| Feed | Steering | Pedals | Runs | Evaluations per step | CVODE steps | Error-test fails | Jacobians | CPU ms (one CPU) | Pose vs ref | Wheel p99 vs ref | Accel p99 vs ref |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `zoh` (as the gate) | step | step | 3 | 208.1 | 89.1 | 7.8 | 1.70 | 161.6 | 0 | 0 | 0 |
| `steer_ramp` | ramp at the rate limit, then hold | step | 2 | 228.1 | 100.1 | 6.9 | 1.91 | 169.5 | 11.2 mm | 0.053 rad/s | 0.0054 m/s² |
| `steer_fine` | the same ramp as 1 ms steps | step | 1 | 326.8 | 141.2 | 9.9 | 2.76 | 310.5 | 10.6 mm | 0.054 rad/s | 0.0054 m/s² |
| `pedal_foh` | step | ramp over the whole step | 2 | 201.8 | 86.5 | 7.6 | 1.64 | 145.4 | 50.7 mm | 0.082 rad/s | 0.037 m/s² |
| `steer_foh` | ramp over the whole step | step | 2 | 117.3 | 49.8 | 3.9 | 0.97 | (other CPU) | 261 mm | 0.37 rad/s | 0.16 m/s² |
| `both_foh` | ramp over the whole step | ramp over the whole step | 2 | 84.3 | 36.1 | 2.5 | 0.71 | 61.9 | 211 mm | 0.37 rad/s | 0.17 m/s² |
| `steer_lag` | step, 20 ms late | step | 1 | 207.4 | 88.7 | 7.8 | 1.68 | 156.9 | 508 mm | 0.19 rad/s | 0.31 m/s² |

The jump cost is the difference between `zoh` and `both_foh`: 123.8
evaluations per step, 60% of the total. The two channels do not add up,
so the split depends on which channel goes first:

- Ramp the steering first (`zoh` to `steer_foh`): 90.8 evaluations, 73% of
  the jump cost. Then the pedals (`steer_foh` to `both_foh`): 33.0, 27%.
- Ramp the pedals first (`zoh` to `pedal_foh`): 6.3 evaluations, 5%. Then
  the steering (`pedal_foh` to `both_foh`): 117.5, 95%.

So the steering carries 73% to 95% of the jump cost, and the pedals 5% to
27%. That matches the error dominance: the steering filter limits 59% of
the CVODE steps, the motor lag 4%.

The causal steering ramp is more faithful than the staircase, but it is
not faster:

- Against `steer_fine`, its reference, `steer_ramp` differs by 0.63 mm in
  pose, 0.018 rad/s in wheel speed p99 and 0.0024 m/s² in acceleration p99.
  The gate's staircase (`zoh`) differs by 10.6 mm, 0.054 rad/s and
  0.0054 m/s².
- At the slalom's peak steering rate (0.52 rad/s at the road wheel), the
  ramp reaches the new angle in about 1 ms of the 20 ms step. The kink
  where it stops is a second corner for CVODE, so it takes 100.1 steps per
  20 ms step against 89.1, and 169.5 against 161.6 ms of CPU (0.95x).

Where the rate limit binds, the ramp is much more faithful, at the same
cost. The `brake` request (`PROFILE=brake SECONDS_SIM=12`, `campaign.sh
stepsteer`) asks for a road-wheel step of 0.3 rad at 5 s and back at 7 s,
at up to 8 m/s, then a brake to 2 m/s at 8 s. The rate limit spreads each
step over 30 ms. Differences from `steer_fine`, from 5 s to 7.5 s, on CPU 0:

| Feed | Runs | CPU ms per step | Pose | Wheel p99 | Accel p99 |
| --- | --- | --- | --- | --- | --- |
| `zoh` | 2 | 94.4 | 119 mm | 5.2 rad/s | 2.7 m/s² |
| `steer_ramp` | 2 | 93.4 | 0.064 mm | 0.0080 rad/s | 0.092 m/s² |
| `steer_fine` | 1 | 188.4 | 0 | 0 | 0 |

The staircase sends the first 0.2 rad of the step at once, and the 50 Hz
filter moves the road wheel there in a few milliseconds, much faster than
the rate limit. The tire slip in the turn-in changes, and the wheel speeds
differ by up to 7.7 rad/s. Before 5 s, all three feeds agree to 0.062 mm.
Over the whole 12 s, the staircase ends 122 mm from `steer_fine` and the
ramp 0.115 mm. So the ramp is a fidelity fix for steering steps, not a
speedup. It needs the runtime edit that applies input derivatives inside a
CVODE call, which the BobLib branch does not have, and the 10 rad/s rate
limit is ASSUMED. That makes it a human decision.

The ramps over the whole step are the only ones that are faster: 1.8x for
the steering and 2.5x for both channels, by evaluations. But they delay
each command by 10 ms on average, a delay that the car does not have. They
move the pose by 211 to 261 mm, about half of the 508 mm that a whole
20 ms steering delay (`steer_lag`) gives. The pedal ramp alone buys 1.03x
for 50.7 mm.

### Which states limit the step

`errdom_report.py` on a 30 s run at tolerance 1e-6 with `LHR_ERRDOM`. That
switch steps CVODE one internal step at a time (`CV_ONE_STEP`) to the same
stop times. It gives the same 89.1 CVODE steps and 208.1 evaluations per
20 ms step as the reference, and the same trajectory to the last bit. For
each accepted step, the state with the largest weighted local error is the
one that sets the next step size.

| Group | Steps it limits | Share | Share of the steps in the first 2 ms after a command |
| --- | --- | --- | --- |
| Steering filter (`driverEnvironment.steeringPosition.w`) | 78,592 | 59% | 43% |
| Rear upright joints (`rrAxleDW.*WishboneUprightLoop.lowerJoint_i.w`) | 46,926 | 35% | 52% |
| Motor torque lag (`motor.motor.tau_act`) | 5,485 | 4% | 5% |
| All other states | 2,677 | 2% | 0% |

- Half of all CVODE steps (66,366 of 133,680) start in the first 2 ms of a
  20 ms command step. That is the jump cost.
- The 50 Hz steering filter limits most of the steps through the whole
  20 ms, not only just after a jump. Its transient after each handwheel
  step lasts about as long as the step.
- The rear upright joints take the smallest steps (median 3.5e-5 s), mostly
  just after a jump.
- The motor torque lag limits 4% of the steps over the 30 s drive. In the
  first 8 s, while the speed builds and the pedals move most, it limits
  17%.
- The three states have nominal value 1 (rad/s or N·m), so their absolute
  tolerance is 1e-6 in those units. Only the motor torque has a nominal
  value far below its working size (1 N·m against tens of N·m). That makes
  its absolute tolerance tight only near zero torque. A larger nominal
  value could save at most a few percent. We did not test it.

So the input path is the lever for the jump cost, and the steering channel
most of all. The [per-channel split](#per-channel-jump-cost) measures it.

### LU reuse in the torn linear systems

Three torn linear systems of two or more unknowns run in every model
evaluation: equation 19553 (20 unknowns, the multibody acceleration solve)
and equations 14201 and 16274 (4 unknowns each). Each is called 451,317
times in the 30 s drive, about 301 times per 20 ms step. The stock runtime
evaluates each matrix column by column and factors it again at every call:
21 residual evaluations for equation 19553. The trace (`LHR_LS_TRACE`) of
the policy that the BobLib branch uses:

| System | Unknowns | Reuse tries | Converged | Mean passes | Fallbacks to a fresh solve |
| --- | --- | --- | --- | --- | --- |
| 19553 | 20 | 451,316 | 441,792 (97.9%) | 4.1 | 9,524 (2.1%) |
| 14201 | 4 | 451,316 | 451,316 (100%) | 2.8 | 0 |
| 16274 | 4 | 451,316 | 451,316 (100%) | 2.5 | 0 |

A reuse costs its passes plus one residual check, about 5 residual
evaluations for equation 19553 against 21. Of its 9,524 fallbacks, 9,337
stopped improving at less than 1e-10 times the largest unknown, between the
1e-12 acceptance and rounding. The 52 single-unknown systems keep the
fresh solve. Their Jacobian is one column, so reuse saves nothing. In an
8 s run with reuse on every system, they caused 248,911 of the 248,913
stalls, at the same CPU time (65 ms against 63 to 65 ms per step).

When to factor afresh, one 30 s run each on one CPU (lab build 3, trace on):

| Factor afresh after | CPU ms per step | Pose vs ref | Wheel p99 vs ref | Accel p99 vs ref |
| --- | --- | --- | --- | --- |
| a refinement of more than 3 passes | 79.4 | 0.12 mm | 0.0052 rad/s | 0.00050 m/s² |
| more than 4 passes | 65.3 | 0.12 mm | 0.0026 rad/s | 0.00051 m/s² |
| more than 5 passes | 58.5 | 0.076 mm | 0.0058 rad/s | 0.00038 m/s² |
| a fallback only (the BobLib branch) | 55.5 | 0.16 mm | 0.0059 rad/s | 0.00046 m/s² |

### CVODE settings

These runs use lab build 3 with the BobLib branch's LU reuse
(`LHR_LS_REUSE=1 LHR_LS_MINSIZE=2 LHR_LS_STALE=8`), at tolerance 1e-6.
They keep CVODE's error control, so they change the result only within the
solver's error.

Jacobian age (`campaign.sh jac`, CPU 0, two interleaved passes):

| Jacobian age (CVODE steps) | Runs | CPU ms per step | Spread | Speedup | Evaluations per step | Jacobians per step | Newton iterations per CVODE step | Pose vs ref | Wheel p99 vs ref | Accel p99 vs ref |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 51 (CVODE's default) | 2 | 60.1 | 5.8% | 1.00x | 207.1 | 1.68 | 1.40 | 0.16 mm | 0.0059 rad/s | 0.00046 m/s² |
| 100 | 2 | 57.5 | 10.6% | 1.05x | 169.9 | 0.91 | 1.40 | 0.095 mm | 0.0032 rad/s | 0.00055 m/s² |
| 200 | 2 | 49.8 | 3.7% | 1.21x | 147.1 | 0.47 | 1.39 | 0.028 mm | 0.0029 rad/s | 0.00028 m/s² |
| 500 (the BobLib branch) | 2 | 47.1 | 5.6% | 1.28x | 133.1 | 0.21 | 1.39 | 0.059 mm | 0.0027 rad/s | 0.00046 m/s² |
| 1000 | 2 | 49.8 | 12.2% | 1.21x | 126.9 | 0.11 | 1.39 | 0.077 mm | 0.0042 rad/s | 0.00039 m/s² |

- CVODE builds a new Jacobian when Newton's iteration fails to converge,
  and otherwise every 51 steps by default. The FMU builds it by finite
  differences, at 49 evaluations, one for each state. At about 89 CVODE
  steps per 20 ms step, the 51-step limit causes nearly all of the 1.68
  rebuilds per step.
- With an older Jacobian, Newton's iteration needs the same 1.39 to 1.40
  iterations per CVODE step, and fails to converge less often (0.021 to
  0.005 times per 20 ms step). The error test, not the Jacobian, sets the
  accuracy. All five rows are within the noise of the reference.
- 500 and 1000 are equal within the noise. The BobLib branch uses 500. It
  saves 92% of the evaluations that 1000 saves, and it still builds a new
  Jacobian at least every 500 steps, about every 0.11 s of simulated time.

Other CVODE settings (`campaign.sh solver`, CPU 2, two passes). The
second pass ran while three other lanes ran, and every run in it was about
22% slower. So the table gives the speedup within each pass:

| Setting | Runs | Evaluations per step | CVODE steps | Speedup, pass 1 | Speedup, pass 2 |
| --- | --- | --- | --- | --- | --- |
| LU reuse, Jacobian age 51 (the base) | 3 | 207.1 | 88.8 | 1.00x (48.5 ms) | 1.00x (60.2 ms) |
| Stability limit detection (`LHR_STALD=1`) | 2 | 208.6 | 89.2 | 0.97x | 0.98x |
| Maximum order 3 (`LHR_MAXORD=3`) | 2 | 296.2 | 140.8 | 0.67x | 0.68x |
| Jacobian age 200 (`LHR_JACFREQ=200`) | 2 | 147.1 | 88.8 | 1.18x | 1.15x |

- Stability limit detection gives nothing. BDF's stability limit is not
  what limits the step here.
- A maximum order of 3 takes 58% more CVODE steps. The high orders do the
  work on this model.

A CVODE restart when an input changes (`LHR_REINIT_INPUT`) helps the stock
runtime, but not the BobLib branch:

| Variant | CPU | Runs | CPU ms per step | Speedup | Evaluations per step | Jacobians per step | Error-test fails per step | Pose vs truth | Wheel p99 vs truth | Accel p99 vs truth |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Stock runtime | 1 | 3 | 161.6 | 1.00x | 208.1 | 1.70 | 7.78 | 0.062 mm | 0.014 rad/s | 0.0012 m/s² |
| Stock runtime, restart | 1 | 2 | 145.4 | 1.11x | 210.0 | 2.05 | 2.52 | 0.028 mm | 0.0076 rad/s | 0.00052 m/s² |
| LU reuse, Jacobian age 500 | 0 | 2 | 47.1 | 1.00x | 133.1 | 0.21 | 7.61 | 0.026 mm | 0.015 rad/s | 0.00082 m/s² |
| LU reuse, Jacobian age 500, restart | 0 | 2 | 54.0 | 0.87x | 167.4 | 1.08 | 2.48 | 0.031 mm | 0.0075 rad/s | 0.00054 m/s² |

- A restart starts CVODE again at order 1 from the new input. That removes
  most of the error-test failures after a jump. It about halves the wheel
  speed and acceleration error against the 1e-7 truth. Without the
  restart, that error is already about ten times smaller than what
  tolerance 1e-5 adds.
- A restart also throws the Jacobian away. With the Jacobian age of 500, a
  restart at every 20 ms step makes CVODE build 1.08 Jacobians per step
  instead of 0.21. That costs more than the restart saves.
- So the BobLib branch does not restart CVODE. BobLib's other exporter,
  `Tools/export_fmu.py`, has `restart_cvode_on_input_change`. This result
  says not to bring it into the exporter that lhre uses.

### Tolerance

Tolerance 1e-5 against 1e-6 on the stock runtime, 2 runs each on one CPU:
118.2 against 161.6 ms of CPU per step (1.37x, spread 9%). Model evaluations
fall from 208.1 to 158.4 per step. Pose moves 0.22 mm, wheel speed p99
0.147 rad/s and acceleration p99 0.011 m/s². That is about 10 times the
reference's own error against the 1e-7 truth for wheel speed and
acceleration (0.014 rad/s and 0.0012 m/s²). #364 measured 0.1 mm and
0.16 rad/s on a 16 s drive. The wheel speed difference here is similar.
The pose difference is about twice as large, on a drive about twice as
long.

On top of the BobLib branch, tolerance 1e-5 gives 1.21x in the final phase
(35.8 against 43.3 ms, 3.94x in all) and 1.19x in the Jacobian age runs
(39.6 against 47.1 ms). It costs the same accuracy there: 0.45 mm,
0.127 rad/s and 0.010 m/s² from the FMU as built at 1e-6. Arjun closed
#364 to find the root causes of the slow solve first. This test found
them, and 1e-5 stays a human decision.

### Physics proposals

These change the plant, so they need sign-off from Robert Horvath or
Arjun. Each sets a run-time parameter of the FMU as built (`--set`), so no
rebuild is needed. They ran on another CPU than the reference, so the
speedup here is the ratio of model evaluations. For the stock model, that
ratio tracks the CPU time: tolerance 1e-5 gave 1.31x by evaluations and
1.37x by CPU time on one CPU.

| Proposal | Runs | Evaluations per step | Speedup | Pose vs ref | Wheel p99 vs ref | Accel p99 vs ref |
| --- | --- | --- | --- | --- | --- | --- |
| As built (2 ms torque lag, 50 Hz steering filter) | 3 | 208.1 | 1.00x | 0 | 0 | 0 |
| Motor torque lag 5 ms (`pVehicle.motor.tau_tau`) | 2 | 205.4 | 1.01x | 15 mm | 0.068 rad/s | 0.035 m/s² |
| Motor torque lag 10 ms | 2 | 204.6 | 1.02x | 40.5 mm | 0.089 rad/s | 0.050 m/s² |
| Steering filter 20 Hz (`steeringFilterFrequency`) | 2 | 161.5 | 1.29x | 166 mm | 0.27 rad/s | 0.091 m/s² |

A slower torque lag buys nothing: the motor lag limits only 4% of the CVODE
steps. A 20 Hz steering filter buys 1.29x. The filter is numerical
smoothing for the multibody position input (the docs in
`PartialVehicleFMI.mo`), not an actuator model, so its frequency is not a
property of the car. But it is the Modelica Standard Library's Bessel
position filter, and its delay at low frequency is 1.3617 / (2π f): 4.3 ms
at 50 Hz and 10.8 ms at 20 Hz. So 20 Hz adds 6.5 ms of steering lag that
the car does not have, and the pose moves 166 mm. We do not recommend
either change.

### BobLib #79, #80 and #81

The report: BobLib #80 makes the FMU 1.4x slower and #81 2.7x slower,
with the same output. The three PRs stack:

- [BobLib #79](https://github.com/BobDyn/BobLib/pull/79) adds tabular
  wheel-bearing compliance.
- [BobLib #80](https://github.com/BobDyn/BobLib/pull/80), on top of #79,
  keeps the differential's capacity continuous and adds clutch friction
  events.
- [BobLib #81](https://github.com/BobDyn/BobLib/pull/81), on top of #80,
  forms the rigid-link constraints from relative positions.

`stack.sh export` exported BobLib's own `VehicleFMI` at each head with
BobLib's exporter, in 18 to 25 min each. `stack.sh replay` replayed the
commands of one reference run into each, open loop, at tolerance 1e-6.
`stack.sh events` counted the state events on the same drive. Differences
are from #79.

CPU time per 20 ms step. Each cell is one run, or the mean of two
interleaved runs. Ratios are against #79 in the same column:

| FMU | First CPU model, CPU 2 | First CPU model, CPU 1 | Second CPU model, CPU 1 | Second CPU model, CPU 2, with BobLib#89's edits |
| --- | --- | --- | --- | --- |
| #79 | 163.0 ms | 159.1 ms (164.7, 153.5) | 151.7 ms (146.5, 156.8) | 45.1 ms (45.9, 44.3) |
| #80 | 281.2 ms (1.73x) | 298.8 ms (1.88x) | 255.5 ms (1.68x) (249.9, 261.0) | 92.0 ms (2.04x) (93.1, 90.9) |
| #81 | - | 635.4 ms (3.99x) | 623.5 ms (4.11x) (622.7, 624.2) | 91.7 ms (2.03x) (88.4, 94.9) |

- The last column is `stack.sh export` and `stack.sh replay` with
  `EDITS="65ee0f3 60f9437"`: each head with the two commits of
  [BobLib#89](https://github.com/BobDyn/BobLib/pull/89) on top. Two
  earlier runs of #81 with the edits on the same CPU, while the #81 replay
  in the third column ran, took 93.2 and 90.2 ms.
- Other lanes ran on the other CPUs during every column. So compare the
  ratios within a column, not the times across columns.
- Output: #80 is within 2.9e-5 m/s of vehicle speed and 5.6e-5 rad/s of
  yaw rate of #79 over the drive, and #81 within 2.8e-5 m/s and
  5.5e-5 rad/s. Each FMU with the edits is within 6.8e-5 m/s and
  2.9e-5 rad/s of the same FMU as exported.

What changes between the heads (`stack.sh events`, and the generated
`VehicleFMI_03lsy.c` in each FMU):

| FMU | Event indicators | State events in 30 s | Event updates in 30 s | Linear systems | Largest two (unknowns) |
| --- | --- | --- | --- | --- | --- |
| #79 | 15 | 48 | 1,548 | 67 | 19, 20 |
| #80 | 23 | 3,062 | 4,562 | 67 | 19, 20 |
| #81 | 23 | 3,062 | 4,562 | 69 | 133, 145 |

- **#80 is slower, with the same output.** It is 1.68x to 1.88x slower
  than #79, not 1.4x. It adds 8 event indicators for the differential's
  clutch. On this drive, CVODE locates 3,062 state events in 30 s instead
  of 48, and each costs a root search and an event update.
- **#81 is slower, with the same output.** It is 2.13x to 2.44x slower
  than #80 and 3.99x to 4.11x slower than #79. The report said 2.7x, and
  we do not know against which head. #81 adds no events. It grows the two
  large linear systems of the multibody model from 19 and 20 to 133 and
  145 unknowns. The stock runtime builds each matrix column by column and
  factors it again at every call, so their cost grows with their size.
- **With BobLib#89's edits, #81 costs no more than #80**: 91.7 against
  92.0 ms. The LU reuse removes the cost of the larger systems. #80's
  events still cost 2.04x against #79. On the second CPU model, the edits
  make #79 3.4x faster, #80 2.8x and #81 6.8x (as exported on CPU 1, with
  the edits on CPU 2).

The reported 1.4x and 2.7x come from another run. We do not know its CPU
or method. The results are on [#80](https://github.com/BobDyn/BobLib/pull/80) and [#81](https://github.com/BobDyn/BobLib/pull/81) for
Robert.

## Method

- [`realtime_bench.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-03-fmu-realtime/realtime_bench.py)
  drives `lhr_sim_fmu`'s `FmuPlant` without ROS or Gazebo, with the request
  of the [solver cost test](../2026-12-02-fmu-solver-cost/README.md):
  speed up to 6 m/s at 1.5 m/s², then a slalom of ±0.25 rad road-wheel
  angle with a 3 s period from 3 s, for 30 s (1,500 steps of 20 ms).
  `FmuPlant` turns the request into handwheel and pedal commands as in the
  gate, with the road-wheel rate limit of 10 rad/s from `vehicle.yaml`. The
  feed changes only how those commands reach the FMU. The feeds of this
  test replace `FmiSession.step`. The `held` and `ramp` feeds, added on
  2026-12-22, keep the shipped step and time it, with `FmuPlant`'s pedal
  holds ([input ramp](../../ros2/src/lhr_sim_fmu/README.md#input-ramp)).
  `--set` changes an FMU parameter before initialization, for the physics
  proposals.
- [`lab_patch.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-03-fmu-realtime/lab_patch.py)
  adds switches to the OpenModelica runtime sources inside the FMU. With no
  switch set, the lab build drives bitwise like the FMU as built. The
  switches are:
  - CVODE counters.
  - Input derivatives applied inside each CVODE call (`LHR_INPUT_RAMP`).
  - A CVODE restart when an input changes (`LHR_REINIT_INPUT`).
  - LU reuse for torn linear systems (`LHR_LS_REUSE` and its tuning knobs)
    and a per-system trace (`LHR_LS_TRACE`).
  - CVODE settings: Jacobian age, stability limit detection, maximum order
    (`LHR_JACFREQ`, `LHR_STALD`, `LHR_MAXORD`).
  - A record of the state with the largest weighted local error at each
    CVODE step (`LHR_ERRDOM`).
- [`exporter_patch.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-03-fmu-realtime/exporter_patch.py)
  adds the source edits of a BobLib exporter branch to the FMU's sources.
  The rebuild is then the FMU that the branch exports, without the
  OpenModelica translation.
- [`run.sh`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-03-fmu-realtime/run.sh)
  rebuilds with the solver cost test's
  [`rebuild_fmu.sh`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-02-fmu-solver-cost/rebuild_fmu.sh)
  and runs each bench alone on one pinned CPU in a container with no
  network. Every Python step runs in an image, so the study needs Docker
  and make only.
  [`campaign.sh`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-03-fmu-realtime/campaign.sh)
  holds the runs by phase. Repeats are interleaved, so drift lands on each
  variant alike.
- [`report.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-03-fmu-realtime/report.py)
  makes the tables. Accuracy is the difference from the reference run
  (zero-order hold, tolerance 1e-6, as built) over the whole drive: the
  largest rear-axle position and yaw difference, and the 99th percentile of
  the wheel speed and IMU acceleration differences over every step and
  component. The truth run is the same at tolerance 1e-7. It shows how far
  the reference itself is from a tighter solve.
  [`errdom_report.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-03-fmu-realtime/errdom_report.py)
  counts the states that limit the step size.
- [`stack.sh`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-03-fmu-realtime/stack.sh),
  [`stack_replay.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-03-fmu-realtime/stack_replay.py)
  [`stack_report.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-03-fmu-realtime/stack_report.py)
  and [`stack_events.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-03-fmu-realtime/stack_events.py)
  export BobLib's own `VehicleFMI` at the heads of BobLib #79, #80 and #81
  with BobLib's exporter, replay the commands of one reference run into
  each, open loop, at tolerance 1e-6, and count the state events.

## Setup

- Cloud x86 VM, 4 vCPUs, one thread per core. Until 00:46 UTC on 4 Dec,
  the CPU was an Intel Xeon @ 2.10 GHz (family 6, model 207). A container
  restart then moved the VM to an Intel Xeon @ 2.30 GHz (family 6,
  model 173). The quiet `final` phase, the last two replay passes of the
  BobLib stack and its runs with BobLib#89's edits ran on the second CPU
  model. All other runs ran on the first. Neither is hil (2x Xeon
  E5-2650 v4). The ratios are the result that transfers to hil, not the
  times.
- Docker only. `lhre-simulation:local` (OpenModelica 1.27.1, clang 14,
  from `make -C simulation build`) for the FMU build and the rebuilds.
  `lhre-fmu-bench:local`
  ([`bench.Dockerfile`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-03-fmu-realtime/bench.Dockerfile):
  that image plus FMPy 0.3.32) for the runs. No OpenModelica on the host.
- The FMU is from `make -C simulation fmu` at BobSim `999dc84` and BobLib
  `2935955`, SHA-256 `9a71631ee59b`. `make fmu` took 576 s (9.6 min) after
  the image was built. Each rebuild of the C sources inside the FMU
  (`rebuild_fmu.sh`, all 4 CPUs) took 431 to 480 s.
- `lhr_sim_fmu`, `lhr_vehicle` and `lhr_sim_bobsim` from this commit's
  `autonomy/ros2/src`, with `BOBSIM_ROOT` at `simulation/bobsim` and
  `BOBSIM_VEHICLE` at `vehicle/vehicle.yml`.
- Each run is alone on one pinned CPU, in a container with no network. Up
  to four runs, each on its own CPU, ran at once. The same variant took
  from 48.5 to 70.7 ms of CPU per step on different CPUs and at different
  times (`solver-base` on CPUs 2 and 0, `jac51` on CPU 0). So this report
  compares times only between runs on the same CPU in the same phase.
  Solver counts (model evaluations, CVODE steps) do not depend on the CPU
  or the load.

## Caveats

- The real-time numbers cover the FMU plant only. On hil, the rest of a
  gate step (Gazebo, rendering, the coordinator, ROS) takes about 28 ms, so
  the gate as a whole cannot reach real time by a faster plant alone.
- One request, open loop, on a cloud VM, not hil. The times do not
  transfer. The ratios and the solver counts should, because hil and
  jet-sone did the same solver work per step in the
  [solver cost test](../2026-12-02-fmu-solver-cost/README.md). Gray should
  confirm the ratios on hil.
- The four CPUs of the VM do not run at the same speed, and up to four runs
  ran at once on separate CPUs. Times are comparable only between runs on
  the same CPU, which this report marks. The headline table ran with
  nothing else on the machine.
- Any change in rounding moves the pose by up to about 0.2 mm over this
  30 s drive, because CVODE's step choices change. The LU reuse variants,
  which solve each linear system to rounding, moved it 0.03 to 0.16 mm. So
  read pose differences below about 0.2 mm as noise. Their wheel speed and
  acceleration differences stay below the reference's own error against
  the 1e-7 truth.
- The road-wheel rate limit of 10 rad/s is ASSUMED in `vehicle.yaml`. The
  causal steering ramp depends on it. At the slalom's peak steering rate
  (0.52 rad/s), each ramp lasts about 1 ms. A 0.3 rad step lasts 30 ms,
  and there the staircase is 119 mm from the ramp's reference. A slower or
  faster real actuator changes both numbers.
- The BobLib #79, #80 and #81 check uses BobLib's own `VehicleFMI` (its
  default car), not Orion. lhre's FMU build refuses a BobLib model tree
  other than the one BobSim `999dc84` pins (`require_matching_models` in
  `simulation/tools/build_fmu.py`). That FMU has no rear-axle pose outputs,
  so the check compares speed and yaw rate only.

## Data

The per-step CSVs, CVODE counter CSVs, error-dominance and linear system
traces, the rebuilt FMUs with their build logs, and the BobLib stack FMUs
were in `simulation/out/fmu-realtime/` on the cloud VM that ran this test.
That VM is temporary, so the raw data is not kept. `results.csv` holds the
summary of every run. Every run can be made again from this folder with
Docker and make: see [Method](#method).

Subfolders of the data folder: `replay/` holds the BobLib stack replays,
`final-loaded/` the final phase that ran under load, `killed/` the runs
that a container restart cut short, and `aside/` one run that ran on
another CPU than its phase.

## Files

- [`results.csv`](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/testing/2026-12-03-fmu-realtime/results.csv):
  one row per variant (`run.sh tool report.py . --csv`). Its speedup and
  difference columns are against `zoh-1e-6`. The phases ran on two CPU
  models and under different loads, so compare times only within one
  phase, as the tables above do. The `step-*` rows drive the steering step
  request, not the slalom, so their differences from `zoh-1e-6` mean
  nothing.
- [`log.md`](log.md): what ran when.
- `realtime_bench.py`, `lab_patch.py`, `exporter_patch.py`, `run.sh`,
  `campaign.sh`, `report.py`, `errdom_report.py`, `stack.sh`,
  `stack_replay.py`, `stack_report.py`, `stack_events.py`,
  `bench.Dockerfile`: the scripts above.
