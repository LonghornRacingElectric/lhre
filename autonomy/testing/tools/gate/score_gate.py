#!/usr/bin/env python3
"""
Score a gate campaign against the pass criteria (docs/plans/).

Reads every run folder run_gate.sh wrote under <out>/runs (metrics.csv from
lhr_metrics, the bag and the launch log) and writes <out>/results.csv, one
row per run, and <out>/summary.md, the pass/fail table. Rerunnable: it only
reads the run folders.

    python3 score_gate.py ~/lhr-test-data/<date>-mvp-gate

Course scoring (completion, off course, cones, CTE, EKF error) is
lhr_metrics' verdict. The bag adds what metrics does not record: when the
truth pose crossed the finish, distance from there to standstill, that the
mission reached FINISHED and that the car stayed stopped. The mission's own
completion runs on the EKF, in autocross too (#607), so it is recorded next to
the truth finish and never stands in for it. Metrics ends an autocross run at
the line, so this file scores the course and the cones from there to the end
of the bag. It also checks that the car did not stop on the way (#619). Times
are sim seconds (lhr_metrics.bag_time): header stamps, or /clock around a
message without one, never wall seconds.
Lap time is scored against the reference lap lhr_metrics computes from the
course and the run's own speed limits (#232); a campaign recorded before
metrics logged those limits falls back to its truth-stack baselines.
end.txt (from watch_run.py) says how the run ended; a hung sim fails
health. watch_run.py ends a run soon after metrics invalidates its lap, so
such a run has no stop to score: stops is n/a, and the run fails on the
invalidation. FMU pose lag comes from fmu_pose's per-frame records on
/lhr/sim/fmu_pose_lag in the bag, or from its once-a-second log lines when
an older bag lacks them; a run on another plant has none to score. sim_fmu's
spring brake has to come on once, at the end of the run, and hold the car.
With camera fusion on, the camera has to color the cones of the map: the
LiDAR gives them a side too, so a run without the camera looks the same.
Events listed in <out>/waived.txt are named in the summary, not scored.
"""

import csv
import json
import math
import os
import re
import sys

from lhr_gazebo.imported_tracks import COURSES
from lhr_metrics.bag_time import clock_pause, MAX_CLOCK_PAUSE_S, on_sim_time
from lhr_metrics.course import CourseEnvelope
from lhr_metrics.reference import imported_reference, paired_centerline, world_geometry
from lhr_metrics.reference_lap import reference_lap
from lhr_metrics.skidpad import SkidpadTruthLaps
from lhr_sim_fmu.brakes import FINISH_REASON
from lhr_sim_fmu.stuck_tilt import StuckTilt
from lhr_trackgen.extreme_autocross import SCENARIOS
from lhr_trackgen.publish_cones import ACCEL_LENGTH_M, ACCEL_STAGING_M
from lhr_vehicle import load_vehicle
from rclpy.serialization import deserialize_message
from rosbag2_py import ConverterOptions, SequentialReader, StorageOptions
from rosidl_runtime_py.utilities import get_message

# Thresholds from the pass criteria.
STOP_LIMIT_M = {'autocross': 30.0, 'acceleration': 75.0, 'skidpad': 25.0}
MAX_CTE_M = 1.0
MAX_EKF_ERROR_M = 0.5
LAP_TIME_RATIO = 1.5
MAX_POSE_LAG_S = 0.1  # rendered sensor pose behind the FMU state
POSE_LAG_TOPIC = '/lhr/sim/fmu_pose_lag'
# sim_fmu's latched count of body tilts held at standstill (lhr_sim_fmu README).
STUCK_TILT_TOPIC = '/lhr/sim/stuck_tilt'
# sim_fmu's record of each time its spring brake comes on or is released.
EBS_TOPIC = '/lhr/sim/ebs'
# The cone map with the camera's color as the namespace, or unknown_cones.
FUSED_TOPIC = '/lhr/perception/cones_fused'
MIN_COLORED = 0.8  # share of the cones; the camera cannot see each one
JOINTS_TOPIC = '/lhr/vehicle/joint_states'
POSE_LAG_LINE = re.compile(
    r'FMU pose lag sensor=(\S+) samples=(\d+) .*max_s=([\d.]+) .*unmatched=(\d+)')
COMPLETE = {'autocross': 'lap', 'acceleration': 'mission_finished',
            'skidpad': 'mission_finished'}
SPEED_LIMITS = ('v_max', 'v_min', 'a_lat_max', 'max_accel', 'max_decel')
WORLDS = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                      '../../../ros2/src/lhr_gazebo/worlds')
READY_S = 5.0  # in READY before the go (DD.3.2.2)
STILL_S = 3.0  # without motion after the go (DD.3.2.3)
START_TOLERANCE_S = 0.1  # one period of /lhr/mission/status, which has no stamp
STOPPED = 0.1  # m/s
MOVED = 0.5  # m/s: rolling again after the stop fails the run
OVERLAP_S = 0.5  # /lhr/metrics/lap_complete has no stamp, so its time is not exact
# The nose crosses acceleration's finish 75 m past the start line it was
# staged 0.30 m behind (DD.4.2.2); base_link travels the same distance.
ACCEL_FINISH_M = ACCEL_LENGTH_M + ACCEL_STAGING_M

