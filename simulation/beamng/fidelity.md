# How close the model is to Orion

This page lists what the BeamNG model of Orion matches and what it does
not, with the reason for each gap. It covers build r17 of 2026-12-13.
The [README](README.md) has the methods and the full results, and each
row links to them.

The checks use three references:

- **The real car** on the 2026-12-08 drive day at COTA, session 93: the
  car's telemetry, and the inertial measurement unit (IMU) and GPS of
  the GoPro on the main hoop. The car drove at 6 m/s to 15 m/s on a
  parking lot.
- **BobSim**, the team's vehicle model: the standard steady-state and
  transient set at 15 m/s on the raw tire grip. BobSim `eed0aba`,
  vehicle bundle `orion-baseline-3`. A run of BobSim `d486bd3`, the pin
  on main since #522, gave the same numbers within 1% (hil,
  2026-12-14).
- **The tire data**: the PAC2002 `.tir` file of that time, on the tire rig
  in BeamNG. That file was a fit of another compound, not of the Hoosier
  R20 that the car runs. BobSim used the same file, so its numbers on this
  page have the same error. The checks against the real car do not depend
  on a tire file as their reference. Since then the committed car loads BobSim's synthetic example
  tire, with less grip and less cornering stiffness. These results are not
  for that tire.

## Summary

- The model is good enough for autonomy work and cone courses at
  drive-day speeds. It holds the real car's pitch, coasting drag and
  understeer gradient. On the driver's own inputs, the median gap to the
  real car's path is 0.8 m after 1 s.
- Its weak points are the rear in a power-on slide, and a steering path
  that is too soft: it needs about 50% more handwheel per g than the real
  car. Most of the gap comes from two limits of BeamNG: the
  node tire and the fixed physics step. More tuning is unlikely to close
  them.
- Some inputs are not measured. Those are data questions for vehicle
  modeling, not limits of BeamNG.
- All checks against the real car come from one day at 6 m/s to
  15 m/s. Nothing checks the model against the car at higher speeds.

## What matches

