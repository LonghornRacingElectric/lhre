"""The FMU sensor error model, without ROS or the native FMU."""

import math

from lhr_sim_fmu.plant import SensorState
from lhr_sim_fmu.sensors import imu_mount_m, SensorModel
from lhr_vehicle import load_vehicle
import numpy as np
import pytest

IMU = load_vehicle().imu
# At rest on level ground, then a left turn: the signs the EKF reads.
REST = SensorState((0., 0., 9.81), (0., 0., 0.), (0., 0., 0., 0.))
LEFT_TURN = SensorState((-1.2, 3.4, 9.81), (.01, -.02, .5), (24., 26., 23.9, 25.9))


@pytest.mark.parametrize('name, value, message', [
    ('seed', -1, 'imu_seed'), ('seed', 2**32, 'imu_seed'),
    ('gyro_bias', math.nan, 'gyro_bias'), ('gyro_bias', math.inf, 'gyro_bias'),
    ('wheel_scale', math.nan, 'wheel_scale_error'),
    ('wheel_scale', -math.inf, 'wheel_scale_error'),
    ('wheel_noise_std', -.01, 'wheel_speed_noise_std'),
    ('wheel_noise_std', math.nan, 'wheel_speed_noise_std'),
    ('wheel_noise_std', math.inf, 'wheel_speed_noise_std'),
])
def test_invalid_settings_are_refused(name, value, message):
    with pytest.raises(ValueError, match=message):
        SensorModel(IMU, .02, **{name: value})


@pytest.mark.parametrize('seed', [0, 2**32 - 1])
def test_the_whole_unsigned_seed_range_is_accepted(seed):
    SensorModel(IMU, .02, seed=seed)


def test_clean_readings_keep_gravity_and_every_sign():
    """No noise: the FMU's specific force, rates and hub speeds pass through unflipped."""
    model = SensorModel(IMU, .02)
    accel, rate = model.imu(REST)
    assert list(accel) == [0., 0., 9.81] and list(rate) == [0., 0., 0.]
    accel, rate = model.imu(LEFT_TURN)
    assert list(accel) == [-1.2, 3.4, 9.81]
    assert list(rate) == [.01, -.02, .5]
    assert model.wheels(LEFT_TURN) == [24., 26., 23.9, 25.9]
    assert model.accel_std == model.gyro_std == 0.


def test_scale_and_gyro_offset_apply_without_noise():
    model = SensorModel(IMU, .02, gyro_bias=-.03, wheel_scale=1.1)
    assert model.imu(LEFT_TURN)[1][2] == pytest.approx(.47)
    assert model.wheels(LEFT_TURN) == pytest.approx([26.4, 28.6, 26.29, 28.49])


def test_wheel_noise_is_seeded_white_and_leaves_the_imu_draws_alone():
    def run(seed, wheel_std, count=4000):
        model = SensorModel(IMU, .02, seed=seed, imu_noise=True, wheel_noise_std=wheel_std)
        wheels = np.array([model.wheels(LEFT_TURN) for _ in range(count)])
        imu = [model.imu(LEFT_TURN) for _ in range(5)]
        return wheels, imu, model

    wheels, imu, model = run(7, .05)
    error = wheels - np.array(LEFT_TURN.wheel_speed)
    assert np.std(error, axis=0) == pytest.approx([.05]*4, rel=.1)
    assert np.abs(np.mean(error, axis=0)).max() < .005
    assert np.array_equal(wheels, run(7, .05)[0])
    assert not np.array_equal(wheels[:10], run(8, .05)[0][:10])
    # The wheel stream is its own: turning wheel noise off changes no IMU draw.
    quiet = run(7, 0.)
    assert np.array_equal(quiet[0], np.tile(LEFT_TURN.wheel_speed, (4000, 1)))
    for (a, r), (qa, qr) in zip(imu, quiet[1]):
        assert np.array_equal(a, qa) and np.array_equal(r, qr)
    assert np.array_equal(model.gyro_bias, quiet[2].gyro_bias)


def test_imu_noise_draws_a_fixed_startup_bias_per_seed():
    first, again = (SensorModel(IMU, .02, seed=3, imu_noise=True) for _ in range(2))
    other = SensorModel(IMU, .02, seed=4, imu_noise=True)
    assert np.array_equal(first.gyro_bias, again.gyro_bias)
    assert np.array_equal(first.accel_bias, again.accel_bias)
    assert not np.array_equal(first.gyro_bias, other.gyro_bias)
    # 25 Hz at the 20 ms step, below autonomy.yml's 50 Hz.
    assert first.gyro_std == pytest.approx(IMU.gyro_noise_density_rad_s_sqrt_hz * 5.)
    assert first.accel_std == pytest.approx(IMU.accel_noise_density_m_s2_sqrt_hz * 5.)
    biases = np.array([SensorModel(IMU, .02, seed=s, imu_noise=True).gyro_bias
                       for s in range(2000)])
    assert np.std(biases, axis=0) == pytest.approx([IMU.gyro_bias_stddev_rad_s]*3, rel=.1)


def test_startup_bias_can_be_dropped_while_the_same_white_noise_stays():
    """The Sim v2 gate's setting until the EKF estimates bias (#87)."""
    biased = SensorModel(IMU, .02, seed=3, imu_noise=True, gyro_bias=-.03)
    white = SensorModel(IMU, .02, seed=3, imu_noise=True, startup_bias=False, gyro_bias=-.03)
    assert white.accel_bias.tolist() == [0., 0., 0.]
    # The explicit offset is a fault, not a startup draw, so it stays.
    assert white.gyro_bias.tolist() == [0., 0., -.03]
    assert biased.accel_bias.any() and biased.gyro_bias[:2].any()
    assert (white.accel_std, white.gyro_std) == (biased.accel_std, biased.gyro_std) != (0., 0.)
    for _ in range(200):
        (accel, rate), (accel_b, rate_b) = white.imu(REST), biased.imu(REST)
        # Same seeded white noise, only the startup offset differs.
        assert accel == pytest.approx(accel_b - biased.accel_bias, abs=1e-12)
        assert rate == pytest.approx(rate_b - biased.gyro_bias + white.gyro_bias, abs=1e-12)
    samples = np.array([white.imu(REST)[1] for _ in range(4000)])
    assert np.std(samples, axis=0) == pytest.approx([white.gyro_std]*3, rel=.1)
    # Off without noise is still clean.
    clean = SensorModel(IMU, .02, startup_bias=False)
    assert list(clean.imu(REST)[0]) == [0., 0., 9.81]


def test_imu_mount_is_orions_chassis_link_origin():
    """Half the wheelbase in vehicle.yml ahead of the rear axle, 0.35 m up (autonomy.yml)."""
    assert imu_mount_m(load_vehicle()) == pytest.approx((.7747, .35))
