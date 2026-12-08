"""Check pose queuing and lag against observed Gazebo poses, not service ACKs."""

import json
import math
from types import SimpleNamespace

from geometry_msgs.msg import TransformStamped
from lhr_gazebo.fmu_pose import FmuPose
from nav_msgs.msg import Odometry
import pytest
import rclpy
from rclpy.parameter import Parameter
from rclpy.task import Future
from rclpy.time import Time
from rosgraph_msgs.msg import Clock
from sensor_msgs.msg import PointCloud2
from tf2_msgs.msg import TFMessage


@pytest.fixture
def node():
    rclpy.init(args=['--ros-args', '-p', 'lockstep:=false'])
    result = FmuPose()
    yield result
    result.destroy_node()
    rclpy.shutdown()


class Client:
    def __init__(self):
        self.requests = []
        self.futures = []

    def service_is_ready(self):
        return True

    def call_async(self, request):
        self.requests.append(request)
        future = Future()
        self.futures.append(future)
        return future


def odom(time, x):
    message = Odometry()
    message.header.stamp = Time(seconds=time).to_msg()
    message.pose.pose.position.x = x
    message.pose.pose.orientation.w = 1.
    return message


def test_pose_requests_coalesce_without_stale_queue(node):
    from ros_gz_interfaces.srv import SetEntityPose
    client = node._client = Client()
    node._truth(odom(1., 1.))
    node._truth(odom(1.02, 2.))
    node._truth(odom(1.04, 3.))
    assert len(client.requests) == 1
    client.futures[0].set_result(SetEntityPose.Response(success=True))
    node._send()
    assert [request.pose.position.x for request in client.requests] == [1., 3.]
    assert client.requests[-1].entity.name == 'fsae_vehicle'


def test_rejected_pose_fails_instead_of_leaving_frozen_sensor_car(node):
    from ros_gz_interfaces.srv import SetEntityPose
    node._client = Client()
    node._truth(odom(1., 1.))
    # Resolve a standalone future so an executor callback cannot swallow the error.
    node._future = Future()
    node._future.set_result(SetEntityPose.Response(success=False))
    with pytest.raises(RuntimeError, match='rejected'):
        node._send()


def test_lag_uses_observed_pose_and_does_not_match_future_state(node):
    node._client = Client()
    for t, x in ((1., 1.), (1.02, 2.), (1.04, 2.)):
        node._truth(odom(t, x))
    observed = TransformStamped()
    observed.child_frame_id = 'fsae_vehicle'
    observed.header.stamp = Time(seconds=1.03).to_msg()
    observed.transform.translation.x = 2.
    observed.transform.rotation.w = 1.
    node._render_pose(TFMessage(transforms=[observed]))
    sensor = PointCloud2()
    sensor.header.stamp = Time(seconds=1.035).to_msg()
    node._sensor(sensor, 'cloud')
    # The next sample shows the 1.03 s one was the latest before the frame.
    node._render_pose(render(1050, 2.))
    count, total, maximum = node._lag['cloud']
    assert count == 1
    assert total == pytest.approx(.015)
    assert maximum == pytest.approx(.015)


def test_unmatched_render_pose_cannot_claim_zero_lag(node):
    sensor = PointCloud2()
    sensor.header.stamp = Time(seconds=1.).to_msg()
    node._sensor(sensor, 'cloud')
    assert node._lag == {}


def stamp(ms):
    """Build an exact stamp from integer milliseconds."""
    return Time(nanoseconds=ms*1_000_000).to_msg()


def render(ms, x):
    """Build Gazebo's model pose sample, as the pose publisher stamps it."""
    observed = TransformStamped()
    observed.child_frame_id = 'fsae_vehicle'
    observed.header.stamp = stamp(ms)
    observed.transform.translation.x = x
    observed.transform.rotation.w = 1.
    return TFMessage(transforms=[observed])


