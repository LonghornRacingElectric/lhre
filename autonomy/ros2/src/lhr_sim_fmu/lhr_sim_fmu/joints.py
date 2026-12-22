"""Turn accepted FMU samples into the viewer's joint values, free of ROS."""

from lhr_vehicle.articulation import JOINTS, TRAVEL

CORNERS = ('FL', 'FR', 'RL', 'RR')
SPIN = tuple(f'wheelSpinAngle{corner}' for corner in CORNERS)
SPRING = tuple(f'springLength{corner}' for corner in CORNERS)


class JointTracker:
    """
    Map each accepted step's viewer outputs onto ``JOINTS``, at true scale.

    Each value comes from the artifact when it has the output, and otherwise
    from the stand-in below, so an artifact from before the #454 rebuild
    still steers and spins its wheels:

    - heave and spring travel are measured from the first sample, the car at
      rest, so the drawn car at rest is the CAD's design pose. Travel has no
      stand-in: ``published`` leaves it out, and the viewer derives it from
      the body's motion;
    - roll and pitch are the FMU's own angles, zero when absent;
    - steer falls back to the applied bicycle angle on both wheels;
    - spin falls back to the trapezoidal integral of the hub speeds.
    """

    def __init__(self):
        self._first = None
        self._time = None
        self._speed = None
        self._spin = [0.0] * len(CORNERS)

    def update(self, time, visual, wheel_speed, steering):
        """Return positions in ``JOINTS`` order for one accepted sample."""
        if self._first is None:
            self._first = dict(visual)
        if self._time is not None:
            dt = time - self._time
            self._spin = [angle + 0.5 * (before + now) * dt for angle, before, now
                          in zip(self._spin, self._speed, wheel_speed)]
        self._time, self._speed = time, tuple(wheel_speed)
        if all(name in visual for name in SPIN):
            spin = [visual[name] for name in SPIN]
        else:
            spin = list(self._spin)
        travel = [self._first[name] - visual[name] if name in visual else 0.0
                  for name in SPRING]
        values = {
            'body_heave': visual['heave'] - self._first['heave'] if 'heave' in visual else 0.0,
            'body_roll': visual.get('roll', 0.0),
            'body_pitch': visual.get('pitch', 0.0),
            'steer_fl': visual.get('leftSteerAngle', steering),
            'steer_fr': visual.get('rightSteerAngle', steering),
            **{f'spin_{c.lower()}': v for c, v in zip(CORNERS, spin)},
            **{f'travel_{c.lower()}': v for c, v in zip(CORNERS, travel)},
        }
        return [float(values[name]) for name in JOINTS]

    @staticmethod
    def published(visual, positions):
        """Return the names and positions to publish: a corner's travel only if measured."""
        measured = {travel for travel, spring in zip(TRAVEL, SPRING) if spring in visual}
        pairs = [(name, value) for name, value in zip(JOINTS, positions)
                 if name not in TRAVEL or name in measured]
        return [name for name, _ in pairs], [value for _, value in pairs]
