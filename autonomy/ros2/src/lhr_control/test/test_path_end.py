"""
The distance to the end of an open path, and the stop at that end (#617).

Before the fix, the distance from the car to the closest path point was added
also when that point was behind the car. The braking then started late.
"""

import math
import random

from lhr_control_core import (
    closest_index, PursuitConfig, PursuitCore, remaining_distance)
from lhr_vehicle import load_vehicle
import pytest

# The speed limits and the lookahead of the Gazebo launch.
LAUNCH = {'lookahead_dist': 5.0, 'lookahead_min': 2.0, 'lookahead_curvature_gain': 9.0,
          'a_lat_max': 3.0, 'v_min': 1.0, 'v_max': 5.0, 'max_accel': 1.0, 'max_decel': 2.0,
          'control_hz': 20.0}

STRAIGHT = [(0.0, 0.0), (2.0, 0.0), (4.0, 0.0), (6.0, 0.0)]
CORNER = [(0.0, 0.0), (4.0, 0.0), (4.0, 3.0)]
# The second step is 5 m long and goes back, 143 degrees to the left.
HAIRPIN = [(0.0, 0.0), (5.0, 0.0), (1.0, 3.0)]
REPEATED = [(0.0, 0.0), (0.0, 0.0), (2.0, 0.0), (2.0, 0.0), (2.0, 0.0), (4.0, 0.0), (4.0, 0.0)]


def make(**overrides):
    """Build an open-path core on the car's geometry and the launch values."""
    vehicle = load_vehicle()
    return PursuitCore(PursuitConfig(**{
        'max_steer': vehicle.max_steer_rad, 'wheelbase': vehicle.wheelbase_m,
        'closed_path': False, **LAUNCH, **overrides}))


def set_pose(core, x, y, yaw):
    core.odom(x, y, 0.0, 0.0, math.sin(yaw / 2.0), math.cos(yaw / 2.0))


def stop_speed(config, left):
    """Return the speed that stops the car in this distance, if it brakes a tick and 0.3 s late."""
    lost = config.max_decel * (1.0 / config.control_hz + 0.3)
    return math.sqrt(lost * lost + 2.0 * config.max_decel * left) - lost


def distance(path, x, y):
    return remaining_distance(path, closest_index(path, x, y), x, y)


@pytest.mark.parametrize('path, car, expected', [
    pytest.param(STRAIGHT, (2.5, 0.0), 3.5, id='closest_point_behind'),
    pytest.param(STRAIGHT, (2.0, 0.0), 4.0, id='closest_point_at_the_car'),
    pytest.param(STRAIGHT, (1.5, 0.0), 4.5, id='closest_point_ahead'),
    pytest.param(STRAIGHT, (3.0, 0.0), 3.0, id='halfway_between_two_points'),
    pytest.param(STRAIGHT, (2.5, 0.9), 3.5, id='beside_and_past_the_point'),
    pytest.param(STRAIGHT, (2.0, -0.9), 4.0, id='beside_the_point'),
    pytest.param(STRAIGHT, (1.5, -0.9), 4.5, id='beside_and_before_the_point'),
    pytest.param(STRAIGHT, (-10.0, 0.0), 16.0, id='first_point_far_ahead'),
    pytest.param(STRAIGHT, (-10.0, 1.0), 16.0, id='first_point_far_ahead_and_beside'),
    pytest.param(STRAIGHT, (5.5, 0.3), 0.5, id='last_point_ahead'),
    pytest.param(STRAIGHT, (6.0, 0.3), 0.0, id='beside_the_last_point'),
    pytest.param(STRAIGHT, (6.5, 0.0), 0.0, id='last_point_behind'),
    pytest.param(CORNER, (3.0, 0.0), 4.0, id='before_a_corner'),
    pytest.param(CORNER, (4.0, 1.0), 2.0, id='past_a_corner'),
    pytest.param(CORNER, (4.5, -0.5), 3.0, id='outside_a_corner'),
    pytest.param(CORNER, (3.0, 0.5), 4.0, id='inside_a_corner_near_the_first_step'),
    pytest.param(CORNER, (3.5, 1.0), 2.0, id='inside_a_corner_near_the_second_step'),
    pytest.param(HAIRPIN, (4.0, 0.0), 6.0, id='before_a_hairpin'),
    pytest.param(HAIRPIN, (4.2, 0.6), 4.0, id='past_a_hairpin'),
    pytest.param(REPEATED, (0.5, 0.0), 3.5, id='repeated_first_point_behind'),
    pytest.param(REPEATED, (-0.5, 0.0), 4.5, id='repeated_first_point_ahead'),
    pytest.param(REPEATED, (1.5, 0.0), 2.5, id='repeated_point_ahead'),
    pytest.param(REPEATED, (2.5, 0.0), 1.5, id='repeated_point_behind'),
    pytest.param(REPEATED, (3.5, 0.0), 0.5, id='repeated_last_point_ahead'),
    pytest.param(REPEATED, (4.5, 0.0), 0.0, id='repeated_last_point_behind'),
    # No direction, so the straight distance.
    pytest.param([(3.0, 4.0)], (0.0, 0.0), 5.0, id='one_point'),
    pytest.param([(3.0, 4.0)] * 3, (0.0, 0.0), 5.0, id='one_point_repeated'),
    pytest.param([(3.0, 4.0)], (3.0, 4.0), 0.0, id='one_point_at_the_car'),
])
def test_distance_to_the_end(path, car, expected):
    assert distance(path, *car) == pytest.approx(expected, abs=1e-12)


def test_the_index_must_be_on_the_path():
    for path in ([], STRAIGHT):
        with pytest.raises(IndexError):
            remaining_distance(path, len(path), 0.0, 0.0)


