"""joint_cmd_adapter brakes the car when the safety heartbeat stops (#290)."""

import importlib.util
from pathlib import Path

from launch import LaunchContext
from launch.actions import DeclareLaunchArgument
from launch_ros.actions import Node
from launch_ros.utilities import evaluate_parameters
from lhr_gazebo.joint_cmd_adapter import JointCmdAdapter
from lhr_mission_manager.mission_core import HEARTBEAT_GAP_S
from lhr_vehicle import load_vehicle
import pytest
import rclpy

VEHICLE = load_vehicle()
DECEL = VEHICLE.brakes.ebs_decel_mps2
# The adapter's timer period.
DT = 0.05
TIMEOUT = 0.25
HEARTBEAT = '/lhr/safety/heartbeat'
STATUS = '/lhr/mission/status'


class _Recorder:
    """Stands in for a publisher and keeps what was published."""

    def __init__(self):
        self.values = []

    def publish(self, msg):
        self.values.append(msg.data)


@pytest.fixture
def adapter(request):
    args = getattr(request, 'param', [])
    rclpy.init(args=['--ros-args', *args])
    node = JointCmdAdapter()
    wheels = [_Recorder() for _ in range(4)]
    (node._pub_vel_fl, node._pub_vel_fr,
     node._pub_vel_rl, node._pub_vel_rr) = wheels
    steering = [_Recorder(), _Recorder()]
    node._pub_steer_fl, node._pub_steer_fr = steering
    yield node, wheels, steering
    node.destroy_node()
    rclpy.shutdown()


def _speed(wheels):
    """Return the ground speed the rear-left wheel was last sent, going straight."""
    return wheels[2].values[-1] * VEHICLE.wheel_radius_m


def _driving(node, speed=5.0, now=10.0, state='DRIVING'):
    """Drive at speed with a mission status and one heartbeat at now."""
    node._on_mission(state)
    node._apply(speed, 0.0, now)
    node._on_heartbeat(now)


def _subscribed(node):
    return {s.topic_name for s in node.subscriptions}


def test_the_default_timeout_is_mission_managers_arming_gap(adapter):
    # With a longer gap there, the mission would stay in DRIVING while this
    # stop holds the car.
    node, _, _ = adapter
    assert node._heartbeat_timeout == TIMEOUT == HEARTBEAT_GAP_S
    assert {HEARTBEAT, STATUS} <= _subscribed(node)


# Without the command timeout, so that only the heartbeat stop can act.
@pytest.mark.parametrize('adapter', [['-p', 'cmd_timeout_s:=0.0']], indirect=True)
def test_a_stalled_heartbeat_brakes_at_the_spring_brake(adapter):
    node, wheels, _ = adapter
    # The heartbeat stop keeps the timer, and brakes on it with no commands.
    assert len(list(node.timers)) == 1
    _driving(node)
    opened = 10.0 + TIMEOUT + DT
    t, speeds = opened, []
    while t < 12.0:
        node._tick(t)
        speeds.append(_speed(wheels))
        t += DT
    assert node._braking
    # It opens at the first tick past the timeout and ramps from there.
    assert speeds[0] == pytest.approx(5.0)
    assert speeds[1] == pytest.approx(5.0 - DECEL * DT)
    assert all(a - b == pytest.approx(DECEL * DT) for a, b in zip(speeds, speeds[1:])
               if b > 0.0)
    assert speeds[-1] == 0.0
    stopped = opened + DT * speeds.index(0.0)
    assert stopped == pytest.approx(opened + 5.0 / DECEL, abs=DT)


def test_a_healthy_heartbeat_does_not_brake(adapter):
    node, wheels, _ = adapter
    _driving(node)
    t = 10.0
    while t < 20.0:
        t += DT
        node._apply(5.0, 0.0, t)
        node._on_heartbeat(t)
        node._tick(t)
    assert not node._braking
    assert all(v * VEHICLE.wheel_radius_m == pytest.approx(5.0) for v in wheels[2].values)


def test_nothing_happens_before_the_first_heartbeat(adapter):
    # Without safety:=true no heartbeat ever arrives, so the stop never arms.
    node, wheels, _ = adapter
    node._on_mission('DRIVING')
    node._apply(5.0, 0.0, 10.0)
    node._heartbeat_watch(100.0)
    assert not node._braking
    assert all(len(w.values) == 1 for w in wheels)


def test_exactly_the_timeout_does_not_brake_but_just_over_does(adapter):
    node, wheels, _ = adapter
    _driving(node)
    # 10.25 - 10.0 is exactly 0.25 in binary floating point.
    node._heartbeat_watch(10.0 + TIMEOUT)
    assert not node._braking
    assert all(len(w.values) == 1 for w in wheels)
    node._heartbeat_watch(10.0 + TIMEOUT + 1e-6)
    assert node._braking
    assert all(len(w.values) == 2 for w in wheels)