def frame(ms):
    sensor = PointCloud2()
    sensor.header.stamp = stamp(ms)
    return sensor


@pytest.fixture
def records(node):
    """Capture the per-frame records that /lhr/sim/fmu_pose_lag carries."""
    published = []
    node._client = Client()
    node._lag_pub = SimpleNamespace(publish=lambda m: published.append(json.loads(m.data)))
    return published


def lockstep_cycle(node, k):
    """Feed FMU state k, at 1 + 20k ms and x = k, and return its pose sample."""
    state = Odometry()
    state.header.stamp = stamp(1 + 20*k)
    state.pose.pose.position.x = float(k)
    state.pose.pose.orientation.w = 1.
    node._truth(state)
    # The pose publisher samples each coordinated step 19 ms in, at the same
    # sim time as a 10 Hz LiDAR frame.
    return render(20 + 20*k, float(k))


def test_late_pose_samples_do_not_age_a_frame_gazebo_rendered_fresh(node, records):
    # 11/30 gate: a LiDAR frame read 0.139 s when six pose samples reached
    # fmu_pose after it. Gazebo had stepped each FMU state in turn.
    samples = [lockstep_cycle(node, k) for k in range(10)]
    for sample in samples[:3]:
        node._render_pose(sample)
    node._sensor(frame(180), 'cloud')  # rendered with state 8, from 161 ms
    for sample in samples[3:]:
        node._render_pose(sample)
    assert node._lag['cloud'][2] == pytest.approx(.019)
    assert records == [{
        'topic': 'cloud', 'sensor_stamp_sec': pytest.approx(.18), 'matched': True,
        'state_stamp_sec': pytest.approx(.161), 'lag_sec': pytest.approx(.019),
        # Scored on arrival it would have read 0.019 s + 6 steps, the 11/30 number.
        'observation_age_sec': 0., 'late_samples': 6, 'lockstep': False}]


def test_frame_waits_for_the_sample_after_it_then_takes_the_one_before(node, records):
    samples = [lockstep_cycle(node, k) for k in range(3)]
    node._render_pose(samples[0])
    node._sensor(frame(25), 'camera')  # between the 20 and 40 ms samples
    assert records == []
    node._render_pose(samples[1])
    assert len(records) == 1
    # The sample cadence, not Gazebo, adds up to one FMU step: an upper bound.
    assert records[0]['lag_sec'] == pytest.approx(.024)
    assert records[0]['observation_age_sec'] == pytest.approx(.005)
    assert records[0]['late_samples'] == 0  # its sample was already in
    node._sensor(frame(35), 'camera')  # already covered, so scored at once
    assert len(records) == 2
    assert records[1]['late_samples'] == 0


def test_pose_no_fmu_state_explains_cannot_borrow_an_older_match(node, records):
    node._render_pose(lockstep_cycle(node, 0))
    node._render_pose(render(40, 7.))  # Gazebo shows a pose the FMU never had
    node._sensor(frame(45), 'cloud')
    node._render_pose(render(60, 7.))
    assert 'cloud' not in node._lag
    assert node._unmatched['cloud'] == 1
    assert records == [{'topic': 'cloud', 'sensor_stamp_sec': pytest.approx(.045),
                        'matched': False, 'lockstep': False}]


def pitched(x, z, pitch):
    """Build an FMU body pose, nose down by ``pitch`` and lifted by ``z``."""
    state = Odometry()
    state.pose.pose.position.x, state.pose.pose.position.z = x, z
    state.pose.pose.orientation.y = math.sin(pitch/2)
    state.pose.pose.orientation.w = math.cos(pitch/2)
    return state


def test_the_pose_request_carries_the_body_roll_pitch_and_heave(node):
    client = node._client = Client()
    state = pitched(1., .012, .025)
    state.header.stamp = stamp(1)
    node._truth(state)
    sent = client.requests[0].pose
    assert (sent.position.x, sent.position.z) == (1., .012)
    assert (sent.orientation.y, sent.orientation.w) == (math.sin(.0125), math.cos(.0125))


