"""The simple car, the marshal, and a few whole laps with the real cores."""

import collections
import copy
import json
import math
from multiprocessing import get_context
from pathlib import Path

from lhr_stress.courses import make_course
from lhr_stress.faults import draw_case
from lhr_stress.loop import Car, DT, Judge, run_case
from lhr_stress.sensors import Sensors
from lhr_vehicle import load_vehicle
import numpy as np
import pytest

VEHICLE = load_vehicle()
CASE = {'seed': 1, 'camera': False, 'faults': {}, 'course': {
    'family': 'acceleration', 'seed': 3, 'width_m': 3.5, 'reverse': False, 'mirror': False,
    'start': 0.0, 'paired': True, 'spacing_m': [4.0, 4.0], 'phase': [0.0, 0.0],
    'placement_sigma_m': 0.0, 'gate': True, 'offset': [0.0, 0.0]}}


def _drive(car, seconds, command, emergency=False):
    car.command = command
    for _ in range(round(seconds / DT)):
        car.step(emergency)


def test_the_car_steers_to_the_lock_and_no_further():
    car = Car(VEHICLE, {})
    _drive(car, 1.0, (0.0, 2.0))
    assert car.steer == pytest.approx(VEHICLE.max_steer_rad, abs=1e-6)
    # The offset is between the encoder and the wheel, so the wheel is at the lock too.
    offset = Car(VEHICLE, {'steer_offset': 0.05})
    _drive(offset, 5.0, (3.0, 2.0))
    _drive(car, 5.0, (3.0, 2.0))
    assert offset.yaw_rate == pytest.approx(car.yaw_rate, rel=1e-3)
    assert car.yaw_rate == pytest.approx(
        car.speed / VEHICLE.wheelbase_m * math.tan(VEHICLE.max_steer_rad), rel=1e-3)


def test_the_steering_moves_no_faster_than_its_rate_limit():
    car = Car(VEHICLE, {})
    before, fastest = 0.0, 0.0
    for _ in range(200):
        _drive(car, DT, (0.0, 2.0))
        fastest = max(fastest, (car.steer - before) / DT)
        before = car.steer
    assert fastest == pytest.approx(VEHICLE.max_steer_rate_rad_s)


def test_the_car_brakes_with_the_service_limit_and_the_emergency_brake():
    for emergency, decel in ((False, VEHICLE.brakes.service_max_decel_mps2),
                             (True, VEHICLE.brakes.ebs_decel_mps2)):
        car = Car(VEHICLE, {})
        _drive(car, 10.0, (10.0, 0.0))
        start = car.x
        assert car.speed == pytest.approx(10.0, abs=0.01)
        slowest = 0.0
        for _ in range(500):
            _drive(car, DT, (0.0, 0.0), emergency)
            slowest = min(slowest, car.accel)
        assert slowest == pytest.approx(-decel, rel=0.01)
        assert car.speed < 0.02
        assert car.x - start > 10.0 ** 2 / 2 / decel


@pytest.mark.parametrize('gap,hit', [(0.02, False), (-0.02, True)])
def test_a_cone_counts_as_hit_when_the_body_touches_its_base(gap, hit):
    course = make_course(CASE['course'])
    car = Car(VEHICLE, {})
    # Straight ahead of the nose, so only the length of the car decides.
    cone = np.array([[VEHICLE.body_front_x_m + 0.114 + gap, 0.0]])
    judge = Judge(course, np.vstack([course.cones, cone]), VEHICLE)
    judge.watch(car, 0.0)
    assert (len(course.cones) in judge.hits) is hit


@pytest.mark.parametrize('beside,outside', [(0.0, 0), (2.3, 2), (3.3, 4), (-3.3, 4)])
def test_the_marshal_counts_the_wheels_outside_the_lane(beside, outside):
    course = make_course(CASE['course'])
    car = Car(VEHICLE, {})
    car.y = beside
    assert Judge(course, course.cones, VEHICLE).watch(car, 0.0) == outside


