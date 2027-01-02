"""Time the FMU plant per channel: how each way of feeding the commands costs and drives.

    python3 realtime_bench.py FEED --fmu OrionFMI.fmu --out run.csv
        [--seconds 30] [--tolerance 1e-6] [--profile slalom] [--set NAME=VALUE ...]

Drives lhr_sim_fmu's FmuPlant without ROS or Gazebo, as solver_bench.py in
../2026-12-02-fmu-solver-cost does, through one fixed open-loop request.
FmuPlant turns it into handwheel and pedal commands each 20 ms step. FEED
changes only how those commands reach the FMU:

  zoh          set both new commands, hold them over the step: the gate
               before FmuPlant's input_ramp (input_ramp:=false)
  steer_ramp   pedals as zoh; the handwheel moves from the last angle to the
               new one at the road-wheel rate limit, then holds. The step is
               split at that kink. Needs an FMU that applies input derivatives
               inside each CVODE call (lab build with LHR_INPUT_RAMP=1)
  steer_fine   the same ramp as steer_ramp, as a staircase of 1 ms sub-steps
               on the stock runtime: the reference for steer_ramp
  steer_foh    pedals as zoh; the handwheel ramps over the whole step from the
               last to the new command (needs LHR_INPUT_RAMP=1)
  pedal_foh    steering as zoh; both pedals ramp over the whole step from the
               last to the new commands (needs LHR_INPUT_RAMP=1)
  both_foh     every command ramps over the whole step: FmuPlant's input_ramp,
               less its pedal holds (needs LHR_INPUT_RAMP=1)
  steer_lag    steering as zoh one step late, pedals as zoh: what one 20 ms
               steering delay does
  held         FmuPlant as it ships, input_ramp off. FmiSession.step itself
               feeds the FMU, so this times the shipped code
  ramp         FmuPlant as it ships, input_ramp on, with its pedal holds on
               the EBS and on a switch between drive and brake (needs #125)

LHR_INPUT_RAMP=1 is the lab build. An FMU from a BobLib with #125 or
later applies input derivatives with no switch.

PROFILE is the request: slalom is solver_bench.py's (speed up to 6 m/s at
1.5 m/s2, then +-0.25 rad every 3 s from 3 s). brake adds two hard stops
and relaunches and a road-wheel step of 0.3 rad.

The CSV has one row per 20 ms step: time, wall and CPU time inside the FMU
calls, wall time of the whole FmuPlant step, the commands at the end of the step and
the plant state. Runtime counters come from the lab build's environment
switches (see lab_patch.py). --set changes an FMU parameter before
initialization, for physics proposals such as pVehicle.motor.tau_tau (the
2 ms motor torque lag) or steeringFilterFrequency (the 50 Hz steering
filter). Those change the plant: they need sign-off before any use.
"""

import argparse
import csv
import math
from pathlib import Path
import time

DT = 0.02
FEEDS = ('zoh', 'steer_ramp', 'steer_fine', 'steer_foh', 'pedal_foh', 'both_foh', 'steer_lag',
         'held', 'ramp')
SHIPPED = ('held', 'ramp')
PROFILES = ('slalom', 'brake')
FINE = 20


def request(profile, t):
    """The speed (m/s) and road-wheel angle (rad) asked for at time t."""
    if profile == 'slalom':
        speed = min(6., 1.5 * t)
        steer = 0. if t < 3. else 0.25 * math.sin(2 * math.pi * (t - 3.) / 3.)
        return speed, steer
    speed = min(8., 2. * t) if t < 8. else (2. if t < 12. else min(7., 2. + 1.5 * (t - 12.)))
    if 20. <= t < 24.:
        speed = 0.
    steer = 0.3 if 5. <= t < 7. else (0.2 * math.sin(2 * math.pi * (t - 13.) / 2.)
                                      if t >= 13. else 0.)
    return speed, steer


class Feed:
    """Replace FmiSession.step so the commands reach the FMU as FEED says."""

    def __init__(self, plant, feed):
        self.plant, self.s, self.feed = plant, plant.session, feed
        self.sent = (0., 0., 0.)
        self.lagged_steer = 0.
        self.rate = plant.geometry.max_steer_rate_rad_s
        self.prev_road = 0.
        self.wall = self.cpu = 0.
        self.s.step = self.step

    def _do(self, t, h, values, slopes):
        s = self.s
        s.slave.setReal(s.inputs, list(values))
        s.slave.setRealInputDerivatives(s.inputs, [1] * 3, list(slopes))
        status = s.slave.doStep(currentCommunicationPoint=t, communicationStepSize=h)
        if status not in (None, 0, 1):
            raise RuntimeError(f'FMU rejected step at {t:.4f} s with status {status}')

    def step(self, dt, controls, hold=()):
        """Feed the commands as FEED says. FmuPlant's pedal holds do not apply here."""
        s, p, f = self.s, self.plant, self.feed
        hw0, a0, b0 = self.sent
        hw1, a1, b1 = controls
        road0, road1 = self.prev_road, p.steering
        self.prev_road = road1
        start, cpu = time.perf_counter(), time.thread_time()
        t = s.time
        if f == 'zoh':
            self._do(t, dt, controls, (0., 0., 0.))
        elif f == 'steer_lag':
            hw = self.lagged_steer
            self.lagged_steer = hw1
            self._do(t, dt, (hw, a1, b1), (0., 0., 0.))
            controls = (hw, a1, b1)
        elif f in ('steer_ramp', 'steer_fine'):
            move = min(dt, abs(road1 - road0) / self.rate)
            if f == 'steer_ramp':
                if hw1 == hw0 or move <= 0.:
                    self._do(t, dt, (hw1, a1, b1), (0., 0., 0.))
                elif move >= dt - 1e-12:
                    self._do(t, dt, (hw0, a1, b1), ((hw1 - hw0) / dt, 0., 0.))
                else:
                    self._do(t, move, (hw0, a1, b1), ((hw1 - hw0) / move, 0., 0.))
                    self._do(t + move, dt - move, (hw1, a1, b1), (0., 0., 0.))
            else:
                h = dt / FINE
                for k in range(FINE):
                    mid = (k + .5) * h
                    hw = hw1 if mid >= move else hw0 + (hw1 - hw0) * mid / move
                    self._do(t + k * h, h, (hw, a1, b1), (0., 0., 0.))
        elif f == 'steer_foh':
            self._do(t, dt, (hw0, a1, b1), ((hw1 - hw0) / dt, 0., 0.))
        elif f == 'pedal_foh':
            self._do(t, dt, (hw1, a0, b0), (0., (a1 - a0) / dt, (b1 - b0) / dt))
        elif f == 'both_foh':
            self._do(t, dt, self.sent, tuple((c - o) / dt for c, o in zip(controls, self.sent, strict=True)))
        else:
            raise ValueError(f)
        self.wall = time.perf_counter() - start
        self.cpu = time.thread_time() - cpu
        self.sent = tuple(controls)
        state = s.state()
        s.time += dt
        return state


