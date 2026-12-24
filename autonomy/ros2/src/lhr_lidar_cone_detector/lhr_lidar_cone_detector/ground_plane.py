"""
Fit the ground plane in one LiDAR scan with the detector's C++ fit.

``ground_plane.hpp`` gives the steps of the fit and their reasons. This module
gives launch files and offline tools the same fit, the same defaults and the
same checks as the node, on NumPy arrays.
"""

from dataclasses import dataclass, fields

import lhr_lidar_cone_detector_core as core
import numpy as np

# 'band' keeps the fixed base_link height band. 'plane' cuts heights above
# the plane fitted to each scan.
GROUND_MODELS = ('band', 'plane')
DEFAULT_GROUND_MODEL = core.DetectorConfig().ground_model

# Why a fit was used or rejected (reason_name in ground_plane.cpp).
OK = 'ok'
TOO_FEW_POINTS = 'too_few_points'
TOO_FEW_INLIERS = 'too_few_inliers'
DEGENERATE = 'degenerate'
TILT = 'tilt'
OFFSET = 'offset'

_PREFIX = 'ground_fit_'
_DEFAULTS = core.GroundFitConfig()
_INTEGERS = ('max_points', 'trim_passes', 'min_inliers')


@dataclass(frozen=True)
class GroundFitConfig:
    """Thresholds for one ground fit, checked by the C++ core. Distances in metres."""

    max_points: int = _DEFAULTS.max_points
    min_range: float = _DEFAULTS.min_range
    max_range: float = _DEFAULTS.max_range
    window: float = _DEFAULTS.window
    inlier_threshold: float = _DEFAULTS.inlier_threshold
    trim_passes: int = _DEFAULTS.trim_passes
    min_inliers: int = _DEFAULTS.min_inliers
    min_spread: float = _DEFAULTS.min_spread
    max_tilt_deg: float = _DEFAULTS.max_tilt_deg
    max_offset: float = _DEFAULTS.max_offset

    def __post_init__(self):
        # ROS types the node's parameters. Here nothing does, so refuse a
        # wrong type by name before C++ converts it.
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


# Node parameter name -> default. The Gazebo launch file declares its
# lidar_<name> arguments from this table, so the two defaults cannot differ.
GROUND_FIT_DEFAULTS = {
    _PREFIX + item.name: getattr(_DEFAULTS, item.name) for item in fields(GroundFitConfig)}


class GroundPlane(core.GroundPlane):
    """The C++ plane, with ``heights`` as a NumPy array."""

    def heights(self, points):
        """Return each point's distance above the plane, metres, for Nx3 points."""
        return np.asarray(super().heights(np.ascontiguousarray(points, dtype=float)))


def fit_ground_plane(points, sensor_xy, config, car_box):
    """
    Fit the ground plane to one scan's likely ground returns.

    ``points`` is Nx3 in base_link, whose origin is at nominal ground level.
    ``sensor_xy`` is the sensor's base_link position, the centre of the
    candidate ring. ``car_box`` is ``(x_min, x_max, half_width)``, the car's
    own footprint in base_link, whose returns are never candidates.
    """
    plane = core.fit_ground_plane(
        np.ascontiguousarray(points, dtype=float).reshape(-1, 3), tuple(sensor_xy),
        config.cpp(), tuple(car_box))
    return GroundPlane(plane.slope_x, plane.slope_y, plane.height, plane.candidates,
                       plane.inliers, plane.reason)
