#!/usr/bin/env python3
"""
Score one fault-injection run from its bag and write its row to a CSV.

Times are sim seconds (lhr_metrics.bag_time): a message's header stamp, or
for one without a header its receive time placed between the /clock samples
around it, so latencies and stops stay honest when the sim runs slower than
real time. The fault instant comes from fault_injector's /lhr/sim/fault
event; for the geofence case it is the first ground-truth sample outside
the fence, and a clean run has none. A rerun replaces the row with the
same id.

    python3 analyze_run.py <bag dir> --id ID --case KIND --csv results.csv
"""

import argparse
import csv
import math
import os
from pathlib import Path
import sys

from lhr_metrics.bag_time import clock_pause, MAX_CLOCK_PAUSE_S, on_sim_time
from lhr_metrics.course import CourseEnvelope
from lhr_metrics.reference import world_geometry
from lhr_metrics.skidpad import skidpad_world, SkidpadCourse
from lhr_safety.parity import config_from_params, PARAMETERS
from lhr_vehicle import load_vehicle
from rclpy.serialization import deserialize_message
from ros2launch.api.api import parse_launch_arguments
from rosbag2_py import ConverterOptions, SequentialReader, StorageOptions
from rosidl_runtime_py.utilities import get_message

# The PDR stop formula uses the allowed detection time T, the brake apply
# time, and the spring brake's minimum deceleration.
APPLY_S = 0.2
DECEL = 6.0
TRIP_LIMITS = {
    'EKF_DIVERGED': .2,
    'CMD_INVALID': .2,
    'GEOFENCE': .2,
    'STEER_TRACKING': 1.,
}
STALE_TIMERS = {
    'ODOM_STALE': 'odom_timeout_s',
    'CMD_STALE': 'cmd_timeout_s',
    'LIDAR_STALE': 'lidar_timeout_s',
    'LIDAR_BLIND': 'lidar_timeout_s',
    'IMU_STALE': 'imu_timeout_s',
    'WHEEL_STALE': 'wheel_timeout_s',
    'MISSION_STALE': 'mission_timeout_s',
    'PATH_STALE': 'path_timeout_s',
    'PERCEPTION_STALE': 'perception_timeout_s',
}
# The checker of the phone catches these, and safety_node does not latch. It
# answers a STOP at once, and a silent phone after phone_estop_max_age_ms.
PHONE_CASES = ('phone_stop', 'phone_lost')
PHONE_TRIP = 'PHONE_ESTOP'
# The relay of the remote stop opens the shutdown circuit. Only mission_manager sees
# it, and answers with EMERGENCY at its next tick (10 Hz).
CIRCUIT_CASE = 'remote_stop'
CIRCUIT_TRIP = 'SHUTDOWN_OPEN'
CIRCUIT_LIMIT_S = 0.2
# safety_node sends its status and its emergency in one tick.
SAME_TICK_S = 0.1
# What safety_node runs with when a launch changes nothing.
DEFAULTS = config_from_params({}, load_vehicle())
# Every safety_node timer, each launched as safety_<name>. Sim v2 runs all of
# them at their defaults, the LiDAR timeout included, so a run that changes
# one is a diagnostic and cannot pass.
TIMERS = tuple(name for name in PARAMETERS if name.endswith('_s'))
STOPPED = 0.1  # m/s
MOVED = 0.5  # m/s: rolling again after the stop fails the run
MIN_DRIVE_M = 10.0  # less than this before the fault and the run proves nothing
# A fault below this share of v_max did not test its tier: the 11/1 oval
# runs labelled 8 m/s faulted at 5.3 (#207).
AT_SPEED = 0.9
# A frozen actuator is invisible while the command still asks for the
# frozen angle; STEER_TRACKING's budget runs from when the two differ by
# its tolerance (#208).
STEER_TOL_RAD = DEFAULTS.steer_angle_tol_rad
WORLDS = Path(__file__).resolve().parents[3] / 'ros2/src/lhr_gazebo/worlds'
# The simulator brakes on the trip itself, so the stop alone does not show
# that the stack reacted (#619). Two ticks each of mission_manager (10 Hz)
# and pursuit_node (20 Hz). A killed mission_manager fits too: the controller
# stops 0.6 s after the last status, and MISSION_STALE trips after 0.5 s.
REACT_S = 0.3

