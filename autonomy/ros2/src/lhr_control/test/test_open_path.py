"""Check local-path endpoints, freshness, and forward-only targets."""

from lhr_control.pursuit import (
    estimate_curvature, find_lookahead, PursuitConfig, PursuitCore)
from lhr_vehicle import load_vehicle
import pytest


def make(**overrides):
    """Build an open-path core on the car's geometry, at the origin facing +x."""
    vehicle = load_vehicle()
    core = PursuitCore(PursuitConfig(**{
        'max_steer': vehicle.max_steer_rad, 'wheelbase': vehicle.wheelbase_m,
        'closed_path': False, **overrides}))
    core.odom(0., 0., 0., 0., 0., 1.)
    return core


def points(xs):
    return [(float(x), float(y)) for x, y in xs]


def test_open_path_does_not_wrap_to_a_point_behind_the_car():
    controller = make()
    path = points([(0., 0.), (2., 0.), (4., 0.)])
    controller.centerline(path, 0)
    controller.odom(5., 0., 0., 0., 0., 1.)
    assert find_lookahead(path, 5., 0., 0., controller.lookahead, False) is None
    assert controller.tick(0).speed == 0.


def test_short_path_uses_its_forward_endpoint():
    path = points([(0., 0.), (1., 0.), (2., 0.)])
    assert find_lookahead(path, 1.5, 0., 0., make().lookahead, False) == (2, 2., 0.)


def test_empty_path_stops_instead_of_leaving_previous_command_active():
    controller = make()
    controller.previous_speed = 8.
    controller.centerline([], 0)
    assert controller.tick(0).speed == 0.
    assert controller.previous_speed == 0.


def test_stale_local_path_stops():
    controller = make()
    controller.centerline(points([(0., 0.), (5., 0.), (10., 0.)]), 0)
    assert controller.tick(2_000_000_000).speed == 0.


def test_open_curvature_does_not_connect_path_ends():
    path = points([(0., 0.), (1., 0.), (2., 0.), (100., 100.)])
    assert estimate_curvature(path, 0, 1, False) == 0.


def test_open_path_accelerates_without_jumping_to_minimum_speed():
    controller = make()
    controller.centerline(points([(0., 0.), (5., 0.), (10., 0.)]), 0)
    assert controller.tick(0).speed == pytest.approx(0.1)
