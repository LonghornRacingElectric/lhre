"""The staging-prior fit of the rules layout to uncolored, partial, noisy cones."""

import math

from lhr_skidpad_planner.defaults import PLANNER_DEFAULTS
import lhr_skidpad_planner_core
from lhr_trackgen.skidpad_geometry import (
    from_layout, layout_from_staging, skidpad_cones, staging_y)
import numpy as np
import pytest

NOSE = 1.8747


def _points(points):
    """Return the points as the contiguous array that the binding takes."""
    return np.ascontiguousarray(np.asarray(points, dtype=np.float64).reshape(-1, 2))


def fit_layout(points, prior, limits, start=None):
    """Fit the layout to any list or array of points."""
    return lhr_skidpad_planner_core.fit_layout(
        _points(points), list(prior), limits, None if start is None else list(start))


def layout_residuals(pose, points, assignment):
    """Return the residual and Jacobian row of each point on its assigned ring."""
    results = [lhr_skidpad_planner_core.layout_residual(list(pose), list(point), int(ring))
               for point, ring in zip(points, assignment, strict=True)]
    residuals, jacobian = zip(*results, strict=True)
    return np.asarray(residuals), np.asarray(jacobian)


def color_check(pose, points, colors, inlier_distance):
    """Return the counts of agreeing and disagreeing colors."""
    return tuple(lhr_skidpad_planner_core.color_check(
        list(pose), _points(points), np.asarray(colors, dtype=int).reshape(-1).tolist(),
        inlier_distance))


def _world(layout, kinds=('blue', 'yellow', 'orange_small', 'orange_large')):
    """Every cone of the layout placed at layout, as map points."""
    cones = skidpad_cones()
    return np.array([from_layout(x, y, layout) for kind in kinds for x, y in cones[kind]])


def _seen_from_staging(layout, radius=15.0):
    """Return the cones a parked car would report: those within radius of it."""
    car = np.array(from_layout(0.0, staging_y(NOSE), layout))
    points = _world(layout)
    return points[np.linalg.norm(points - car, axis=1) <= radius], car


@pytest.mark.parametrize('layout', [(0.0, 0.0, 0.0), (40.0, -25.0, 1.1), (-8.0, 3.0, -2.9)])
@pytest.mark.parametrize('staging_error', [(0.0, 0.0, 0.0), (0.4, -0.3, 0.05)])
def test_fit_recovers_the_layout_from_what_staging_sees(layout, staging_error):
    points, car = _seen_from_staging(layout)
    points = points + np.random.default_rng(3).normal(0.0, 0.03, points.shape)
    # The prior comes from where the car thinks it is staged.
    prior = layout_from_staging(car[0] + staging_error[0], car[1] + staging_error[1],
                                layout[2] + math.pi / 2 + staging_error[2], NOSE)
    fit = fit_layout(points, prior, PLANNER_DEFAULTS)
    assert fit is not None
    assert fit['pose'][:2] == pytest.approx(layout[:2], abs=0.05)
    assert math.remainder(fit['pose'][2] - layout[2], 2 * math.pi) == pytest.approx(0, abs=0.01)
    assert min(fit['support']) >= PLANNER_DEFAULTS['fit_min_cones_per_circle']
    assert fit['rms'] < 0.06


def test_orange_cones_and_clutter_are_outliers_not_support():
    layout = (5.0, 5.0, 0.4)
    points = np.vstack([_world(layout), [[30.0, 30.0], [-30.0, 25.0], [5.0, 5.0]]])
    fit = fit_layout(points, layout, PLANNER_DEFAULTS)
    assert fit is not None
    assert sum(fit['support']) == 60  # the 60 ring cones, nothing else
    assert fit['pose'] == pytest.approx(layout, abs=1e-6)


