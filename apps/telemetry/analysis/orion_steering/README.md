# Orion steering decode

This package turns Orion's logged steering column angle into a continuous,
zeroed column angle in degrees. Positive is left (counterclockwise from the
driver's seat), and 0 is straight ahead. Use it to read the steering in any
Orion run in the telemetry database.

- [`steering.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/telemetry/analysis/orion_steering/steering.py):
  the forward model, the unwrap and the zero and ratio fit.
- [`cli.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/telemetry/analysis/orion_steering/cli.py):
  reads a CSV export and writes the unwrapped angle.
- [`curve.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/telemetry/analysis/orion_steering/curve.py)
  and [`curve_cli.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/telemetry/analysis/orion_steering/curve_cli.py):
  the steering curve, yaw-derived wheel angle against handwheel angle (see
  [Steering curve](#steering-curve)).
- [`steering_test.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/telemetry/analysis/orion_steering/steering_test.py):
  hermetic tests on synthetic traces.

## The signal

The database column is `dynamics.steer_col_angle`. On the CAN bus it is
`STEERING_COLUMN.steering_column_angle`: a signed 16-bit field with
0.004 deg per count (see the [CAN matrix](../../../../docs/can-matrix.md)).
The logger stores it at 20 Hz.

## Why the logged value is garbled

The VCU reads a single-turn sensor (0.5-4.5 V for one turn) and computes a
firmware angle with the
[`SteeringParams`](https://github.com/LonghornRacingElectric/lhre/blob/main/boards/VCU/App/config/params.hpp)
values. Orion's firmware used the same values. The +72.53 deg wrap edge that
they give is within 0.05 deg of the edge in the logged data. Three things
garble the value:

1. **Sensor-turn wrap.** The firmware wraps the sensor fraction above
   `wrap_above` (0.8). The firmware angle jumps by one sensor turn,
   230 / 0.62 = 370.97 deg. The logged value jumps between +72.53 deg and
   -80.79 deg there.
2. **int16 wrap.** Orion's VCU wrote the angle to the 16-bit field without a
   clamp. Values past +/-131.072 deg wrap by 262.144 deg.
3. **Clamp code.** When the sensor is outside 0.5-4.5 V, the firmware clamps
   the sensor fraction to 0. The logger then stores exactly -115.416 deg. The
   sensor's own wrap point is about 9 deg left of straight ahead on Orion. So
   the clamp code shows on most passes through the centre, and it fills long
   stretches while parked.

On Orion the straight-ahead angle logs as about -125 deg, close to the int16
wrap. One drive day can hold several hundred wraps. Rounding each step to the
nearest 262.144 deg fails, because it does not know the sensor-turn wrap.

## How it decodes

`theta` is the firmware angle without the sensor-turn wrap. It moves
continuously with the column. The forward model (`logged_from_theta`) maps
`theta` to the logged value. Each logged value has two or three candidate
`theta` values in one sensor turn. They are 108.8 deg or 262.1 deg apart.

`unwrap` picks one candidate per sample by continuity. It finds the path with
the smallest sum of squared steps. A sample whose candidates are all far
from the path is left out as a glitch. Clamp samples have no candidates. The
output keeps a `margin` per sample: the extra cost to choose another
candidate there. A margin below about 5 means that the choice is unsure.

`column_angle` subtracts the zero and scales to column degrees. It assumes
that one sensor turn is one column turn (360 deg).

## Zero and ratio (optional)

`fit_reference` fits the zero, the steering ratio, an understeer gradient
and a lag against a yaw-rate reference. The model is:

```
theta = theta0 + b1 * atan(L * r / v) + b2 * v * r
```

`L` is the wheelbase, `r` the yaw rate and `v` the rear-axle speed. The model
assumes that the tyres grip. Pass `use=` to leave slides out. The fit needs
spread in speed and yaw rate. Steady driving on one circle gives no fit. A
GoPro gyro or the GPS course rate can give `r`.

The table below used `dynamics.gps_speed` for `v`. That column is in knots.
The gateway stores the NMEA ground speed as it comes, and the
[CAN spec](../../../../lib/spec/README.md) gives the unit as knots. The CLI
converts it to m/s. On 12/08/2026 the GPS reported a point about 0.56 m ahead
of the rear axle and 0.11 m left. That point is the reference point that the
LocusLock receiver reports, not the antenna by the dash. In the tightest turns
above 6 m/s, it moves up to about 4 % faster or slower than the rear axle. The
fit does not correct for this.

Results on 12/08/2026 at COTA:

| Drive day | Reference | Straight ahead logs as | Ratio | Median residual |
| --------- | --------- | ---------------------- | ----- | --------------- |
| 93 | GoPro gyro | -124.8 deg | 4.76 | 5.5 deg |
| 99 | GPS course rate (13.8 m GPS accuracy that day) | -125.5 deg | 4.13 | 12.6 deg |
| 100 | GPS course rate | -125.1 deg | 4.66 | 6.8 deg |

The residuals are in column degrees, on samples with grip. They cover every
sample in range, so samples that the 40 deg trim dropped count against the
fit. `Fit.n` counts only the samples that the fit kept. Full lock showed
at about +/-122 column deg, symmetric about the zero.
[`vehicle/vehicle.yml`](https://github.com/LonghornRacingElectric/lhre/blob/main/vehicle/vehicle.yml)
gives a ratio of 4.10 on centre (rack travel per turn and steering arm). The
fitted ratio is 14% to 16% higher on the two days with good GPS. The fit
cannot separate the ratio well from the understeer term. The
[steering curve](#steering-curve) below measures the ratio with almost no
tyre effect.

On day 93 the unwrap and the reference disagreed by more than 54 deg in
short stretches. The GoPro footage showed the driver countersteering in
slides there, so the unwrap was right. The unwrap uses no reference for
that reason.

`ORION_THETA0_DEG` (246.2 deg) is the day 93 zero. It is valid while nobody
moves the sensor on the column.

## Steering curve

The steering curve is the yaw-derived front wheel angle against the
handwheel angle, from centre to full lock. `curve.py` measures it at low speed
and low lateral acceleration. For each sample it computes `atan(L r / v)`.
`L` is the wheelbase, `r` the yaw rate from the GoPro gyro, and `v` the speed
of the rear axle centre. This is the mean front road-wheel angle that a car
without tyre slip needs for that yaw rate. The real car scrubs its tyres near
lock, so read [What the curve is](#what-the-curve-is) before you use the
numbers. Two sources give `v`:

- **Motor speed** (`--speed motor`, the default). The diff carrier turns at
  the mean speed of the two rear wheels, so `v = k * rpm`. `motor_k` gets `k`
  (m/s per rpm) for each clip from straight driving, where the position of
  the GPS point has no effect. This route does not need the GPS point.
- **GPS speed** (`--speed gps`). The GPS reports the speed of one point on
  the car (the GPS point). `rear_speed` takes out its lever arm with
  `ANTENNA_AHEAD_M` and `ANTENNA_LEFT_M` from `curve.py`. A wrong position
  bends the curve near lock (see [GPS reference point](#gps-reference-point)).

The samples must:

- be at 1.5 m/s to 6 m/s,
- be under 0.3 g of lateral acceleration, as the steering predicts it (a cut
  on the measured value keeps the samples whose noise lowers it, and reads
  large angles low),
- be forward only (motor speed above 50 rpm),
- have an unwrapped steering sample,
- with motor speed, have less than 40 N m of motor torque, and a motor speed
  within 15 % of the GPS speed (no wheelspin or lockup).

Each clip gets its own steering-to-yaw lag (0 s to 0.4 s, least scatter) and
its own zero offset. The bins are medians with a 95 % interval from a
bootstrap over 1 s blocks.

The fitted form has three numbers: a lash, a mid ratio and the angle at lock
(120.8 deg handwheel, the rack stop in `vehicle.yml`):

```
wheel = sign(h) * max(|h| - lash, 0) / ratio / (1 + c * (h / 120.8)^2)
c = (120.8 - lash) / (ratio * lock) - 1
```

### What the curve is

The curve is an effective angle. It is the mean front road-wheel angle that a
car without tyre slip needs for the measured yaw rate. At low speed near lock
the tyres scrub, and the car yaws less than its road-wheel angle gives. So
near lock the curve reads less than the mean road-wheel angle.

The as-built BeamNG model of Orion (PR #498), made from `vehicle.yml`, shows
this. Measured the same way (1.5 m/s to 6 m/s, forward, under 0.3 g, 10 deg
bins of handwheel), the model gives the car's curve within about 1 deg. Over
25 bins the median difference is 0.5 deg, and the largest is 1.5 deg. At full
lock in the same model, the mean road-wheel angle is 29.7 deg, but the
yaw-derived angle is 23.9 deg.

Here the scrub is the mean road-wheel angle minus the yaw-derived angle. At
2 m/s and full lock, the model's scrub is 5.3 deg as built. It is 4.5 deg
with an open diff, 3.5 deg with zero Ackermann and 2.7 deg with both.

Near the centre, the model's curve has the same shape as the car's. At
10 deg of handwheel the model gives 1.3 deg to 1.5 deg, and the fitted curve
gives 1.4 deg. In the model, compliance gives this shape. So the lash in the
fit describes the shape of the curve. It is not a measured free play.

Use the curve for these tasks:

- Compare a model with the car. Measure the model the same way.
- Map the car's handwheel angle to a replay input in yaw terms.

Do not read the curve as the mean road-wheel angle. Do not compare it
directly with the geometric angles in `vehicle.yml` (4.10 on centre, 31.5 deg
at lock), because the scrub is in the curve and not in the geometry.

### GPS reference point

On 12/08/2026 the GPS reported a point about 0.56 m ahead of the rear axle
and 0.11 m left of the centre line. That point is the reference point that
the LocusLock receiver reports. It is not the antenna, which was the puck by
the dash, about 1.50 m ahead of the rear axle. `curve.py` holds the point in
`ANTENNA_AHEAD_M` and `ANTENNA_LEFT_M`, and `fit_antenna` measures it.

All car GPS fields on 12/08/2026 come from the one receiver: `gps_speed`,
`gps` and `gps_precise`. The mean offset between their positions is 0.00 m
along and across the car. `gps_speed` and the positions change on the same
fixes. The first
values, 0.35 m and 0.10 m, came from the telemetry viewer's GG config.

`fit_antenna` compares the GPS speed with the motor speed. The GPS point moves
at `(v - r * left, r * ahead)` in the car frame. So the GPS speed over the
motor speed depends on the path curvature `rho = r / v`:

```
(v_gps / v_motor)^2 = c^2 - 2 * left * rho + (ahead^2 + left^2) * rho^2
```

`c` is a speed scale for each clip. The fit uses samples with less than
30 N m of torque and less than 0.3 g. On 12/08 it gives:

| Samples | Ahead of the rear axle | Left of the centre line |
| ------- | ---------------------- | ----------------------- |
| Under 0.3 g, under 30 N m (the CLI) | 0.56 m (-0.54 m to 0.92 m) | 0.11 m (0.08 m to 0.15 m) |
| Under 0.1 g, under 15 N m | 0.60 m (-0.57 m to 1.31 m) | 0.16 m (0.08 m to 0.26 m) |
| Under 0.2 g, under 30 N m | 0.33 m (-0.67 m to 0.86 m) | 0.11 m (0.07 m to 0.16 m) |

The intervals are 95 %, over 1 s blocks. A negative forward value means
that the GPS speed falls in tight turns. No position of the GPS point gives
that. At 0.20 1/m to 0.32 1/m of curvature and under 2.5 m/s (0.07 g), a
point 1.50 m ahead gives 7.5 % more GPS speed than motor speed, as the mean of
left and right turns. The data give 0.4 %.

The forward interval is wide. On the GoPro's own GPS, whose position is
known, the same fit read the forward offset about 0.7 m low. A fit with no
motor speed, against the rear axle speed from the GoPro GPS, gives 0.73 m
(-0.23 m to 1.02 m) ahead and 0.13 m left. It also excludes 1.50 m. The
motor speed route does not use the GPS point, so it stays the default.

### Result on 12/08/2026

Nine GoPro clips (days 92 to 101) gave 3077 samples on motor speed. The
intervals are 95 %, from 200 bootstraps over 1 s blocks.

| Side | Lash (handwheel deg) | Mid ratio | Wheel angle at 120.8 deg |
| ---- | -------------------- | --------- | ------------------------ |
| Both | 3.75 (3.0 to 4.0) | 4.37 (4.32 to 4.48) | 24.2 deg (23.6 to 25.0) |
| Left | 4.0 (3.25 to 4.25) | 4.33 (4.24 to 4.46) | 24.3 deg (23.7 to 25.3) |
| Right | 2.75 (1.0 to 3.75) | 4.52 (4.34 to 4.84) | 24.1 deg (22.5 to 24.6) |

`ORION_CURVE` and `orion_wheel_angle` hold these numbers.

The same clips with the GPS speed and the GPS point 0.56 m ahead and 0.11 m
left, as a check:

| Side | Lash (handwheel deg) | Mid ratio | Wheel angle at 120.8 deg |
| ---- | -------------------- | --------- | ------------------------ |
| Both | 4.0 (3.25 to 4.25) | 4.30 (4.23 to 4.43) | 23.8 deg (23.5 to 24.0) |
| Left | 4.25 (3.25 to 4.5) | 4.31 (4.24 to 4.50) | 24.2 deg (23.9 to 24.6) |
| Right | 3.75 (3.0 to 4.25) | 4.23 (4.12 to 4.37) | 23.1 deg (22.4 to 23.5) |

With the GPS point at the first estimate (0.35 m, 0.10 m) the GPS speed gave
23.7 deg at lock. At the dash antenna (1.50 m, 0.17 m) it gave 25.5 deg.

- The curve flattens near lock. At 120.8 deg, the motor speed curve is
  2.6 deg (10 %) under a straight line at its mid ratio. The local ratio
  there is 5.9. With the GPS speed the flattening is 3.4 deg.
- On motor speed the left and right lock angles agree within 0.2 deg. With
  the GPS speed the right lock is 1.1 deg less than the left. The motor speed
  gives the right side 1.0 deg more than the GPS speed.
- The overall effective ratio (handwheel angle over the curve's angle) is
  4.8 to 5.0 from 30 deg to lock.
- The rack stops are 242 deg to 246 deg of handwheel apart on the four clips
  that reach both. `vehicle.yml` gives 241.6 deg. Relative to the zero of
  each clip, the left stop is at 121 deg to 129 deg.
- At the left stop the wheel angle is 24.3 deg and 25.4 deg (two clips). At
  the right stop it is 23.9 deg (one clip, 3 s of data). The torque cap
  leaves out most samples at the stops.
- `motor_k` gives 6.12 to 6.35 mm/s per rpm. The clip scales of
  `fit_antenna` are 0.978 to 1.017, so `k` holds within about 2 % at
  1.5 m/s to 6 m/s.
- The understeer gradient is +0.2 deg/g, so no tyre effect shows below
  0.3 g.
- The torque cap changes the right lock most. With 30 N m it is 21.8 deg,
  from 4 s of near-lock data. With 60 N m it is 24.1 deg.
- The rear limited-slip diff can scrub in a tight turn and make the lock
  angle read low. With the torque cap at 60 N m and more than 80 deg of
  handwheel, the samples with 10 N m to 60 N m of torque are on the curve
  within 0.2 deg. The samples with less than 10 N m read 0.8 deg less
  (95 %: 1.9 deg less to 0.6 deg less). So more drive torque does not lower
  the reading. A scrub from the diff preload would act at every torque. This
  test cannot find such a scrub. In the BeamNG model the diff gives 0.8 deg of
  the 5.3 deg scrub at full lock and 2 m/s.
- On eight clips the straight-ahead zero is 2 deg to 9 deg of handwheel to
  the right of `ORION_THETA0_DEG`. The two clips of day 95 differ by 2 deg.
  The day 93 clip has too little straight driving and keeps
  `ORION_THETA0_DEG`. The fit takes out the zero of each clip.
- The steering-to-yaw lag is 0 s to 0.1 s on all nine clips.
- GPS path curvature (`--gps`) is a cross-check only. It uses the GPS point
  too. On days 91, 92 and 100 it gives 25.2 deg at lock.

Run it:

```bash
py orion_steering.curve_cli --boot 200 --allow-failed-sync \
    --gyro d100=day99_100.csv,GX020169/gopro.npz,GX020169/sync.json \
    --gps d92=day92.csv --out out/
```

Run it from the work folder. `py` is in the
[overlay video README](../overlay_video/README.md#pipeline). It runs Python
with `-I`, because the GoPro data comes from a download. The exports come
from `overlay_video.export`, the GoPro metadata from `overlay_video.gopro`
and the sync from `overlay_video.sync`. The example clip needs
`--allow-failed-sync` (see below).

Both speed routes need `motor_speed_rpm`, because only forward driving is
used. A sample with a blank rpm is not forward driving. The motor speed route
also needs `motor_torque_nm`. A blank torque cell stays unknown, and a sample
with no known torque in its window is dropped. The CLI stops if an export has
no values in a column that it needs. Add `--speed gps` for the GPS speed
route. A `--gps` export with no fixes or no rpm gives no samples, and the CLI
leaves it out of the cross-check with a note.

The CLI refuses a clip whose sync failed a check, unless you give
`--allow-failed-sync`. On 12/08/2026 three syncs failed one check each, and
the result above used them with that option:

- GX010168: the GoPro track was 48.6 m RMS from the car's track (limit
  3 m). We did not find the cause.
- GX020169: the GoPro track was 3.43 m RMS from the car's track.
- GX010170: the yaw correlation was 0.827 (limit 0.85).

On all three the speed correlation was 0.997 or more, and the speed and yaw
lags agreed within 0.27 s. The output is `out/curve.json`: the
bins, the fit for both sides and each side, the intervals, the lag and zero
of each clip, and with motor speed the `k` of each clip and the fit of the
GPS point (`antenna_fit`). A fit with fewer than 3 bins, or with a bin that
is not finite, gets `null` for the fit and its intervals. Too few bins happen
to one side with no right turns, or to every fit with a short clip set.

## Run it

Export one drive day from the Orion database. Ask the telemetry lead for
database access. `car_id` 5 is Orion.

```bash
psql --csv -d orion -c "
  SELECT p.time AS time_ms, d.steer_col_angle, d.gps_speed AS gps_speed_kn
  FROM dynamics d
  JOIN packet p USING (packet_id)
  JOIN drive_day dd ON d.packet_id BETWEEN dd.packet_start AND dd.packet_end
  WHERE dd.day_id = 93 AND dd.car_id = 5
  ORDER BY p.time" > day93.csv
```

Add your own connection options. The query reads one drive day only.

Then unwrap it:

```bash
bazel run //apps/telemetry/analysis/orion_steering:steer_unwrap -- $PWD/day93.csv $PWD/day93_steer.csv
```

Without Bazel, run it from the repository root with numpy installed:

```bash
PYTHONPATH=apps/telemetry/analysis python -m orion_steering.cli day93.csv day93_steer.csv
```

Input columns are `time_ms` and `steer_col_angle`. A blank `time_ms` is an
error. Optional columns are `speed_mps` or `gps_speed_kn`, and
`yaw_rate_rad_s` (+ = left). Add `--fit` to
fit the zero against the yaw rate and use it. Otherwise the CLI uses
`ORION_THETA0_DEG`.

The output has `time_ms`, `steer_col_angle`, `theta_deg`, `column_deg`,
`status` and `margin`. `status` is `ok`, `clamp`, `glitch` or `missing`.
`theta_deg` and `column_deg` are empty unless `status` is `ok`.

## Limits

- **Fast sweeps.** One step can be up to about 54 deg per sample
  (1080 deg/s). A sustained sweep above about 35 deg per sample (700 deg/s)
  can make it skip samples and choose the other candidate.
  `test_faster_sweeps_can_pick_the_other_branch` pins this limit.
- **Long clamp runs.** Continuity does not carry over a clamp run of several
  seconds, which is common while parked. After the run, the tracker takes the
  candidate nearest the last angle, and the margin is small. If the column
  moved more than about 54 deg during the run, that choice may be wrong until
  the next pass through a unique region. Check those stretches against a
  reference.
- **Glitches near the true angle.** A glitch within about 25 deg of the true
  angle looks like real motion and stays in the output.
- **Firmware.** The model uses the `SteeringParams` values above. Change the
  constants in `steering.py` if Orion's VCU firmware or its sensor changes.
- **Zero.** Refit the zero after any work that moves the sensor on the column.

## Tests

```bash
bazel test //apps/telemetry/analysis/orion_steering:all
```

The tests make seeded synthetic traces, pass them through the forward model,
and check that the unwrap recovers them to 0.01 deg. They cover lock-to-lock
drives with the clamp code at every pass of the sensor's wrap point, fast
steps and sweeps, clamp runs, wraps at full lock, glitches and a long parked
clamp run. They also check that the fit recovers a known zero, ratio and lag,
and that it refuses data that cannot separate the zero, ratio and understeer.
The CLI tests round-trip a CSV file with and without `--fit`, check the
zeroed column angle, and check that a blank time is an error.

`curve_test` checks the kinematic angle from the yaw rate and from the path
curvature, the lever arm of the GPS point, the motor speed scale,
`fit_antenna`, the bins and their bootstrap, the session zeros and the
understeer term, and that the model fit recovers known numbers.
`curve_cli_test` runs the CLI on a synthetic drive with a known curve, a gyro
bias, a pitched GoPro and a wheelspin window. On motor speed it recovers the
curve and the GPS point, for a point near the axle and one far forward. On
GPS speed it recovers the curve when the GPS point is where `curve.py` puts
it, and misses the lock angle when it is not. It also checks:

- Blank torque cells do not lower the mean torque of a window under the cap.
- A missing torque or rpm column stops the CLI, and a blank rpm is not
  forward driving.
- The GPS cross-check on a synthetic GPS track, and a `--gps` export with no
  fixes or no rpm.
- The intervals of the GPS point fit, and that a seed repeats them.
- No bins, and a side with no fit, give `null` fits and `null` intervals.
