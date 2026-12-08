"""
Fit the ground plane in one LiDAR scan, so heights follow body roll and pitch.

The detector cuts heights in base_link. It moves each scan there through
the fixed sensor mount, so the scan rolls and pitches with the body, but TF
is planar: base_link does not roll or pitch over the ground. When the body
tilts, the ground on one side rises into a fixed height band and clusters
into false cones. At 1 degree of roll, ground beyond about 8.6 m to the
side passes a 0.15 m cut. A plane fitted to each scan follows body roll and
pitch, a road grade and a small mount error.

The fit (``fit_ground_plane``):

1. Take every k-th point of the scan, so that at most ``max_points``
   remain. This bounds the cost of the fit.
2. Pick candidates: points between ``min_range`` and ``max_range`` of
   horizontal distance from the sensor, outside the car's own box, and no
   more than ``window`` above or below base_link's nominal ground (z = 0).
3. Fit ``z = slope_x * x + slope_y * y + height`` by least squares.
4. Keep the candidates within ``inlier_threshold`` of that plane, and fit
   again. Do this ``trim_passes`` times. The trims remove cone and clutter
   returns that the window let in.
5. Reject the plane, and use the fixed band for this scan, if there are
   too few candidates or inliers, if the inliers do not spread across the
   ground around the car, if its tilt exceeds ``max_tilt_deg``, or if it is
   more than ``max_offset`` from the base_link origin.

The fit is deterministic: no random sampling, and the same scan always
gives the same plane. It has no ROS dependency, so it is unit-testable and
ports to C++ step by step.
"""

from dataclasses import dataclass, fields
import math

import numpy as np

# 'band' keeps the fixed base_link height band. 'plane' cuts heights above
# the plane fitted to each scan.
GROUND_MODELS = ('band', 'plane')

# The C++ port checks parity with this node at its default parameters
# (#372), so the default stays 'band' until that core fits the plane too.
DEFAULT_GROUND_MODEL = 'band'

# Node parameter name -> default. The node declares these, and the Gazebo
# launch file declares its lidar_<name> arguments from the same table, so
# the two defaults cannot drift apart.
GROUND_FIT_DEFAULTS = {
    'ground_fit_max_points': 5000,
    'ground_fit_min_range': 1.0,
    'ground_fit_max_range': 15.0,
    'ground_fit_window': 0.3,
    'ground_fit_inlier_threshold': 0.08,
    'ground_fit_trim_passes': 2,
    'ground_fit_min_inliers': 200,
    'ground_fit_min_spread': 1.0,
    'ground_fit_max_tilt_deg': 5.0,
    'ground_fit_max_offset': 0.15,
}

# Why a fit was used or rejected.
OK = 'ok'
TOO_FEW_POINTS = 'too_few_points'
TOO_FEW_INLIERS = 'too_few_inliers'
DEGENERATE = 'degenerate'
TILT = 'tilt'
OFFSET = 'offset'

_PREFIX = 'ground_fit_'
_INTEGERS = ('max_points', 'trim_passes', 'min_inliers')


@dataclass(frozen=True)
class GroundFitConfig:
    """Thresholds for one ground fit. Distances in metres."""

    max_points: int = GROUND_FIT_DEFAULTS['ground_fit_max_points']
    min_range: float = GROUND_FIT_DEFAULTS['ground_fit_min_range']
    max_range: float = GROUND_FIT_DEFAULTS['ground_fit_max_range']
    window: float = GROUND_FIT_DEFAULTS['ground_fit_window']
    inlier_threshold: float = GROUND_FIT_DEFAULTS['ground_fit_inlier_threshold']
    trim_passes: int = GROUND_FIT_DEFAULTS['ground_fit_trim_passes']
    min_inliers: int = GROUND_FIT_DEFAULTS['ground_fit_min_inliers']
    min_spread: float = GROUND_FIT_DEFAULTS['ground_fit_min_spread']
    max_tilt_deg: float = GROUND_FIT_DEFAULTS['ground_fit_max_tilt_deg']
    max_offset: float = GROUND_FIT_DEFAULTS['ground_fit_max_offset']

    def __post_init__(self):
        values = {item.name: getattr(self, item.name) for item in fields(self)}
        for name in _INTEGERS:
            if isinstance(values[name], bool) or not isinstance(values[name], int):
                raise ValueError(f'{_PREFIX}{name} must be an integer')
        if not all(math.isfinite(value) for value in values.values()):
            raise ValueError('Ground fit parameters must be finite')
        if not 0.0 <= self.min_range < self.max_range:
            raise ValueError('Require 0 <= ground_fit_min_range < ground_fit_max_range')
        if self.window <= 0.0 or self.inlier_threshold <= 0.0 or self.max_offset <= 0.0:
            raise ValueError(
                'ground_fit_window, ground_fit_inlier_threshold and ground_fit_max_offset '
                'must be positive')
        if self.min_spread < 0.0:
            raise ValueError('ground_fit_min_spread must not be negative')
        if not 0.0 < self.max_tilt_deg < 90.0:
            raise ValueError('ground_fit_max_tilt_deg must be between 0 and 90 degrees')
        if self.trim_passes < 0:
            raise ValueError('ground_fit_trim_passes must not be negative')
        # Three points define a plane. Fewer cannot reject anything.
        if not 3 <= self.min_inliers <= self.max_points:
            raise ValueError('Require 3 <= ground_fit_min_inliers <= ground_fit_max_points')

    @classmethod
    def from_parameters(cls, values):
        """Build a config from node parameter names, ``ground_fit_<field>``."""
        return cls(**{item.name: values[_PREFIX + item.name] for item in fields(cls)})