def test_a_displaced_cone_is_dropped_and_leaves_the_fit_unchanged():
    layout = (2.0, -1.0, 0.3)
    points = _world(layout, ('blue', 'yellow'))
    reference = fit_layout(np.delete(points, 5, axis=0), layout, PLANNER_DEFAULTS)
    points[5] += [0.9, 0.0]
    fit = fit_layout(points, layout, PLANNER_DEFAULTS)
    assert fit['pose'] == pytest.approx(reference['pose'], abs=1e-6)
    assert sum(fit['support']) == 59


def test_fit_refuses_too_few_cones_one_circle_or_wrong_dimensions():
    layout = (0.0, 0.0, 0.0)
    cones = skidpad_cones()
    assert fit_layout([cones['blue'][0]] * 40, layout, PLANNER_DEFAULTS) is None
    assert fit_layout(cones['blue'][:17], layout, PLANNER_DEFAULTS) is None
    assert fit_layout(_world(layout, ('blue', 'yellow')) * 1.3, layout, PLANNER_DEFAULTS) is None


def test_fit_refuses_to_stray_from_the_prior():
    layout = (0.0, 0.0, 0.0)
    points = _world(layout, ('blue', 'yellow'))
    # The cones fit perfectly, just not near where the car was staged.
    assert fit_layout(points, (1.2, 0.8, 0.0), PLANNER_DEFAULTS) is not None
    limits = dict(PLANNER_DEFAULTS, fit_max_offset_m=0.5)
    assert fit_layout(points, (1.2, 0.8, 0.0), limits) is None
    limits = dict(PLANNER_DEFAULTS, fit_max_heading_deg=2.0)
    assert fit_layout(points, (0.0, 0.0, math.radians(5.0)), limits) is None


def test_fit_refuses_a_narrow_arc():
    angles = np.linspace(-0.15, 0.15, 8)
    points = [(cx + radius * math.cos(angle), radius * math.sin(angle))
              for cx in (-9.125, 9.125) for radius in (7.511, 10.739) for angle in angles]
    assert fit_layout(points, (0.0, 0.0, 0.0), PLANNER_DEFAULTS) is None


def test_radial_jacobian_matches_central_differences():
    pose = np.array([3.0, -4.0, 0.6])
    points = np.array([[12, 5], [-5, 3], [15, -7], [-10, -8]], dtype=float)
    assignment = np.array([0, 1, 2, 3])
    _, jacobian = layout_residuals(pose, points, assignment)
    numerical = np.empty_like(jacobian)
    for column in range(3):
        step = np.zeros(3)
        step[column] = 1e-6
        numerical[:, column] = (layout_residuals(pose + step, points, assignment)[0]
                                - layout_residuals(pose - step, points, assignment)[0]) / 2e-6
    assert jacobian == pytest.approx(numerical, abs=1e-7)


def test_camera_colors_check_the_rings_but_ignore_orange():
    layout = (0.0, 0.0, 0.2)
    cones = skidpad_cones()
    blue = _world(layout, ('blue',))
    yellow = _world(layout, ('yellow',))
    orange = _world(layout, ('orange_small',))
    points = np.vstack([blue, yellow, orange])
    colors = np.r_[np.zeros(len(blue)), np.ones(len(yellow)), np.zeros(len(orange))]
    assert color_check(layout, points, colors, 0.3) == (60, 0)
    assert color_check(layout, points, 1 - colors, 0.3) == (0, 60)
    # Mirrored, the layout's rings swap colors: the check catches a fit
    # facing the wrong way.
    flipped = (layout[0], layout[1], layout[2] + math.pi)
    assert color_check(flipped, np.vstack([blue, yellow]),
                       colors[:60], 0.3) == (0, 60)
    ring_colors = lhr_skidpad_planner_core.RING_COLORS
    assert len(cones['blue']) == len(blue) and ring_colors == (0, 1, 1, 0)
    assert color_check(layout, np.zeros((0, 2)), np.zeros(0), 0.3) == (0, 0)