def test_a_case_gives_the_same_result_to_the_last_bit():
    case = draw_case(3)
    first = run_case(copy.deepcopy(case))
    assert first == run_case(case)
    # The seed of the noise matters, so the equal results above are not an empty check.
    assert first['last_pose'] != run_case({**case, 'seed': 4})['last_pose']


def test_the_faults_reach_the_cores():
    """A fault that no core notices would make the whole test worthless."""
    clean = run_case(CASE)
    assert clean['outcome'] == 'ok'
    for faults in ({'gyro_bias': {'size': 0.001}}, {'wheel_scale': {'size': 0.01}},
                   {'position_noise': {'size': 0.05}}, {'miss_rate': {'size': 0.3}},
                   {'ghosts': {'size': 0.5}}, {'map_delay': {'size': 0.2}},
                   {'map_drop': {'size': 0.3}}, {'steer_delay': {'size': 0.05}},
                   {'speed_lag': {'size': 0.2}}, {'steer_offset': {'size': 0.01}},
                   {'mount_yaw': {'size': 0.02}}, {'short_range': {'size': 8.0}},
                   {'narrow_view': {'size': 170.0}},
                   # The tolerance of the pairs is 1 m, so there is no path.
                   {'width_setting': {'size': 1.1}},
                   {'missing': {'cones': [[0.1, 0]]}}, {'pose_age': {'size': 0.1}},
                   {'spare_cones': {'cones': [[0.1, 0.7]]}},
                   {'pose_jump': {'at': 0.1, 'x_m': 0.2, 'y_m': 0.2, 'yaw_rad': 0.0}}):
        assert run_case({**CASE, 'faults': faults})['last_pose'] != clean['last_pose'], faults


def test_a_spare_cone_stands_beside_the_lane_and_not_in_it():
    course = make_course(CASE['course'])
    case = {**CASE, 'faults': {'spare_cones': {'cones': [[0.1, 0.7], [0.5, -0.7]]}}}
    sensors = Sensors(case, course, VEHICLE, collections.defaultdict(np.random.default_rng))
    # The lane is straight along x, and its cones stand half a lane width from the center.
    assert sensors.spare[:, 1] == pytest.approx(
        [course.width_m / 2.0 + 0.7, -course.width_m / 2.0 - 0.7])


def test_a_long_gap_in_the_cone_map_ends_in_a_safe_stop():
    result = run_case({**CASE, 'faults': {'map_gaps': {'gaps': [[0.3, 2.0]]}}})
    assert (result['outcome'], result['why']) == ('safe_stop', 'PERCEPTION_STALE')
    short = run_case({**CASE, 'faults': {'map_gaps': {'gaps': [[0.3, 0.5]]}}})
    assert short['outcome'] == 'ok'


@pytest.mark.parametrize('camera', [False, True])
def test_the_cones_of_the_start_keep_the_finish_right_with_a_gyro_bias(camera):
    """With the odometry alone, the car stops 1 m before the finish line here."""
    result = run_case({'seed': 1, 'camera': camera, 'faults': {'gyro_bias': {'size': -0.00927}},
                       'course': {
        'family': 'amz_fsi', 'seed': 634267124, 'width_m': 4.37, 'reverse': True, 'mirror': True,
        'start': 0.739, 'paired': False, 'spacing_m': [3.54, 4.79], 'phase': [0.507, 0.774],
        'placement_sigma_m': 0.076, 'gate': False, 'offset': [0.151, 0.0233]}})
    assert result['outcome'] == 'ok'
    # The car stands about 5 m after the finish of the mission manager (10 m).
    assert result['progress_m'] - result['length_m'] == pytest.approx(15.0, abs=1.0)


def test_the_fixed_seeds_still_finish():
    """These random cases finish on main. README.md says what to do when one does not."""
    seeds = json.loads((Path(__file__).parent / 'fixed_seeds.json').read_text(encoding='utf-8'))
    # pytest has threads by now, so a fork could hang.
    with get_context('spawn').Pool(2) as pool:
        results = pool.map(run_case, [draw_case(seed) for seed in seeds])
    failed = {result['seed']: (result['outcome'], result['why'], result['faults'])
              for result in results if result['outcome'] != 'ok'}
    assert not failed
