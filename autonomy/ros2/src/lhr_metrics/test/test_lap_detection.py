"""Scoring and the mission's lap latch must agree with an analytic fixed gate."""

import csv
import math
import os
from pathlib import Path as FilePath
import subprocess
import time

from ament_index_python.packages import get_package_prefix
from diagnostic_msgs.msg import DiagnosticArray, DiagnosticStatus
import domain_coordinator
from geometry_msgs.msg import PoseStamped
from lhr_metrics.course import footprint_extent, vehicle_boxes
from lhr_metrics.metrics_node import MetricsNode, OUTCOME_QOS, OUTCOME_TOPIC
from lhr_mission_manager.parity import MissionAdapter
from lhr_trackgen.cone_geometry import CONE_SPECS
from lhr_vehicle import load_vehicle
from nav_msgs.msg import Odometry, Path
import pytest
import rclpy
from rclpy.duration import Duration
from std_msgs.msg import Bool, String
from visualization_msgs.msg import Marker, MarkerArray

SQUARE = [(0., 0.), (10., 0.), (10., 10.), (0., 10.)]


def reference(points=SQUARE):
    result = MarkerArray()
    for namespace, shift, base in [('left_cones', 4., 0), ('right_cones', -4., 10000)]:
        for index, (x, y) in enumerate(points):
            before, after = points[index-1], points[(index+1) % len(points)]
            dx, dy = after[0]-before[0], after[1]-before[1]
            length = math.hypot(dx, dy) or 1.
            marker = Marker()
            marker.header.frame_id = 'map'
            marker.ns, marker.id = namespace, base + index
            marker.pose.position.x = x - shift*dy/length
            marker.pose.position.y = y + shift*dx/length
            result.markers.append(marker)
    return result


def odom(x, y, stamp, speed=5., yaw=0.):
    result = Odometry()
    result.header.frame_id, result.child_frame_id = 'map', 'base_link'
    sec, nanosec = divmod(round(stamp*1e9), 1000000000)
    result.header.stamp.sec, result.header.stamp.nanosec = sec, nanosec
    result.pose.pose.position.x, result.pose.pose.position.y = float(x), float(y)
    result.pose.pose.orientation.z = math.sin(yaw/2)
    result.pose.pose.orientation.w = math.cos(yaw/2)
    result.twist.twist.linear.x = speed
    return result


def circuit():
    for a, b in zip(SQUARE, SQUARE[1:] + SQUARE[:1]):
        for index in range(10):
            yield a[0] + index*(b[0]-a[0])/10, a[1] + index*(b[1]-a[1])/10
    yield SQUARE[0]


@pytest.fixture
def ros_domain(monkeypatch):
    """Reserve a ROS domain on this machine, so that no other node hears these topics."""
    with domain_coordinator.domain_id() as domain:
        monkeypatch.setenv('ROS_DOMAIN_ID', str(domain))
        monkeypatch.setenv('ROS_AUTOMATIC_DISCOVERY_RANGE', 'LOCALHOST')
        yield


@pytest.fixture
def metrics(tmp_path, request, ros_domain):
    extra = []
    for name, value in getattr(request, 'param', {}).items():
        extra += ['-p', f'{name}:={value}']
    rclpy.init(args=['--ros-args', '-p', f'output_csv:={tmp_path}/metrics.csv',
                     '-p', 'mission:=autocross', *extra])
    node = MetricsNode()
    yield node
    node.destroy_node()
    rclpy.shutdown()


