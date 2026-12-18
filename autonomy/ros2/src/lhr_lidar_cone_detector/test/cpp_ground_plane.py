"""
Give lhr_perception.ground_plane's API on the C++ core.

test_cpp_core.py loads lhr_perception's ground fit tests with this module in
place of the Python one, so every case runs on the C++ fit. The defaults,
the checks, the fit and the plane's angles and heights all come from C++.
The tables and reason names come from the Python module, so the cases also
check that C++ gives the same ones.
"""

from dataclasses import dataclass, fields

import lhr_lidar_cone_detector_core as core
from lhr_perception.ground_plane import (
    DEGENERATE,
    GROUND_FIT_DEFAULTS,
    GROUND_MODELS,
    OFFSET,
    OK,
    TILT,
    TOO_FEW_INLIERS,
    TOO_FEW_POINTS,
)
import numpy as np

__all__ = [
    'DEFAULT_GROUND_MODEL', 'DEGENERATE', 'fit_ground_plane', 'GROUND_FIT_DEFAULTS',
    'GROUND_MODELS', 'GroundFitConfig', 'GroundPlane', 'OFFSET', 'OK', 'TILT',
    'TOO_FEW_INLIERS', 'TOO_FEW_POINTS',
]

DEFAULT_GROUND_MODEL = core.DetectorConfig().ground_model

_PREFIX = 'ground_fit_'
_CPP_DEFAULTS = core.GroundFitConfig()
_INTEGERS = ('max_points', 'trim_passes', 'min_inliers')


@dataclass(frozen=True)
class GroundFitConfig:
    """Thresholds for one ground fit, checked by the C++ core. Distances in metres."""

    max_points: int = _CPP_DEFAULTS.max_points
    min_range: float = _CPP_DEFAULTS.min_range
    max_range: float = _CPP_DEFAULTS.max_range
    window: float = _CPP_DEFAULTS.window
    inlier_threshold: float = _CPP_DEFAULTS.inlier_threshold
    trim_passes: int = _CPP_DEFAULTS.trim_passes
    min_inliers: int = _CPP_DEFAULTS.min_inliers
    min_spread: float = _CPP_DEFAULTS.min_spread
    max_tilt_deg: float = _CPP_DEFAULTS.max_tilt_deg
    max_offset: float = _CPP_DEFAULTS.max_offset

    def __post_init__(self):
        # The C++ fields are int64, and ROS types the node parameters, so only
        # Python can pass another type. Refuse it as the Python config does.
        for name in _INTEGERS:
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f'{_PREFIX}{name} must be an integer')
        self.cpp().validate()

    def cpp(self):
        """Return the C++ config with these values."""
        config = core.GroundFitConfig()
        for item in fields(self):
            setattr(config, item.name, getattr(self, item.name))
        return config

    @classmethod
    def from_parameters(cls, values):
        """Build a config from node parameter names, ``ground_fit_<field>``."""
        return cls(**{item.name: values[_PREFIX + item.name] for item in fields(cls)})


class GroundPlane(core.GroundPlane):
    """The C++ plane, with heights as a NumPy array like the Python plane."""

    def heights(self, points):
        """Return each point's distance above the plane, metres, for Nx3 points."""
        return np.asarray(super().heights(np.ascontiguousarray(points, dtype=float)))


def fit_ground_plane(points, sensor_xy, config, car_box):
    """Fit the ground plane to one scan on the C++ core."""
    plane = core.fit_ground_plane(
        np.ascontiguousarray(points, dtype=float).reshape(-1, 3), tuple(sensor_xy),
        config.cpp(), tuple(car_box))
    return GroundPlane(plane.slope_x, plane.slope_y, plane.height, plane.candidates,
                       plane.inliers, plane.reason)