@pytest.mark.parametrize('state, brakes', [
    ('READY', True), ('DRIVING', True),
    ('OFF', False), ('FINISHED', False), ('EMERGENCY', False), (None, False)])
def test_only_ready_and_driving_count(adapter, state, brakes):
    node, _, _ = adapter
    if state is not None:
        node._on_mission(state)
    node._apply(5.0, 0.0, 10.0)
    node._on_heartbeat(10.0)
    node._heartbeat_watch(15.0)
    assert node._braking is brakes


def test_emergency_alone_does_not_brake(adapter):
    # On this plant mission_manager stops the car first on every latch.
    node, _, _ = adapter
    _driving(node)
    node._on_mission('EMERGENCY')
    node._heartbeat_watch(10.0 + DT)
    assert not node._braking


def test_a_dead_mission_manager_still_counts_as_armed(adapter):
    # mission_kill: the last status is DRIVING and no other ever comes.
    node, _, _ = adapter
    _driving(node)
    t = 10.0
    while t < 10.5:
        t += DT
        node._apply(5.0, 0.0, t)
        node._on_heartbeat(t)
        node._tick(t)
    assert not node._braking
    node._tick(t + TIMEOUT + DT)
    assert node._braking


def test_a_heartbeat_that_returns_keeps_braking(adapter):
    node, wheels, _ = adapter
    _driving(node)
    node._heartbeat_watch(10.0 + TIMEOUT + DT)
    t, speeds = 10.0 + TIMEOUT + DT, []
    while t < 12.0:
        t += DT
        node._on_heartbeat(t)
        node._apply(8.0, 0.0, t)  # the controller still asks for speed
        node._tick(t)
        speeds.append(_speed(wheels))
    assert node._braking
    assert all(b <= a for a, b in zip(speeds, speeds[1:]))
    assert speeds[-1] == 0.0


def test_off_releases_the_stop_and_commands_drive_again(adapter):
    node, wheels, _ = adapter
    _driving(node)
    node._heartbeat_watch(10.0 + TIMEOUT + DT)
    node._heartbeat_watch(15.0)
    assert node._braking and _speed(wheels) == 0.0
    node._on_mission('OFF')
    assert not node._braking
    # Still OFF with the heartbeat stale: nothing reopens it.
    node._heartbeat_watch(16.0)
    assert not node._braking
    node._apply(3.0, 0.0, 16.0)
    assert _speed(wheels) == pytest.approx(3.0)


def test_the_ramp_runs_from_the_last_sent_speed_and_commands_cannot_override_it(adapter):
    node, wheels, _ = adapter
    _driving(node)
    opened = 10.0 + TIMEOUT + DT
    node._heartbeat_watch(opened)
    # Between ticks, a faster command gets the ramp's speed at its own time.
    node._apply(8.0, 0.0, opened + 0.02)
    assert _speed(wheels) == pytest.approx(5.0 - DECEL * 0.02)
    # The next tick ramps on from there, not from the tick before.
    node._tick(opened + DT)
    assert _speed(wheels) == pytest.approx(5.0 - DECEL * DT)
    node._apply(0.0, 0.0, opened + 2 * DT)
    assert _speed(wheels) == pytest.approx(5.0 - DECEL * 2 * DT)


def test_the_ramp_starts_from_a_slower_command_too(adapter):
    node, wheels, _ = adapter
    _driving(node, speed=2.0)
    node._heartbeat_watch(10.0 + TIMEOUT + DT)
    node._heartbeat_watch(10.0 + TIMEOUT + 2 * DT)
    assert _speed(wheels) == pytest.approx(2.0 - DECEL * DT)


def test_steering_still_follows_commands(adapter):
    node, wheels, steering = adapter
    _driving(node)
    node._heartbeat_watch(10.0 + TIMEOUT + DT)
    left, right = node._ackermann_angles(0.2)
    node._apply(5.0, 0.2, 10.0 + TIMEOUT + 2 * DT)
    assert (steering[0].values[-1], steering[1].values[-1]) == pytest.approx((left, right))
    # The wheels keep the turn's speed split, at the ramp's speed.
    ramp = 5.0 - DECEL * DT
    expected = node._wheel_velocities(ramp, 0.2)
    assert [w.values[-1] for w in wheels] == pytest.approx(list(expected))
    # The timer keeps the last steering's split.
    node._tick(10.0 + TIMEOUT + 3 * DT)
    expected = node._wheel_velocities(ramp - DECEL * DT, 0.2)
    assert [w.values[-1] for w in wheels] == pytest.approx(list(expected))


def test_the_command_timeout_still_stops_at_once_while_braking(adapter):
    node, wheels, _ = adapter
    _driving(node)
    node._heartbeat_watch(10.26)
    node._tick(10.28)
    assert _speed(wheels) == pytest.approx(5.0 - DECEL * 0.02)
    node._tick(10.0 + node._cmd_timeout + 0.01)
    assert _speed(wheels) == 0.0
    node._tick(10.0 + node._cmd_timeout + DT)
    assert _speed(wheels) == 0.0