| Item | Model | Reference | Notes |
| --- | --- | --- | --- |
| Pitch under drive and brake | 1.82 deg/g peak at 3.58 Hz | Real car: 1.85 deg/g at 3.75 Hz | `DAMPER_SCALE` trims the dampers to the real pitch. Last measured in round 9, at 8.9 psi. See [Pitch on the real car](README.md#pitch-on-the-real-car) |
| Coasting deceleration | 0.71 m/s^2 at 7.8 m/s, 0.86 m/s^2 at 10.6 m/s | Real car: 0.70 m/s^2 to 0.80 m/s^2 at 7 m/s to 10 m/s | A drag of 4.55 N m at each hub stands in for rolling resistance, pad drag and the bearings. See [Data questions for vehicle modeling](README.md#data-questions-for-vehicle-modeling) |
| Spins in the replay of session 93 | 1 in 15 windows | Real car: 1 | See [Drexler differential](README.md#drexler-differential) |
| Path in the replay | 0.77 m from the car's GPS path at 1 s, 1.61 m at 2 s and 3.3 m at 3 s (median of 15 windows) | Real car | The model gets the driver's recorded inputs, not a driver. So the gap grows with time. See [Rear sliding friction](README.md#rear-sliding-friction) |
| Understeer gradient, steady state | +0.28 deg/g | BobSim: +0.38 deg/g. Real car: +0.2 deg/g below 0.3 g | The Drexler lock moved it from -0.39 deg/g. The real value is from the low-speed fit in [orion_steering](../../apps/telemetry/analysis/orion_steering/README.md) |
| Maximum lateral acceleration, steady state | 9.99 m/s^2 | BobSim: 9.93 m/s^2 | Raw tire grip. See [Rear sliding friction](README.md#rear-sliding-friction) |
| Tire peak side force | Within 3% at 300 N, 650 N and 1100 N | PAC2002 | See [Tire refit with air](README.md#tire-refit-with-air) |
| Handwheel travel, lock to lock | 241.6 deg | Real car: 242 deg to 246 deg | See [orion_steering](../../apps/telemetry/analysis/orion_steering/README.md) |
| Steering curve at low speed | Yaw-derived wheel angle within about 1 deg of the car's, a median of 0.5 deg over 25 bins of handwheel angle | Real car, 1.5 m/s to 6 m/s, under 0.3 g | Both measured the same way. `vehicle.yml` gives more geometric wheel angle than the car's curve, but the tires scrub it off in the model as in the car. See [orion_steering](../../apps/telemetry/analysis/orion_steering/README.md#what-the-curve-is) |
| Front wheel at full lock | No shake in the 5 replay windows that reach full lock | Real car: no shake | The steer stop is 3.0 deg past the lock. See [Front shake at full lock](README.md#front-shake-at-full-lock) |

## What does not match

The cause column says where the gap comes from. "BeamNG tire" and
"BeamNG step" are limits of the game. "Input data" is a value that
vehicle modeling can measure or correct.

| Item | Model | Reference | Why | Cause |
| --- | --- | --- | --- | --- |
| Power-on slides in the replay | 9 slides over 10 deg without a spin. The sideslip grows about 6 deg at the car's slides. Peak rear slip ratio 0.40 | Real car: 13 slides, 14 deg, 0.72 | The node tire makes its force from beams and the ground's friction, so the `.tir` curve cannot be loaded. Its rear force fell past the peak, and the model then spun where the real car held a slide. The rear sliding friction of 1.4 times the peak is a patch that stops most of the spins. See [Rear sliding friction](README.md#rear-sliding-friction) | BeamNG tire |
| Steering gain | Handwheel gradient 34.3 deg/g at 15 m/s. Step-steer yaw gain 0.87 1/s | Real car: 22 deg/g (21 deg/g to 24 deg/g), see [Handwheel gradient of the real car](#handwheel-gradient-of-the-real-car). BobSim: 17.4 deg/g and 1.70 1/s | The front steering path has a compliance of 53.5 mdeg/(N m) at the wheel. A real upright is about 100 times stiffer. The fixed 2000 Hz step caps the beam stiffness, because `vehicle.yml` fixes the node masses. The long tire trail bends this soft path more. See [Limits of BeamNG](README.md#limits-of-beamng) | BeamNG step, partly |
| Sideslip gradient, steady state | -0.70 deg/g | BobSim: +0.53 deg/g | The node tire may cause it. Its cornering stiffness hardly grows above 650 N: 28% low at 650 N and 36% low at 1100 N. So the loaded outer tire gains little. See [Limits of BeamNG](README.md#limits-of-beamng) | BeamNG tire |
| Step-steer response | Lateral acceleration overshoot 43%. Yaw rise time 0.067 s | BobSim: 21% and 0.053 s | Not known. Round 3 found that the lateral acceleration builds slower than in BobSim, and a long tire relaxation length may cause that. We did not measure it | Not known |
| Tire trail | 37 mm, 43 mm and 45 mm at 300 N, 650 N and 1100 N | PAC2002: 16 mm, 31 mm and 44 mm | The tire is 16 rays of tread nodes about 80 mm apart. More rays need lighter tread nodes than the physics step allows | BeamNG tire and step |
| Chassis torsional stiffness | 184 kN m/rad | `vehicle.yml`: 300 kN m/rad | The physics step caps the beam stiffness. The effect on the lateral load transfer is less than 0.5 percentage points. See [Frame stiffness](README.md#frame-stiffness) | BeamNG step |
| Wheel shake at the grip limit | 5 or 6 of 22 abuse runs pass every limit. The full-lock steps at 22 m/s and the full-lock brake runs at 27 m/s fail on front-wheel shake | Real car: not driven this hard | The steering dampers are at the limit of the explicit step. See [Open problems for phase 2](README.md#open-problems-for-phase-2) | BeamNG step |

## Handwheel gradient of the real car

The handwheel gradient is the handwheel angle per g of lateral
acceleration in a steady turn at a constant speed. The standard BobSim
set measures it at 15 m/s. The 12/08 drive day had no constant-speed
test, so a fit estimates the same number from all of that day's
quasi-steady driving.

1. Data: the 9 GoPro clips of 2026-12-08 from the steering curve work in
   [orion_steering](../../apps/telemetry/analysis/orion_steering/README.md).
   The handwheel angle is the decoded column angle, the yaw rate r comes
   from the GoPro gyro, and the speed v from the motor speed.
2. Samples: 5 m/s to 20 m/s, 1 m/s^2 to 9 m/s^2 of lateral acceleration
   `v * r`, under 100 deg of handwheel and under 80 N m of motor torque.
   The yaw rate changes by less than 0.25 rad/s^2 and the handwheel by
   less than 25 deg/s. The GPS speed is within 10% of the motor speed,
   so no wheel spins. 1965 samples remain.
3. Fit: handwheel = `c + lash * sign(r) + a * atan(L r / v) + b * v r / g`,
   with one offset c for each clip and L = 1.5494 m. It drops samples
   more than 4 robust standard deviations out. The handwheel gradient
   at 15 m/s is `a * L g / 15^2` in degrees, plus b.
4. Intervals: 95%, from 300 bootstraps over 1 s blocks.

| Samples | a (handwheel per wheel angle) | b (deg/g) | Handwheel gradient at 15 m/s (deg/g) |
| --- | ---: | ---: | ---: |
| All, under 80 N m | 4.40 | 5.8 | 22.8 (22.0 to 23.9) |
| Under 40 N m | 4.48 | 6.4 | 23.7 (22.5 to 25.5) |
| Under 6 m/s^2 | 4.35 | 5.3 | 22.2 (21.0 to 23.3) |
| 10 m/s to 20 m/s only | 4.71 | 3.2 | 21.4 (18.1 to 27.4) |

- b is the handwheel angle per g beyond the path curvature: the
  understeer plus the steering compliance. On the car it is about
  6 deg/g. In the model it is about 17 deg/g to 18 deg/g: 34.3 deg/g
  minus 4.1 to 4.4 times the 3.87 deg of path curvature per g at
  15 m/s. So the model's steering path gives about three times the
  car's angle per g.
- Seven clips give 20 deg/g to 27 deg/g each. Session 93 gives
  47.5 deg/g from only 88 samples. That session ran the full motor
  torque and had many slides. One clip has too few samples for a fit
  of its own.
- The car's grip on 12/08 was lower than the raw tire grip of the
  BobSim set. Lower grip may raise b near the limit. The fit under
  6 m/s^2 gives about the same number.

## Inputs that are not measured

The model uses these values, but nobody has measured them on Orion.
[Data questions for vehicle modeling](README.md#data-questions-for-vehicle-modeling)
and [Approximations](README.md#approximations) have the details.

| Input | Model | Problem |
| --- | --- | --- |
| Differential | Drexler FS2017, 40 deg drive and 50 deg coast ramps, 16.5 N m preload | The ramp option is from memory. Nobody knows how the preload was measured. If the case was held, the preload is 8.25 N m. The replays do not change with the diff, but the steady balance does. See [Drexler differential](README.md#drexler-differential) |
| Aero balance | The `vehicle.yml` map | The map puts the centre of pressure behind the rear axle. Its moment reference is probably 2.0 m ahead of the front axle, not 1.0 m. The team CFD balance is an option in the game |
| Aero against ride height | Fixed coefficients at the design pose | The real car has a map against ride height and pitch |
| Drag | The map, a CdA of about 1.27 m^2 | A coastdown on 2026-07-23 gave 0.938 m^2 |
| Brake torque | BobLib's default limit of 1500 N m | Not in `vehicle.yml` |
| Wheel spin inertia | 0.16 kg m^2 | `vehicle.yml` gives 0.02 kg m^2, which looks too low |
| Grip of the Drive day 12/08 config | A peak tire friction of 1.08 | An estimate of that day's track from the replay, not a measurement |
| Battery | 6 kWh | An assumption |

## Not checked

- Speeds above 15 m/s against the real car.
- Braking against the real car. At full pedal on the raw grip the model
  stops at about 1.8 g to 2.1 g, and BobSim at about 1.7 g.
- Other sessions and drive days. Only session 93 has a replay.
- The real car's step-steer response.

## What would close the gaps

1. Stiffen the front steering path toward the real car's 22 deg/g. The
   node budget limits this. One option in
   [Open problems for phase 2](README.md#open-problems-for-phase-2) is
   heavier upright nodes, if vehicle modeling confirms a heavier unsprung
   mass.
2. At the next drive day, drive a skidpad and a slow steering ramp at a
   constant speed. These measure the steering gain and the balance
   directly, on a known grip.
3. Ask vehicle modeling to correct the diff, the aero reference and the
   wheel inertia in `vehicle.yml`.
4. Leave the tire as it is. Rounds 7 to 9 tuned the node tire, and each
   gain at 650 N made the tire unsteady at another load. The slide and
   stiffness gaps probably need a different tire model.
