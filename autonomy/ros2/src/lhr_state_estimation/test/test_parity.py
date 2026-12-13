"""Check EKF parity with a synthetic bag and its simulated clock."""

import math
from pathlib import Path

from lhr_cpp import bags, parity
from lhr_state_estimation.ekf import EkfCore
from lhr_state_estimation.parity import EkfAdapter
from lhr_state_estimation_core import EkfConfig, EkfCore as CppEkfCore
from nav_msgs.msg import Odometry
import numpy as np
import pytest
from rosgraph_msgs.msg import Clock
from sensor_msgs.msg import Imu, JointState


def _clock(nanosec):
    msg = Clock()
    msg.clock.sec = 2
    msg.clock.nanosec = nanosec
    return msg


def _pose(x):
    msg = Odometry()
    msg.pose.pose.position.x = x
    msg.pose.pose.orientation.w = 1.0
    return msg


def _imu():
    msg = Imu()
    msg.linear_acceleration.x = 0.5
    msg.angular_velocity.z = 0.2
    return msg


def test_parity_on_a_bag_waits_for_the_seed(tmp_path):
    """Compare both cores at every clock tick with the original sensor messages."""
    adapter = EkfAdapter({})
    bag = tmp_path / 'ekf'
    imu = adapter.inputs['imu']
    wheel = adapter.inputs['wheel']
    pose = adapter.inputs['init_pose']
    events = [
        ('/clock', _clock(0)),
        (imu, _imu()),
        ('/clock', _clock(20_000_000)),
        (pose, _pose(3.0)),
        (pose, _pose(100.0)),
        (wheel, JointState(name=['rr', 'fl', 'rl'], velocity=[5.0, 99.0, 3.0])),
        (imu, _imu()),
        ('/clock', _clock(40_000_000)),
        ('/clock', _clock(60_000_000)),
    ]
    bags.write_messages(bag, [(topic, msg, 10_000_000_000 + i)
                              for i, (topic, msg) in enumerate(events)])
    config = Path(__file__).resolve().parents[1] / 'config' / 'ekf_parity_tolerances.yaml'
    report = parity.run(adapter, [bag], parity.Tolerances.from_yaml(config), sim_time=True)
    assert report.passed, report.summary()
    assert (report.messages, report.ticks, report.outputs, report.skipped) == (5, 3, 2, 0)


def test_bag_adapter_rejects_a_wheel_message_without_all_velocities():
    """Reject a truncated recording before it reaches either core."""
    adapter = EkfAdapter({})
    message = JointState(name=['rr', 'rl'], velocity=[5.0])
    with pytest.raises(ValueError, match=r"wheel joint 'rl' has no velocity"):
        adapter.decode('wheel', message)


def test_full_core_parity_through_turns_and_clock_changes():
    """Compare the full state and covariance on a repeatable drive."""
    cpp_config = EkfConfig()
    cpp_config.wheel_radius = 0.25
    cpp_config.await_initial_pose = True
    config = {name: getattr(cpp_config, name) for name in (
        'sigma_accel', 'sigma_yaw_accel', 'speed_variance', 'yaw_rate_variance',
        'wheel_radius', 'init_x', 'init_y', 'init_yaw', 'await_initial_pose',
    )}
    stamp_ns = 4_000_000_000
    python = EkfCore(config, stamp_ns)
    cpp = CppEkfCore(cpp_config, stamp_ns)
    cores = (python, cpp)
    stamp_ns += 20_000_000
    previous_yaw = math.pi - 0.003
    for core in cores:
        core.imu(0.5, 0.4)
        assert core.tick(stamp_ns) is None
        assert core.seed_pose(3.0, -1.0, previous_yaw)
        assert not core.seed_pose(100.0, 100.0, 0.0)

    rng = np.random.default_rng(375)
    tolerances = parity.Tolerances(default=parity.Tolerance(absolute=1e-10))
    special_intervals = {200: 0, 400: -30_000_000, 600: 3_000_000_000}
    wrapped = False
    for step in range(1000):
        dt_ns = special_intervals.get(step, int(rng.integers(10_000_000, 30_000_000)))
        stamp_ns += dt_ns
        if step != 600:
            left, right = rng.uniform(5.0, 30.0, size=2)
            accel_x = rng.uniform(-2.0, 2.0)
            yaw_rate = 0.4 if step < 2 else rng.uniform(-0.8, 0.8)
            for core in cores:
                core.wheels(left, right)
                core.imu(accel_x, yaw_rate)
        previous_state = python.x if dt_ns <= 0 else None
        for core in cores:
            assert core.tick(stamp_ns) is not None
        if previous_state is not None:
            np.testing.assert_array_equal(python.x, previous_state)
        expected = {'state': python.x, 'covariance': python.P}
        actual = {'state': cpp.x, 'covariance': cpp.P}
        assert all(np.isfinite(values).all() for values in (*expected.values(), *actual.values()))
        problems = parity.compare(expected, actual, tolerances)
        assert not problems, f'tick {step}: {problems[:5]}'
        yaw = python.x[2]
        wrapped |= previous_yaw > 3.0 and yaw < -3.0
        previous_yaw = yaw
    assert wrapped