def test_the_distance_falls_by_the_distance_that_the_car_drives():
    # Straight, left, right and left again, with steps of 1.3 m to 5 m.
    path = [(0.0, 0.0), (3.0, 0.0), (6.0, 4.0), (6.0, 6.5), (7.2, 7.0), (11.2, 7.0)]
    steps = [3.0, 5.0, 2.5, 1.3, 4.0]
    driven = 0.0
    for (ax, ay), (bx, by), step in zip(path, path[1:], steps):
        for k in range(20):
            part = k / 20.0
            x, y = ax + part * (bx - ax), ay + part * (by - ay)
            assert distance(path, x, y) == pytest.approx(15.8 - driven - part * step, abs=1e-12)
        driven += step


def test_every_distance_is_finite_and_not_negative():
    rng = random.Random(617)
    for _ in range(3000):
        size = rng.choice([0.0, 1e-300, 1e-6, 1.0, 1e6, 1e150])
        path = [(rng.uniform(-size, size), rng.uniform(-size, size))
                for _ in range(rng.randint(1, 6))]
        path = [point for point in path for _ in range(rng.choice([1, 1, 2]))]
        x, y = rng.uniform(-size, size), rng.uniform(-size, size)
        for closest in range(len(path)):
            result = remaining_distance(path, closest, x, y)
            assert math.isfinite(result) and result >= 0.0, (path, closest, x, y)


@pytest.mark.parametrize('x, left', [(2.6, 2.4), (3.0, 2.0), (3.4, 1.6)],
                         ids=['closest_point_ahead', 'at_the_car', 'behind'])
@pytest.mark.parametrize('y', [0.0, 0.4, -0.4])
def test_the_speed_can_stop_the_car_at_the_end(x, left, y):
    # Remove the rate limits, to read the speed limit in one tick.
    core = make(max_accel=1000.0, max_decel=1.0)
    core.centerline([(float(k), 0.0) for k in range(6)], 0)
    set_pose(core, x, y, 0.0)
    assert core.tick(0).speed == pytest.approx(stop_speed(core.config, left), abs=1e-12)


def test_the_speed_counts_the_distance_around_a_corner():
    # The car has 1.6 m to the corner and 2 m after it. The goal is the last
    # point, so a distance from the goal and not from the closest point is 2 m.
    core = make(max_accel=1000.0, max_decel=1.0, a_lat_max=1e6, lookahead_min=4.0)
    path = [(0.0, 0.0), (1.0, 0.0), (2.0, 0.0), (3.0, 0.0), (3.0, 1.0), (3.0, 2.0)]
    core.centerline(path, 0)
    set_pose(core, 1.4, 0.0, 0.0)
    command = core.tick(0)
    assert (command.target.x, command.target.y) == path[-1]
    assert command.speed == pytest.approx(stop_speed(core.config, 3.6), abs=1e-12)


def test_a_closed_path_has_no_end():
    # The same points, with the car 0.1 m before the last one.
    core = make(closed_path=True)
    core.centerline([(float(k), 0.0) for k in range(6)], 0)
    core.previous_speed = 5.0
    set_pose(core, 4.9, 0.0, 0.0)
    assert core.tick(0).speed == 5.0


def drive_to_the_end(path, start):
    """
    Return how far past the end of the path a kinematic car stops, in metres.

    The car takes each command at once, but it cannot slow more than max_decel.
    """
    core = make()
    config = core.config
    dt = 1.0 / config.control_hz
    x, y, yaw, speed = start, 0.0, 0.0, 0.0
    for k in range(2000):
        stamp = k * 50_000_000
        core.centerline(path, stamp)
        set_pose(core, x, y, yaw)
        command = core.tick(stamp)
        speed = max(command.speed, speed - config.max_decel * dt)
        if speed == 0.0:
            break
        x += speed * dt * math.cos(yaw)
        y += speed * dt * math.sin(yaw)
        yaw += speed * dt * math.tan(command.steering_angle) / config.wheelbase
    assert speed == 0.0, 'the car did not stop'
    (ax, ay), (bx, by) = path[-2:]
    length = math.hypot(bx - ax, by - ay)
    return ((x - bx) * (bx - ax) + (y - by) * (by - ay)) / length


# This car has no delay, but the plan allows for one of 0.3 s. So the car does
# not pass the end. The command becomes 0 when the car is 0.1 m from the last
# point, so the car stops less than that before the end.
BEFORE_M = 0.1


@pytest.mark.parametrize('spacing', [0.5, 1.0, 1.5, 3.0])
def test_the_car_stops_at_the_end_of_a_straight(spacing):
    path = [(k * spacing, 0.0) for k in range(round(39.0 / spacing) + 1)]
    for part in range(10):
        past = drive_to_the_end(path, start=part / 10.0 * spacing)
        assert -BEFORE_M <= past <= 0.0, part


@pytest.mark.parametrize('spacing', [0.5, 1.0, 1.5])
@pytest.mark.parametrize('side', [1, -1], ids=['left', 'right'])
def test_the_car_stops_at_the_end_of_a_curve(side, spacing):
    # A straight of 24 m, then a quarter turn of 9 m radius, which the car
    # can drive at v_max.
    radius = 9.0
    path = [(k * spacing, 0.0) for k in range(round(24.0 / spacing))]
    count = round(radius * math.pi / 2.0 / spacing)
    path += [(24.0 + radius * math.sin(a), side * radius * (1.0 - math.cos(a)))
             for a in (math.pi / 2.0 * k / count for k in range(count + 1))]
    for part in range(10):
        past = drive_to_the_end(path, start=part / 10.0 * spacing)
        assert -BEFORE_M <= past <= 0.0, part