def test_live_metrics_mirror_score_without_advancing_it(metrics):
    metrics._reference_cb(reference())
    metrics._status_cb(String(data='DRIVING'))
    metrics._score_odom(odom(0., 0., 1.))
    metrics._score_odom(odom(1., 0., 1.2))
    before = metrics._build_row()
    messages = []
    subscription = metrics.create_subscription(
        DiagnosticArray, '/lhr/metrics/live', messages.append, 1)
    try:
        deadline = time.monotonic() + 3.
        while not messages and time.monotonic() < deadline:
            metrics._publish_live()
            rclpy.spin_once(metrics, timeout_sec=.02)
        assert messages
        status = messages[-1].status[0]
        assert status.level == DiagnosticStatus.OK
        assert status.message == 'running'
        values = {value.key: value.value for value in status.values}
        assert all(value == before[key] for key, value in values.items())
        assert values['mean_pos_error'] == ''  # No truth comparison, not zero error.
        assert metrics._build_row() == before
        metrics.finish('invalid_lap')
        deadline = time.monotonic() + 3.
        while messages[-1].status[0].message != 'invalid_lap' and time.monotonic() < deadline:
            rclpy.spin_once(metrics, timeout_sec=.02)
        assert messages[-1].status[0].level == DiagnosticStatus.WARN
    finally:
        metrics.destroy_subscription(subscription)


def test_shutdown_skips_viewer_publication_but_records_outcome(metrics, monkeypatch):
    def unexpected_publish(_):
        pytest.fail('Shutdown must not publish through an invalid ROS context')

    monkeypatch.setattr(metrics.context, 'ok', lambda: False)
    monkeypatch.setattr(metrics._live_pub, 'publish', unexpected_publish)
    monkeypatch.setattr(metrics._outcome_pub, 'publish', unexpected_publish)
    monkeypatch.setattr(metrics._outcome_pub, 'wait_for_all_acked', unexpected_publish)
    metrics.finish('interrupted')
    assert metrics.finished
    assert metrics._build_row()['outcome'] == 'interrupted'
    assert metrics.deliver_outcome() is False


def spin_until(node, done, seconds=3.):
    """Spin node until done() holds or seconds pass; a bounded wait, not a timing check."""
    deadline = time.monotonic() + seconds
    while not done() and time.monotonic() < deadline:
        rclpy.spin_once(node, timeout_sec=.02)
    return done()


# The finishing sample overshoots the gate to here, so a cone can touch the
# car there and nowhere else on the lap, the start included.
OVERSHOOT_Y = -.5


def finish_line_cone():
    """Return an orange cone whose base overlaps the car by 5 cm at the overshoot only."""
    half_width = footprint_extent(vehicle_boxes(load_vehicle()))[2]
    marker = Marker()
    marker.header.frame_id = 'map'
    marker.ns, marker.id, marker.text = 'start_finish', 7, 'orange_large'
    marker.pose.position.y = (OVERSHOOT_Y - half_width
                              - CONE_SPECS['orange_large'].base_width_m/2 + .05)
    marker.pose.orientation.w = 1.
    return marker


@pytest.mark.parametrize('contact', [False, True])
def test_contact_in_the_finishing_sample_invalidates_the_lap_and_says_so(
        metrics, monkeypatch, contact, tmp_path):
    """
    A cone hit in the sample that crosses the finish wins, and the runner hears it (#352).

    Without the cone the same samples complete the lap, so the race is real.
    """
    laps, sent = [], []
    monkeypatch.setattr(metrics._lap_pub, 'publish', laps.append)
    publish = metrics._outcome_pub.publish

    def record(message):
        sent.append(message.data)
        publish(message)
    monkeypatch.setattr(metrics._outcome_pub, 'publish', record)
    message = reference()
    if contact:
        message.markers.append(finish_line_cone())
    metrics._reference_cb(message)
    samples = list(circuit())[:-1] + [(0., OVERSHOOT_Y)]
    for index, (x, y) in enumerate(samples):
        assert not metrics.finished
        metrics._odom_cb(odom(x, y, 10.+index*.2))
    assert metrics.finished
    # The finishing sample crossed the gate either way.
    assert metrics._lap.completed_at is not None
    outcome = 'invalid_lap' if contact else 'lap'
    row = metrics._build_row()
    assert (row['outcome'], row['lap_completed']) == (outcome, str(not contact).lower())
    assert row['lap_invalid_reason'] == ('cone_contact' if contact else '')
    assert row['cone_hit_ids'] == ('start_finish/7' if contact else '')
    assert laps == ([] if contact else [Bool(data=True)])
    metrics.finish('interrupted')  # a second ending changes nothing
    assert sent == [outcome]
    # Latched: a reader that joins after the end still gets it.
    received = []
    subscription = metrics.create_subscription(
        String, OUTCOME_TOPIC, lambda m: received.append(m.data), OUTCOME_QOS)
    try:
        assert spin_until(metrics, lambda: received)
        assert received == [outcome]
        # Every matched reader has it, so the node may exit.
        assert metrics.deliver_outcome() is True
    finally:
        metrics.destroy_subscription(subscription)
    assert metrics.finalize() == (1 if contact else 0)
    with open(tmp_path / 'metrics.csv', newline='') as f:
        (written,) = csv.DictReader(f)
    assert (written['outcome'], written['lap_invalid_reason']) == (
        outcome, row['lap_invalid_reason'])