CHECKS = ['completes', 'start', 'nonstop', 'stops', 'brake', 'off_course', 'cones', 'cte', 'ekf',
          'lap_time', 'health', 'pose_lag', 'stuck_tilt', 'camera']
FIELDS = (['id', 'kind', 'event', 'track_style', 'seed', 'outcome', 'lap_time_s',
           'reference_lap_s', 'baseline_lap_s', 'lap_reference', 'lap_ratio', 'max_cte',
           'off_track_count', 'cones_hit', 'max_pos_error',
           'ready_s', 'still_s',
           'off_track_after_finish', 'cones_hit_after_finish', 'cone_ids_after_finish',
           'stop_dist_m', 'stop_time_s', 'max_v_after_stop', 'stops_before_finish',
           'first_stop_s', 'truth_finish_s', 'mission_finish_s', 'finish_gap_m', 'finished',
           'finished_after_s', 'emergency', 'tripped', 'ebs', 'ebs_at_finish',
           'early_exits', 'end', 'sim_s', 'wall_s', 'clock_pause_s', 'max_pose_lag_s', 'pose_lag_frames',
           'pose_lag_unmatched', 'pose_lag_source', 'stuck_tilt_episodes', 'stuck_tilt_max_deg',
           'stuck_tilt_source', 'cones_mapped', 'cones_colored', 'camera_source',
           'invalid_reason'] + CHECKS + ['passed'])
AUTOCROSS_STYLES = ('autocross', 'rules_autocross', *COURSES, *SCENARIOS)
RUN_ID = re.compile(r'^(baseline_|phone_)?(' + '|'.join(map(re.escape, (
    *AUTOCROSS_STYLES, 'acceleration', 'skidpad'))) + r')(?:_s(\d+))?(?:_r(\d+))?$')


def read(bag):
    reader = SequentialReader()
    reader.open(StorageOptions(uri=bag, storage_id='mcap'), ConverterOptions('', ''))
    types = {t.name: t.type for t in reader.get_all_topics_and_types()}
    out = {}
    while reader.has_next():
        topic, data, t = reader.read_next()
        out.setdefault(topic, []).append((t * 1e-9, deserialize_message(
            data, get_message(types[topic]))))
    return out


def first_true(samples):
    return next((t for t, m in samples if m.data), None)


def quat_yaw(q):
    return math.atan2(2.0 * (q.w * q.z + q.x * q.y), 1.0 - 2.0 * (q.y * q.y + q.z * q.z))


def truth_finish(odom, event, heading):
    """Return when the truth pose crossed acceleration's or skidpad's finish, or None."""
    previous = None
    if event == 'acceleration':
        # Along the staged heading, from the staged pose.
        _, x0, y0, _ = odom[0]
        for t, x, y, _ in odom:
            done = (x - x0) * math.cos(heading) + (y - y0) * math.sin(heading)
            if done >= ACCEL_FINISH_M:
                if previous is None:
                    return t
                return previous[0] + ((ACCEL_FINISH_M - previous[1]) / (done - previous[1])
                                      * (t - previous[0]))
            previous = (t, done)
    elif event == 'skidpad':
        # Metrics' own count on truth: the crossing of the timing line (y = 0
        # in the layout, which is the map frame) that completes 2 right, 2 left.
        laps = SkidpadTruthLaps()
        for t, x, y, _ in odom:
            laps.observe(x, y)
            if laps.complete:
                return previous[0] + -previous[1] / (y - previous[1]) * (t - previous[0])
            previous = (t, y)
    return None


def path_between(odom, start, end):
    """Truth path length from start to end, negative when end comes first."""
    low, high = sorted((start, end))
    points = [o[1:3] for o in odom if low <= o[0] <= high]
    length = sum(math.dist(a, b) for a, b in zip(points, points[1:]))
    return length if end >= start else -length


def stops_on_the_way(odom, finish):
    """Return the times when the car stood still and then drove on, up to a finish or None."""
    stops, driving, stood = [], False, None
    for t, _, _, speed in odom:
        if finish is not None and t >= finish:
            # It crossed the line, so it drove on, however slowly.
            return stops + ([] if stood is None else [stood])
        if speed > MOVED:
            if stood is not None:
                stops.append(stood)
            driving, stood = True, None
        elif driving and stood is None and speed < STOPPED:
            stood = t
    return stops