def test_a_rendered_pose_matches_an_fmu_state_only_in_all_six_degrees(node, records):
    # The body rolls, pitches and heaves (#460): a level render of a pitched
    # state is a pose the FMU never had, not a match.
    state = pitched(1., .012, .025)
    state.header.stamp = stamp(1)
    node._truth(state)
    level = render(20, 1.)
    node._render_pose(level)
    node._sensor(frame(25), 'cloud')
    node._render_pose(render(40, 1.))
    assert records[-1]['matched'] is False
    shown = render(60, 1.)
    shown.transforms[0].transform.translation.z = .012
    shown.transforms[0].transform.rotation = state.pose.pose.orientation
    node._render_pose(shown)
    node._sensor(frame(65), 'cloud')
    node._render_pose(render(80, 1.))
    assert records[-1]['matched'] is True
    assert records[-1]['state_stamp_sec'] == pytest.approx(.001)


def test_pose_samples_are_kept_in_render_order(node, records):
    samples = [lockstep_cycle(node, k) for k in range(3)]
    node._render_pose(samples[2])
    node._render_pose(samples[1])  # reordered on the way in
    node._sensor(frame(50), 'cloud')
    assert records[0]['state_stamp_sec'] == pytest.approx(.021)


def test_frames_without_pose_samples_are_bounded_and_reported(node, records, monkeypatch):
    monkeypatch.setattr('lhr_gazebo.fmu_pose.WAITING', 2)
    for ms in (1000, 1100, 1200):
        node._sensor(frame(ms), 'cloud')
    assert len(node._waiting) == 2
    assert records == [{'topic': 'cloud', 'sensor_stamp_sec': pytest.approx(1.),
                        'matched': False, 'lockstep': False}]


def test_lost_pose_response_fails_on_wall_time(node):
    node._client = Client()
    node._truth(odom(1., 1.))
    node._request_started -= 10.
    with pytest.raises(RuntimeError, match='response timed out'):
        node._send()


def test_missing_pose_service_cannot_wait_forever_on_paused_clock(node):
    from types import SimpleNamespace
    node._client = SimpleNamespace(service_is_ready=lambda: False)
    node.set_parameters([Parameter('startup_timeout_sec', value=5.)])
    node._started -= 10.
    with pytest.raises(RuntimeError, match='unavailable'):
        node._send()


def test_bootstrap_waits_for_gazebo_clock_not_just_bridge_services(coordinated):
    from std_msgs.msg import String
    node = coordinated
    node._clock_seen = False
    node._provenance(String(data='{"plant":"fmu"}'))
    assert not node._control.requests
    node._gazebo_clock(Clock())
    assert len(node._control.requests) == 1


def test_startup_can_exceed_service_timeout_but_is_bounded(coordinated, monkeypatch):
    node = coordinated
    monkeypatch.setattr('lhr_gazebo.fmu_pose.time.monotonic', lambda: node._started + 10.)
    node._send()
    assert not node._control.requests
    monkeypatch.setattr('lhr_gazebo.fmu_pose.time.monotonic', lambda: node._started + 61.)
    with pytest.raises(RuntimeError, match='unavailable'):
        node._send()


def test_slow_fmu_step_has_its_own_deadline(coordinated, monkeypatch):
    node = coordinated
    node._ready = node._startup_complete = True
    node._cycle_target_ns = 21_000_000
    node._bootstrap = False
    monkeypatch.setattr('lhr_gazebo.fmu_pose.time.monotonic', lambda: node._cycle_started + 10.)
    node._send()
    monkeypatch.setattr('lhr_gazebo.fmu_pose.time.monotonic', lambda: node._cycle_started + 31.)
    with pytest.raises(RuntimeError, match='did not produce'):
        node._send()


