"""Check the accelerometer mount check against synthetic gravity."""

import math

from lhr_perception.mount_check import check_mount, DEFAULT_LIMIT_RAD, gravity_up
from lhr_vehicle import load_vehicle
import numpy as np
import pytest

G = 9.80665
MOUNT_RPY = load_vehicle().lidar_rpy_rad


def tilted(rpy, d_roll=0., d_pitch=0., n=600, noise=0., unit=1., seed=0):
    """Return n still samples at a mount moved by d_roll and d_pitch, as the sensor reads them."""
    up = gravity_up(rpy[0] + d_roll, rpy[1] + d_pitch) * unit
    return up + np.random.default_rng(seed).normal(0., noise * unit, (n, 3))


def test_configured_mount_passes_and_gives_its_angles():
    result = check_mount(tilted(MOUNT_RPY), gravity_up(*MOUNT_RPY[:2]))
    assert result.ok
    assert result.error_rad == pytest.approx(0., abs=1e-9)
    assert math.cos(result.roll_rad) == pytest.approx(math.cos(MOUNT_RPY[0]))
    assert math.sin(result.roll_rad) == pytest.approx(math.sin(MOUNT_RPY[0]), abs=1e-9)
    assert result.pitch_rad == pytest.approx(MOUNT_RPY[1])


def test_gravity_up_matches_hand_computed_vectors():
    # Worked by hand, not with gravity_up: 30 deg nose down puts up at -x by
    # sin 30 deg. A 90 deg roll puts up on +y. Upside down at 30 deg flips z.
    assert gravity_up(0., math.radians(30.)) == pytest.approx([-0.5, 0., math.sqrt(3.) / 2.])
    assert gravity_up(math.pi / 2., 0.) == pytest.approx([0., 1., 0.], abs=1e-12)
    assert gravity_up(math.pi, math.radians(30.)) == \
        pytest.approx([-0.5, 0., -math.sqrt(3.) / 2.], abs=1e-12)


def test_hand_computed_samples_give_their_roll_and_pitch():
    result = check_mount([[-0.5, 0., math.sqrt(3.) / 2.]], [-0.5, 0., math.sqrt(3.) / 2.])
    assert result.ok
    assert math.degrees(result.pitch_rad) == pytest.approx(30.)
    assert result.roll_rad == pytest.approx(0., abs=1e-12)


@pytest.mark.parametrize('d_roll', [-0.01, 0.01])
def test_upright_mount_passes_and_keeps_roll_near_zero(d_roll):
    upright = (0., math.radians(7.), 0.)
    result = check_mount(tilted(upright, d_roll=d_roll), gravity_up(*upright[:2]))
    assert result.ok
    assert result.roll_rad == pytest.approx(d_roll)
    assert result.pitch_rad == pytest.approx(upright[1])


@pytest.mark.parametrize('d_roll', [-0.02, 0.02])
def test_flipped_mount_roll_stays_near_180_degrees(d_roll):
    # Without a wrap, atan2 gives +179 deg on one side and -179 deg on the other.
    result = check_mount(tilted(MOUNT_RPY, d_roll=d_roll), gravity_up(*MOUNT_RPY[:2]))
    assert result.roll_rad == pytest.approx(math.pi + d_roll)


def test_yaw_does_not_change_the_result():
    turned = (MOUNT_RPY[0], MOUNT_RPY[1], MOUNT_RPY[2] + 1.)
    assert check_mount(tilted(turned), gravity_up(*MOUNT_RPY[:2])).error_rad == \
        pytest.approx(0., abs=1e-9)


@pytest.mark.parametrize('axis', ['roll', 'pitch'])
def test_limit_is_inclusive_on_each_axis(axis):
    expected = gravity_up(*MOUNT_RPY[:2])
    # Roll turns about the pitched x axis, so gravity moves by the angle a with
    # cos(a) = sin(p)^2 + cos(p)^2 cos(roll error). Pitch moves it one for one.
    cos_p = math.cos(MOUNT_RPY[1]) if axis == 'roll' else 1.
    for want, ok in ((DEFAULT_LIMIT_RAD * 0.999, True), (DEFAULT_LIMIT_RAD * 1.001, False)):
        tilt = math.acos(1. - (1. - math.cos(want)) / cos_p ** 2)
        result = check_mount(tilted(MOUNT_RPY, **{'d_' + axis: tilt}), expected)
        assert result.error_rad == pytest.approx(want, rel=1e-9)
        assert result.ok is ok


def test_seven_degree_pitch_error_fails():
    # The hoop mount built level instead of 7 deg nose down.
    result = check_mount(tilted((MOUNT_RPY[0], 0., 0.)), gravity_up(*MOUNT_RPY[:2]))
    assert not result.ok
    assert math.degrees(result.error_rad) == pytest.approx(math.degrees(MOUNT_RPY[1]))


def test_twelve_eight_bench_noise_averages_below_a_tenth_degree():
    # 12/8 bench: about 0.01 g of noise at rest. Three seconds at 200 Hz.
    result = check_mount(tilted(MOUNT_RPY, d_pitch=math.radians(0.5), noise=0.01),
                         gravity_up(*MOUNT_RPY[:2]))
    assert result.ok
    assert math.degrees(result.error_rad) == pytest.approx(0.5, abs=0.1)


def test_g_and_metres_per_second_squared_agree():
    expected = gravity_up(*MOUNT_RPY[:2])
    in_g = check_mount(tilted(MOUNT_RPY, d_roll=0.02, noise=0.01), expected)
    in_si = check_mount(tilted(MOUNT_RPY, d_roll=0.02, noise=0.01, unit=G), expected * 3.)
    assert in_si == pytest.approx(in_g)


def test_custom_limit():
    expected = gravity_up(*MOUNT_RPY[:2])
    samples = tilted(MOUNT_RPY, d_pitch=math.radians(1.5))
    assert not check_mount(samples, expected).ok
    assert check_mount(samples, expected, limit_rad=math.radians(2.)).ok


@pytest.mark.parametrize('accel', [
    np.empty((0, 3)),
    [[0., 0., 1.], [0., math.nan, 1.]],
    [[0., 0., math.inf]],
    [[0., 0., 1.], [0., 0., -1.]],
    np.ones((3, 4)),  # 12 values: reshape(-1, 3) would take it as 4 x 3
    [0., 0., 1., 0., 0., 1.],
])
def test_missing_or_bad_samples_raise(accel):
    with pytest.raises(ValueError):
        check_mount(accel, [0., 0., 1.])


@pytest.mark.parametrize('expected', [[0., 0., 0.], [0., math.nan, 1.], [0., 0., math.inf]])
def test_zero_or_non_finite_expected_up_raises(expected):
    with pytest.raises(ValueError):
        check_mount([[0., 0., 1.]], expected)