# The mission manager gets the odometry on a topic of its own. metrics_node also subscribes to
# the usual topic, and would score each sample a second time.
MISSION_ODOM = '/lap_detection_test/odom'


@pytest.fixture
def mission_manager(ros_domain, tmp_path):
    """Run the mission manager that the car and the simulation run, as its own process."""
    executable = (FilePath(get_package_prefix('lhr_mission_manager'))
                  / 'lib/lhr_mission_manager/mission_manager_cpp')
    with open(tmp_path / 'mission_manager.log', 'w') as log:
        process = subprocess.Popen(
            [executable, '--ros-args', '-p', 'mission:=autocross', '-p', 'auto_go:=false',
             '-p', 'ready_hold_sec:=0.0', '-p', 'status_hz:=50.0',
             '-r', f'/lhr/vehicle/odom:={MISSION_ODOM}'],
            cwd=tmp_path, stdout=log, stderr=subprocess.STDOUT,
            env={**os.environ, 'ROS_LOG_DIR': str(tmp_path)})
        try:
            yield process
        finally:
            process.terminate()
            try:
                process.wait(timeout=30)
            finally:
                process.kill()


def test_full_square_with_rolling_planner_does_not_end_the_mission(metrics, mission_manager):
    """The scorer counts the lap. The mission manager does not hear it, and drives on."""
    metrics._reference_cb(reference())
    sha = metrics._reference.sha256
    metrics._reference_cb(reference([(x+100., y) for x, y in SQUARE]))
    assert metrics._reference.sha256 == sha
    planner = metrics.create_publisher(Path, '/lhr/track/centerline', 10)
    go = metrics.create_publisher(Bool, '/lhr/mission/go', 10)
    odometry = metrics.create_publisher(Odometry, MISSION_ODOM, 10)
    complete = []  # one value for each tick of the mission manager
    metrics.create_subscription(
        Bool, '/lhr/mission/complete', lambda message: complete.append(message.data), 10)

    def ticks(count):
        """Wait for ticks. After 3, the node has used each message that it received before."""
        target = len(complete) + count
        assert spin_until(metrics, lambda: len(complete) >= target, 30.)

    # DDS connects a publisher only to a subscriber with a compatible QoS.
    assert spin_until(metrics, lambda: all(
        publisher.get_subscription_count() == 1
        for publisher in (planner, go, odometry)), 30.), 'no matched subscriber'
    ticks(1)
    # The mission has no input from the scorer, so the scorer stays its judge.
    # ROS can report the name of a node later than its topics.

    def inputs():
        if ('mission_manager', '/') not in metrics.get_node_names_and_namespaces():
            return []
        return [topic for topic, _ in metrics.get_subscriber_names_and_types_by_node(
            'mission_manager', '/')]
    wanted = {MISSION_ODOM, '/lhr/track/centerline', '/lhr/mission/go'}
    assert spin_until(metrics, lambda: wanted <= set(inputs()), 30.), inputs()
    assert not [topic for topic in inputs() if 'metrics' in topic]
    initial = Path()
    initial.poses.append(PoseStamped())
    planner.publish(initial)
    assert spin_until(metrics, lambda: metrics._mission_state == 'READY', 30.)
    go.publish(Bool(data=True))
    assert spin_until(metrics, lambda: metrics._mission_state == 'DRIVING', 30.)
    for index, (x, y) in enumerate(circuit()):
        moving = PoseStamped()
        moving.pose.position.x, moving.pose.position.y = x, y
        planner.publish(Path(poses=[moving]))
        if index == 40:
            # The car is one sample before the gate, and the mission knows its speed.
            assert odometry.wait_for_all_acked(Duration(seconds=30))
            ticks(3)
            assert not metrics._lap_completed
            assert not any(complete)
        message = odom(x, y, 10.+index*.2)
        odometry.publish(message)
        metrics._odom_cb(message)
        if index < 40:
            assert not metrics._lap_completed
    assert metrics._lap_completed
    # A lap for the scorer. The mission reads its own odometry, which never
    # turned, and 40 m is no autocross lap.
    assert odometry.wait_for_all_acked(Duration(seconds=30))
    ticks(3)
    assert not any(complete) and metrics._mission_state == 'DRIVING'
    assert metrics._cte.max_cte == pytest.approx(0., abs=1e-10)
    row = metrics._build_row()
    assert float(row['lap_time_s']) == pytest.approx(8.)
    assert float(row['lap_gate_x_m']) == 0.
    assert float(row['lap_gate_y_m']) == 0.
    assert float(row['lap_start_stamp_s']) == 10.
    assert float(row['duration_s']) == pytest.approx(8.)
    assert float(row['lap_progress_m']) == pytest.approx(40.)
    assert not row['lap_invalid_reason']
    odometry.publish(odom(0., 0., 18.2, speed=0.))
    assert odometry.wait_for_all_acked(Duration(seconds=30))
    ticks(3)
    assert not any(complete) and metrics._mission_state == 'DRIVING'
    assert mission_manager.poll() is None