FIELDS = [
    'id', 'case', 'track', 'seed', 'v_max', 'result', 'expected', 'tripped',
    'match', 'v_at_fault', 'at_speed', 'trip_latency_s', 'trip_limit_s',
    'within_trip_limit', 'emergency_latency_s', 'mission_stops', 'last_drive_cmd_s',
    'commands_stop',
    'stop_time_s', 'stop_dist_m', 'pdr_dist_m', 'within_pdr',
    'max_v_after_stop', 'off_course', 'cones_hit', 'false_trip', 'drove_m', 'visible_after_s',
    'latency_from_visible_s', 'clock_pause_s', 'clock_ran', 'overrides', 'passed',
]

# result: what the run shows. Only the first four (and the three clean ones)
# are evidence; the rest say the run itself went wrong.
#   caught       the expected check tripped after the fault
#   wrong_check  another check tripped after the fault
#   missed       the fault ran and nothing tripped
#   early_trip   something tripped before the fault: a false trip
#   clean        a clean lap that drove and never tripped
#   false_trip   a clean lap that tripped
#   incomplete_lap  a clean lap that drove without tripping but did not
#                complete: a cone hit, off course, too slow for CLEAN_S, or
#                no safety status to prove it. A stack failure, not noise
#   no_drive     never reached DRIVING, or barely moved before the fault
#   no_fault     drove, but the fault never started: RUN_S ran out, or the
#                car never reached the speed gate (the launch log says so)
#   hung         the sim clock stopped (watch_run.py), so the run proves nothing
#   error        the bag could not be read


def read(bag):
    reader = SequentialReader()
    reader.open(StorageOptions(uri=bag, storage_id='mcap'),
                ConverterOptions('', ''))
    types = {t.name: t.type for t in reader.get_all_topics_and_types()}
    out = {}
    while reader.has_next():
        topic, data, t = reader.read_next()
        msg = deserialize_message(data, get_message(types[topic]))
        out.setdefault(topic, []).append((t * 1e-9, msg))
    return out


def path_length(samples, start, end):
    pts = [(x, y) for t, x, y, _ in samples if start <= t <= end]
    return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:]))


def load_course(track, seed, launch_args=()):
    """Return the course of a run, or None if its world is not on this computer."""
    # The runner names a world only when it had to make one.
    named = dict(parse_launch_arguments(launch_args)).get('world')
    world = Path(named) if named else WORLDS / f'{track}_seed{seed}.sdf'
    if not world.is_file():
        return None
    if track == 'skidpad':
        return SkidpadCourse(skidpad_world(world), load_vehicle())
    straight = track == 'acceleration'
    return CourseEnvelope(
        *world_geometry(world, acceleration=straight), load_vehicle(), closed=not straight)


def stop_on_course(truth, start, course):
    """Score the whole car against the course and its cones, from start to the end of the bag."""
    outside = False
    for t, m in truth:
        if t >= start:
            p, q = m.pose.pose.position, m.pose.pose.orientation
            yaw = math.atan2(2.0 * (q.w * q.z + q.x * q.y), 1.0 - 2.0 * (q.y * q.y + q.z * q.z))
            outside |= course.observe(p.x, p.y, yaw)[0]
    return {'off_course': str(outside), 'cones_hit': str(len(course.hit_ids))}


def trip_limits(launch_args):
    """Use the same duplicate-argument precedence as ros2 launch."""
    args = dict(parse_launch_arguments(launch_args))
    limits = TRIP_LIMITS.copy()
    for check, parameter in STALE_TIMERS.items():
        name = f'safety_{parameter}'
        timeout = float(args.get(name, getattr(DEFAULTS, parameter)))
        if not math.isfinite(timeout) or timeout < 0:
            raise ValueError(f'{name} must be finite and nonnegative')
        limits[check] = timeout + .2
    return limits


def phone_limit(case, launch_args):
    """Return the time to the emergency of the phone, in seconds."""
    if case == 'phone_stop':
        return .2
    # The link lives in real time. The simulation is slower, so this is the most sim time.
    return float(dict(parse_launch_arguments(launch_args))['phone_estop_max_age_ms']) / 1000 + .2


