"""Skidpad scoring: the world is the rules layout, the area is two annuli and the lanes."""

import csv
import math

from lhr_metrics.metrics_node import MetricsNode
from lhr_metrics.skidpad import skidpad_world, SkidpadCourse, SkidpadProgress, SkidpadTruthLaps
from lhr_trackgen.skidpad_geometry import (
    circle_center, MID_RADIUS, OUTER_RADIUS, route_points, skidpad_cones, staging_y)
from lhr_vehicle import load_vehicle
from nav_msgs.msg import Odometry
import pytest
import rclpy
from std_msgs.msg import String

# Staged where the world stages Orion: the foremost point, the body box's
# nose or the front tyres (generate_world.py), from vehicle.yaml.
_VEHICLE = load_vehicle()
NOSE = max(_VEHICLE.body_front_x_m, _VEHICLE.wheelbase_m + _VEHICLE.wheel_radius_m)


def write_world(path, move=None):
    """Write the layout the way generate_world.py does, optionally moving one cone."""
    includes = []
    for kind, points in skidpad_cones().items():
        for index, (x, y) in enumerate(points):
            if move is not None and (kind, index) == move[0]:
                x, y = x + move[1][0], y + move[1][1]
            includes.append(f'<include><uri>model://cone_{kind}</uri>'
                            f'<name>cone_{kind}_{index}</name>'
                            f'<pose>{x:.4f} {y:.4f} 0.2 0 0 0</pose></include>')
    path.write_text('<sdf><world><include><uri>model://fsae_vehicle</uri>'
                    '<name>fsae_vehicle</name></include>' + ''.join(includes)
                    + '</world></sdf>')
    return path


def drive(points, offset=0.0):
    """Yield (x, y, yaw) along points, offset to the left of the direction of travel."""
    for a, b in zip(points, points[1:]):
        yaw = math.atan2(b[1] - a[1], b[0] - a[0])
        yield b[0] - offset * math.sin(yaw), b[1] + offset * math.cos(yaw), yaw


def test_world_must_be_the_rules_layout(tmp_path):
    cones = skidpad_world(write_world(tmp_path / 'skidpad.sdf'))
    assert len(cones) == 96
    assert {kind for *_, kind in cones} == {'blue', 'yellow', 'orange_small', 'orange_large'}
    with pytest.raises(ValueError, match='blue'):
        skidpad_world(write_world(tmp_path / 'moved.sdf', (('blue', 3), (0.05, 0.0))))


def course(tmp_path):
    return SkidpadCourse(skidpad_world(write_world(tmp_path / 'skidpad.sdf')), load_vehicle())


def test_driving_the_route_from_staging_to_the_stop_zone_is_on_course(tmp_path):
    area = course(tmp_path)
    points, _ = route_points(staging_y(NOSE), 20.0, spacing=0.1)
    for pose in drive(points):
        assert area.observe(*pose) == (False, set()), pose
    assert not area.hit_ids


@pytest.mark.parametrize('offset, outside', [(0.4, False), (-0.4, False), (0.75, True),
                                             (-0.75, True)])
def test_running_wide_or_cutting_in_on_a_circle_leaves_the_course(tmp_path, offset, outside):
    area = course(tmp_path)
    points, ends = route_points(-17.0, 15.0, spacing=0.1)
    # Half way round the right circle, far from the lanes.
    arc = 0.0
    for a, b in zip(points, points[1:]):
        arc += math.dist(a, b)
        if arc > ends[0] + 20.0:
            yaw = math.atan2(b[1] - a[1], b[0] - a[0])
            pose = (b[0] - offset * math.sin(yaw), b[1] + offset * math.cos(yaw), yaw)
            break
    assert area.pose_check(*pose)[0] is outside


def test_cone_contact_is_counted(tmp_path):
    area = course(tmp_path)
    x, y = skidpad_cones()['orange_small'][0]
    assert area.pose_check(x - 0.9, y - 0.5, math.pi / 2)[1] == {'cone_orange_small_0'}