def test_the_scorer_and_the_mission_end_the_same_lap_on_their_own(metrics):
    """The scorer counts the lap at its gate, and the mission ends the run 10 m past it."""
    radius, count = 20., 60
    metrics._reference_cb(reference([
        (radius*math.sin(2*math.pi*i/count), radius*(1-math.cos(2*math.pi*i/count)))
        for i in range(count)]))
    metrics._status_cb(String(data='DRIVING'))
    adapter = MissionAdapter({'auto_go': True, 'ready_hold_sec': 0.})
    mission = adapter.core()
    initial = Path()
    initial.poses.append(PoseStamped())
    mission.feed('centerline', adapter.decode('centerline', initial), 0)
    mission.tick(0)
    assert mission.tick(0)['state'] == 'DRIVING'
    counted = ended = None
    for index in range(720):  # two laps, 0.35 m apart
        angle = 2*math.pi*index/360
        message = odom(radius*math.sin(angle), radius*(1-math.cos(angle)),
                       10.+index*.07, yaw=angle)
        mission.feed('odom', adapter.decode('odom', message), 0)
        metrics._odom_cb(message)
        if counted is None and metrics._lap_completed:
            counted = radius*angle
        if ended is None and mission.tick(0)['complete']:
            ended = radius*angle
    lap = 2*math.pi*radius
    assert counted == pytest.approx(lap, abs=.7)
    assert ended == pytest.approx(lap+10.8, abs=.6)
    assert metrics._outcome == 'lap'


def test_false_early_return_and_index_coverage_changes_do_not_count(metrics):
    metrics._reference_cb(reference())
    for index, x in enumerate([0., 4., 9., 8., 4., 0.]):
        metrics._odom_cb(odom(x, 0., 10.+index))
        # A partial or reordered observed map is not a new scoring reference.
        metrics._reference_cb(reference(SQUARE[:2] if index % 2 else list(reversed(SQUARE))))
    assert not metrics._lap_completed
    assert metrics._outcome != 'lap'