@pytest.mark.parametrize('impl', ('python', 'cpp'))
def test_first_seed_and_wheel_correction_reach_odom_and_tf(impl):
    """Check the tick's timestamp, pose, twist, and covariance against known values."""
    adapter = EkfAdapter({'wheel_radius': 0.25})
    replay = getattr(adapter, impl)()
    assert replay.tick(2_020_000_000) is None
    replay.feed('init_pose', (3.0, -1.0, 0.0), 2_020_000_000)
    replay.feed('init_pose', (100.0, 100.0, 0.0), 2_020_000_000)
    wheel = JointState(name=['rr', 'fl', 'rl'], velocity=[5.0, 99.0, 3.0])
    replay.feed('wheel', adapter.decode('wheel', wheel), 2_020_000_000)
    replay.feed('imu', (0.5, 0.2), 2_020_000_000)
    output = replay.tick(2_040_000_000)

    odom = output['odom']
    pose = odom['pose']['pose']
    twist = odom['twist']['twist']
    speed = 0.1 / (0.1 + 0.01)
    yaw_rate = 0.2 * 0.1 / (0.1 + 0.0004)
    assert odom['header'] == {'stamp': {'sec': 2, 'nanosec': 40_000_000}, 'frame_id': 'map'}
    assert odom['child_frame_id'] == 'base_link'
    assert pose['position'] == pytest.approx({'x': 3.0 + speed * 0.02, 'y': -1.0, 'z': 0.0})
    assert pose['orientation']['z'] == pytest.approx(math.sin(yaw_rate * 0.02 / 2.0))
    assert twist['linear']['x'] == pytest.approx(speed + 0.5 * 0.02)
    assert twist['angular']['z'] == pytest.approx(yaw_rate)
    assert odom['pose']['covariance'][0] > 1.0
    assert odom['twist']['covariance'][0] < 0.1
    assert output['tf'] == {'header': odom['header'], 'child_frame_id': 'base_link',
                            'transform': {'translation': pose['position'],
                                          'rotation': pose['orientation']}}


@pytest.mark.parametrize('impl', ('python', 'cpp'))
def test_explicit_pose_disables_seed_topic_and_uses_configured_period(impl):
    """Use custom topics, frame IDs, and wheel names with no initial-pose message."""
    adapter = EkfAdapter({
        'init_pose_topic': '', 'init_x': -2.0, 'init_y': 1.0, 'init_yaw': 0.0,
        'frame_id': 'world', 'child_frame_id': 'chassis', 'publish_tf': False,
        'publish_hz': 25.0, 'imu_topic': '/imu', 'wheel_topic': '/joints',
        'rear_wheel_names': ['left', 'right'], 'wheel_radius': 0.2,
    })
    assert adapter.inputs == {'imu': '/imu', 'wheel': '/joints'}
    assert adapter.tick_period_ns == 40_000_000
    replay = getattr(adapter, impl)()
    wheel = JointState(name=['right', 'left'], velocity=[2.0, 8.0])
    replay.feed('wheel', adapter.decode('wheel', wheel), 3_003_000_000)
    output = replay.tick(3_040_000_000)
    assert set(output) == {'odom'}
    odom = output['odom']
    assert odom['header'] == {'stamp': {'sec': 3, 'nanosec': 40_000_000}, 'frame_id': 'world'}
    assert odom['child_frame_id'] == 'chassis'
    speed = 0.1 / (0.1 + 0.01)
    assert odom['pose']['pose']['position']['x'] == pytest.approx(-2.0 + speed * 0.04)
    assert odom['pose']['pose']['position']['y'] == pytest.approx(1.0)