def test_the_outer_line_is_the_edge_of_the_course(tmp_path):
    area = course(tmp_path)
    assert area.contains(9.125 + OUTER_RADIUS - 0.01, 0.0)
    assert not area.contains(9.125 + OUTER_RADIUS + 0.01, 0.0)
    assert not area.contains(9.125, 0.0)  # the infield
    assert area.contains(0.0, -20.0) and not area.contains(1.6, -20.0)


def circle(side, n=300):
    """One lap of a circle from the crossing, clockwise right, counterclockwise left."""
    cx, _ = circle_center(side)
    start, turn = (math.pi, -1.0) if side == 'right' else (0.0, 1.0)
    return [(cx + MID_RADIUS * math.cos(start + turn * 2 * math.pi * i / n),
             MID_RADIUS * math.sin(start + turn * 2 * math.pi * i / n)) for i in range(1, n + 1)]


def figure_eight(sides, start_y=staging_y(NOSE), end_y=6.0):
    """Drive the entry lane, the given circles in order, then the exit lane."""
    entry = [(0.0, start_y * (1 - i / 80)) for i in range(81)]
    exit_lane = [(0.0, end_y * i / 30) for i in range(1, 31)]
    return entry + [p for side in sides for p in circle(side)] + exit_lane


def count(points):
    laps = SkidpadTruthLaps()
    for x, y in points:
        laps.observe(x, y)
    return laps


def test_truth_laps_count_the_route_as_two_right_then_two_left():
    points, _ = route_points(staging_y(NOSE), 6.0, spacing=0.2)
    laps = count(points)
    assert laps.started and laps.laps == ['right', 'right', 'left', 'left'] and laps.complete
    assert count(figure_eight(('right', 'right', 'left', 'left'))).complete


@pytest.mark.parametrize('sides', [('right', 'left', 'right', 'left'),
                                   ('left', 'left', 'right', 'right'),
                                   ('right', 'right', 'left'),
                                   ('right', 'right', 'left', 'left', 'left')])
def test_truth_laps_are_not_complete_out_of_order_short_or_long(sides):
    laps = count(figure_eight(sides))
    assert laps.laps == list(sides) and not laps.complete


def test_truth_laps_ignore_jitter_reversing_and_crossings_outside_the_lane():
    laps = count([(0.0, -1.0), (0.0, 0.1), (0.0, -0.05), (0.0, 0.05), (0.0, -0.5), (0.0, 0.5)])
    assert laps.started and laps.laps == []
    assert not count([(2.0, -0.5), (2.0, 0.5)]).started
    # Jitter on the line after a lap does not count a second one.
    path = figure_eight(('right',), end_y=0.5)
    laps = count(path[:-30] + [(0.0, -0.2), (0.0, 0.1), (0.0, -0.1)] + path[-30:])
    assert laps.laps == ['right']


def test_progress_starts_with_motion_and_never_completes():
    progress = SkidpadProgress(start_speed=0.1, max_gap=1.0)
    assert not progress.observe(0.0, -16.0, 1.0, 0.0)
    assert progress.started_at is None
    progress.observe(0.0, -16.0, 1.1, 1.0)
    for i in range(1, 50):
        assert not progress.observe(0.0, -16.0 + 0.2 * i, 1.1 + 0.05 * i, 4.0)
    assert progress.progress == pytest.approx(9.8)
    progress.observe(0.0, 0.0, 10.0, 4.0)
    assert progress.invalid_reason == 'odometry_gap'


def _odom(x, y, yaw, stamp, speed=4.0):
    msg = Odometry()
    msg.header.frame_id = 'map'
    sec, nanosec = divmod(round(stamp * 1e9), 1000000000)
    msg.header.stamp.sec, msg.header.stamp.nanosec = sec, nanosec
    msg.pose.pose.position.x, msg.pose.pose.position.y = x, y
    msg.pose.pose.orientation.z, msg.pose.pose.orientation.w = math.sin(yaw / 2), math.cos(yaw / 2)
    msg.twist.twist.linear.x = speed
    return msg