def start_timing(topics):
    """Return the time in READY and the time from DRIVING to the first motion."""
    topics = on_sim_time(topics)
    status = [(t, m.data) for t, m in topics.get('/lhr/mission/status', [])]
    driving = next((t for t, state in status if state == 'DRIVING'), None)
    if driving is None:
        return {}
    ready = driving
    for t, state in reversed([s for s in status if s[0] < driving]):
        if state != 'READY':
            break
        ready = t
    truth = topics.get('/lhr/vehicle/odom_truth') or topics.get('/lhr/vehicle/odom', [])
    moved = next((t for t, m in truth if t >= ready and math.hypot(
        m.twist.twist.linear.x, m.twist.twist.linear.y) >= STOPPED), None)
    # Below 0, the car already moved in READY.
    return {'ready_s': driving - ready} | ({} if moved is None else {'still_s': moved - driving})


def finish_and_stop(topics, event):
    """Distance and time from the truth finish to standstill, plus how the run ended."""
    topics = on_sim_time(topics)
    truth = topics.get('/lhr/vehicle/odom_truth') or topics.get('/lhr/vehicle/odom', [])
    odom = [(t, m.pose.pose.position.x, m.pose.pose.position.y,
             math.hypot(m.twist.twist.linear.x, m.twist.twist.linear.y)) for t, m in truth]
    status = [(t, m.data) for t, m in topics.get('/lhr/mission/status', [])]
    result = {'finished': any(s == 'FINISHED' for _, s in status),
              'emergency': any(s == 'EMERGENCY' for _, s in status)}
    # Which check stopped the car, so a health failure says why.
    tripped = next((m.message for _, m in topics.get('/lhr/safety/status', [])
                    if any(kv.key == 'latched' and kv.value == 'True' for kv in m.values)),
                   None)
    if tripped:
        result['tripped'] = tripped
    mission = first_true(topics.get('/lhr/mission/complete', []))
    if mission is not None:
        result['mission_finish_s'] = mission
    if not odom:
        return result
    # The finish is judged on truth: metrics' reference gate for a lap, and the
    # truth pose crossing the line for acceleration and skidpad. The mission
    # completes on the EKF, which drift can put short of or past the line, and
    # in autocross on purpose a few metres past it.
    if event == 'autocross':
        finish = first_true(topics.get('/lhr/metrics/lap_complete', []))
    else:
        finish = truth_finish(odom, event, quat_yaw(truth[0][1].pose.pose.orientation))
    stops = stops_on_the_way(odom, finish)
    result['stops_before_finish'] = len(stops)
    if stops:
        result['first_stop_s'] = stops[0]
    if finish is None:
        return result
    result['truth_finish_s'] = finish
    if 'mission_finish_s' in result:
        result['finish_gap_m'] = path_between(odom, finish, result['mission_finish_s'])
    done = next((t for t, s in status if s == 'FINISHED'), None)
    if done is not None:
        # The rules give 30 s from the stop to the finished state (DD.2.1.3.c).
        # This time starts at the line, so it is the longer one.
        result['finished_after_s'] = done - finish
    after = [o for o in odom if o[0] >= finish]
    stop = next((o for o in after if o[3] < STOPPED), None)
    if stop is None:
        return result
    moving = [o for o in after if o[0] <= stop[0]]
    result['stop_dist_m'] = sum(math.dist(a[1:3], b[1:3]) for a, b in zip(moving, moving[1:]))
    result['stop_time_s'] = stop[0] - finish
    result['max_v_after_stop'] = max(o[3] for o in odom if o[0] >= stop[0])
    return result


def world_file(metrics, out):
    """Return the world of a metrics row, or None if this machine does not have it."""
    # The path is from the machine that ran; the same world is in the
    # campaign's worlds/ (generated) or the source tree (committed).
    world = metrics.get('reference_world', '')
    return next((path for path in (world, os.path.join(out, 'worlds', os.path.basename(world)),
                                   os.path.join(WORLDS, os.path.basename(world)))
                 if world and os.path.isfile(path)), None)


def after_finish(topics, finish, world):
    """
    Score the course and the cones from an autocross finish to the end of the bag.

    Metrics ends its run at the line, but the car still has to brake there.
    The other events need no second look: their run ends at FINISHED.
    """
    left, right, cones = world_geometry(world)
    course = CourseEnvelope(left, right, cones, load_vehicle(), closed=True)
    topics = on_sim_time(topics)
    truth = topics.get('/lhr/vehicle/odom_truth') or topics.get('/lhr/vehicle/odom', [])
    poses = [(t, m.pose.pose.position.x, m.pose.pose.position.y,
              quat_yaw(m.pose.pose.orientation)) for t, m in truth]
    # Metrics saw the poses up to the line, so an overlap adds nothing and leaves no gap.
    outside = sum(course.observe(x, y, yaw)[0] for t, x, y, yaw in poses
                  if t >= finish - OVERLAP_S)
    return {'off_track_after_finish': outside, 'cones_hit_after_finish': len(course.hit_ids),
            'cone_ids_after_finish': ';'.join(sorted(course.hit_ids))}


