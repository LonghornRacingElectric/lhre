"""Analytic steering and speed regressions through the pursuit core's control tick."""

import math

from lhr_control_core import (
    closest_index, estimate_curvature, find_lookahead, PursuitConfig, PursuitCore)
from lhr_vehicle import load_vehicle
import pytest


def make(**overrides):
    """Build a core on the car's geometry with some parameters changed."""
    vehicle = load_vehicle()
    return PursuitCore(PursuitConfig(**{
        'max_steer': vehicle.max_steer_rad, 'wheelbase': vehicle.wheelbase_m, **overrides}))


def set_pose(core, x=0., y=0., yaw=0.):
    core.odom(float(x), float(y), 0., 0., math.sin(yaw / 2.), math.cos(yaw / 2.))


def set_path(core, points):
    core.centerline([(float(x), float(y)) for x, y in points], 0)


def circle_points(radius, direction=1, origin=(0., 0.), angle=0.):
    # A circle has exactly known curvature even when sampled as a polygon.
    points = []
    for index in range(100):
        theta = angle + direction * index * 2. * math.pi / 100
        points.append((origin[0] + radius * math.cos(theta),
                       origin[1] + radius * math.sin(theta)))
    return points


def set_circle(core, radius, direction=1, origin=(0., 0.), angle=0.):
    """Put the car on the circle's first point, tangent to it. Use curvature_window=2."""
    points = circle_points(radius, direction, origin, angle)
    set_path(core, points)
    set_pose(core, *points[0], yaw=angle + direction * math.pi / 2.)


def command(core):
    out = core.tick(0)
    assert out is not None
    return out


@pytest.mark.parametrize('yaw', [0., math.pi / 2., -math.pi / 2., math.pi])
def test_straight_ahead_steering_is_zero_in_each_map_heading(yaw):
    controller = make()
    x, y = 13., -7.
    set_pose(controller, x, y, yaw)
    set_path(controller, [(x + d * math.cos(yaw), y + d * math.sin(yaw))
                          for d in (0., 5., 10.)])
    assert command(controller).steering_angle == pytest.approx(0., abs=1e-12)


@pytest.mark.parametrize('direction', [-1, 1])
@pytest.mark.parametrize('origin,angle', [((0., 0.), 0.), ((13., -7.), 1.2)])
def test_circle_steering_has_analytic_magnitude_and_correct_sign(direction, origin, angle):
    radius = 10.
    # The goal is the fifth point after the car, so it is on the circle and not
    # on a side of the polygon.
    controller = make(curvature_window=2, lookahead_curvature_gain=0.,
                      lookahead_dist=2. * radius * math.sin(5. * math.pi / 100.))
    set_circle(controller, radius, direction, origin, angle)
    assert command(controller).steering_angle == pytest.approx(
        direction * math.atan(controller.config.wheelbase / radius), abs=1e-10)


@pytest.mark.parametrize('direction', [-1, 1])
def test_sharp_target_saturates_at_vehicle_steering_limit(direction):
    controller = make()
    set_pose(controller)
    set_path(controller, [(.2, direction * .2)])
    assert command(controller).steering_angle == pytest.approx(
        direction * controller.config.max_steer)


def test_closed_lookahead_wraps_forward_from_nearest_vertex():
    path = [(0., 0.), (5., 0.), (5., 5.), (0., 5.)]
    assert closest_index(path, 0., 4.5) == 3
    assert find_lookahead(path, 0., 4.5, -math.pi / 2., 4., True) == (0, 0., .5)


@pytest.mark.parametrize('direction', [-1, 1])
@pytest.mark.parametrize('radius', [5., 10., 20.])
def test_circumcircle_curvature_matches_signed_inverse_radius(radius, direction):
    path = circle_points(radius, direction)
    for index in (0, 1, 50, 99):
        assert estimate_curvature(path, index, 2, True) == pytest.approx(direction / radius)


@pytest.mark.parametrize('points', [
    [], [(0., 0.)], [(0., 0.), (1., 0.)],
    [(0., 0.), (1., 0.), (2., 0.)], [(0., 0.), (0., 0.), (1., 0.)]])
def test_insufficient_collinear_and_duplicate_points_have_finite_zero_curvature(points):
    assert estimate_curvature(points, 0, 1, True) == 0.


@pytest.mark.parametrize('direction', [-1, 1])
def test_circle_speed_obeys_lateral_acceleration_budget_in_both_directions(direction):
    # Remove only the transient rate limit, to measure the steady target.
    controller = make(curvature_window=2, max_accel=1000., max_decel=1000.)
    radius = 10.
    set_circle(controller, radius, direction)
    controller.previous_speed = 8.
    a_lat_max = controller.config.a_lat_max
    speed = command(controller).speed
    # The goal can be on a side of the polygon, up to 5 mm inside the circle.
    # The curvature is then up to 1.03% higher, and the speed up to 0.52% lower.
    assert 0.9948 * math.sqrt(a_lat_max * radius) <= speed
    assert speed <= math.sqrt(a_lat_max * radius) + 1e-9


def test_straight_speed_is_capped_and_curvature_epsilon_avoids_division_by_zero():
    controller = make(closed_path=False)
    set_pose(controller)
    set_path(controller, [(0., 0.), (100., 0.), (200., 0.)])
    controller.previous_speed = controller.config.v_max
    assert command(controller).speed == controller.config.v_max


