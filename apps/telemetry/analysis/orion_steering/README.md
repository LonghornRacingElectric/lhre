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
  the steering curve, road-wheel angle against handwheel angle (see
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

`L` is the wheelbase, `r` the yaw rate and `v` the speed. The model assumes
that the tyres grip. Pass `use=` to leave slides out. A GoPro gyro or the GPS
course rate can give `r`.

Results on 12/08/2026 at COTA:

| Drive day | Reference | Straight ahead logs as | Ratio | Median residual |
| --------- | --------- | ---------------------- | ----- | --------------- |
| 93 | GoPro gyro | -124.8 deg | 4.76 | 5.5 deg |
| 99 | GPS course rate (13.8 m GPS accuracy that day) | -125.5 deg | 4.13 | 12.6 deg |
| 100 | GPS course rate | -125.1 deg | 4.66 | 6.8 deg |

The residuals are in column degrees, on samples with grip. Full lock showed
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

The steering curve is the mean front road-wheel angle against the handwheel
angle, from centre to full lock. `curve.py` measures it at low speed and low
lateral acceleration, where the tyres barely slip. There the car turns about
a point on the rear axle line, and the mean road-wheel angle is
`atan(L r / v)`. `r` is the yaw rate from the GoPro gyro, and `v` is the speed
of the rear axle centre. Two sources give `v`:

- **Motor speed** (`--speed motor`, the default). The diff carrier turns at
  the mean speed of the two rear wheels, so `v = k * rpm`. `motor_k` gets `k`
  (m/s per rpm) for each clip from straight driving, where the antenna
  position has no effect. This route does not need the antenna position.
- **GPS speed** (`--speed gps`). `rear_speed` takes out the antenna's lever
  arm with `ANTENNA_AHEAD_M` and `ANTENNA_LEFT_M` from `curve.py`. A wrong
  antenna position bends the curve near lock (see
  [Antenna position](#antenna-position)).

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

### Antenna position

On 12/08/2026 only the front GPS receiver logged. The day 93 GoPro video
shows its antenna zip-tied to the upper left of the front hoop, the frame
tube that holds the dash. The frame CAD (a GLB model) puts that point 1.50 m
(+/-0.05 m) ahead of the rear axle and 0.15 m to 0.20 m left of the centre
line. `curve.py` uses 1.50 m and 0.17 m. The old values, 0.35 m and 0.10 m,
came from the telemetry viewer's GG config.

`fit_antenna` gives a second estimate from the data. The antenna moves at
`(v - r * left, r * ahead)` in the car frame. So the GPS speed over the motor
speed depends on the path curvature `rho = r / v`:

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
that the GPS speed falls in tight turns. No antenna position gives that.

The two estimates of the forward position do not agree. At 0.20 1/m to
0.32 1/m of curvature and under 2.5 m/s (0.07 g), a 1.50 m antenna gives
7.5 % more GPS speed than motor speed, as the mean of left and right turns.
The data give 0.4 %. At that lateral
acceleration the diff and the tyres should change the motor speed little.
We do not know the cause. Possible causes are:

1. The receiver reports the speed of a point other than the antenna.
2. The antenna in the video is not the one that logged.
3. The motor speed reads high in tight turns for a cause that we did not
   find.

The motor speed route does not use the antenna position, so it is the
default.

### Result on 12/08/2026

Nine GoPro clips (days 92 to 101) gave 3077 samples on motor speed. The
intervals are 95 %, from 200 bootstraps over 1 s blocks.

| Side | Lash (handwheel deg) | Mid ratio | Wheel angle at 120.8 deg |
| ---- | -------------------- | --------- | ------------------------ |
| Both | 3.75 (3.0 to 4.0) | 4.37 (4.32 to 4.48) | 24.2 deg (23.6 to 25.0) |
| Left | 4.0 (3.25 to 4.25) | 4.33 (4.24 to 4.46) | 24.3 deg (23.7 to 25.3) |
| Right | 2.75 (1.0 to 3.75) | 4.52 (4.34 to 4.84) | 24.1 deg (22.5 to 24.6) |

`ORION_CURVE` and `orion_wheel_angle` hold these numbers.

The same clips with the GPS speed:

| Antenna in `curve.py` | Side | Lash (handwheel deg) | Mid ratio | Wheel angle at 120.8 deg |
| --------------------- | ---- | -------------------- | --------- | ------------------------ |
| 1.50 m ahead, 0.17 m left | Both | 4.0 (3.5 to 4.25) | 4.25 (4.20 to 4.34) | 25.5 deg (25.3 to 25.8) |
| 1.50 m ahead, 0.17 m left | Left | 4.25 (3.75 to 4.5) | 4.23 (4.18 to 4.35) | 25.7 deg (25.5 to 26.1) |
| 1.50 m ahead, 0.17 m left | Right | 3.5 (2.75 to 4.25) | 4.28 (4.15 to 4.40) | 25.2 deg (24.7 to 25.7) |
| 0.35 m ahead, 0.10 m left | Both | 4.0 (3.25 to 4.25) | 4.31 (4.25 to 4.42) | 23.7 deg (23.4 to 23.9) |
| 0.35 m ahead, 0.10 m left | Left | 4.5 (3.75 to 4.75) | 4.28 (4.23 to 4.46) | 24.1 deg (23.8 to 24.5) |
| 0.35 m ahead, 0.10 m left | Right | 3.75 (3.0 to 4.25) | 4.24 (4.13 to 4.37) | 22.9 deg (22.3 to 23.3) |

- The curve flattens near lock. At 120.8 deg, the motor speed curve is
  2.6 deg (10 %) under a straight line at its mid ratio. The local ratio
  there is 5.9. With the GPS speed the flattening is 2.0 deg (antenna at
  1.50 m) or 3.4 deg (antenna at 0.35 m).
- On motor speed the left and right lock angles agree within 0.2 deg. With
  the GPS speed and the antenna at 0.35 m, the right lock read 1.2 deg less
  than the left.
- The overall ratio (handwheel angle over wheel angle) is 4.8 to 5.0 from
  30 deg to lock.
- `vehicle.yml` gives 4.10 on centre and 31.5 deg at lock. That is about
  23 % too much wheel angle at 30 deg and 30 % too much at lock.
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
  test cannot find such a scrub.
- On eight clips the straight-ahead zero is 2 deg to 9 deg of handwheel to
  the right of `ORION_THETA0_DEG`. The two clips of day 95 differ by 2 deg.
  The day 93 clip has too little straight driving and keeps
  `ORION_THETA0_DEG`. The fit takes out the zero of each clip.
- The steering-to-yaw lag is 0 s to 0.1 s on all nine clips.
- GPS path curvature (`--gps`) is a cross-check only. It uses the antenna
  position too. On days 91, 92 and 100 it gives 27.4 deg at lock with the
  antenna at 1.50 m, and 25.0 deg with the antenna at 0.35 m.

Run it:

```bash
cd apps/telemetry/analysis
python -m orion_steering.curve_cli --boot 200 \
    --gyro d100=day99_100.csv,GX020169/gopro.npz,GX020169/sync.json \
    --gps d92=day92.csv --out out/
```

The exports come from `overlay_video.export`, the GoPro metadata from
`overlay_video.gopro` and the sync from `overlay_video.sync` (see the
[overlay video README](../overlay_video/README.md)). The exports must have
`motor_speed_rpm` and `motor_torque_nm` for the motor speed route. Add
`--speed gps` for the GPS speed route. The output is `out/curve.json`: the
bins, the fit for both sides and each side, the intervals, the lag and zero
of each clip, and with motor speed the `k` of each clip and the antenna fit.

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

Without Bazel, run it with numpy installed:

```bash
cd apps/telemetry/analysis
python -m orion_steering.cli day93.csv day93_steer.csv
```

Input columns are `time_ms` and `steer_col_angle`. Optional columns are
`speed_mps` or `gps_speed_kn`, and `yaw_rate_rad_s` (+ = left). Add `--fit` to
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
and that the CLI round-trips a CSV file.

`curve_test` checks the kinematic angle from the yaw rate and from the path
curvature, the antenna lever arm, the motor speed scale, the antenna fit,
the bins and their bootstrap, the session zeros and the understeer term,
and that the model fit recovers known numbers. `curve_cli_test` runs the CLI
on a synthetic drive with a known curve, a gyro bias, a pitched GoPro and a
wheelspin window. On motor speed it recovers the curve and the antenna
position for an antenna near the axle and one far forward. On GPS speed it
recovers the curve when the antenna is where `curve.py` puts it, and misses
the lock angle when it is not.