def course_reference(metrics, out):
    """Return the reference lap for a metrics row, or None if the row cannot give one."""
    try:
        limits = {name: float(metrics.get(name) or 0.0) for name in SPEED_LIMITS}
        gate = [float(metrics[k]) for k in ('lap_gate_x_m', 'lap_gate_y_m',
                                            'lap_gate_tangent_x', 'lap_gate_tangent_y')]
    except (KeyError, ValueError):
        return None
    if limits['v_max'] <= 0.0:
        return None  # recorded before the Gazebo launch forwarded the limits
    world = world_file(metrics, out)
    if world is None:
        return None
    left, right, _ = world_geometry(world)
    imported = imported_reference(world)
    points = imported['centerline'] if imported else paired_centerline(left, right)
    return reference_lap(points, start=gate[:2], tangent=gate[2:], **limits)


def early_exits(log_path):
    """Return nodes that exited before teardown began; metrics ending a run is not one."""
    if not os.path.exists(log_path):
        return ['no launch log']
    died = []
    with open(log_path, errors='replace') as log:
        for line in log:
            if re.search(r'user interrupted|signal_handler|sending signal', line):
                break
            # A clean exit mid-run is as fatal as a crash for any node but
            # metrics, which ends the run on purpose.
            match = re.search(
                r'\] \[([\w-]+)\]: process has (?:died|finished cleanly)', line)
            if match and not match.group(1).startswith('metrics_node'):
                died.append(match.group(1))
    return died


def run_end(path):
    """Return watch_run.py's key=value line as a dict; runs from before #227 have none."""
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        fields = dict(kv.split('=', 1) for kv in f.read().split() if '=' in kv)
    return {'end': fields.get('reason', ''), 'sim_s': fields.get('sim_s', ''),
            'wall_s': fields.get('wall_s', '')}


def launch_value(run_dir, name, default):
    """Return an argument's value in args.txt, the launch's default if unnamed, or None."""
    path = os.path.join(run_dir, 'args.txt')
    if not os.path.exists(path):
        return None
    value = default
    with open(path) as f:
        for line in f:
            # ros2 launch keeps the last value of a repeated argument.
            if line.startswith(f'{name}:='):
                value = line.strip().split(':=', 1)[1]
    return value


def pose_lag_from_bag(records):
    """Return the worst lag over fmu_pose's per-frame records, and unmatched frames."""
    frames = [json.loads(m.data) for _, m in records]
    matched = [f for f in frames if f['matched']]
    # Frames rendered before the first FMU pose reached Gazebo match nothing.
    start = min((f['sensor_stamp_sec'] for f in matched), default=math.inf)
    # Lags are whole physics steps; rounding keeps 100 ms at the limit, not over it.
    return {'max_pose_lag_s': round(max(f['lag_sec'] for f in matched), 6) if matched else None,
            'pose_lag_frames': len(matched),
            'pose_lag_unmatched': sum(not f['matched'] and f['sensor_stamp_sec'] >= start
                                      for f in frames) if matched else len(frames),
            'pose_lag_source': 'bag'}


def pose_lag_from_log(log_path):
    """Return the same from fmu_pose's log lines, which carry running totals per sensor."""
    first, last = {}, {}
    if os.path.exists(log_path):
        with open(log_path, errors='replace') as log:
            for line in log:
                match = POSE_LAG_LINE.search(line)
                if match:
                    sensor = match.group(1)
                    totals = (int(match.group(2)), float(match.group(3)), int(match.group(4)))
                    first.setdefault(sensor, totals)
                    last[sensor] = totals
    if not last:
        return None
    # A sensor logs once a sim second, so the last second of a run is not in it.
    return {'max_pose_lag_s': max(t[1] for t in last.values()),
            'pose_lag_frames': sum(t[0] for t in last.values()),
            'pose_lag_unmatched': sum(last[s][2] - first[s][2] for s in last),
            'pose_lag_source': 'log'}


def pose_lag(records, log_path, plant):
    """Return the pose-lag fields; an FMU run with nothing to score has an empty source."""
    found = pose_lag_from_bag(records) if records else pose_lag_from_log(log_path)
    if found:
        return found
    # Without args.txt the plant is unknown, so the run cannot pass this check.
    return {'pose_lag_source': '' if plant in (None, 'fmu') else 'n/a'}


def stuck_tilt_from_joints(joints, truth):
    """Count episodes with sim_fmu's default limits from the body joints and truth speed."""
    def stamp(message):
        return message.header.stamp.sec + message.header.stamp.nanosec * 1e-9

    speeds = sorted((stamp(m), math.hypot(m.twist.twist.linear.x, m.twist.twist.linear.y))
                    for _, m in truth)
    watch, k, speed = StuckTilt(), 0, None
    for _, m in sorted(joints, key=lambda sample: stamp(sample[1])):
        t = stamp(m)
        while k < len(speeds) and speeds[k][0] <= t:
            speed = speeds[k][1]
            k += 1
        body = dict(zip(m.name, m.position))
        if speed is not None and 'body_roll' in body and 'body_pitch' in body:
            watch.update(t, body['body_roll'], body['body_pitch'], speed)
    return {'stuck_tilt_episodes': watch.episodes, 'stuck_tilt_max_deg': round(watch.worst_deg, 4),
            'stuck_tilt_source': 'joints'}