def test_tight_circle_preserves_configured_minimum_speed():
    controller = make(curvature_window=2)
    set_circle(controller, .1)
    controller.previous_speed = controller.config.v_min
    assert command(controller).speed == controller.config.v_min


def test_open_straight_acceleration_is_bounded_on_each_control_tick():
    controller = make(closed_path=False)
    config = controller.config
    set_pose(controller)
    set_path(controller, [(0., 0.), (100., 0.), (200., 0.)])
    speeds = [command(controller).speed for _ in range(10)]
    assert speeds == pytest.approx([config.max_accel / config.control_hz * n
                                    for n in range(1, 11)])


def test_curve_transition_decelerates_at_the_configured_rate():
    controller = make(curvature_window=2)
    config = controller.config
    set_circle(controller, 1.)
    controller.previous_speed = 10.
    speeds = [command(controller).speed for _ in range(10)]
    assert speeds == pytest.approx([10. - config.max_decel / config.control_hz * n
                                    for n in range(1, 11)])


def test_open_endpoint_speed_can_fall_below_minimum_to_stop():
    controller = make(closed_path=False)
    set_pose(controller)
    set_path(controller, [(0., 0.), (.2, 0.)])
    controller.previous_speed = .5
    # The car starts to brake with 3 m/s^2 one tick and 0.3 s late.
    lost = 3. * (1. / controller.config.control_hz + .3)
    assert command(controller).speed == pytest.approx(math.sqrt(lost ** 2 + 2. * 3. * .2) - lost)


@pytest.mark.parametrize('radius,expected', [(10., 3.1), (1., 2.)])
def test_adaptive_lookahead_shortens_on_curves_and_respects_minimum(radius, expected):
    controller = make(curvature_window=2)
    set_circle(controller, radius)
    command(controller)
    assert controller.lookahead == pytest.approx(expected)


def stadium_offset(x, y, radius, straight):
    """Return the distance from a stadium centerline with straights on y = +-radius."""
    if 0. <= x <= straight:
        return abs(abs(y) - radius)
    return abs(math.hypot(x - (straight if x > straight else 0.), y) - radius)


@pytest.mark.parametrize('direction', [-1, 1])
def test_minimum_radius_turns_keep_the_footprint_inside_a_minimum_width_course(direction):
    # DD.4.4.1's tightest legal course: 4.5 m turns in a 3 m wide lane, the
    # extreme_combined hairpin. A kinematic car closes the loop through the
    # control tick on the Gazebo launch's speed and lookahead settings, with
    # the path sampled about as densely as track_builder publishes it.
    controller = make(lookahead_dist=5., a_lat_max=3., v_min=1., v_max=5.,
                      max_accel=1., max_decel=2.)
    config = controller.config
    dt = 1. / config.control_hz
    radius, straight, half_width, spacing = 4.5, 30., 1.5, 1.
    count = math.ceil(straight / spacing)
    arc = math.ceil(math.pi * radius / spacing)
    points = [(straight * k / count, -radius) for k in range(count)]
    points += [(straight + radius * math.sin(math.pi * k / arc),
                -radius * math.cos(math.pi * k / arc)) for k in range(arc)]
    points += [(straight * (1. - k / count), radius) for k in range(count)]
    points += [(-radius * math.sin(math.pi * k / arc),
                radius * math.cos(math.pi * k / arc)) for k in range(arc)]
    set_path(controller, [(x, direction * y) for x, y in points])
    # The scorer's body and wheel boxes (lhr_metrics course.py), from autonomy.yml.
    vehicle = load_vehicle()
    wheel = math.hypot(vehicle.wheel_radius_m, vehicle.wheel_width_m / 2.)
    boxes = ((vehicle.body_rear_x_m, vehicle.body_front_x_m, vehicle.body_width_m / 2.),
             (-wheel, vehicle.wheelbase_m + wheel, vehicle.half_track_m + wheel))
    corners = [(u, v) for rear, front, side in boxes
               for u, v in ((rear, -side), (front, -side), (front, side), (rear, side))]
    x, y, yaw, travelled, worst = 5., -direction * radius, 0., 0., 0.
    lap = 2. * straight + 2. * math.pi * radius
    while travelled < 1.2 * lap:
        set_pose(controller, x, y, yaw)
        drive = command(controller)
        step = drive.speed * dt
        x += step * math.cos(yaw)
        y += step * math.sin(yaw)
        yaw += step * math.tan(drive.steering_angle) / config.wheelbase
        travelled += step
        for u, v in corners:
            worst = max(worst, stadium_offset(
                x + u * math.cos(yaw) - v * math.sin(yaw),
                y + u * math.sin(yaw) + v * math.cos(yaw), radius, straight))
    assert worst < half_width


@pytest.mark.parametrize('status', ['READY', 'BRAKING', 'FINISHED', 'FAULT'])
def test_non_driving_mission_stops_and_resets_acceleration_history(status):
    # Open, so the first command after the stop shows the rate limit, not the
    # closed path's v_min floor.
    controller = make(curvature_window=2, closed_path=False)
    config = controller.config
    set_circle(controller, 10.)
    controller.previous_speed = 8.
    controller.mission_status(status)
    drive = command(controller)
    assert drive.speed == drive.steering_angle == 0.
    assert controller.previous_speed == 0.
    controller.mission_status('DRIVING')
    controller.tick(-3_000_000_000)  # The car stands still for the first 3 s.
    assert command(controller).speed == pytest.approx(config.max_accel / config.control_hz)
