"""The random cases: limits, repeats, and that one fault does not change another."""

import math

from lhr_stress.courses import Lane, make_course, MAPS
from lhr_stress.faults import ALL, draw_case, LARGEST, size_of, smaller, without
import numpy as np
import pytest

SPEC = {'family': 'rules', 'seed': 3, 'width_m': 3.5, 'reverse': False, 'mirror': False,
        'start': 0.0, 'paired': False, 'spacing_m': [3.0, 4.0], 'phase': [0.2, 0.7],
        'placement_sigma_m': 0.0, 'gate': True, 'offset': [0.0, 0.0]}


def test_a_seed_always_gives_the_same_case():
    assert draw_case(5) == draw_case(5)
    assert draw_case(5) != draw_case(6)


def test_draws_stay_in_their_limits_and_use_every_fault():
    seen = {}
    for seed in range(3000):
        case = draw_case(seed)
        for name, fault in case['faults'].items():
            seen.setdefault(name, []).append(abs(size_of(name, fault)))
        if not case['camera']:
            assert not {'color_noise', 'no_color', 'wrong_color'} & set(case['faults'])
    assert set(seen) == set(ALL)
    for name, largest in LARGEST.items():
        assert max(seen[name]) <= largest
        # A draw that never gets near the limit tests less than the table says.
        assert max(seen[name]) > 0.8 * largest


def test_only_gives_at_least_one_of_the_named_faults():
    for seed in range(50):
        assert set(draw_case(seed, ['gyro_bias'])['faults']) == {'gyro_bias'}


@pytest.mark.parametrize('name', ALL)
def test_smaller_faults_are_smaller(name):
    for seed in range(20):
        fault = draw_case(seed, [name])['faults'].get(name)
        if fault is None:  # a color fault in a case without a camera
            continue
        for candidate in smaller(name, fault):
            assert abs(size_of(name, candidate)) <= abs(size_of(name, fault))


def test_without_removes_one_fault_and_keeps_the_rest():
    case = next(case for case in map(draw_case, range(100)) if len(case['faults']) == 3)
    first, *rest = case['faults']
    assert list(without(case, first)['faults']) == rest
    assert len(case['faults']) == 3


@pytest.mark.parametrize('family', ['rules', 'autocross', 'extreme_hairpin', *MAPS])
@pytest.mark.parametrize('reverse,mirror', [(False, False), (True, False), (False, True)])
def test_the_course_starts_at_the_car_and_the_lane_is_between_the_lines(family, reverse, mirror):
    course = make_course({**SPEC, 'family': family, 'reverse': reverse, 'mirror': mirror})
    lane = Lane(course)
    assert course.center[0] == pytest.approx((0.0, 0.0), abs=1e-9)
    # The start is on a straight part, up to the bend that _start permits.
    assert abs(course.yaw[0]) < 0.2
    assert lane.contains(course.center).all()
    # 0.7 m past each line is outside, and blue is on the left.
    normal = np.column_stack([-np.sin(course.yaw), np.cos(course.yaw)])
    half = course.width_m / 2.0
    straight = np.abs(np.diff(course.yaw, append=course.yaw[0])) < 0.02
    for side in (1.0, -1.0):
        assert lane.contains(course.center + side * (half - 0.7) * normal)[straight].all()
        assert not lane.contains(course.center + side * (half + 0.7) * normal)[straight].any()
    blue = course.cones[[kind == 'blue' for kind in course.kinds]]
    near = blue[(blue[:, 0] > 0.0) & (blue[:, 0] < 8.0) & (np.abs(blue[:, 1]) < 4.0)]
    assert len(near) and (near[:, 1] > 0.0).all()


def test_the_start_offset_moves_the_car_not_the_course():
    course = make_course({**SPEC, 'offset': [0.3, 0.1]})
    # The car stands 0.3 m left of the centerline and points 0.1 rad to the left of it.
    assert course.center[0] == pytest.approx((-0.3 * math.sin(0.1), -0.3 * math.cos(0.1)))
    assert course.yaw[:4].mean() == pytest.approx(-0.1, abs=0.03)


def test_the_cones_keep_the_spacing_of_the_case():
    course = make_course(SPEC)
    for kind, spacing in (('blue', 3.0), ('yellow', 4.0)):
        cones = course.cones[[name == kind for name in course.kinds]]
        gaps = np.hypot(*(np.roll(cones, -1, axis=0) - cones).T)
        assert gaps.max() <= spacing + 0.05
        assert gaps.min() > 1.5