def stuck_tilt(topics, plant):
    """Return sim_fmu's last stuck-tilt record; an FMU run without one has an empty source."""
    records = topics.get(STUCK_TILT_TOPIC)
    if records:
        last = json.loads(records[-1][1].data)
        return {'stuck_tilt_episodes': int(last['episodes']),
                'stuck_tilt_max_deg': float(last['worst_deg']), 'stuck_tilt_source': 'bag'}
    if plant in (None, 'fmu'):
        # Bags from before the record (12/8) still carry the body joints (#454).
        truth = topics.get('/lhr/vehicle/odom_truth') or topics.get('/lhr/vehicle/odom')
        if topics.get(JOINTS_TOPIC) and truth:
            return stuck_tilt_from_joints(topics[JOINTS_TOPIC], truth)
        return {'stuck_tilt_source': ''}
    return {'stuck_tilt_source': 'n/a'}


def finish_brake(topics, plant):
    """Return the spring brake's records, and whether the only one is the hold at the finish."""
    if plant not in (None, 'fmu'):
        return {'ebs': 'n/a'}
    names = ('/clock', EBS_TOPIC, '/lhr/mission/complete', '/lhr/mission/status')
    topics = on_sim_time({name: topics[name] for name in names if name in topics})
    records = [(t, json.loads(m.data)) for t, m in topics.get(EBS_TOPIC, [])]
    complete = first_true(topics.get('/lhr/mission/complete', []))
    finished = next((t for t, m in topics.get('/lhr/mission/status', [])
                     if m.data == 'FINISHED'), None)
    at_finish = False
    if len(records) == 1 and complete is not None and finished is not None:
        t, record = records[0]
        at_finish = record['reason'] == FINISH_REASON and complete <= t <= finished
    return {'ebs': '; '.join(f'{r["reason"] or "released"} at {t:.2f} s' for t, r in records),
            'ebs_at_finish': at_finish}


def camera(records, fusion):
    """Count the cones of the map, and those that the camera gave a color at least once."""
    if fusion == 'false':
        return {'camera_source': 'n/a'}
    if not records:
        # Without args.txt it is not known if fusion was on, so that run has to fail too.
        return {'camera_source': ''}
    mapped, colored = set(), set()
    for _, message in records:
        for marker in message.markers:
            if marker.action == marker.ADD:
                mapped.add(marker.id)
                if marker.ns != 'unknown_cones':
                    colored.add(marker.id)
    return {'cones_mapped': len(mapped), 'cones_colored': len(colored), 'camera_source': 'bag'}


def number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def score(run_dir, run_id):
    match = RUN_ID.match(run_id)
    if not match:
        return None
    prefix, style, seed, _ = match.groups()
    event = 'autocross' if style in AUTOCROSS_STYLES else style
    row = {'id': run_id, 'kind': 'baseline' if prefix == 'baseline_' else 'gate', 'event': event,
           'seed': seed or '', 'track_style': style}
    if not os.path.isdir(run_dir):
        # Planned but never run: a campaign cut short must not read as a pass.
        return {**row, 'outcome': 'missing', 'early_exits': ''}
    campaign, metrics = os.path.dirname(os.path.dirname(run_dir)), {}
    metrics_csv = os.path.join(run_dir, 'metrics.csv')
    if os.path.exists(metrics_csv):
        with open(metrics_csv, newline='') as f:
            rows = list(csv.DictReader(f))
        if rows:
            metrics = rows[-1]
            row.update({k: metrics.get(k, '') for k in (
                'outcome', 'lap_time_s', 'max_cte', 'off_track_count', 'cones_hit',
                'max_pos_error')})
            row['invalid_reason'] = metrics.get('lap_invalid_reason', '')
            if event == 'autocross':
                try:
                    ref = course_reference(metrics, campaign)
                # A bad world fails lap_time, not the score. ElementTree's
                # ParseError is a SyntaxError, not a ValueError.
                except (OSError, ValueError, SyntaxError) as error:
                    ref = None
                    row['invalid_reason'] = '; '.join(
                        x for x in (row['invalid_reason'], f'reference lap: {error}') if x)
                row['reference_lap_s'] = '' if ref is None else f'{ref:.2f}'
    row.setdefault('outcome', 'no_metrics')
    if not os.path.exists(os.path.join(run_dir, 'args.txt')):
        # run_gate.sh writes args.txt last, so the run was cut short.
        row['outcome'] = 'incomplete'
    bag = os.path.join(run_dir, 'bag')
    topics = {}
    if os.path.isdir(bag):
        try:
            topics = read(bag)
            row['clock_pause_s'] = clock_pause(topics)
            row.update(start_timing(topics))
            row.update(finish_and_stop(topics, event))
            if event == 'autocross' and 'truth_finish_s' in row:
                # Empty, not 0: a stop on an unknown course does not pass.
                row.update(off_track_after_finish='', cones_hit_after_finish='')
                world = world_file(metrics, campaign)
                if world:
                    row.update(after_finish(topics, row['truth_finish_s'], world))
        except Exception as error:  # noqa: BLE001 - an unreadable bag fails the run, it never crashes the score
            row['invalid_reason'] = f'bag: {error}'
    plant = launch_value(run_dir, 'plant', 'gazebo')
    row.update(pose_lag(topics.get(POSE_LAG_TOPIC), os.path.join(run_dir, 'launch.log'), plant))
    row.update(stuck_tilt(topics, plant))
    row.update(finish_brake(topics, plant))
    row.update(camera(topics.get(FUSED_TOPIC),
                      launch_value(run_dir, 'enable_camera_lidar_fusion', 'false')))
    row['early_exits'] = ';'.join(early_exits(os.path.join(run_dir, 'launch.log')))
    row.update(run_end(os.path.join(run_dir, 'end.txt')))
    return row


