"""Where the FMU plant's solve time goes, one way of feeding it per run.

    python3 solver_bench.py VARIANT --fmu OrionFMI.fmu --out run.csv [--seconds 30]

Drives the gate's FmuPlant without ROS or Gazebo through one fixed request:
speed up to 6 m/s, then a slalom of +-0.25 rad road-wheel angle every 3 s.
FmuPlant turns that into handwheel and pedal commands every 20 ms step (a
rate-limited handwheel and a P controller on the plant's own speed), so the
inputs change at every step. VARIANT changes only how they reach the FMU:

  zoh      as the gate does: set the new commands, hold them over the step
  zoh_lag  the previous step's commands, held: zoh delayed by one step
  foh      start from the previous commands and pass the change over the
           step as fmi2SetRealInputDerivatives, asking the FMU to ramp to the
           new ones (the FMU declares canInterpolateInputs). If the FMU
           ignored the ramp inside the step, this would match zoh_lag
  hold5    new commands only every 5th step (100 ms), held in between
  hold25   new commands only every 25th step (0.5 s)
  const    zoh until 5 s, then the commands at 5 s held for good

The CSV has one row per step: time, wall time of the FMU step, whether any
input jumped at its start, the three inputs and the plant state. Run it with
LHR_CVODE_STATS set to a path and an FMU from rebuild_fmu.sh's stats build to
get CVODE's counters for every call too.
"""

import argparse
import csv
import math
from pathlib import Path
import time

DT = 0.02
VARIANTS = ('zoh', 'zoh_lag', 'foh', 'hold5', 'hold25', 'const')


def request(t):
    """The speed (m/s) and road-wheel angle (rad) asked for at time t."""
    speed = min(6., 1.5 * t)
    steer = 0. if t < 3. else 0.25 * math.sin(2 * math.pi * (t - 3.) / 3.)
    return speed, steer


class Feed:
    """Replace FmiSession.step so the commands reach the FMU as VARIANT says."""

    def __init__(self, session, variant):
        self.s, self.variant = session, variant
        self.sent = (0., 0., 0.)  # what the FMU holds now
        self.index, self.jumped, self.wall = 0, False, 0.
        session.step = self.step

    def step(self, dt, controls, hold=()):
        """Feed the commands as VARIANT says. FmuPlant's pedal holds do not apply here."""
        s, v, i = self.s, self.variant, self.index
        if v == 'zoh_lag':
            new, ramp = self.lagged if i else (0., 0., 0.), None
            self.lagged = tuple(controls)
        elif v == 'foh':
            new = self.sent
            ramp = [(c - p) / dt for c, p in zip(controls, self.sent, strict=True)]
        elif v in ('hold5', 'hold25'):
            every = 5 if v == 'hold5' else 25
            new, ramp = (tuple(controls) if i % every == 0 else self.sent), None
        elif v == 'const':
            new, ramp = (tuple(controls) if s.time < 5. - 1e-9 else self.sent), None
        else:
            new, ramp = tuple(controls), None
        self.jumped = any(a != b for a, b in zip(new, self.sent, strict=True))
        start = time.perf_counter()
        s.slave.setReal(s.inputs, list(new))
        if ramp is not None:
            s.slave.setRealInputDerivatives(s.inputs, [1] * len(ramp), ramp)
        status = s.slave.doStep(currentCommunicationPoint=s.time, communicationStepSize=dt)
        self.wall = time.perf_counter() - start
        if status not in (None, 0, 1):
            raise RuntimeError(f'FMU rejected step at {s.time:.3f} s with status {status}')
        # With a ramp, the FMU ends the step at the new commands.
        self.sent = tuple(controls) if ramp is not None else new
        state = s.state()
        s.time += dt
        self.index += 1
        return state


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('variant', choices=VARIANTS)
    parser.add_argument('--fmu', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--seconds', type=float, default=30.)
    parser.add_argument('--keep-extracted', action='store_true',
                        help='leave the unpacked FMU in place, for perf to read symbols')
    args = parser.parse_args()

    from lhr_sim_fmu.plant import FmuPlant
    from lhr_vehicle import load_vehicle
    # This study measured commands held over each step.
    plant = FmuPlant(load_vehicle(), (0., 0., 0.), args.fmu, input_ramp=False)
    feed = Feed(plant.session, args.variant)
    steps = round(args.seconds / DT)
    names = ('t', 'wall_ms', 'jumped', 'handwheel', 'accel', 'brake', 'x', 'y', 'yaw',
             'u', 'v', 'yaw_rate', 'ws_fl', 'ws_fr', 'ws_rl', 'ws_rr', 'ax', 'ay')
    begin = time.perf_counter()
    try:
        with open(args.out, 'w', newline='') as f:
            w = csv.writer(f, lineterminator='\n')
            w.writerow(names)
            for _ in range(steps):
                speed, steer = request(plant.time)
                plant.step(DT, speed, steer)
                x, y, yaw, u, v, r = plant.session.state()
                sensors = plant.sensors
                w.writerow([f'{plant.time:.2f}', f'{feed.wall * 1e3:.3f}', int(feed.jumped),
                            *(f'{c:.9g}' for c in feed.sent),
                            *(f'{c:.9g}' for c in (x, y, yaw, u, v, r)),
                            *(f'{c:.9g}' for c in sensors.wheel_speed),
                            *(f'{c:.9g}' for c in sensors.acceleration[:2])])
    finally:
        if args.keep_extracted:
            print(f'unpacked FMU kept at {plant.session.directory}')
            plant.session.directory = None
        plant.close()
    print(f'{args.variant}: {steps} steps in {time.perf_counter() - begin:.1f} s')


if __name__ == '__main__':
    main()
