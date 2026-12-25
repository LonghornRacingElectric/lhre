"""ekf_node's parity adapter and the full core, checked against golden outputs."""

import math
from pathlib import Path

from lhr_cpp import bags, parity
from lhr_state_estimation.parity import EkfAdapter
from lhr_state_estimation_core import (
    EkfConfig, EkfCore, IDX_V, IDX_X, IDX_Y, IDX_YAW, IDX_YAW_RATE)
from lhr_vehicle import load_vehicle
from nav_msgs.msg import Odometry
import numpy as np
import pytest
from rosgraph_msgs.msg import Clock
from sensor_msgs.msg import Imu, JointState

# What the Python core gave on these runs before its removal (#382).
GOLDEN = Path(__file__).with_name('parity_golden.json')
DRIVE_START_NS = 4_000_000_000
# One golden entry for each block, so a small drift still moves a mean.
DRIVE_BLOCK_TICKS = 100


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
    msg.header.frame_id = 'base_link'
    msg.linear_acceleration.x = 0.5
    msg.angular_velocity.z = 0.2
    return msg


def test_parity_on_a_bag_waits_for_the_seed(tmp_path):
    """Compare every clock tick with the golden, from the original sensor messages."""
    # The radius of vehicle.yml on 2026-12-23. It is fixed here, so an edit of
    # the vehicle does not change the golden.
    adapter = EkfAdapter({'wheel_radius': 0.2045})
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
    run = parity.record(adapter, [bag], sim_time=True)
    outputs = run.outputs()
    tolerances = parity.Tolerances.from_yaml(config)
    assert not parity.check_golden(GOLDEN, 'seed_bag', outputs, tolerances)
    assert (run.messages, run.ticks, len(outputs), run.skipped) == (5, 3, 2, 0)


@pytest.mark.parametrize('message', [
    JointState(name=['rr', 'rl'], velocity=[5.0]),
    JointState(name=['rr', 'fl'], velocity=[5.0, 5.0]),
    JointState(name=['rr', 'rl'], velocity=[5.0, math.nan]),
])
def test_bag_adapter_rejects_a_wheel_message_that_the_node_drops(message):
    """Reject a truncated recording before it reaches the core."""
    adapter = EkfAdapter({})
    with pytest.raises(ValueError, match=r"no finite velocity for each of \['rl', 'rr'\]"):
        adapter.decode('wheel', message)


def test_bag_adapter_decodes_the_imu_as_the_node_does():
    """Turn the IMU in the LiDAR with its mount, and reject what the node drops."""
    adapter = EkfAdapter({})
    imu = _imu()
    assert adapter.decode('imu', imu) == (0.5, 0.2)
    # The z axis of the sensor in the axes of the car, for a yaw rate of 0.2.
    roll, pitch, _ = load_vehicle().lidar_rpy_rad
    imu.header.frame_id = 'livox_frame'
    imu.angular_velocity.x = -0.2 * math.sin(pitch)
    imu.angular_velocity.y = 0.2 * math.cos(pitch) * math.sin(roll)
    imu.angular_velocity.z = 0.2 * math.cos(pitch) * math.cos(roll)
    assert adapter.decode('imu', imu)[1] == pytest.approx(0.2)
    imu.linear_acceleration.y = math.nan
    with pytest.raises(ValueError, match='livox_frame'):
        adapter.decode('imu', imu)
    with pytest.raises(ValueError, match='imu_link'):
        unknown = _imu()
        unknown.header.frame_id = 'imu_link'
        adapter.decode('imu', unknown)


def _drive_core(**changes):
    """Make the core for ``_drive``, with any config field changed."""
    config = EkfConfig()
    config.wheel_radius = 0.25
    config.await_initial_pose = True
    for name, value in changes.items():
        setattr(config, name, value)
    return EkfCore(config, DRIVE_START_NS)