@dataclass(frozen=True)
class GroundPlane:
    """
    One scan's ground: ``z = slope_x * x + slope_y * y + height`` in base_link.

    ``reason`` is ``OK`` for a plane the detector uses. Any other value is a
    fallback to the fixed band. A rejected plane keeps its coefficients for
    the log, except after ``TOO_FEW_POINTS``, where they are NaN.
    ``candidates`` and ``inliers`` count sampled points.
    """

    slope_x: float
    slope_y: float
    height: float
    candidates: int
    inliers: int
    reason: str

    @property
    def valid(self) -> bool:
        """Return whether the detector uses this plane."""
        return self.reason == OK

    @property
    def roll(self) -> float:
        """Return body roll over this ground, radians. Positive lifts the left side."""
        return math.atan(-self.slope_y)

    @property
    def pitch(self) -> float:
        """Return body pitch over this ground, radians. Positive puts the nose down."""
        return math.atan(self.slope_x / math.hypot(1.0, self.slope_y))

    @property
    def tilt(self) -> float:
        """Return the angle between this plane and base_link's x-y plane, radians."""
        return math.atan(math.hypot(self.slope_x, self.slope_y))

    @property
    def offset(self) -> float:
        """Return the signed distance from the base_link origin up to the plane, metres."""
        return self.height / math.sqrt(1.0 + self.slope_x ** 2 + self.slope_y ** 2)

    def heights(self, points: np.ndarray) -> np.ndarray:
        """Return each point's distance above the plane, metres, for Nx3 points."""
        scale = 1.0 / math.sqrt(1.0 + self.slope_x ** 2 + self.slope_y ** 2)
        return (points[:, 2] - self.slope_x * points[:, 0] - self.slope_y * points[:, 1]
                - self.height) * scale


def _least_squares(x, y, z):
    """
    Fit ``z = a x + b y + c`` and return (a, b, c, spread).

    The sums are taken about the means, which keeps them well conditioned in
    float64. ``spread`` is the standard deviation of the points along their
    narrowest horizontal direction: near zero, the points lie on a line and
    cannot fix the tilt across it.
    """
    count = len(z)
    mean_x, mean_y, mean_z = x.mean(), y.mean(), z.mean()
    dx, dy, dz = x - mean_x, y - mean_y, z - mean_z

    # einsum, not @: a BLAS dot can start threads, and on 10^4 points that
    # costs 20 times the arithmetic.
    def dot(u, v):
        return float(np.einsum('i,i->', u, v))

    sxx, sxy, syy = dot(dx, dx), dot(dx, dy), dot(dy, dy)
    sxz, syz = dot(dx, dz), dot(dy, dz)
    half_gap = math.hypot(0.5 * (sxx - syy), sxy)
    spread = math.sqrt(max(0.5 * (sxx + syy) - half_gap, 0.0) / count)
    det = sxx * syy - sxy * sxy
    if not det > 0.0:
        return math.nan, math.nan, math.nan, 0.0
    a = (syy * sxz - sxy * syz) / det
    b = (sxx * syz - sxy * sxz) / det
    return a, b, float(mean_z - a * mean_x - b * mean_y), spread


def fit_ground_plane(points: np.ndarray, sensor_xy, config: GroundFitConfig,
                     car_box=None) -> GroundPlane:
    """
    Fit the ground plane to one scan's likely ground returns.

    ``points`` is Nx3 in base_link, whose origin is at nominal ground level.
    ``sensor_xy`` is the sensor's base_link position, the centre of the
    candidate ring. ``car_box`` is ``(x_min, x_max, half_width)``, the car's
    own footprint in base_link, whose returns are never candidates.
    """
    step = -(-len(points) // config.max_points)
    # One contiguous row per axis: column views of Nx3 are strided, and every
    # pass over them costs several times more.
    x, y, z = np.ascontiguousarray(points[::max(step, 1)].T, dtype=np.float64)
    dx, dy = x - sensor_xy[0], y - sensor_xy[1]
    range_sq = dx * dx + dy * dy
    mask = ((range_sq >= config.min_range ** 2) & (range_sq <= config.max_range ** 2)
            & (np.abs(z) <= config.window))
    if car_box is not None:
        x_min, x_max, half_width = car_box
        mask &= ~((x > x_min) & (x < x_max) & (np.abs(y) < half_width))
    cx, cy, cz = x[mask], y[mask], z[mask]
    candidates = len(cz)
    if candidates < config.min_inliers:
        return GroundPlane(math.nan, math.nan, math.nan, candidates, 0, TOO_FEW_POINTS)

    keep = np.ones(candidates, dtype=bool)
    a = b = c = math.nan
    for _ in range(config.trim_passes + 1):
        count = int(np.count_nonzero(keep))
        if count < config.min_inliers:
            return GroundPlane(a, b, c, candidates, count, TOO_FEW_INLIERS)
        a, b, c, spread = _least_squares(cx[keep], cy[keep], cz[keep])
        if spread < config.min_spread or not math.isfinite(a):
            return GroundPlane(a, b, c, candidates, count, DEGENERATE)
        keep = np.abs(cz - (a * cx + b * cy + c)) <= config.inlier_threshold

    plane = GroundPlane(a, b, c, candidates, int(np.count_nonzero(keep)), OK)
    if plane.inliers < config.min_inliers:
        reason = TOO_FEW_INLIERS
    elif plane.tilt > math.radians(config.max_tilt_deg):
        reason = TILT
    elif abs(plane.offset) > config.max_offset:
        reason = OFFSET
    else:
        return plane
    return GroundPlane(a, b, c, candidates, plane.inliers, reason)