@pytest.fixture
def make(tmp_path):
    nodes = []

    def build():
        world = write_world(tmp_path / 'skidpad_seed1.sdf')
        rclpy.init(args=['--ros-args', '-p', f'output_csv:={tmp_path}/metrics.csv',
                         '-p', 'mission:=skidpad', '-p', 'track_style:=skidpad',
                         '-p', f'reference_world:={world}'])
        nodes.append(MetricsNode())
        return nodes[-1]
    try:
        yield build
    finally:
        for node in nodes:
            node.destroy_node()
        if nodes:
            rclpy.shutdown()


def test_a_full_run_scores_on_the_figure_eight_and_finishes_on_the_mission(make, tmp_path):
    metrics = make()
    metrics._status_cb(String(data='DRIVING'))
    points, _ = route_points(staging_y(NOSE), 6.0, spacing=0.2)
    stamp = 10.0
    for pose in drive(points, offset=0.3):
        stamp += 0.05
        metrics._score_odom(_odom(*pose, stamp))
    assert not metrics.finished
    metrics._status_cb(String(data='FINISHED'))
    assert metrics.finalize() == 0
    with open(tmp_path / 'metrics.csv') as f:
        row = next(csv.DictReader(f))
    assert row['outcome'] == 'mission_finished'
    assert row['off_track_count'] == '0' and row['cones_hit'] == '0'
    # Cross-track error is to the lane centerlines, not to paired blue and yellow cones.
    assert float(row['max_cte']) == pytest.approx(0.3, abs=0.02)
    assert float(row['lap_progress_m']) > 4 * 2 * math.pi * MID_RADIUS


def _run(metrics, points):
    metrics._status_cb(String(data='DRIVING'))
    stamp = 10.0
    for pose in drive(points):
        stamp += 0.05
        metrics._score_odom(_odom(*pose, stamp))
    assert not metrics.finished
    metrics._status_cb(String(data='FINISHED'))


@pytest.mark.parametrize('sides, seen', [(('right', 'right', 'left'), 'RRL'),
                                         (('right', 'left', 'right', 'left'), 'RLRL'),
                                         ((), 'none')])
def test_finished_without_the_sequence_on_truth_is_an_invalid_completion(
        make, tmp_path, sides, seen):
    # The mission manager said FINISHED; the odometry metrics scored says otherwise.
    metrics = make()
    _run(metrics, figure_eight(sides))
    assert metrics._outcome == 'invalid_completion'
    assert metrics.finalize() == 1
    with open(tmp_path / 'metrics.csv') as f:
        row = next(csv.DictReader(f))
    assert row['outcome'] == 'invalid_completion'
    assert row['lap_invalid_reason'] == f'skidpad_laps_{seen}'
    assert row['off_track_count'] == '0' and row['cones_hit'] == '0'


def test_finished_after_the_sequence_on_truth_is_mission_finished(make):
    metrics = make()
    _run(metrics, figure_eight(('right', 'right', 'left', 'left')))
    assert metrics._outcome == 'mission_finished' and metrics.finalize() == 0


def test_leaving_the_course_ends_the_run(make):
    metrics = make()
    metrics._status_cb(String(data='DRIVING'))
    metrics._score_odom(_odom(0.0, -16.0, math.pi / 2, 10.0))
    metrics._score_odom(_odom(0.0, -15.8, math.pi / 2, 10.05))
    metrics._score_odom(_odom(1.2, -15.6, math.pi / 2, 10.1))
    assert metrics.finished and metrics._outcome == 'invalid_lap'
    assert metrics._lap.invalid_reason == 'vehicle_off_course'