def test_a_clock_that_jumps_backwards_brakes(adapter):
    # A Gazebo world reset rewinds sim time below the last heartbeat.
    node, wheels, _ = adapter
    _driving(node, now=50.0)
    node._heartbeat_watch(1.0)
    assert node._braking
    node._heartbeat_watch(1.0 + DT)
    assert _speed(wheels) == pytest.approx(5.0 - DECEL * DT)


def test_a_clock_that_jumps_backwards_while_braking_stops_at_once(adapter):
    node, wheels, _ = adapter
    _driving(node)
    node._heartbeat_watch(10.0 + TIMEOUT + DT)
    assert _speed(wheels) == pytest.approx(5.0)
    node._heartbeat_watch(1.0)
    assert _speed(wheels) == 0.0


@pytest.mark.parametrize('adapter', [['-p', 'heartbeat_timeout_s:=0.0']], indirect=True)
def test_zero_disables_the_heartbeat_stop(adapter):
    node, wheels, _ = adapter
    assert node._heartbeat_timeout == 0.0
    assert not {HEARTBEAT, STATUS} & _subscribed(node)
    _driving(node)
    node._heartbeat_watch(15.0)
    assert not node._braking
    assert all(len(w.values) == 1 for w in wheels)


@pytest.mark.parametrize('adapter', [
    ['-p', 'heartbeat_timeout_s:=0.0', '-p', 'cmd_timeout_s:=0.0']], indirect=True)
def test_both_timeouts_at_zero_start_no_timer(adapter):
    node, _, _ = adapter
    # Node.timers is a generator in Jazzy.
    assert list(node.timers) == []


@pytest.mark.parametrize('value', ['-1.0', '.nan', '.inf'])
def test_a_bad_timeout_is_refused(value):
    rclpy.init(args=['--ros-args', '-p', f'heartbeat_timeout_s:={value}'])
    try:
        with pytest.raises(ValueError, match='heartbeat_timeout_s'):
            JointCmdAdapter()
    finally:
        rclpy.shutdown()


def _launch_context(monkeypatch):
    """Load the launch file and return it with a context of its declared defaults."""
    launch_path = Path(__file__).parents[1] / 'launch/gazebo_demo.launch.py'
    spec = importlib.util.spec_from_file_location('gazebo_demo', launch_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, '_find_world', lambda context: '/tmp/test.sdf')
    monkeypatch.setattr(module, 'get_package_share_directory',
                        lambda package: str(Path(__file__).parents[1]))
    context = LaunchContext()
    for action in module.generate_launch_description().entities:
        if isinstance(action, DeclareLaunchArgument):
            action.execute(context)
    return module, context


def _launch_adapter(monkeypatch, **overrides):
    """Evaluate the launch file and return the adapter's parameters."""
    module, context = _launch_context(monkeypatch)
    # A misspelled or renamed argument would otherwise be silently ignored.
    assert set(overrides) <= set(context.launch_configurations)
    context.launch_configurations.update(overrides)
    (node,) = [a for a in module._launch_setup(context)
               if isinstance(a, Node) and a.node_executable == 'joint_cmd_adapter']
    return evaluate_parameters(context, node._Node__parameters)[0]


@pytest.mark.parametrize('perception', ['sim', 'lidar'])
@pytest.mark.parametrize('override, expected', [(None, TIMEOUT), ('1', 1.0), ('0', 0.0)])
def test_launch_timeout_reaches_the_node_as_a_float(monkeypatch, perception, override,
                                                    expected):
    overrides = {'perception': perception, 'safety': 'true'}
    if override is not None:
        overrides['adapter_heartbeat_timeout_s'] = override
    params = _launch_adapter(monkeypatch, **overrides)
    assert params['heartbeat_timeout_s'] == expected
    assert type(params['heartbeat_timeout_s']) is float
    rclpy.init(args=['--ros-args', '-p',
                     f'heartbeat_timeout_s:={params["heartbeat_timeout_s"]}'])
    node = JointCmdAdapter()
    try:
        assert node._heartbeat_timeout == expected
        assert (HEARTBEAT in _subscribed(node)) is (expected > 0.0)
    finally:
        node.destroy_node()
        rclpy.shutdown()


def test_the_launch_default_matches_the_node_and_the_fmu_plant(monkeypatch):
    # One heartbeat timeout for both plants until #200 picks the real one.
    params = _launch_adapter(monkeypatch)
    rclpy.init()
    node = JointCmdAdapter()
    try:
        assert params['heartbeat_timeout_s'] == node._heartbeat_timeout
    finally:
        node.destroy_node()
        rclpy.shutdown()
    _, context = _launch_context(monkeypatch)
    fmu = context.launch_configurations['fmu_ebs_heartbeat_timeout_s']
    assert params['heartbeat_timeout_s'] == float(fmu)
