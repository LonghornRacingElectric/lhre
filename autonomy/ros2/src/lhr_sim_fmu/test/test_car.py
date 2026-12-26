"""The car that FmuPlant reads from BobSim: its size and its steering curve."""

import math

from lhr_sim_fmu.car import dependency_paths, rack_table, read_car
from lhr_vehicle import load_vehicle
import numpy as np
import pytest

# Road-wheel angle (rad) to rack travel (m) of vehicle.yml, from the steering
# lookup of BobSim d89184e, which no longer exists.
RACK = {.05: .0029025922, .15: .0086705690, .25: .0143266409,
        .35: .0197946125, .45: .0249953761, .55: .0298414308}
# That lookup interpolated. BobSim now solves the linkage for each angle, which
# differs by up to 0.55 um (0.002 deg at the handwheel).
RACK_TOLERANCE_M = 1e-6


@pytest.fixture(scope='module')
def car():
    return read_car(*dependency_paths())


def test_the_size_is_the_vehicle_files(car):
    assert car.wheelbase_m == pytest.approx(1.5494, abs=1e-9)
    assert car.tracks_m == pytest.approx((1.21222153, 1.21222154), abs=1e-8)
    assert car.wheel_radii_m == pytest.approx((.2045, .2045), abs=1e-9)


@pytest.mark.parametrize('side', [1, -1])
@pytest.mark.parametrize('steer', RACK)
def test_the_steering_curve_does_not_move(car, steer, side):
    assert car.rack_from_steering(side*steer) == pytest.approx(
        side*RACK[steer], abs=RACK_TOLERANCE_M)


def test_no_steer_is_no_rack_travel(car):
    assert car.rack_from_steering(0.) == 0.


@pytest.mark.parametrize('steer', [math.nan, .8])
def test_an_angle_that_the_linkage_cannot_reach_is_an_error(car, steer):
    with pytest.raises(ValueError):
        car.rack_from_steering(steer)


def test_the_plants_table_follows_the_linkage_to_full_lock(car):
    limit = load_vehicle().max_steer_rad
    table = rack_table(car.rack_from_steering, limit)
    for steer in np.linspace(-limit, limit, 88):
        assert table(steer) == pytest.approx(car.rack_from_steering(float(steer)), abs=1e-7)


def test_a_car_that_cannot_reach_full_lock_stops_before_it_drives(car):
    with pytest.raises(ValueError):
        rack_table(car.rack_from_steering, .8)