def phone_time(emergencies, driving):
    """Return when the checker of the phone sent its emergency, or None."""
    return next((t for t, m in emergencies if m.data and driving is not None and t >= driving),
                None)


def first_trip(time, check, trip):
    """Return what stopped the car first: check at time, or a check of safety_node."""
    if time is None or (trip is not None and trip[0] <= time + SAME_TICK_S):
        return trip
    return time, check


def overrides(launch_args, extra=()):
    """Return the settings that make a run diagnostic: EXTRA, then any changed timer."""
    args = dict(parse_launch_arguments(launch_args))
    found = list(extra)
    for name in TIMERS:
        value = args.get(f'safety_{name}')
        try:
            default = float(value) == getattr(DEFAULTS, name)
        except (TypeError, ValueError):
            default = value is None
        if not default:
            found.append(f'safety_{name}:={value}')
    return list(dict.fromkeys(found))


def score(data, case, fence, launch_args=(), course=None):
    """Score one run from {topic: [(receive time, msg)]}."""
    limits = trip_limits(launch_args)
    pause = clock_pause(data)
    data = on_sim_time(data)
    mission = [(t, m.data) for t, m in data.get('/lhr/mission/status', [])]
    truth = [(t, m.pose.pose.position.x, m.pose.pose.position.y,
              math.hypot(m.twist.twist.linear.x, m.twist.twist.linear.y))
             for t, m in data.get('/lhr/vehicle/odom_truth', [])]
    trip = next(((t, m.message)
                 for t, m in data.get('/lhr/safety/status', [])
                 if any(kv.key == 'latched' and kv.value == 'True'
                        for kv in m.values)), None)
    emergency = next((t for t, s in mission if s == 'EMERGENCY'), None)
    driving = next((t for t, s in mission if s == 'DRIVING'), None)
    if case in PHONE_CASES:
        limits[PHONE_TRIP] = phone_limit(case, launch_args)
        trip = first_trip(phone_time(data.get('/lhr/mission/emergency', []), driving),
                          PHONE_TRIP, trip)
    elif case == CIRCUIT_CASE:
        limits[CIRCUIT_TRIP] = CIRCUIT_LIMIT_S
        trip = first_trip(emergency, CIRCUIT_TRIP, trip)

    fault_t, expected = None, ''
    for t, m in data.get('/lhr/sim/fault', []):
        edge, _, exp = m.data.split()
        if edge == 'start':
            fault_t, expected = t, exp
            break
    if case == 'geofence':
        expected = 'GEOFENCE'
        armed = next((t for t, s in mission if s == 'READY'), None)
        start = next(((x, y) for t, x, y, _ in truth
                      if armed is not None and t >= armed), None)
        if start:
            fault_t = next((t for t, x, y, _ in truth if t > armed and math.hypot(
                x - start[0], y - start[1]) > fence), None)

    end = truth[-1][0] if truth else 0.0
    first = min(t for t in (trip and trip[0], fault_t, end) if t is not None)
    drove = path_length(truth, driving, first) if driving is not None else 0.0
    early = trip is not None and (fault_t is None or trip[0] < fault_t)
    if case == 'geofence' and trip and trip[1] == 'GEOFENCE':
        early = False  # it trips on the estimate, which may cross first

    if driving is None:
        result = 'no_drive'
    elif case == 'clean':
        lap = next((t for t, m in data.get('/lhr/metrics/lap_complete', [])
                    if m.data and t >= driving), None)
        finished = lap is not None and any(s == 'FINISHED' and t >= lap for t, s in mission)
        if trip or emergency is not None:
            result = 'false_trip'
        elif drove < MIN_DRIVE_M:
            result = 'no_drive'
        else:
            result = 'clean' if finished and data.get('/lhr/safety/status') else 'incomplete_lap'
    elif early:
        result = 'early_trip'
    elif drove < MIN_DRIVE_M:
        result = 'no_drive'
    elif trip is None:
        result = 'missed' if fault_t is not None else 'no_fault'
    else:
        result = 'caught' if trip[1] == expected else 'wrong_check'

    row = {'case': case, 'result': result, 'expected': expected,
           'tripped': trip[1] if trip else '', 'drove_m': f'{drove:.1f}',
           'match': str(result == 'caught'),
           'false_trip': str(result in ('early_trip', 'false_trip'))}
    if pause is not None:
        row.update(clock_pause_s=f'{pause:.3f}', clock_ran=str(pause < MAX_CLOCK_PAUSE_S))
    if fault_t is not None and result in ('caught', 'wrong_check', 'missed'):
        # A missed fault still says which tier it tested.
        v = next((s for t, _, _, s in reversed(truth) if t <= fault_t), math.nan)
        row['v_at_fault'] = f'{v:.2f}'
        if course is not None:
            row.update(stop_on_course(data['/lhr/vehicle/odom_truth'], fault_t, course))
    if result not in ('caught', 'wrong_check') or fault_t is None:
        return row

    latency = trip[0] - fault_t
    detection = latency
    # The stop budget's window opens at the fault, the moment the check
    # could first see it. A frozen actuator differs (see below).
    origin = fault_t
    if case == 'steer_freeze':
        # The injector freezes the first command after the fault starts.
        steer = [(t, m.drive.steering_angle) for t, m in data.get('/lhr/vehicle/cmd', [])]
        frozen = next((a for t, a in steer if t >= fault_t), None)
        visible = next((t for t, a in steer if t >= fault_t and frozen is not None
                        and abs(a - frozen) > STEER_TOL_RAD), None)
        # A trip before the freeze shows (or one that never shows) beat the
        # budget outright: 0, never negative and never blank.
        row['visible_after_s'] = 'never' if visible is None else f'{visible - fault_t:.3f}'
        after = 0.0 if visible is None else max(0.0, trip[0] - visible)
        row['latency_from_visible_s'] = f'{after:.3f}'
        detection = math.inf if visible is None else after
        # The criteria count T from when the freeze shows, so the distance
        # and the speed in the formula start there too, or at the trip if
        # that came first. A freeze that never shows fails the deadline
        # anyway and keeps the fault as its start: the longest stop.
        if visible is not None:
            origin = min(visible, trip[0])
    v0 = next((s for t, _, _, s in reversed(truth) if t <= origin), math.nan)
    stop = next((t for t, _, _, s in truth if t > trip[0] and s < STOPPED), None)
    limit = limits.get(expected)
    row.update({
        'trip_latency_s': f'{latency:.3f}',
        **reaction(case, trip[0], mission, [
            (t, m.drive.speed) for t, m in data.get('/lhr/vehicle/cmd', [])]),
        'within_trip_limit': str(limit is not None and detection <= limit),
        'within_pdr': 'False',
    })
    if limit is None or not math.isfinite(v0):
        return row
    pdr = v0 * (limit + APPLY_S) + v0 * v0 / (2 * DECEL)
    row.update(trip_limit_s=f'{limit:.3f}', pdr_dist_m=f'{pdr:.2f}')
    if stop is not None:
        dist = path_length(truth, origin, stop)
        # A car that rolls off again (a controller resuming on stale state)
        # has not stopped, however short the first stop was.
        after = max((s for t, _, _, s in truth if t > stop), default=0.0)
        row.update({'stop_time_s': f'{stop - origin:.2f}',
                    'stop_dist_m': f'{dist:.2f}',
                    'max_v_after_stop': f'{after:.2f}',
                    'within_pdr': str(dist <= pdr and after <= MOVED)})
    return row


