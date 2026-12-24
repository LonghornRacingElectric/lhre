"""Skidpad layout against the rules, its route, and the timed-lap count."""

import itertools
import math

from lhr_trackgen.cone_geometry import CONE_SPECS
from lhr_trackgen.publish_cones import generate_skidpad_track, GENERATORS, skidpad_orange
from lhr_trackgen.skidpad_geometry import (
    CENTER_SEPARATION, circle_center, ENTRY_LANE_M, EXIT_LANE_M, from_layout, INNER_RADIUS,
    LANE_HALF_WIDTH, layout_from_staging, MID_RADIUS, OUTER_RADIUS, route_points, skidpad_cones,
    SkidpadLaps, STAGING_M, staging_y, to_layout)
import pytest


def _half_base(kind):
    return CONE_SPECS[kind].base_width_m / 2.0


def test_rules_dimensions():
    # D.10.1: centers 18.25 m apart, circles 15.25 m and 21.25 m across, a 3.0 m path.
    assert CENTER_SEPARATION == 18.25
    assert 2 * INNER_RADIUS == 15.25 and 2 * OUTER_RADIUS == 21.25
    assert 2 * LANE_HALF_WIDTH == pytest.approx(3.0)
    assert MID_RADIUS == pytest.approx(9.125)
    assert STAGING_M == 15.0


def test_rings_have_the_rules_counts_colors_and_sit_outside_the_path():
    cones = skidpad_cones()
    assert {kind: len(points) for kind, points in cones.items()} == {
        'blue': 30, 'yellow': 30, 'orange_small': 32, 'orange_large': 4}
    rings = {}
    for kind in ('blue', 'yellow'):
        for x, y in cones[kind]:
            side = 'left' if x < 0 else 'right'
            cx, _ = circle_center(side)
            radius = math.hypot(x - cx, y)
            ring = 'inner' if radius < MID_RADIUS else 'outer'
            rings.setdefault((side, ring), set()).add(kind)
            rings.setdefault((side, ring, 'count'), []).append(radius)
            # Bases touch the line from outside the 3.0 m path (D.10.1).
            edge = radius + _half_base(kind) if ring == 'inner' else radius - _half_base(kind)
            assert edge == pytest.approx(INNER_RADIUS if ring == 'inner' else OUTER_RADIUS)
    # 17 inside each inner circle (DD.4.3), 13 outside each outer one (D.10).
    for side in ('left', 'right'):
        assert len(rings[(side, 'inner', 'count')]) == 17
        assert len(rings[(side, 'outer', 'count')]) == 13
    # Blue is the left boundary driving the right circle clockwise and the
    # left circle counterclockwise.
    assert rings[('left', 'inner')] == {'blue'} and rings[('left', 'outer')] == {'yellow'}
    assert rings[('right', 'inner')] == {'yellow'} and rings[('right', 'outer')] == {'blue'}


def test_every_cone_base_clears_the_driving_path_and_lanes():
    for kind, points in skidpad_cones().items():
        half = _half_base(kind)
        for x, y in points:
            for side in ('left', 'right'):
                radius = math.hypot(x - circle_center(side)[0], y)
                assert not INNER_RADIUS - half + 1e-9 < radius < OUTER_RADIUS + half - 1e-9
            # Every base, ring cones at the lane mouths included, stays out of
            # the 3.0 m entry and exit lanes.
            gap = math.hypot(max(abs(x) - LANE_HALF_WIDTH, 0.0),
                             max(-ENTRY_LANE_M - y, y - EXIT_LANE_M, 0.0))
            assert gap >= half - 1e-9, (kind, x, y)
            if kind == 'orange_small':
                assert abs(x) - half == pytest.approx(LANE_HALF_WIDTH)


def test_no_two_cones_closer_than_the_detector_association_radius():
    points = [p for kind in skidpad_cones().values() for p in kind]
    assert len(set(points)) == len(points)
    assert min(math.dist(a, b) for a, b in itertools.combinations(points, 2)) >= 1.9


def test_lanes_run_from_behind_staging_to_past_the_stop_zone():
    small, large = skidpad_orange()
    ys = [y for _, y in small]
    assert min(ys) < staging_y(1.9) - 2.2 and max(ys) > 25.0
    assert all(abs(y) > 7.5 for y in ys)
    # Large orange cones stand before and after the timing line on both sides.
    assert sorted((x > 0, y > 0) for x, y in large) == [
        (False, False), (False, True), (True, False), (True, True)]


def test_generator_is_the_fixed_layout():
    left, right = GENERATORS['skidpad'](seed=1)
    cones = skidpad_cones()
    assert (left, right) == (cones['blue'], cones['yellow'])
    assert generate_skidpad_track(seed=1) == generate_skidpad_track(
        seed=42, radius_m=100.0, width_m=8.0, jitter_m=10.0)


def test_route_is_entry_two_right_two_left_exit():
    points, ends = route_points(-16.0, 12.0, spacing=0.2)
    circle = 2 * math.pi * MID_RADIUS
    assert ends[0] == pytest.approx(16.0)
    for lap in range(1, 5):
        assert ends[lap] - ends[lap - 1] == pytest.approx(circle, rel=1e-4)
    assert ends[5] - ends[4] == pytest.approx(12.0)
    assert points[0] == (0.0, -16.0) and points[-1] == pytest.approx((0.0, 12.0))
    arcs = [0.0]
    for a, b in zip(points, points[1:]):
        arcs.append(arcs[-1] + math.dist(a, b))

    def at(arc):
        return points[min(range(len(arcs)), key=lambda i: abs(arcs[i] - arc))]
    # Every lap starts on the line heading +y; right laps bend toward +x
    # (clockwise round the right circle), left laps toward -x.
    for lap, sign in zip(range(4), (1, 1, -1, -1)):
        assert at(ends[lap]) == pytest.approx((0.0, 0.0), abs=1e-9)
        x, y = at(ends[lap] + 3.0)
        assert y > 2.5 and sign * x > 0.3
    with pytest.raises(ValueError):
        route_points(1.0, 12.0)