class Shipped:
    """Time FmiSession.step as it ships. Unlike Feed, it changes nothing that the FMU gets."""

    def __init__(self, plant):
        self.s, self.inner = plant.session, plant.session.step
        self.sent = (0., 0., 0.)
        self.wall = self.cpu = 0.
        self.s.step = self.step

    def step(self, dt, controls, hold=()):
        """Call the shipped step. The time includes its state read, which Feed leaves out."""
        start, cpu = time.perf_counter(), time.thread_time()
        state = self.inner(dt, controls, hold=hold)
        self.wall = time.perf_counter() - start
        self.cpu = time.thread_time() - cpu
        self.sent = tuple(controls)
        return state


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('feed', choices=FEEDS)
    parser.add_argument('--fmu', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--seconds', type=float, default=30.)
    parser.add_argument('--tolerance', type=float, default=1e-6)
    parser.add_argument('--profile', choices=PROFILES, default='slalom')
    parser.add_argument('--set', action='append', default=[], metavar='NAME=VALUE')
    args = parser.parse_args()
    overrides = {k: float(v) for k, v in (s.split('=', 1) for s in args.set)}

    from fmpy.fmi2 import FMU2Slave
    setup = FMU2Slave.setupExperiment

    def tolerance(self, tolerance=None, startTime=0.0, stopTime=None):
        return setup(self, tolerance=args.tolerance, startTime=startTime, stopTime=stopTime)
    FMU2Slave.setupExperiment = tolerance
    enter = FMU2Slave.enterInitializationMode

    def initialize(self):
        if overrides:
            from fmpy import read_model_description
            refs = {v.name: v.valueReference
                    for v in read_model_description(str(args.fmu)).modelVariables}
            self.setReal([refs[k] for k in overrides], list(overrides.values()))
            self.overrides = [refs[k] for k in overrides]
        return enter(self)
    FMU2Slave.enterInitializationMode = initialize

    from lhr_sim_fmu.plant import FmuPlant
    from lhr_vehicle import load_vehicle
    # Feed replaces the step, so for its feeds input_ramp=False only skips the
    # runtime check. The shipped feeds set it as FmuPlant would.
    plant = FmuPlant(load_vehicle(), (0., 0., 0.), args.fmu, input_ramp=args.feed == 'ramp')
    feed = Shipped(plant) if args.feed in SHIPPED else Feed(plant, args.feed)
    if overrides:
        slave = plant.session.slave
        check = slave.getReal(slave.overrides)
        if check != list(overrides.values()):
            raise RuntimeError(f'parameters not set: {overrides}, read back {check}')
    steps = round(args.seconds / DT)
    names = ('t', 'fmu_ms', 'fmu_cpu_ms', 'plant_ms', 'handwheel', 'accel', 'brake', 'x', 'y', 'yaw',
             'u', 'v', 'yaw_rate', 'ws_fl', 'ws_fr', 'ws_rl', 'ws_rr', 'ax', 'ay', 'az')
    begin = time.perf_counter()
    try:
        with open(args.out, 'w', newline='') as out:
            w = csv.writer(out, lineterminator='\n')
            w.writerow(names)
            for _ in range(steps):
                speed, steer = request(args.profile, plant.time)
                tick = time.perf_counter()
                plant.step(DT, speed, steer)
                whole = time.perf_counter() - tick
                sensors = plant.sensors
                w.writerow([f'{plant.time:.2f}', f'{feed.wall * 1e3:.3f}',
                            f'{feed.cpu * 1e3:.3f}', f'{whole * 1e3:.3f}',
                            *(f'{c:.12g}' for c in feed.sent),
                            *(f'{c:.12g}' for c in plant.native),
                            *(f'{c:.12g}' for c in sensors.wheel_speed),
                            *(f'{c:.12g}' for c in sensors.acceleration)])
    finally:
        plant.close()
    print(f'{args.feed} {args.profile} tol {args.tolerance:g}: {steps} steps in '
          f'{time.perf_counter() - begin:.1f} s')


if __name__ == '__main__':
    main()
