"""Spot a body tilt that the FMU holds while the car stands still. No ROS."""

import math

# From the 12/8 gates (#462): in 41 healthy runs the body never tilted more
# than 0.044 deg while the car stood still, and 0.30 deg while it drove.
# Two runs held 0.69 deg at standstill after a step in the FMU's suspension
# state. 0.25 deg sits well clear of both.
TILT_DEG = 0.25
SPEED_MPS = 0.1
HOLD_S = 2.0


class StuckTilt:
    """
    Count episodes of roll or pitch above a limit while the car stands still.

    An episode starts once the car has been slower than ``speed_mps`` with
    roll or pitch above ``tilt_deg`` for ``hold_s``, and ends when either
    condition clears. A car at rest sits level on its springs, so a held
    tilt there points at the plant, not at the driving. The tilt itself is
    left alone: the sensors and perception must see what the FMU says.
    """

    def __init__(self, tilt_deg=TILT_DEG, speed_mps=SPEED_MPS, hold_s=HOLD_S):
        for name, value in (('tilt_deg', tilt_deg), ('speed_mps', speed_mps),
                            ('hold_s', hold_s)):
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f'stuck tilt {name} must be finite and positive')
        self.tilt_deg, self.speed_mps, self.hold_s = tilt_deg, speed_mps, hold_s
        self.episodes, self.worst_deg = 0, 0.
        self._since, self._spell_deg, self._counted = None, 0., False

    def update(self, time, roll, pitch, speed):
        """Feed one accepted step (s, rad, rad, m/s); return True when an episode starts."""
        tilt = math.degrees(max(abs(roll), abs(pitch)))
        if abs(speed) >= self.speed_mps or tilt <= self.tilt_deg:
            self._since, self._spell_deg, self._counted = None, 0., False
            return False
        if self._since is None:
            self._since = time
        self._spell_deg = max(self._spell_deg, tilt)
        # A nanosecond of slack, so float step times reach the hold exactly.
        started = not self._counted and time - self._since >= self.hold_s - 1e-9
        if started:
            self._counted = True
            self.episodes += 1
        if self._counted:
            self.worst_deg = max(self.worst_deg, self._spell_deg)
        return started

    def record(self, time, roll, pitch):
        """Return the summary the node publishes, as plain data."""
        return {'episodes': self.episodes, 'worst_deg': round(self.worst_deg, 4),
                'fmu_time_sec': round(time, 3), 'roll_deg': round(math.degrees(roll), 4),
                'pitch_deg': round(math.degrees(pitch), 4), 'tilt_deg': self.tilt_deg,
                'speed_mps': self.speed_mps, 'hold_s': self.hold_s}