def test_world_control_response_keeps_short_service_deadline(coordinated, monkeypatch):
    node = coordinated
    node._startup_complete = True
    node._step_world(node._physics_ns)
    monkeypatch.setattr('lhr_gazebo.fmu_pose.time.monotonic', lambda: node._cycle_started + 6.)
    with pytest.raises(RuntimeError, match='world-control response timed out'):
        node._send()


@pytest.mark.parametrize('name', [
    'request_timeout_sec', 'startup_timeout_sec', 'step_timeout_sec'])
@pytest.mark.parametrize('value', ['0.0', '-1.0', '.nan', '.inf'])
def test_invalid_timeouts_rejected_at_startup(name, value):
    rclpy.init(args=['--ros-args', '-p', f'{name}:={value}'])
    try:
        with pytest.raises(ValueError, match=f'{name} must be finite and positive'):
            FmuPose()
    finally:
        rclpy.shutdown()


def test_pose_observer_subscribes_to_selected_rendered_cloud():
    rclpy.init(args=['--ros-args', '-p', 'lidar_topic:=/lhr/lidar/gazebo_points'])
    node = FmuPose()
    try:
        topics = {subscription.topic_name for subscription in node.subscriptions}
        assert '/lhr/lidar/gazebo_points' in topics
        assert '/lhr/lidar/points' not in topics
    finally:
        node.destroy_node()
        rclpy.shutdown()


@pytest.fixture
def coordinated():
    rclpy.init()
    result = FmuPose()
    result._client, result._control = Client(), Client()
    result._gazebo_clock(Clock())
    yield result
    result.destroy_node()
    rclpy.shutdown()


def test_world_waits_for_fmu_readiness_and_applied_pose(coordinated):
    from ros_gz_interfaces.srv import ControlWorld, SetEntityPose
    from std_msgs.msg import String
    node = coordinated
    node._send()
    assert node._control.requests == []
    node._provenance(String(data='{"plant":"fmu"}'))
    assert len(node._control.requests) == 1
    assert node._control.requests[0].world_control.pause
    node._control.futures[0].set_result(ControlWorld.Response(success=True))
    node._send()
    assert not node._client.requests
    assert len(node._control.requests) == 1
    node._truth(odom(.001, 0.))
    assert len(node._client.requests) == 1
    assert len(node._control.requests) == 1
    node._client.futures[0].set_result(SetEntityPose.Response(success=True))
    node._send()
    assert len(node._control.requests) == 2
    assert node._control.requests[0].world_control.multi_step == 2
    assert node._control.requests[-1].world_control.multi_step == 20
    assert node._cycle_target_ns == 21_000_000
    node._control.futures[-1].set_result(ControlWorld.Response(success=True))
    node._send()
    assert len(node._control.requests) == 2
    node.set_parameters([Parameter('step_timeout_sec', value=5.)])
    node._cycle_started -= 10.
    with pytest.raises(RuntimeError, match='did not produce'):
        node._send()


def test_external_unpause_cannot_silently_run_ahead(coordinated):
    node = coordinated
    node._cycle_target_ns = 21_000_000
    node._bootstrap = False
    with pytest.raises(RuntimeError, match='ran ahead'):
        node._truth(odom(.041, 1.))


def test_rejected_world_control_stops_the_coordinator(coordinated):
    from ros_gz_interfaces.srv import ControlWorld
    node = coordinated
    node._control_future = Future()
    node._control_future.set_result(ControlWorld.Response(success=False))
    with pytest.raises(RuntimeError, match='rejected the coordinated'):
        node._send()


def test_bootstrap_accepts_latest_clock_in_initial_two_ticks(coordinated):
    from ros_gz_interfaces.srv import ControlWorld
    from std_msgs.msg import String
    node = coordinated
    node._provenance(String(data='{"plant":"fmu"}'))
    node._control.futures[0].set_result(ControlWorld.Response(success=True))
    node._truth(odom(.002, 0.))
    assert node._cycle_target_ns == 2_000_000
    assert len(node._client.requests) == 1