def clock_stopped(row):
    return (number(row.get('clock_pause_s')) or 0.0) >= MAX_CLOCK_PAUSE_S


def after(row, what):
    """Return the summary's note on what happened between the finish and the stop."""
    count = row.get(f'{what}_after_finish', 0)
    return f' + {count or "unknown"} after the finish' if count != 0 else ''


def judge(row, baselines):
    event = row['event']
    stop = number(row.get('stop_dist_m'))
    v_after = number(row.get('max_v_after_stop'))
    cte = number(row.get('max_cte'))
    ekf = number(row.get('max_pos_error'))
    lag = number(row.get('max_pose_lag_s'))
    checks = {
        # FINISHED comes from the EKF; the car has to have crossed the line on truth.
        'completes': row['outcome'] == COMPLETE[event] and (
            event == 'autocross' or number(row.get('truth_finish_s')) is not None),
        'start': (row.get('ready_s', 0.0) >= READY_S - START_TOLERANCE_S
                  and row.get('still_s', 0.0) >= STILL_S - START_TOLERANCE_S),
        'nonstop': not row.get('stops_before_finish'),
        # None is n/a: watch_run.py ends the run after an invalid lap, so
        # there is no stop to score. It fails completes, never passes here.
        'stops': None if row['outcome'] == 'invalid_lap' else (
            stop is not None and stop <= STOP_LIMIT_M[event] and bool(row.get('finished'))
            and v_after is not None and v_after <= MOVED),
        # The brake holds a finished car before the mission says FINISHED
        # (DO.1.1.1). A record before that is a trip. An invalid lap ends
        # before the finish, so it has no brake to score either.
        'brake': row.get('ebs', 'n/a') == 'n/a' or (
            None if row['outcome'] == 'invalid_lap' else bool(row.get('ebs_at_finish'))),
        # Metrics' count ends at the finish in autocross, where the car still brakes.
        'off_course': (row.get('off_track_count') == '0'
                       and row.get('off_track_after_finish', 0) == 0),
        'cones': row.get('cones_hit') == '0' and row.get('cones_hit_after_finish', 0) == 0,
        'cte': cte is not None and cte <= MAX_CTE_M,
        'ekf': ekf is not None and ekf <= MAX_EKF_ERROR_M,
        # A hung sim proves nothing, whatever its metrics say. A shorter pause of
        # its clock hides the same delay in every time of the run.
        'health': (not row['early_exits'] and not row.get('emergency')
                   and row.get('end') != 'hung' and not clock_stopped(row)),
        # Only the FMU plant renders sensors from another process's pose.
        'pose_lag': row.get('pose_lag_source', 'n/a') == 'n/a' or (
            lag is not None and lag <= MAX_POSE_LAG_S
            and number(row.get('pose_lag_unmatched')) == 0),
        # A body tilt the FMU held with the car stopped is a plant fault the
        # sensors saw; flag it rather than pass the run quietly.
        'stuck_tilt': row.get('stuck_tilt_source', 'n/a') == 'n/a' or (
            row.get('stuck_tilt_source') in ('bag', 'joints')
            and row.get('stuck_tilt_episodes') == 0),
        # A camera that stops on the way leaves the cones after that point without a color.
        'camera': row.get('camera_source', 'n/a') == 'n/a' or bool(row.get('cones_mapped')) and (
            row['cones_colored'] >= MIN_COLORED * row['cones_mapped']),
    }
    if event == 'autocross':
        lap = number(row.get('lap_time_s'))
        base = baselines.get((row.get('track_style', event), row['seed']))
        row['baseline_lap_s'] = '' if base is None else f'{base:.2f}'
        ref = number(row.get('reference_lap_s'))
        if ref:
            row['lap_reference'] = 'course'
        elif base:
            ref, row['lap_reference'] = base, 'truth baseline'
        if lap is not None and ref:
            row['lap_ratio'] = f'{lap / ref:.2f}'
        checks['lap_time'] = lap is not None and bool(ref) and lap <= LAP_TIME_RATIO * ref
    else:
        checks['lap_time'] = True  # no lap to compare on a straight
    row.update({k: 'n/a' if v is None else 'pass' if v else 'FAIL' for k, v in checks.items()})
    # An n/a check is falsy here: a run passes only when every check passes.
    row['passed'] = all(checks.values())