@pytest.mark.parametrize('layout', [(0.0, 0.0, 0.0), (20.0, -10.0, 1.3), (-5.0, 7.0, -2.9)])
def test_layout_transforms_round_trip_and_staging_prior(layout):
    x, y = from_layout(3.0, -4.0, layout)
    local = to_layout(x, y, 0.3, layout)
    assert local[:2] == pytest.approx((3.0, -4.0))
    nose = 1.8747
    car_x, car_y = from_layout(0.0, staging_y(nose), layout)
    prior = layout_from_staging(car_x, car_y, layout[2] + math.pi / 2, nose)
    assert prior[:2] == pytest.approx(layout[:2])
    assert math.remainder(prior[2] - layout[2], 2 * math.pi) == pytest.approx(0.0, abs=1e-12)


def _drive(laps, points):
    events = []
    for a, b in zip(points, points[1:]):
        event = laps.update(*b, math.atan2(b[1] - a[1], b[0] - a[0]))
        if event:
            events.append(event)
    return events


def test_laps_count_the_rules_sequence_and_complete_on_the_last_crossing():
    points, ends = route_points(-16.0, 12.0)
    laps = SkidpadLaps()
    seen = []
    for a, b in zip(points, points[1:]):
        event = laps.update(*b, math.atan2(b[1] - a[1], b[0] - a[0]))
        if event:
            seen.append(event)
            # Complete exactly on the crossing that ends the fourth lap.
            assert laps.complete == (len(seen) == 5)
    assert seen == ['start', 'right', 'right', 'left', 'left']
    assert laps.complete and not laps.failed


def test_wrong_order_fails_and_never_completes():
    points, _ = route_points(-16.0, 12.0)
    entry = [p for p in points if p[0] == 0.0 and p[1] <= 0.0]

    def circle(sign):
        return [(sign * (CENTER_SEPARATION / 2 - MID_RADIUS * math.cos(2 * math.pi * i / 300)),
                 MID_RADIUS * math.sin(2 * math.pi * i / 300)) for i in range(1, 301)]
    path = entry + circle(1) + circle(-1) + circle(1) + circle(-1) + [(0.0, 1.0)]
    laps = SkidpadLaps()
    events = _drive(laps, path)
    assert events == ['start', 'right', 'left']
    assert 'lap 2 went left' in laps.failed and not laps.complete


def test_jitter_on_the_line_and_reversing_do_not_count():
    laps = SkidpadLaps()
    up = math.pi / 2
    for y in (-1.0, 0.1, -0.05, 0.05, -0.02, 0.2):
        laps.update(0.0, y, up)
    assert laps.started and laps.laps == []
    # Backing up over the line and driving forward again is not a lap.
    for y in (0.5, -0.5, 0.5):
        laps.update(0.0, y, up)
    assert laps.laps == []


def _with_bad_poses(poses, bad, every):
    """Return the poses with a bad one after each ``every``-th pose."""
    mixed = []
    for i, pose in enumerate(poses):
        mixed.append(pose)
        if i % every == 0:
            mixed.append(tuple(p if b is None else b for p, b in zip(pose, bad)))
    return mixed


NAN, INF = math.nan, math.inf


@pytest.mark.parametrize('bad', [
    (None, None, NAN), (NAN, None, None), (None, NAN, None), (NAN, NAN, NAN),
    (None, None, INF), (-INF, None, None), (None, INF, None)])
@pytest.mark.parametrize('every', [1, 7])
def test_non_finite_poses_change_no_lap(bad, every):
    """One NaN yaw made the next crossing a left lap, and so a DNF (#406)."""
    points, _ = route_points(-16.0, 12.0)
    poses = [(*b, math.atan2(b[1] - a[1], b[0] - a[0])) for a, b in zip(points, points[1:])]
    clean, mixed = SkidpadLaps(), SkidpadLaps()
    want = [event for pose in poses if (event := clean.update(*pose))]
    got = [event for pose in _with_bad_poses(poses, bad, every) if (event := mixed.update(*pose))]
    assert got == want == ['start', 'right', 'right', 'left', 'left']
    assert mixed.complete and not mixed.failed


def test_a_nan_yaw_does_not_make_jitter_on_the_line_a_lap():
    laps = SkidpadLaps()
    up = math.pi / 2
    for pose in ((0.0, -1.0, up), (0.0, 0.1, up), (0.0, 0.2, NAN), (0.0, -0.1, up)):
        laps.update(*pose)
    assert laps.update(0.0, 0.1, up) is None
    assert laps.started and laps.laps == [] and not laps.failed


def test_a_nan_pose_on_the_line_does_not_hide_the_crossing():
    laps = SkidpadLaps()
    up = math.pi / 2
    assert laps.update(0.0, -0.1, up) is None
    assert laps.update(NAN, NAN, NAN) is None
    assert laps.update(0.0, 0.1, up) == 'start'


def test_crossings_outside_the_lane_or_sideways_do_not_count():
    laps = SkidpadLaps()
    laps.update(2.0, -0.5, math.pi / 2)
    laps.update(2.0, 0.5, math.pi / 2)
    assert not laps.started
    laps.update(0.0, -0.5, 0.0)
    laps.update(0.2, 0.5, 0.0)
    assert not laps.started
