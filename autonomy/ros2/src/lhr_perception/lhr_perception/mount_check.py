"""Compare the LiDAR mount roll and pitch with gravity from the Mid-360 accelerometer."""

import math
from typing import NamedTuple

import numpy as np

# Issue #479 proposes 1 deg. A mount error of 1 deg moves a cone at 10 m by about 17 cm.
DEFAULT_LIMIT_RAD = math.radians(1.0)


class MountCheck(NamedTuple):
    """Sensor roll and pitch from gravity, and the angle to the configured mount."""

    roll_rad: float
    pitch_rad: float
    error_rad: float
    ok: bool


def gravity_up(roll_rad, pitch_rad):
    """Return the unit vector that a still accelerometer reads at a URDF roll and pitch."""
    # Third row of Rz(yaw) Ry(pitch) Rx(roll): yaw does not change it.
    return np.array([-math.sin(pitch_rad), math.sin(roll_rad) * math.cos(pitch_rad),
                     math.cos(roll_rad) * math.cos(pitch_rad)])


def check_mount(accel, expected_up, limit_rad=DEFAULT_LIMIT_RAD):
    """
    Check a parked window of accelerometer samples against the expected up vector.

    accel is an N by 3 array in the sensor frame, in any unit (g or m/s^2).
    Only its direction counts. expected_up is a vector in the sensor frame,
    for example gravity_up(*vehicle.lidar_rpy_rad[:2]). Give samples from a
    still car on level ground only. Any acceleration of the car tilts the
    result.

    Roll is in -pi to pi for an upright mount. For an upside-down mount
    (expected_up z below zero), roll is in 0 to 2 pi, so it stays near pi.
    """
    samples = np.asarray(accel, dtype=float)
    if samples.ndim != 2 or samples.shape[1] != 3:
        raise ValueError(f'Accelerometer window must be N x 3, not {samples.shape}')
    if not len(samples) or not np.isfinite(samples).all():
        raise ValueError('Accelerometer window must be nonempty and finite')
    mean = samples.mean(axis=0)
    expected = np.asarray(expected_up, dtype=float)
    if not np.isfinite(expected).all():
        raise ValueError('Expected up vector must be finite')
    if np.linalg.norm(mean) == 0. or np.linalg.norm(expected) == 0.:
        raise ValueError('Accelerometer window has no gravity direction')
    error = math.atan2(np.linalg.norm(np.cross(mean, expected)), mean @ expected)
    centre = math.pi if expected[2] < 0. else 0.
    roll = centre + math.remainder(math.atan2(mean[1], mean[2]) - centre, 2. * math.pi)
    return MountCheck(roll,
                      math.atan2(-mean[0], math.hypot(mean[1], mean[2])),
                      error, error <= limit_rad)