def main(out):
    runs = os.path.join(out, 'runs')
    ids = set(os.listdir(runs)) if os.path.isdir(runs) else set()
    expected_path = os.path.join(out, 'expected.txt')
    if os.path.exists(expected_path):
        with open(expected_path) as f:
            ids |= {line.strip() for line in f if line.strip()}
    rows = [r for r in (score(os.path.join(runs, d), d) for d in sorted(ids)) if r]
    baselines = {(r['track_style'], r['seed']): number(r['lap_time_s']) for r in rows
                 if r['kind'] == 'baseline' and r['outcome'] == 'lap'}
    gate = [r for r in rows if r['kind'] == 'gate']
    for row in gate:
        judge(row, baselines)
    for row in rows:
        for key in ('ready_s', 'still_s', 'stop_dist_m', 'stop_time_s', 'max_v_after_stop',
                    'first_stop_s', 'truth_finish_s', 'mission_finish_s', 'finish_gap_m',
                    'finished_after_s'):
            if isinstance(row.get(key), float):
                row[key] = f'{row[key]:.2f}'
        for key in ('max_pose_lag_s', 'clock_pause_s'):
            if isinstance(row.get(key), float):
                row[key] = f'{row[key]:.3f}'
    with open(os.path.join(out, 'results.csv'), 'w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(rows)
    passed = sum(r['passed'] for r in gate)
    waived_path = os.path.join(out, 'waived.txt')
    waived = []
    if os.path.exists(waived_path):
        with open(waived_path) as f:
            waived = [line.strip() for line in f if line.strip()]
    lines = [f'# Gate: {"PASS" if gate and passed == len(gate) else "FAIL"}, '
             f'{passed} of {len(gate)} runs pass'
             + (f', {", ".join(w.split(":")[0] for w in waived)} waived' if waived else ''),
             '',
             '| Run | Outcome | Stop after finish | Brake | Off course | Cones | Max CTE | '
             'Max EKF error | Lap / reference | Health | Max pose lag | Stuck tilt | '
             'Cones with a color | Pass |',
             '|' + ' --- |' * 14]
    for r in gate:
        stop = ('n/a' if r['stops'] == 'n/a' else f'{r["stop_dist_m"]} m'
                if r.get('stop_dist_m') else 'never stopped')
        ratio = r.get('lap_ratio') or (
            'n/a' if r['event'] != 'autocross'
            else 'no lap' if number(r.get('lap_time_s')) is None else 'no reference')
        lag = (f'{r["max_pose_lag_s"]} s' if r.get('max_pose_lag_s')
               else 'n/a' if r.get('pose_lag_source', 'n/a') == 'n/a' else 'no data')
        tilt = ({'n/a': 'n/a', '': 'no data'}.get(r.get('stuck_tilt_source', 'n/a'))
                or (f'{r["stuck_tilt_episodes"]}, {r["stuck_tilt_max_deg"]:.2f} deg'
                    if r.get('stuck_tilt_episodes') else '0'))
        source = r.get('camera_source', 'n/a')
        colors = (source or 'no data') if source != 'bag' else (
            f'{r["cones_colored"]} of {r["cones_mapped"]}')
        lines.append(
            f'| {r["id"]} | {r["outcome"]} | {stop} ({r["stops"]}) | '
            f'{r.get("ebs", "n/a") or "never on"} ({r["brake"]}) | '
            f'{r.get("off_track_count", "")}{after(r, "off_track")} ({r["off_course"]}) | '
            f'{r.get("cones_hit", "")}{after(r, "cones_hit")} ({r["cones"]}) | '
            f'{r.get("max_cte", "")} ({r["cte"]}) | '
            f'{r.get("max_pos_error", "")} ({r["ekf"]}) | {ratio} ({r["lap_time"]}) | '
            f'{r["health"]} | {lag} ({r["pose_lag"]}) | {tilt} ({r["stuck_tilt"]}) | '
            f'{colors} ({r["camera"]}) | {"yes" if r["passed"] else "**no**"} |')
    # Results must not depend on this; it says how long the campaign took.
    speeds = [number(r['sim_s']) / number(r['wall_s']) for r in rows
              if number(r.get('sim_s')) and number(r.get('wall_s'))]
    if speeds:
        lines += ['', f'Sim speed: {min(speeds):.2f} to {max(speeds):.2f} times real time '
                  '(sim seconds per wall second, startup included).']
    if gate:
        lines += ['', '## Finish on truth', '',
                  'The stop is measured from where truth crossed the finish. The mission '
                  'completes on the EKF; the gap is how far truth drove from the line to '
                  'that completion, negative when it came early. FINISHED is counted from '
                  'the truth finish.', '',
                  '| Run | Truth finish (s) | Mission completion (s) | Gap (m) | '
                  'FINISHED after (s) |',
                  '| --- | --- | --- | --- | --- |']
        lines += [f'| {r["id"]} | {r.get("truth_finish_s") or "never"} | '
                  f'{r.get("mission_finish_s") or "never"} | {r.get("finish_gap_m", "")} | '
                  f'{r.get("finished_after_s") or "never"} |'
                  for r in gate]
    references = sorted({(r['track_style'], r['seed'], r['reference_lap_s']) for r in gate
                         if r.get('lap_reference') == 'course'})
    if references:
        lines += ['', '## Reference laps', '',
                  "Computed from each course and the run's speed limits (#232).", '',
                  '| Style | Seed | Reference lap (s) |', '| --- | --- | --- |']
        lines += [f'| {style} | {seed} | {ref} |' for style, seed, ref in references]
    baseline_rows = [r for r in rows if r['kind'] == 'baseline']
    if baseline_rows:
        lines += ['', '## Truth-stack baselines', '', '| Style | Seed | Outcome | Lap time (s) |',
                  '| --- | --- | --- | --- |']
        lines += [f'| {r["track_style"]} | {r["seed"]} | {r["outcome"]} | '
                  f'{r.get("lap_time_s", "")} |' for r in baseline_rows]
    audit_path = os.path.join(out, 'course_audits.json')
    if os.path.exists(audit_path):
        with open(audit_path) as f:
            audits = json.load(f)
        if audits:
            lines += ['', '## Imported course audits', '',
                      'Imported geometry flags; default-setting planner acceptance is tracked '
                      'in #225.', '']
            for name, audit in sorted(audits.items()):
                flags = '; '.join(audit['violations']) or 'no envelope violations'
                lines.append(f'- {name}: **{audit["status"]}** — {flags}')
    if waived:
        lines += ['', '## Waived', ''] + [f'- {w}' for w in waived]
    failed = [r for r in gate if not r['passed']]
    if failed:
        lines += ['', '## Failures', '']
        for r in failed:
            why = [c for c in CHECKS if r[c] == 'FAIL']
            # The invalidation is the failure; the checks it fails follow from it.
            invalid = r['outcome'] == 'invalid_lap'
            lead = (f'invalid lap ({r.get("invalid_reason") or "no reason recorded"}), fails '
                    if invalid else '')
            extra = '; '.join(x for x in (
                not invalid and r.get('invalid_reason'),
                r['event'] != 'autocross' and not r.get('truth_finish_s')
                and 'truth never crossed the finish line',
                r['early_exits'] and f'early exits: {r["early_exits"]}',
                r.get('tripped') and f'safety tripped {r["tripped"]}',
                r['start'] == 'FAIL' and r.get('ready_s') and (
                    f'{r["ready_s"]} s in READY, first motion '
                    f'{r.get("still_s") or "never"} s after DRIVING'),
                r.get('stops_before_finish') and (
                    f'stood still on the way {r["stops_before_finish"]} times, first at '
                    f'{r["first_stop_s"]} s'),
                r.get('off_track_after_finish') and (
                    f'off the course in {r["off_track_after_finish"]} poses after the finish'),
                r.get('cones_hit_after_finish')
                and f'cones hit after the finish: {r["cone_ids_after_finish"]}',
                r.get('off_track_after_finish') == '' and 'no course to score the stop on',
                r.get('end') == 'hung' and f'sim clock stopped at {r["sim_s"]} s',
                clock_stopped(r) and f'sim clock paused for {r["clock_pause_s"]} s',
                number(r.get('pose_lag_unmatched'))
                and f'{r["pose_lag_unmatched"]} sensor frames matched no FMU pose',
                r['brake'] == 'FAIL' and f'spring brake: {r["ebs"] or "never on"}',
                r['pose_lag'] == 'FAIL' and r.get('pose_lag_source') == ''
                and 'no FMU pose-lag records or log lines',
                r.get('stuck_tilt_episodes') and (
                    f'{r["stuck_tilt_episodes"]} stuck-tilt episodes, worst '
                    f'{r["stuck_tilt_max_deg"]:.2f} deg at standstill'),
                r['stuck_tilt'] == 'FAIL' and r.get('stuck_tilt_source') == ''
                and 'no stuck-tilt record or body joints',
                r['camera'] == 'FAIL' and (
                    f'the camera colored {r["cones_colored"]} of {r["cones_mapped"]} cones'
                    if r['camera_source'] else f'no {FUSED_TOPIC} in the bag')) if x)
            lines.append(f'- {r["id"]}: {lead}{", ".join(why)}' + (f' ({extra})' if extra else ''))
    summary = '\n'.join(lines) + '\n'
    with open(os.path.join(out, 'summary.md'), 'w') as f:
        f.write(summary)
    print(summary)
    return 0 if gate and passed == len(gate) else 1


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