def _drive(core):
    """
    Drive a core through turns and clock changes for 1000 ticks.

    Returns the full state and covariance after each tick, and whether the yaw
    wrapped.
    """
    stamp_ns = DRIVE_START_NS + 20_000_000
    previous_yaw = math.pi - 0.003
    core.imu(0.5, 0.4)
    assert core.tick(stamp_ns) is None
    assert core.seed_pose(3.0, -1.0, previous_yaw)
    assert not core.seed_pose(100.0, 100.0, 0.0)

    rng = np.random.default_rng(375)
    special_intervals = {200: 0, 400: -30_000_000, 600: 3_000_000_000}
    wrapped = False
    outputs = []
    for step in range(1000):
        dt_ns = special_intervals.get(step, int(rng.integers(10_000_000, 30_000_000)))
        stamp_ns += dt_ns
        if step != 600:
            left, right = rng.uniform(5.0, 30.0, size=2)
            accel_x = rng.uniform(-2.0, 2.0)
            yaw_rate = 0.4 if step < 2 else rng.uniform(-0.8, 0.8)
            core.wheels(left, right)
            core.imu(accel_x, yaw_rate)
        previous_state = core.x if dt_ns <= 0 else None
        assert core.tick(stamp_ns) is not None
        if previous_state is not None:
            np.testing.assert_array_equal(core.x, previous_state)
        state, covariance = core.x, core.P
        assert np.isfinite(state).all() and np.isfinite(covariance).all(), f'tick {step}'
        # A field for each state and each row of the covariance. In one list,
        # the metres of x and y would hide a drift in the other states.
        indices = {'x': IDX_X, 'y': IDX_Y, 'yaw': IDX_YAW, 'v': IDX_V, 'yaw_rate': IDX_YAW_RATE}
        outputs.append({'state': {name: state[i] for name, i in indices.items()},
                        'covariance': {name: covariance[i] for name, i in indices.items()}})
        yaw = state[IDX_YAW]
        wrapped |= bool(previous_yaw > 3.0 and yaw < -3.0)
        previous_yaw = yaw
    return outputs, wrapped


def _drive_problems(outputs):
    """Compare a drive with its golden, block by block."""
    tolerances = parity.Tolerances(default=parity.Tolerance(absolute=1e-10))
    return [(first, *problem)
            for first in range(0, len(outputs), DRIVE_BLOCK_TICKS)
            for problem in parity.check_golden(
                GOLDEN, f'drive_{first:03}', outputs[first:first + DRIVE_BLOCK_TICKS], tolerances)]


def test_full_core_parity_through_turns_and_clock_changes():
    """Compare the full state and covariance on a repeatable drive."""
    outputs, wrapped = _drive(_drive_core())
    assert len(outputs) == 1000
    assert wrapped
    assert not _drive_problems(outputs)


def test_a_core_that_drifts_fails_on_the_field(monkeypatch):
    """Show that the golden sees a small change of one measurement variance."""
    # Never write these outputs over the entries of the drive.
    monkeypatch.delenv(parity.RECORD_GOLDEN, raising=False)
    outputs, _ = _drive(_drive_core(speed_variance=0.01001))
    problems = _drive_problems(outputs)
    assert {'state.v.sums', 'covariance.v[*].sums'} <= {path for _, path, *_ in problems}
    # Every block sees it, not only the first one.
    assert {first for first, *_ in problems} == set(range(0, 1000, DRIVE_BLOCK_TICKS))


def test_first_seed_and_wheel_correction_reach_odom_and_tf():
    """Check the tick's timestamp, pose, twist, and covariance against known values."""
    adapter = EkfAdapter({'wheel_radius': 0.25})
    replay = adapter.core()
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


def test_explicit_pose_disables_seed_topic_and_uses_configured_period():
    """Use custom topics, frame IDs, and wheel names with no initial-pose message."""
    adapter = EkfAdapter({
        'init_pose_topic': '', 'init_x': -2.0, 'init_y': 1.0, 'init_yaw': 0.0,
        'frame_id': 'world', 'child_frame_id': 'chassis', 'publish_tf': False,
        'publish_hz': 25.0, 'imu_topic': '/imu', 'wheel_topic': '/joints',
        'rear_wheel_names': ['left', 'right'], 'wheel_radius': 0.2,
    })
    assert adapter.inputs == {'imu': '/imu', 'wheel': '/joints'}
    assert adapter.tick_period_ns == 40_000_000
    replay = adapter.core()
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