def test_pre_drive_wait_and_paused_simulation_do_not_add_time_or_progress(metrics):
    metrics._reference_cb(reference())
    metrics._status_cb(String(data='READY'))
    metrics._odom_cb(odom(0., 0., 1., speed=0.))
    metrics._odom_cb(odom(0., 0., 100., speed=0.))
    assert metrics._cte.samples == 0
    metrics._status_cb(String(data='DRIVING'))
    metrics._odom_cb(odom(0., 0., 100.2))
    for x, y in circuit():
        metrics._odom_cb(odom(x, y, 100.2))
    assert metrics._lap.progress == 0.
    assert metrics._build_row()['duration_s'] == '0.00'
    assert not metrics._lap_completed


def test_missing_reference_or_stamp_never_falls_back_to_planner_or_wall_clock(metrics):
    metrics._reference_cb(MarkerArray())
    metrics._odom_cb(odom(0., 0., 10.))
    assert metrics._cte.samples == 0
    assert metrics.finalize() == 1
    metrics._reference_cb(reference())
    metrics._odom_cb(odom(0., 0., 0.))
    assert metrics._cte.samples == 0
    assert metrics._lap.started_at is None


def test_late_first_observation_does_not_credit_unseen_course(metrics):
    metrics._reference_cb(reference())
    for index, (x, y) in enumerate(list(circuit())[20:]):
        metrics._odom_cb(odom(x, y, 100.+index*.2))
    assert not metrics._lap_completed
    assert metrics._lap.progress == pytest.approx(20.)


def test_external_finished_without_a_verified_autocross_lap_is_failure(metrics):
    metrics._reference_cb(reference())
    metrics._odom_cb(odom(0., 0., 10.))
    metrics._status_cb(String(data='FINISHED'))
    assert metrics._outcome == 'invalid_completion'
    assert metrics.finalize() == 1


@pytest.mark.parametrize('metrics', [{'truth_odom_topic': '/test/truth'}], indirect=True)
def test_biased_estimate_does_not_change_truth_cte_or_lap(metrics):
    metrics._reference_cb(reference())
    for index, (x, y) in enumerate(circuit()):
        metrics._truth_cb(odom(x, y, 10.+index*.2))
        metrics._odom_cb(odom(x+100., y+100., 10.+index*.2))
    assert metrics._lap_completed
    assert metrics._cte.max_cte == pytest.approx(0.)
    assert float(metrics._build_row()['mean_pos_error']) > 100.
    assert metrics._build_row()['scoring_odom_topic'] == '/test/truth'


@pytest.mark.parametrize('metrics', [{'truth_odom_topic': '/test/truth'}], indirect=True)
def test_estimate_cannot_hide_truth_off_course_or_replace_missing_truth(metrics):
    metrics._reference_cb(reference())
    metrics._odom_cb(odom(0., 0., 10.))
    assert metrics._cte.samples == 0
    metrics._truth_cb(odom(0., 0., 10.))
    metrics._odom_cb(odom(1., 0., 10.2))
    metrics._truth_cb(odom(100., 100., 10.2))
    assert metrics.finished
    assert metrics._outcome == 'invalid_lap'
    assert metrics._cte.max_cte > 100.
    assert not metrics._lap_completed
    assert metrics.finalize() == 1


def test_telemetry_gap_ends_the_run_with_a_failure(metrics):
    metrics._reference_cb(reference())
    metrics._odom_cb(odom(0., 0., 10.))
    metrics._odom_cb(odom(1., 0., 12.))
    assert metrics.finished
    assert metrics._outcome == 'invalid_lap'
    assert metrics._lap.invalid_reason == 'odometry_gap'
    assert metrics.finalize() == 1


@pytest.mark.parametrize('metrics', [{'truth_odom_topic': '/test/truth'}], indirect=True)
def test_ready_estimates_do_not_dilute_driving_error(metrics):
    metrics._reference_cb(reference())
    metrics._status_cb(String(data='READY'))
    for stamp in (1., 2., 3.):
        metrics._truth_cb(odom(0., 0., stamp, speed=0.))
        metrics._odom_cb(odom(0., 0., stamp, speed=0.))
    assert metrics._err_samples == 0
    metrics._status_cb(String(data='DRIVING'))
    metrics._truth_cb(odom(0., 0., 4.))
    metrics._odom_cb(odom(1., 0., 4.))
    assert metrics._err_samples == 1
    assert metrics._build_row()['mean_pos_error'] == '1.0000'


