"""
Fit the rules skidpad layout to uncolored cones, starting from the staging prior.

The car stages at a known spot (DD.4.3), so the layout is known before any
cone is seen, to within how well the car was staged. The fit only has to
correct that: it assigns each cone to the nearest of the four rings,
solves for the rigid layout pose, drops cones that do not fit and solves
again until the assignment stops changing. Color plays no part in the fit.
LiDAR side labels mean nothing on a circle, and from staging the camera
sees too few cones to be a gate, so camera color is a separate check.
"""

import math

from lhr_trackgen.skidpad_geometry import (
    CENTER_SEPARATION, INNER_CONE_RADIUS, OUTER_CONE_RADIUS)
import numpy as np
from scipy.optimize import least_squares

FIT_DEFAULTS = {
    'fit_inlier_distance': 0.3,
    'fit_rms_limit': 0.15,
    'fit_min_cones_per_circle': 6,
    'fit_min_arc_deg': 60.0,
    'fit_max_offset_m': 1.5,
    'fit_max_heading_deg': 10.0,
}

# Ring index = 2 * circle + ring: circle 0 is left, 1 right; ring 0 inner, 1 outer.
RADII = np.array([INNER_CONE_RADIUS, OUTER_CONE_RADIUS, INNER_CONE_RADIUS, OUTER_CONE_RADIUS])
OFFSETS = np.array([-1.0, -1.0, 1.0, 1.0]) * CENTER_SEPARATION / 2.0
# The color each ring should be, blue 0 and yellow 1 (skidpad_geometry.skidpad_cones).
RING_COLORS = np.array([0, 1, 1, 0])
# Prior errors bigger than the fine gate are pulled in by a first, wide pass.
_WIDE_GATE_M = 1.0


def _wrap(angle):
    return math.atan2(math.sin(angle), math.cos(angle))


def layout_residuals(pose, points, assignment):
    """Return radial residuals to the assigned rings and their analytic Jacobian."""
    offsets = OFFSETS[assignment]
    c, s = math.cos(pose[2]), math.sin(pose[2])
    centers = np.asarray(pose[:2]) + offsets[:, None] * np.array([c, s])
    delta = points - centers
    distance = np.linalg.norm(delta, axis=1)
    # A detection at a center is not a usable radial observation.
    safe = np.maximum(distance, 1e-9)
    jacobian = np.column_stack([
        -delta[:, 0] / safe, -delta[:, 1] / safe,
        offsets * (delta[:, 0] * s - delta[:, 1] * c) / safe])
    return distance - RADII[assignment], jacobian


def nearest_rings(pose, points):
    """Return each point's signed residual to its nearest ring and that ring's index."""
    c, s = math.cos(pose[2]), math.sin(pose[2])
    centers = np.asarray(pose[:2]) + OFFSETS[:, None] * np.array([c, s])
    residual = np.linalg.norm(points[:, None, :] - centers[None], axis=2) - RADII
    assignment = np.argmin(np.abs(residual), axis=1)
    return residual[np.arange(len(points)), assignment], assignment


def _unique(points):
    points = np.asarray(points, dtype=float).reshape(-1, 2)
    points = points[np.isfinite(points).all(axis=1)]
    kept = []
    for point in points[np.lexsort((points[:, 1], points[:, 0]))]:
        # One cone reported twice must not count as two.
        if all(np.linalg.norm(point - other) >= 0.4 for other in kept):
            kept.append(point)
    return np.asarray(kept).reshape(-1, 2)


def fit_layout(points, prior, limits, start=None):
    """
    Fit the layout pose (x, y, yaw) to cone positions, or return None.

    prior is the pose the fit may not stray from by more than
    fit_max_offset_m or fit_max_heading_deg; start, if given, is where the
    solve begins instead. Returns the pose, the inlier RMS and the support
    on each circle and each ring.
    """
    points = _unique(points)
    minimum = int(limits['fit_min_cones_per_circle'])
    if len(points) < 2 * minimum:
        return None
    prior = np.asarray(prior, dtype=float)
    pose = np.array(prior if start is None else start, dtype=float)
    threshold = float(limits['fit_inlier_distance'])
    inliers = assignment = None
    converged = False
    for iteration in range(12):
        gate = max(_WIDE_GATE_M, threshold) if iteration < 2 else threshold
        residual, assignment = nearest_rings(pose, points)
        inliers = np.abs(residual) <= gate
        if np.count_nonzero(inliers) < 2 * minimum:
            return None
        kept, rings = points[inliers], assignment[inliers]
        result = least_squares(
            lambda value: layout_residuals(value, kept, rings)[0], pose,
            jac=lambda value: layout_residuals(value, kept, rings)[1],
            loss='soft_l1', f_scale=0.1, max_nfev=50)
        if not result.success:
            return None
        pose = result.x
        pose[2] = _wrap(pose[2])
        residual, updated = nearest_rings(pose, points)
        settled = np.abs(residual) <= threshold
        if iteration >= 2 and np.array_equal(updated, assignment) and np.array_equal(
                settled, inliers):
            converged = True
            break
    if not converged:
        return None
    if (np.linalg.norm(pose[:2] - prior[:2]) > limits['fit_max_offset_m']
            or abs(_wrap(pose[2] - prior[2])) > math.radians(limits['fit_max_heading_deg'])):
        return None
    rms = float(np.sqrt(np.mean(residual[inliers] ** 2)))
    if rms > limits['fit_rms_limit']:
        return None
    rings = [int(np.count_nonzero(inliers & (updated == ring))) for ring in range(4)]
    support = [rings[0] + rings[1], rings[2] + rings[3]]
    if min(support) < minimum or min(rings) < 2:
        return None
    c, s = math.cos(pose[2]), math.sin(pose[2])
    for circle in range(2):
        selected = inliers & (updated // 2 == circle)
        center = pose[:2] + OFFSETS[2 * circle] * np.array([c, s])
        delta = points[selected] - center
        angles = np.sort(np.mod(np.arctan2(delta[:, 1], delta[:, 0]), 2 * math.pi))
        arc = 2 * math.pi - np.max(np.diff(np.r_[angles, angles[0] + 2 * math.pi]))
        if math.degrees(arc) < limits['fit_min_arc_deg']:
            return None
    # Small residuals do not prove all three pose variables are observable.
    if np.linalg.matrix_rank(layout_residuals(pose, points[inliers], updated[inliers])[1]) < 3:
        return None
    return {'pose': pose, 'rms': rms, 'support': support, 'rings': rings}


def color_check(pose, points, colors, inlier_distance):
    """
    Count camera colors that agree and disagree with the fitted rings.

    colors holds 0 for blue and 1 for yellow. Only cones within
    inlier_distance of a ring count: an orange lane cone has no ring color.
    """
    points = np.asarray(points, dtype=float).reshape(-1, 2)
    colors = np.asarray(colors).reshape(-1)
    if not len(points):
        return 0, 0
    residual, assignment = nearest_rings(pose, points)
    near = np.abs(residual) <= inlier_distance
    agree = int(np.count_nonzero(near & (colors == RING_COLORS[assignment])))
    return agree, int(np.count_nonzero(near)) - agree