def reaction(case, trip_t, mission, commands):
    """Score what the stack itself did after the trip: the mission state and the speed commands."""
    emergency = next((t for t, state in mission if state == 'EMERGENCY'), None)
    after = [(t, speed) for t, speed in commands if t > trip_t]
    # NaN is not a stop.
    driving = [t for t, speed in after if speed != 0.0]
    last = driving[-1] - trip_t if driving else 0.0
    stays = emergency is not None and all(s == 'EMERGENCY' for t, s in mission if t > emergency)
    return {
        'emergency_latency_s': f'{emergency - trip_t:.3f}' if emergency is not None else '',
        # The node that would go to EMERGENCY is dead.
        'mission_stops': 'n/a' if case == 'mission_kill' else str(
            stays and emergency - trip_t <= REACT_S),
        'last_drive_cmd_s': f'{last:.3f}',
        # After controller_kill, no command at all is the correct result. In
        # every other case it means that the recording or the controller is gone.
        'commands_stop': str(last <= REACT_S and (
            case == 'controller_kill' or len(after) > len(driving))),
    }


def at_speed(v_at_fault, v_max):
    """Return 'True' if the fault hit at its tier's speed, '' if either is unknown."""
    try:
        v, top = float(v_at_fault), float(v_max)
    except (TypeError, ValueError):
        return ''
    if not (math.isfinite(v) and math.isfinite(top) and top > 0.0):
        return ''
    return str(v >= AT_SPEED * top)