@pytest.mark.parametrize('metrics', [{'truth_odom_topic': '/test/truth'}], indirect=True)
def test_estimate_waits_for_truth_at_its_own_stamp(metrics):
    # Truth delivered late must not read as estimator error (#165).
    metrics._reference_cb(reference())
    metrics._status_cb(String(data='DRIVING'))
    metrics._truth_cb(odom(0., 0., 10.))
    metrics._truth_cb(odom(1., 0., 10.2))
    metrics._odom_cb(odom(1.5, 0., 10.3))  # exact, but its truth is not in yet
    assert metrics._err_samples == 0
    metrics._truth_cb(odom(2., 0., 10.4))
    assert metrics._err_samples == 1
    assert metrics._build_row()['max_pos_error'] == '0.0000'


def lane_reference(half_width=1.75):
    message = MarkerArray()
    for namespace, side in [('left_cones', 1), ('right_cones', -1)]:
        for index, x in enumerate((-10., 1., 20.)):
            marker = Marker()
            marker.header.frame_id = 'map'
            marker.ns, marker.id = namespace, index
            marker.pose.position.x, marker.pose.position.y = x, side*half_width
            message.markers.append(marker)
    return message


@pytest.mark.parametrize('metrics', [{'reference_closed': 'false', 'mission': 'acceleration'}],
                         indirect=True)
def test_low_cte_cannot_hide_vehicle_crossing_boundary_or_hitting_a_cone(metrics):
    metrics._reference_cb(lane_reference())
    metrics._odom_cb(odom(0., 1., 10.))
    assert metrics.finished and not metrics._lap_completed
    row = metrics._build_row()
    assert row['lap_invalid_reason'] == 'vehicle_off_course'
    assert float(row['max_cte']) == 1.  # Below the former 2 m point threshold.
    assert row['off_track_count'] == row['cones_hit'] == '1'
    assert row['cone_hit_ids'] == 'left_cones/1'
    assert row['course_sha256']
    assert metrics.finalize() == 1


@pytest.mark.parametrize('metrics', [{'reference_closed': 'false', 'mission': 'acceleration'}],
                         indirect=True)
def test_orange_contact_between_samples_prevents_a_clean_finish(metrics):
    message = lane_reference(half_width=4.)
    marker = Marker()
    marker.header.frame_id = 'map'
    marker.ns, marker.id, marker.text = 'start_finish', 42, 'orange_large'
    marker.pose.position.x = 2.
    message.markers.append(marker)
    metrics._reference_cb(message)
    metrics._odom_cb(odom(-2., 0., 10.))
    metrics._odom_cb(odom(5., 0., 10.5))
    metrics._status_cb(String(data='FINISHED'))
    row = metrics._build_row()
    assert row['outcome'] == 'invalid_lap'
    assert row['lap_invalid_reason'] == 'cone_contact'
    assert row['cones_hit'] == '1'
    assert row['off_track_count'] == '0'
    assert metrics.finalize() == 1


@pytest.mark.parametrize('metrics,expected', [
    ({'plant': 'fmu', 'fmu_pedal_gain': .25, 'fmu_input_ramp': True}, ('0.25', 'True', 'False')),
    ({'plant': 'fmu', 'fmu_pedal_gain': .25, 'fmu_private_tire': True}, ('0.25', 'False', 'True')),
    ({'plant': 'kinematic', 'fmu_pedal_gain': .25, 'fmu_private_tire': True}, ('', '', '')),
    ({'plant': 'gazebo', 'fmu_pedal_gain': .25, 'fmu_input_ramp': True}, ('', '', '')),
], indirect=['metrics'])
def test_fmu_settings_are_recorded_only_for_the_fmu_plant(metrics, expected):
    # A ramped run and a run on the private tire differ in pose, so the row says which it was.
    assert (metrics._run_params['fmu_pedal_gain'],
            metrics._run_params['fmu_input_ramp'],
            metrics._run_params['fmu_private_tire']) == expected