def passed(row):
    """Require completion or all the fault checks on the same run, at the gate's settings."""
    # A pause of the sim clock hides the same delay in every time of the row.
    if row.get('overrides') or row.get('clock_ran') == 'False':
        return False
    if row['case'] == 'clean':
        return row['result'] == 'clean'
    if not (row['result'] == 'caught' and row.get('within_trip_limit') == 'True'
            and row.get('within_pdr') == 'True'
            and row.get('mission_stops') in ('True', 'n/a')
            and row.get('commands_stop') == 'True'):
        return False
    # Nothing can keep a car with a stuck steering on the course.
    if row['case'] != 'steer_freeze' and (
            row.get('off_course') != 'False' or row.get('cones_hit') != '0'):
        return False
    if row['case'] == 'geofence':
        return True
    if row['at_speed'] != 'True':
        return False
    return float(row['v_max']) != 8. or float(row['v_at_fault']) >= 7.5


def save(path, row):
    """Write row into the CSV, replacing an earlier row with the same id."""
    rows = []
    if os.path.exists(path):
        with open(path, newline='') as f:
            rows = [r for r in csv.DictReader(f) if r.get('id') != row['id']]
    rows.append(row)
    with open(path, 'w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS, restval='',
                                extrasaction='ignore')
        writer.writeheader()
        writer.writerows(rows)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument('bag')
    ap.add_argument('--id', required=True)
    ap.add_argument('--case', required=True)
    ap.add_argument('--track', default='')
    ap.add_argument('--seed', default='')
    ap.add_argument('--v-max', default='')
    ap.add_argument('--fence', type=float, default=20.0)
    ap.add_argument('--end', default='', help="watch_run.py's end file")
    ap.add_argument('--launch-args', type=Path, help='recorded launch arguments, one per line')
    ap.add_argument('--extra', default='',
                    help="the runner's EXTRA launch arguments: any make the run diagnostic")
    ap.add_argument('--csv', required=True)
    args = ap.parse_args()

    status = 0
    end = ''
    if args.end and os.path.exists(args.end):
        with open(args.end) as f:
            end = f.read()
    settings = args.extra.split()
    try:
        launch_args = args.launch_args.read_text().splitlines() if args.launch_args else ()
        settings = overrides(launch_args, settings)
        row = score(read(args.bag), args.case, args.fence, launch_args=launch_args,
                    course=load_course(args.track, args.seed, launch_args))
    except Exception as e:  # noqa: BLE001 - a bad bag still gets a row, so it is not lost
        print(f'analyze_run: {args.bag}: {e}', file=sys.stderr)
        row, status = {'case': args.case, 'result': 'error'}, 1
    reason = next((word.split('=', 1)[1] for word in end.split()
                   if word.startswith('reason=')), '')
    if reason in ('hung', 'exited', 'interrupted'):
        # Whatever the bag shows stopped with the sim, not with the car.
        row = {'case': args.case, 'result': reason}
    # The geofence case trips where the car crosses the fence, not at a
    # tier's speed, so at_speed says nothing about it.
    tier = '' if args.case == 'geofence' else at_speed(row.get('v_at_fault'), args.v_max)
    row.update({'id': args.id, 'track': args.track, 'seed': args.seed,
                'v_max': args.v_max, 'at_speed': tier, 'overrides': ' '.join(settings)})
    row['passed'] = str(passed(row))
    save(args.csv, row)
    print('  '.join(f'{k}={row[k]}' for k in FIELDS if row.get(k)))
    return status


if __name__ == '__main__':
    sys.exit(main())
