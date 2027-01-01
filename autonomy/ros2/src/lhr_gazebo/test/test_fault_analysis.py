"""The fault tools' scoring: whether a run tested its tier's speed (#207)."""

import csv
import importlib.util
import math
from pathlib import Path
import sys
from types import SimpleNamespace as NS

from lhr_metrics.course import CourseEnvelope
from lhr_metrics.reference import world_centerline
from lhr_vehicle import load_vehicle
import pytest

TOOLS = Path(__file__).parents[4] / 'testing/tools/fault_injection'


def _load(name):
    spec = importlib.util.spec_from_file_location(f'fault_{name}', TOOLS / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


analyze = _load('analyze_run')
summarize = _load('summarize')


@pytest.mark.parametrize('v, v_max, expected', [
    ('7.70', '8', 'True'),
    ('7.25', '8', 'True'),   # just over 90%
    ('7.15', '8', 'False'),  # just under
    ('5.30', '8', 'False'),  # the 11/1 oval runs labelled 8 m/s
    ('3.01', '3', 'True'),
    ('nan', '8', ''),        # no ground truth before the fault
    ('', '8', ''),
    ('5.0', '', ''),
    ('5.0', '0', ''),
])
def test_at_speed(v, v_max, expected):
    assert analyze.at_speed(v, v_max) == expected


def test_analysis_records_at_speed_against_the_runs_tier(tmp_path, monkeypatch):
    """The same fault speed passes the 5 m/s tier and fails the 8 m/s one."""
    out = tmp_path / 'results.csv'
    monkeypatch.setattr(analyze, 'read', lambda bag: {})
    monkeypatch.setattr(analyze, 'score', lambda data, case, fence, launch_args, course: {
        'case': case, 'result': 'caught', 'expected': 'ODOM_STALE',
        'tripped': 'ODOM_STALE', 'v_at_fault': '5.30'})
    for run_id, v_max in (('ekf_kill_v5_r1', '5'), ('ekf_kill_v8_r1', '8')):
        monkeypatch.setattr(sys, 'argv', [
            'analyze_run.py', str(tmp_path / 'bag'), '--id', run_id,
            '--case', 'ekf_kill', '--v-max', v_max, '--csv', str(out)])
        assert analyze.main() == 0
    with out.open(newline='') as f:
        rows = {r['id']: r for r in csv.DictReader(f)}
    assert rows['ekf_kill_v5_r1']['at_speed'] == 'True'
    assert rows['ekf_kill_v8_r1']['at_speed'] == 'False'


def test_geofence_is_not_scored_against_its_tier(tmp_path, monkeypatch):
    """It trips where the car crosses the fence, so the summary must not call it slow."""
    out = tmp_path / 'results.csv'
    monkeypatch.setattr(analyze, 'read', lambda bag: {})
    monkeypatch.setattr(analyze, 'score', lambda data, case, fence, launch_args, course: {
        'case': case, 'result': 'caught', 'expected': 'GEOFENCE',
        'tripped': 'GEOFENCE', 'v_at_fault': '6.18'})
    monkeypatch.setattr(sys, 'argv', [
        'analyze_run.py', str(tmp_path / 'bag'), '--id', 'geofence_v8_r1',
        '--case', 'geofence', '--v-max', '8', '--csv', str(out)])
    assert analyze.main() == 0
    with out.open(newline='') as f:
        (row,) = csv.DictReader(f)
    assert row['v_at_fault'] == '6.18'
    assert row['at_speed'] == ''


def _odom(x, v, y=0.0, yaw=0.0):
    return NS(pose=NS(pose=NS(position=NS(x=x, y=y), orientation=NS(
                  x=0.0, y=0.0, z=math.sin(yaw / 2), w=math.cos(yaw / 2)))),
              twist=NS(twist=NS(linear=NS(x=v, y=0.0))))


def _cmd(speed, steering_angle=0.):
    return NS(drive=NS(speed=speed, steering_angle=steering_angle))


@pytest.mark.parametrize(('latency', 'distance', 'within_time', 'within_pdr'), [
    (.05, 4., 'True', 'True'),
    (.46, 4., 'False', 'True'),
    (.05, 6., 'True', 'False'),
])
def test_fault_scores_deadline_and_stop_distance_independently(
        latency, distance, within_time, within_pdr):
    data = {
        '/lhr/mission/status': [(1., NS(data='DRIVING'))],
        '/lhr/vehicle/odom_truth': [
            (1., _odom(0., 5.)), (5., _odom(20., 5.)),
            (6., _odom(20.+distance, 0.)), (7., _odom(20.+distance, 0.))],
        '/lhr/sim/fault': [(5., NS(data='start ekf_kill ODOM_STALE'))],
        '/lhr/safety/status': [(5.+latency, NS(
            message='ODOM_STALE', values=[NS(key='latched', value='True')]))],
    }
    row = analyze.score(data, 'ekf_kill', 20.)
    assert row['trip_limit_s'] == '0.450'
    assert row['within_trip_limit'] == within_time
    assert row['pdr_dist_m'] == '5.33'
    assert row['within_pdr'] == within_pdr


def _phone_run(case, emergency_t, safety=()):
    """Drive at 5 m/s to the fault at 5 s, and stop in 2.5 m."""
    commands = [(5. + i * .05, _cmd(5.)) for i in range(4)] + [(6., _cmd(0.)), (6.9, _cmd(0.))]
    data = {
        '/lhr/mission/status': [
            (1., NS(data='READY')), (2., NS(data='DRIVING')),
            (emergency_t + .05, NS(data='EMERGENCY')), (7., NS(data='EMERGENCY'))],
        # The checker sends an emergency until the phone arms the car.
        '/lhr/mission/emergency': [(.5, NS(data=True)), (emergency_t, NS(data=True))],
        '/lhr/vehicle/odom_truth': [
            (2., _odom(0., 5.)), (5., _odom(15., 5.)),
            (6.5, _odom(17.5, 0.)), (7., _odom(17.5, 0.))],
        '/lhr/vehicle/cmd': commands,
        '/lhr/sim/fault': [(5., NS(data=f'start {case} PHONE_ESTOP'))],
        '/lhr/safety/status': [(t, NS(
            message=name, values=[NS(key='latched', value='True')])) for t, name in safety],
    }
    return analyze.score(data, case, 20., launch_args=('phone_estop_max_age_ms:=1000',))


@pytest.mark.parametrize(('case', 'emergency_t', 'within', 'limit'), [
    ('phone_stop', 5.1, 'True', '0.200'), ('phone_stop', 5.3, 'False', '0.200'),
    ('phone_lost', 5.3, 'True', '1.200'), ('phone_lost', 6.3, 'False', '1.200')])
def test_the_phone_stops_the_car_without_a_trip_of_safety_node(case, emergency_t, within, limit):
    row = _phone_run(case, emergency_t)
    assert (row['result'], row['tripped']) == ('caught', 'PHONE_ESTOP')
    assert (row['within_trip_limit'], row['trip_limit_s']) == (within, limit)
    assert row['trip_latency_s'] == f'{emergency_t - 5.:.3f}'
    assert row['mission_stops'] == row['commands_stop'] == 'True'


@pytest.mark.parametrize(('emergency_t', 'safety', 'result', 'tripped'), [
    # safety_node sends the same emergency, but it latches in that tick.
    (5.1, [(5.12, 'ODOM_STALE')], 'wrong_check', 'ODOM_STALE'),
    (5.1, [(5.6, 'CMD_STALE')], 'caught', 'PHONE_ESTOP'),
    (4., [], 'early_trip', 'PHONE_ESTOP')])
def test_only_the_phone_counts_as_the_phone(emergency_t, safety, result, tripped):
    row = _phone_run('phone_stop', emergency_t, safety)
    assert (row['result'], row['tripped']) == (result, tripped)


def test_a_phone_that_stops_nothing_is_missed():
    # The last emergency is from before the car was armed.
    assert _phone_run('phone_lost', 1.5)['result'] == 'missed'


def _circuit_run(emergency_t, safety=(), end='EMERGENCY'):
    """Drive at 5 m/s until the relay opens at 5 s. Only the mission says so."""
    data = {
        '/lhr/mission/status': [
            (1., NS(data='READY')), (2., NS(data='DRIVING')), (7., NS(data=end))],
        '/lhr/vehicle/odom_truth': [
            (2., _odom(0., 5.)), (5., _odom(15., 5.)),
            (6.5, _odom(17.5, 0.)), (7., _odom(17.5, 0.))],
        '/lhr/vehicle/cmd': [(5., _cmd(5.)), (5.1, _cmd(5.)), (6., _cmd(0.)), (6.9, _cmd(0.))],
        '/lhr/sim/fault': [(5., NS(data='start remote_stop SHUTDOWN_OPEN'))],
        '/lhr/safety/status': [(t, NS(
            message=name, values=[NS(key='latched', value='True')])) for t, name in safety],
    }
    if emergency_t is not None:
        data['/lhr/mission/status'].insert(2, (emergency_t, NS(data='EMERGENCY')))
    return analyze.score(data, 'remote_stop', 20.)


@pytest.mark.parametrize(('emergency_t', 'within'), [(5.1, 'True'), (5.3, 'False')])
def test_the_mission_catches_an_open_shutdown_circuit(emergency_t, within):
    row = _circuit_run(emergency_t)
    assert (row['result'], row['tripped']) == ('caught', 'SHUTDOWN_OPEN')
    assert (row['within_trip_limit'], row['trip_limit_s']) == (within, '0.200')
    assert row['trip_latency_s'] == f'{emergency_t - 5.:.3f}'
    assert (row['within_pdr'], row['mission_stops'], row['commands_stop']) == ('True',) * 3


def test_only_the_open_circuit_counts_as_the_open_circuit():
    # The plant brakes, and a check of safety_node sees a slow car first.
    row = _circuit_run(5.5, [(5.4, 'EKF_DIVERGED')])
    assert (row['result'], row['tripped']) == ('wrong_check', 'EKF_DIVERGED')
    # The brake holds the car while the relay is open, and the mission does not know why.
    assert _circuit_run(None, end='DRIVING')['result'] == 'missed'


def test_a_car_that_leaves_the_emergency_when_the_relay_closes_fails():
    assert _circuit_run(5.1, end='DRIVING')['mission_stops'] == 'False'


@pytest.mark.parametrize(('timeout', 'limit', 'within_time', 'allowance'), [
    ('0.1', '0.300', 'False', '4.58'),
    ('1.5', '1.700', 'True', '11.58'),
])
def test_analysis_uses_recorded_timeout_override(
        tmp_path, monkeypatch, timeout, limit, within_time, allowance):
    """A changed timer is scored as launched, and the run cannot pass: no exception."""
    launch_args = tmp_path / 'launch-args.txt'
    launch_args.write_text(f'safety_lidar_timeout_s:=0.3\nsafety_lidar_timeout_s:={timeout}\n')
    data = {
        '/lhr/mission/status': [(1., NS(data='DRIVING'))],
        '/lhr/vehicle/odom_truth': [
            (1., _odom(0., 5.)), (5., _odom(20., 5.)),
            (6., _odom(24., 0.)), (7., _odom(24., 0.))],
        '/lhr/sim/fault': [(5., NS(data='start lidar_drop LIDAR_STALE'))],
        '/lhr/safety/status': [(5.4, NS(
            message='LIDAR_STALE', values=[NS(key='latched', value='True')]))],
    }
    out = tmp_path / 'results.csv'
    monkeypatch.setattr(analyze, 'read', lambda bag: data)
    monkeypatch.setattr(sys, 'argv', [
        'analyze_run.py', str(tmp_path / 'bag'), '--id', 'lidar_drop_v5_r1',
        '--case', 'lidar_drop', '--v-max', '5', '--csv', str(out),
        '--launch-args', str(launch_args)])
    assert analyze.main() == 0
    with out.open(newline='') as stream:
        (row,) = csv.DictReader(stream)
    assert row['trip_limit_s'] == limit
    assert row['within_trip_limit'] == within_time
    assert row['pdr_dist_m'] == allowance
    assert row['overrides'] == f'safety_lidar_timeout_s:={timeout}'
    assert row['passed'] == 'False'


@pytest.mark.parametrize(('check', 'argument', 'default'), [
    ('LIDAR_BLIND', 'safety_lidar_timeout_s', 0.3),
    ('PATH_STALE', 'safety_path_timeout_s', 0.6),
])
def test_the_silent_failures_have_a_deadline_from_their_timeout(check, argument, default):
    assert analyze.trip_limits([])[check] == pytest.approx(default + 0.2)
    assert analyze.trip_limits([f'{argument}:=1.0'])[check] == pytest.approx(1.2)


def _lidar_drop():
    """Return a LiDAR dropout at 5 s that trips at 5.4 s and meets every check."""
    return {
        '/lhr/mission/status': [(1., NS(data='DRIVING')), (5.3, NS(data='DRIVING')),
                                (5.5, NS(data='EMERGENCY')), (7., NS(data='EMERGENCY'))],
        '/lhr/vehicle/cmd': [(5.3, _cmd(5.)), (5.5, _cmd(5.)), (5.55, _cmd(0.)), (7., _cmd(0.))],
        '/lhr/vehicle/odom_truth': [
            (1., _odom(0., 5.)), (5., _odom(20., 5.)),
            (6., _odom(24., 0.)), (7., _odom(24., 0.))],
        '/lhr/sim/fault': [(5., NS(data='start lidar_drop LIDAR_STALE'))],
        '/lhr/safety/status': [(5.4, NS(
            message='LIDAR_STALE', values=[NS(key='latched', value='True')]))],
    }


def _straight():
    """Return a course 4 m wide along +x, with one cone at its left edge."""
    left, right = ([(x, y) for x in (-10., 1000.)] for y in (2., -2.))
    return CourseEnvelope(left, right, [('cone_blue_0', 24., 2., 0., 'blue')],
                          load_vehicle(), closed=False)


def _lidar_drop_run(tmp_path, monkeypatch, args, extra):
    """Score that run with these launch settings."""
    launch_args = tmp_path / 'launch-args.txt'
    launch_args.write_text(''.join(f'{arg}\n' for arg in args))
    out = tmp_path / 'results.csv'
    monkeypatch.setattr(analyze, 'read', lambda bag: _lidar_drop())
    monkeypatch.setattr(analyze, 'load_course', lambda track, seed, launch_args: _straight())
    monkeypatch.setattr(sys, 'argv', [
        'analyze_run.py', str(tmp_path / 'bag'), '--id', 'lidar_drop_v5_r1',
        '--case', 'lidar_drop', '--v-max', '5', '--csv', str(out),
        '--launch-args', str(launch_args), f'--extra={extra}'])
    assert analyze.main() == 0
    with out.open(newline='') as stream:
        (row,) = csv.DictReader(stream)
    return row


@pytest.mark.parametrize(('args', 'extra', 'overrides'), [
    # Default values, however they are spelled, are the gate's settings.
    ([], '', ''),
    (['safety_lidar_timeout_s:=0.30', 'safety_mission_timeout_s:=0.5'], '', ''),
    (['safety_geofence_radius_m:=20'], '', ''),
    # EXTRA is a run's own setting even when it changes no timer.
    ([], 'a_lat_max:=2.0', 'a_lat_max:=2.0'),
    (['safety_lidar_timeout_s:=1.5'], 'safety_lidar_timeout_s:=1.5',
     'safety_lidar_timeout_s:=1.5'),
    (['safety_mission_timeout_s:=1.0'], '', 'safety_mission_timeout_s:=1.0'),
    (['safety_steer_window_s:=2'], '', 'safety_steer_window_s:=2'),
    # Stricter is still a run's own setting.
    (['safety_wheel_timeout_s:=0.1'], '', 'safety_wheel_timeout_s:=0.1'),
])
def test_only_default_settings_can_pass(tmp_path, monkeypatch, args, extra, overrides):
    row = _lidar_drop_run(tmp_path, monkeypatch, args, extra)
    assert row['result'] == 'caught' and row['within_pdr'] == 'True'
    assert row['overrides'] == overrides
    assert row['passed'] == str(not overrides)


@pytest.mark.parametrize(('stop', 'off_course', 'cones_hit'), [
    ((24., 0., 0.), 'False', '0'),
    ((24., 1.5, 0.), 'True', '1'),    # the left wheels are over the line, on the cone
    ((21., -1.5, 0.), 'True', '0'),   # over the other line, where no cone stands
    ((24., 0., 1.57), 'True', '1'),   # across the course: the heading counts too
])
def test_the_car_must_stop_on_the_course(stop, off_course, cones_hit):
    """A stop can be short enough and still end next to the course (#606, #619)."""
    x, y, yaw = stop
    data = _lidar_drop()
    data['/lhr/vehicle/odom_truth'][-2:] = [(t, _odom(x, 0., y, yaw)) for t in (6., 7.)]
    row = analyze.score(data, 'lidar_drop', 20., course=_straight())
    assert row['within_pdr'] == 'True'
    assert (row['off_course'], row['cones_hit']) == (off_course, cones_hit)


def test_only_the_drive_after_the_fault_is_scored_against_the_course():
    data = _lidar_drop()
    data['/lhr/vehicle/odom_truth'][0] = (1., _odom(0., 5., y=5.))
    row = analyze.score(data, 'lidar_drop', 20., course=_straight())
    assert (row['off_course'], row['cones_hit']) == ('False', '0')


def test_a_run_without_its_world_shows_nothing_about_the_course():
    row = analyze.score(_lidar_drop(), 'lidar_drop', 20., course=None)
    assert row['result'] == 'caught'
    assert 'off_course' not in row and 'cones_hit' not in row


def test_the_course_comes_from_the_world_of_the_run(tmp_path):
    line = world_centerline(analyze.WORLDS / 'oval_seed1.sdf')
    # Along the line of the committed oval, and then 3 m to the side of it.
    poses = [(*a, math.atan2(b[1] - a[1], b[0] - a[0])) for a, b in zip(line, line[1:])]
    for side, off_course in ((0., 'False'), (3., 'True')):
        truth = [(float(i), _odom(x - side * math.sin(yaw), 5., y + side * math.cos(yaw), yaw))
                 for i, (x, y, yaw) in enumerate(poses)]
        course = analyze.load_course('oval', '1')
        assert analyze.stop_on_course(truth, 0., course)['off_course'] == off_course
    assert analyze.load_course('oval', '99') is None
    assert analyze.load_course('', '') is None
    # The runner names the world that it generated for the run. The last one counts.
    named = [f'world:={tmp_path / "no.sdf"}', f'world:={analyze.WORLDS / "autocross_seed2.sdf"}']
    generated = analyze.load_course('autocross', '99', named)
    assert generated.sha256 == analyze.load_course('autocross', '2').sha256
    assert analyze.load_course('oval', '1', named[:1]) is None


@pytest.mark.parametrize(('track', 'on', 'off'), [
    ('skidpad', (0., -13., math.pi / 2), (0., -13., 0.)),
    ('acceleration', (20., 0., 0.), (20., 2.5, 0.)),
])
def test_each_committed_kind_of_course_can_be_scored(track, on, off):
    for (x, y, yaw), off_course in ((on, 'False'), (off, 'True')):
        course = analyze.load_course(track, '1')
        truth = [(1., _odom(x, 0., y, yaw))]
        assert analyze.stop_on_course(truth, 0., course)['off_course'] == off_course


def _clock(pause):
    """Return a /clock from 0 s to 8 s that stops at the fault, at 5 s, for pause seconds."""
    return [(t, NS(clock=NS(sec=int(t), nanosec=round(t % 1. * 1e9))))
            for t in (i / 100 for i in range(801)) if not 5. < t < 5. + pause]


@pytest.mark.parametrize(('pause', 'ran'), [(.17, True), (.99, True), (1., False), (2., False)])
def test_a_run_fails_when_the_clock_of_the_simulation_stops(pause, ran):
    """Every latency is in sim time, so no other field shows the pause (#715)."""
    data = _lidar_drop()
    expected = {**analyze.score(data, 'lidar_drop', 20., course=_straight()),
                'clock_pause_s': f'{pause:.3f}', 'clock_ran': str(ran)}
    data['/clock'] = _clock(pause)
    row = analyze.score(data, 'lidar_drop', 20., course=_straight())
    assert row == expected
    row.update(at_speed='True', v_max='5')
    assert analyze.passed(row) is ran


@pytest.mark.parametrize('ran', ['True', 'False'])
def test_a_clean_lap_needs_a_clock_that_runs(ran):
    row = {'case': 'clean', 'result': 'clean', 'clock_ran': ran}
    assert analyze.passed(row) is (ran == 'True')


def test_summary_names_the_runs_whose_clock_stopped(tmp_path, monkeypatch, capsys):
    common = {'case': 'imu_drop', 'v_max': '5', 'result': 'caught'}
    rows = [{**common, 'id': 'imu_drop_v5_r1', 'clock_pause_s': '0.090', 'clock_ran': 'True'},
            {**common, 'id': 'imu_drop_v5_r2', 'clock_pause_s': '2.004', 'clock_ran': 'False'},
            {'id': 'clean_s1', 'case': 'clean', 'v_max': '5', 'result': 'clean',
             'clock_pause_s': '1.020', 'clock_ran': 'False'}]
    _, out = _summary(tmp_path, monkeypatch, capsys, rows)
    assert out.split('clock stopped for 1 s or more, so these runs fail: ')[1].splitlines()[0] == (
        'imu_drop_v5_r2 (2.004 s), clean_s1 (1.020 s)')
    _, out = _summary(tmp_path, monkeypatch, capsys, rows[:1])
    assert 'clock stopped' not in out


DRIVING, EMERGENCY, FINISHED = (NS(data=s) for s in ('DRIVING', 'EMERGENCY', 'FINISHED'))


@pytest.mark.parametrize(('status', 'mission_stops', 'latency'), [
    ([(5.5, EMERGENCY)], 'True', '0.100'),
    ([(5.7, EMERGENCY)], 'True', '0.300'),
    ([(5.71, EMERGENCY)], 'False', '0.310'),
    ([], 'False', ''),
    # An emergency ends only with a reset, and nobody sends one here.
    ([(5.5, EMERGENCY), (6., DRIVING), (7., EMERGENCY)], 'False', '0.100'),
    ([(5.5, FINISHED)], 'False', ''),
])
def test_the_mission_must_go_to_emergency_and_stay_there(status, mission_stops, latency):
    """The simulator brakes on the trip alone, so the stop does not show this (#619)."""
    data = _lidar_drop()
    data['/lhr/mission/status'] = [(1., DRIVING), (5.3, DRIVING), *status]
    row = analyze.score(data, 'lidar_drop', 20., course=_straight())
    assert (row['within_pdr'], row['commands_stop']) == ('True', 'True')
    assert (row['mission_stops'], row['emergency_latency_s']) == (mission_stops, latency)
    row.update(at_speed='True', v_max='5')
    assert analyze.passed(row) is (mission_stops == 'True')


@pytest.mark.parametrize(('commands', 'commands_stop', 'last'), [
    ([(5.7, 5.), (5.75, 0.), (7., 0.)], 'True', '0.300'),
    ([(5.71, 5.), (5.75, 0.), (7., 0.)], 'False', '0.310'),
    ([(5.45, 0.), (7., 0.)], 'True', '0.000'),
    ([(5.45, 0.), (7., 0.1)], 'False', '1.600'),
    ([(5.45, 0.), (7., float('nan'))], 'False', '1.600'),
    # Silence is not a stop command: the recording or the controller is gone.
    ([], 'False', '0.000'),
    ([(5.45, 5.)], 'False', '0.050'),
])
def test_the_controller_must_command_speed_0_and_keep_it(commands, commands_stop, last):
    data = _lidar_drop()
    data['/lhr/vehicle/cmd'] = [(5.3, _cmd(5.))] + [(t, _cmd(v)) for t, v in commands]
    row = analyze.score(data, 'lidar_drop', 20., course=_straight())
    assert (row['within_pdr'], row['mission_stops']) == ('True', 'True')
    assert (row['commands_stop'], row['last_drive_cmd_s']) == (commands_stop, last)
    row.update(at_speed='True', v_max='5')
    assert analyze.passed(row) is (commands_stop == 'True')


@pytest.mark.parametrize(('commands', 'commands_stop'), [
    ([], 'True'), ([(5.45, _cmd(5.))], 'True'), ([(6., _cmd(5.))], 'False')])
def test_a_killed_controller_sends_nothing(commands, commands_stop):
    data = _lidar_drop()
    data['/lhr/vehicle/cmd'] = [(4.9, _cmd(5.)), *commands]
    data['/lhr/sim/fault'] = [(5., NS(data='start controller_kill CMD_STALE'))]
    data['/lhr/safety/status'][0][1].message = 'CMD_STALE'
    assert analyze.score(data, 'controller_kill', 20.)['commands_stop'] == commands_stop


def test_summary_names_the_runs_without_a_reaction(tmp_path, monkeypatch, capsys):
    common = {'case': 'imu_drop', 'v_max': '5', 'result': 'caught', 'expected': 'IMU_STALE',
              'tripped': 'IMU_STALE', 'within_pdr': 'True', 'within_trip_limit': 'True'}
    good = {'mission_stops': 'True', 'commands_stop': 'True', 'off_course': 'False',
            'cones_hit': '0'}
    rows = [{**common, **good, 'id': 'imu_drop_v5_r1', 'passed': 'True'},
            {**common, **good, 'id': 'imu_drop_v5_r2', 'mission_stops': 'False'},
            {**common, 'id': 'imu_drop_v5_r3', 'mission_stops': 'False', 'commands_stop': 'False'},
            {**common, **good, 'id': 'mission_kill_v5_r1', 'case': 'mission_kill',
             'mission_stops': 'n/a', 'passed': 'True'},
            {**common, 'id': 'ekf_kill_v5_r1', 'case': 'ekf_kill'}]
    code, out = _summary(tmp_path, monkeypatch, capsys, rows)
    assert code == 1
    ends = {line.split('`')[1]: line.split('|')[-3].strip()
            for line in out.splitlines() if line.startswith('| `')}
    # The last campaign is from before the scorer had these columns.
    assert ends == {'imu_drop': '1/3', 'mission_kill': '1/1', 'ekf_kill': '-'}
    assert out.split('did not react to the trip: ')[1].splitlines()[0] == (
        'imu_drop_v5_r2 (no lasting EMERGENCY), '
        'imu_drop_v5_r3 (no lasting EMERGENCY and speed command not 0)')


def test_summary_names_the_runs_that_left_the_course(tmp_path, monkeypatch, capsys):
    common = {'case': 'imu_drop', 'v_max': '8', 'result': 'caught', 'within_pdr': 'True'}
    rows = [{**common, 'id': 'imu_drop_v8_r1', 'off_course': 'False', 'cones_hit': '0'},
            {**common, 'id': 'imu_drop_v8_r2', 'off_course': 'True', 'cones_hit': '0'},
            {**common, 'id': 'imu_drop_v8_r3', 'off_course': 'True', 'cones_hit': '2'},
            {**common, 'id': 'ekf_kill_v8_r1', 'case': 'ekf_kill'}]
    _, out = _summary(tmp_path, monkeypatch, capsys, rows)
    ends = {line.split('`')[1]: line.split('|')[-2].strip()
            for line in out.splitlines() if line.startswith('| `')}
    # The last campaign is from before the scorer had these columns.
    assert ends == {'imu_drop': '1/3', 'ekf_kill': '-'}
    assert out.split('hit a cone after the fault: ')[1].splitlines()[0] == (
        'imu_drop_v8_r2 (off the course), imu_drop_v8_r3 (off the course and cones hit: 2)')


def test_every_safety_timer_is_checked_for_overrides():
    """A timer added to SafetyConfig is covered without editing the list."""
    assert {'lidar_timeout_s', 'odom_timeout_s', 'imu_timeout_s', 'wheel_timeout_s',
            'mission_timeout_s', 'cmd_timeout_s', 'steer_angle_window_s',
            'steer_angle_timeout_s', 'steer_window_s'} <= set(analyze.TIMERS)
    assert set(analyze.STALE_TIMERS.values()) <= set(analyze.TIMERS)
    # A value that is not a number is not the default either.
    assert analyze.overrides(['safety_odom_timeout_s:=abc', 'safety_cmd_timeout_s:=nan']) == [
        'safety_odom_timeout_s:=abc', 'safety_cmd_timeout_s:=nan']


def test_mission_stale_has_a_trip_deadline():
    """mission_kill is scored against its timeout, not failed for having no limit."""
    data = {
        '/lhr/mission/status': [(1., NS(data='DRIVING'))],
        '/lhr/vehicle/odom_truth': [
            (1., _odom(0., 5.)), (5., _odom(20., 5.)),
            (6., _odom(24., 0.)), (7., _odom(24., 0.))],
        '/lhr/sim/fault': [(5., NS(data='start mission_kill MISSION_STALE'))],
        '/lhr/safety/status': [(5.6, NS(
            message='MISSION_STALE', values=[NS(key='latched', value='True')]))],
    }
    row = analyze.score(data, 'mission_kill', 20.)
    assert row['trip_limit_s'] == '0.700'
    assert row['within_trip_limit'] == 'True'
    assert row['within_pdr'] == 'True'


def _mission_kill(brake_at):
    """
    Return an 8 m/s mission_kill run from t=30 that lasts to RUN_S, 60 s after the fault.

    The status stops with the killed node, so no EMERGENCY ever comes, and
    the controller stops on its own 0.6 s after the last status. The
    heartbeat stop ramps the car down at 6 m/s^2 from brake_at, or never.
    """
    def speed(t):
        return 8. if brake_at is None or t <= brake_at else max(0., 8. - 6. * (t - brake_at))

    def position(t):
        if brake_at is None or t <= brake_at:
            return 8. * (t - 1.)
        braking = min(t - brake_at, 8. / 6.)
        return 8. * (brake_at - 1.) + 8. * braking - 3. * braking ** 2

    # Rounded, so the sample at the fault falls on it exactly.
    times = [round(1. + .05 * i, 2) for i in range(round(89. / .05) + 1)]
    return {
        '/lhr/mission/status': [(t, NS(data='DRIVING')) for t in times if t < 30.],
        '/lhr/vehicle/cmd': [(t, _cmd(8. if t <= 30.6 else 0.)) for t in times],
        '/lhr/vehicle/odom_truth': [(t, _odom(position(t), speed(t))) for t in times],
        '/lhr/sim/fault': [(30., NS(data='start mission_kill MISSION_STALE'))],
        '/lhr/safety/status': [(30.52, NS(
            message='MISSION_STALE', values=[NS(key='latched', value='True')]))],
    }


@pytest.mark.parametrize('brake_at, within_pdr', [(30.8, 'True'), (None, 'False')])
def test_a_killed_mission_manager_is_scored_like_the_other_stale_streams(brake_at, within_pdr):
    """No EMERGENCY and a run that goes on to RUN_S still score; only the stop decides."""
    row = analyze.score(_mission_kill(brake_at), 'mission_kill', 20., course=_straight())
    assert row['result'] == 'caught'
    assert (row['emergency_latency_s'], row['mission_stops']) == ('', 'n/a')
    assert (row['commands_stop'], row['last_drive_cmd_s']) == ('True', '0.080')
    assert row['trip_latency_s'] == '0.520'
    assert row['within_trip_limit'] == 'True'
    # T is the trip-time limit: v(0.7 s + 0.2 s) + v^2/2a at 8 m/s.
    assert row['pdr_dist_m'] == '12.53'
    assert row['within_pdr'] == within_pdr
    if brake_at is not None:
        # 0.8 s at 8 m/s, then 64/12 m of braking, and it stays stopped.
        assert float(row['stop_dist_m']) == pytest.approx(8. * .8 + 64. / 12., abs=.01)
        assert row['max_v_after_stop'] == '0.00'
    else:
        assert 'stop_dist_m' not in row
    row.update(at_speed=analyze.at_speed(row['v_at_fault'], '8'), v_max='8')
    assert analyze.passed(row) is (within_pdr == 'True')


def test_a_controller_that_drives_on_without_a_mission_manager_fails():
    """All six mission_kill runs of 12/24 did this and passed, because the plant brakes (#678)."""
    data = _mission_kill(30.8)
    data['/lhr/vehicle/cmd'] = [(t, _cmd(8.)) for t, _ in data['/lhr/vehicle/cmd']]
    row = analyze.score(data, 'mission_kill', 20.)
    assert (row['within_pdr'], row['commands_stop']) == ('True', 'False')
    row.update(at_speed='True', v_max='8')
    assert analyze.passed(row) is False


def _steer_freeze(visible, trip):
    """Return a 5 m/s steer_freeze from t=5 that stops 0.75 s and 1.25 m after the trip."""
    # Truth every 0.25 s from t=1 up to the trip, as the 50 Hz odometry would.
    times = [1. + .25 * i for i in range(round((trip - 1.) / .25) + 1)]
    at_trip = 5. * (trip - 1.)
    steer = [(5., .1), (6., .1)] + ([(visible, .2)] if visible else []) + [(10., .1)]
    return {
        '/lhr/mission/status': [(1., NS(data='DRIVING')), (trip + .1, NS(data='EMERGENCY'))],
        '/lhr/vehicle/odom_truth': [(t, _odom(5. * (t - 1.), 5.)) for t in times] + [
            (trip + .75, _odom(at_trip + 1.25, 0.)), (trip + 1.75, _odom(at_trip + 1.25, 0.))],
        '/lhr/vehicle/cmd': [(t, _cmd(5. if t < trip else 0., a)) for t, a in sorted(steer)],
        '/lhr/sim/fault': [(5., NS(data='start steer_freeze STEER_TRACKING'))],
        '/lhr/safety/status': [(trip, NS(
            message='STEER_TRACKING', values=[NS(key='latched', value='True')]))],
    }


@pytest.mark.parametrize(
    ('visible', 'trip', 'shown', 'from_visible', 'within_time', 'stop_s', 'stop_m', 'pdr'), [
        # Visible 2 s in at 5 m/s: 12.5 m from the fault, over the 8.08 m
        # allowance, but 2.5 m from when the freeze shows (the 10/28 bug).
        (7., 7.25, '2.000', '0.250', 'True', '1.00', '2.50', 'True'),
        # Tripped before it shows: the window opens at the trip.
        (7., 6.5, '2.000', '0.000', 'True', '0.75', '1.25', 'True'),
        # Never shows: fails the deadline, and the stop counts from the fault.
        (None, 7.25, 'never', '0.000', 'False', '3.00', '12.50', 'False'),
    ])
def test_steer_freeze_stop_counts_from_when_the_freeze_shows(
        visible, trip, shown, from_visible, within_time, stop_s, stop_m, pdr):
    row = analyze.score(_steer_freeze(visible, trip), 'steer_freeze', 20.)
    assert row['result'] == 'caught'
    assert row['v_at_fault'] == '5.00'
    assert row['visible_after_s'] == shown
    assert row['latency_from_visible_s'] == from_visible
    assert row['trip_limit_s'] == '1.000'
    assert row['within_trip_limit'] == within_time
    assert row['pdr_dist_m'] == '8.08'
    assert row['stop_time_s'] == stop_s
    assert row['stop_dist_m'] == stop_m
    assert row['within_pdr'] == pdr
    row.update(at_speed='True', v_max='5')
    assert analyze.passed(row) is (within_time == pdr == 'True')


def test_steer_freeze_allowance_uses_the_speed_when_the_freeze_shows():
    """A car already slowing when the freeze shows gets that speed's allowance."""
    data = _steer_freeze(7., 7.25)
    truth = data['/lhr/vehicle/odom_truth']
    shown = next(i for i, (t, _) in enumerate(truth) if t == 7.)
    truth[shown] = (7., _odom(30., 3.))
    row = analyze.score(data, 'steer_freeze', 20.)
    assert row['v_at_fault'] == '5.00'
    # 3 m/s: 3 (1.0 + 0.2) + 9 / 12.
    assert row['pdr_dist_m'] == '4.35'


@pytest.mark.parametrize('timeout', ['-0.1', 'nan', 'inf'])
def test_trip_limits_reject_invalid_recorded_timeouts(timeout):
    with pytest.raises(ValueError, match='safety_lidar_timeout_s'):
        analyze.trip_limits([f'safety_lidar_timeout_s:={timeout}'])


@pytest.mark.parametrize(('lap', 'finished', 'trip', 'expected'), [
    (True, True, False, 'clean'),
    (False, True, False, 'incomplete_lap'),
    (True, False, False, 'incomplete_lap'),
    (True, True, True, 'false_trip'),
])
def test_clean_run_requires_a_completed_lap_and_no_safety_trip(lap, finished, trip, expected):
    data = {
        '/lhr/mission/status': [(1., NS(data='DRIVING'))],
        '/lhr/vehicle/odom_truth': [(1., _odom(0., 5.)), (5., _odom(20., 0.))],
        '/lhr/metrics/lap_complete': [(4., NS(data=lap))],
        '/lhr/safety/status': [(3., NS(message='NONE', values=[]))],
    }
    if finished:
        data['/lhr/mission/status'].append((5., NS(data='FINISHED')))
    if trip:
        data['/lhr/safety/status'] = [(4.5, NS(
            message='STEER_TRACKING', values=[NS(key='latched', value='True')]))]
    assert analyze.score(data, 'clean', 20.)['result'] == expected


@pytest.mark.parametrize(('rows', 'expected_code'), [
    (['clean_s1'], 0), ([], 1), (['clean_s1', 'clean_s1'], 1),
])
def test_campaign_acceptance_requires_exactly_one_result_per_planned_run(
        tmp_path, monkeypatch, rows, expected_code):
    path = tmp_path / 'results.csv'
    expected = tmp_path / 'expected.txt'
    expected.write_text('clean_s1\n')
    with path.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=analyze.FIELDS, restval='')
        writer.writeheader()
        for run in rows:
            writer.writerow({'id': run, 'case': 'clean', 'result': 'clean', 'passed': 'True'})
    monkeypatch.setattr(sys, 'argv', ['summarize.py', str(path), '--expected', str(expected)])
    assert summarize.main() == expected_code


def _summary(tmp_path, monkeypatch, capsys, rows):
    path = tmp_path / 'results.csv'
    expected = tmp_path / 'expected.txt'
    expected.write_text(''.join(f"{row['id']}\n" for row in rows))
    with path.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=analyze.FIELDS, restval='')
        writer.writeheader()
        writer.writerows(rows)
    monkeypatch.setattr(sys, 'argv', ['summarize.py', str(path), '--expected', str(expected)])
    code = summarize.main()
    return code, capsys.readouterr().out


def test_campaign_with_its_own_settings_is_diagnostic(tmp_path, monkeypatch, capsys):
    """EXTRA or a changed timer never reads as acceptance, whatever the rows say."""
    rows = [{'id': 'clean_s1', 'case': 'clean', 'result': 'clean', 'passed': 'True',
             'overrides': 'safety_lidar_timeout_s:=1.5'},
            {'id': 'clean_s2', 'case': 'clean', 'result': 'clean', 'passed': 'True'}]
    code, out = _summary(tmp_path, monkeypatch, capsys, rows)
    assert code == 1
    assert 'Acceptance: FAIL' in out and 'PASS' not in out
    assert 'Diagnostic, not acceptance' in out
    assert 'safety_lidar_timeout_s:=1.5' in out


def test_incomplete_clean_lap_is_a_failure_not_a_rerun(tmp_path, monkeypatch, capsys):
    rows = [{'id': 'clean_s1', 'case': 'clean', 'result': 'clean', 'passed': 'True'},
            {'id': 'clean_s2', 'case': 'clean', 'result': 'incomplete_lap', 'passed': 'False'},
            {'id': 'clean_s3', 'case': 'clean', 'result': 'hung', 'passed': 'False'}]
    code, out = _summary(tmp_path, monkeypatch, capsys, rows)
    assert code == 1
    assert 'Clean laps: 2 runs, 0 false trips, 1 incomplete (clean_s2).' in out
    assert out.split('Not scored (rerun these): ')[1].splitlines()[0] == 'clean_s3 (hung)'


@pytest.mark.parametrize(('overrides', 'expected'), [
    ({}, True),
    ({'v_at_fault': '7.49'}, False),
    ({'within_trip_limit': 'False'}, False),
    ({'within_pdr': 'False'}, False),
    ({'result': 'wrong_check'}, False),
    ({'mission_stops': 'False'}, False),
    ({'commands_stop': 'False'}, False),
    # A row from before #619 does not show the reaction.
    ({'mission_stops': '', 'commands_stop': ''}, False),
    ({'off_course': 'True'}, False),
    ({'cones_hit': '1'}, False),
    ({'off_course': '', 'cones_hit': ''}, False),  # its world was not there to score
    # A car with a stuck steering cannot follow the course.
    ({'case': 'steer_freeze', 'off_course': 'True', 'cones_hit': '1'}, True),
    ({'case': 'geofence', 'at_speed': '', 'off_course': 'True'}, False),
    ({'case': 'geofence', 'at_speed': ''}, True),
])
def test_fault_acceptance_requires_speed_deadline_stop_and_expected_check(overrides, expected):
    row = {'case': 'lidar_drop', 'result': 'caught', 'at_speed': 'True',
           'v_max': '8', 'v_at_fault': '7.50', 'within_trip_limit': 'True',
           'within_pdr': 'True', 'mission_stops': 'True', 'commands_stop': 'True',
           'off_course': 'False', 'cones_hit': '0'}
    row.update(overrides)
    assert analyze.passed(row) is expected


@pytest.mark.parametrize(('case', 'trip_t', 'result'), [
    # odom_nan_v8_r2's frozen cone map, had the check existed: it trips
    # before the fault, and that fails the run instead of reading no_fault.
    ('odom_nan', 3., 'early_trip'),
    ('odom_nan', 5.1, 'wrong_check'),
    ('clean', 3., 'false_trip'),
])
def test_a_perception_stale_trip_fails_the_run_by_name(case, trip_t, result):
    data = {
        '/lhr/mission/status': [(1., NS(data='DRIVING'))],
        '/lhr/vehicle/odom_truth': [
            (1., _odom(0., 7.7)), (5., _odom(30., 7.7)),
            (6., _odom(33., 0.)), (7., _odom(33., 0.))],
        '/lhr/metrics/lap_complete': [(6.5, NS(data=True))],
        '/lhr/safety/status': [(trip_t, NS(
            message='PERCEPTION_STALE', values=[NS(key='latched', value='True')]))],
    }
    if case != 'clean':
        data['/lhr/sim/fault'] = [(5., NS(data='start odom_nan EKF_DIVERGED'))]
    row = analyze.score(data, case, 20.)
    assert (row['result'], row['tripped']) == (result, 'PERCEPTION_STALE')
    assert row['false_trip'] == str(result != 'wrong_check')
    row.update(id=f'{case}_v8_r2', v_max='8', at_speed='True')
    assert analyze.passed(row) is False


def test_summary_names_the_check_behind_an_unexpected_trip(tmp_path, monkeypatch, capsys):
    common = {'case': 'odom_nan', 'v_max': '8', 'expected': 'EKF_DIVERGED',
              'tripped': 'PERCEPTION_STALE', 'passed': 'False'}
    rows = [{**common, 'id': 'odom_nan_v8_r1', 'result': 'early_trip'},
            {**common, 'id': 'odom_nan_v8_r2', 'result': 'wrong_check'}]
    code, out = _summary(tmp_path, monkeypatch, capsys, rows)
    assert code == 1
    assert out.split('Tripped by another check: ')[1].splitlines()[0] == (
        'odom_nan_v8_r1 PERCEPTION_STALE (before the fault), '
        'odom_nan_v8_r2 PERCEPTION_STALE (after the fault)')


def test_missed_fault_still_records_the_speed_it_hit():
    """A fault nothing caught still says which tier it tested."""
    times = [1.0 + 0.1 * i for i in range(100)]
    data = {
        '/lhr/mission/status': [(0.0, NS(data='READY')), (1.0, NS(data='DRIVING'))],
        '/lhr/vehicle/odom_truth': [(t, _odom(7.7 * (t - 1.0), 7.7)) for t in times],
        '/lhr/sim/fault': [(5.0, NS(data='start ekf_kill ODOM_STALE'))],
    }
    row = analyze.score(data, 'ekf_kill', 20.0)
    assert row['result'] == 'missed'
    assert row['v_at_fault'] == '7.70'


def test_summary_shows_speed_at_fault_and_names_slow_runs(tmp_path, monkeypatch, capsys):
    path = tmp_path / 'results.csv'
    common = {'case': 'ekf_kill', 'v_max': '8', 'result': 'caught', 'expected': 'ODOM_STALE',
              'tripped': 'ODOM_STALE', 'trip_latency_s': '0.28', 'stop_dist_m': '6.00',
              'pdr_dist_m': '9.00', 'within_pdr': 'True'}
    with path.open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=analyze.FIELDS, restval='')
        writer.writeheader()
        writer.writerow({**common, 'id': 'ekf_kill_v8_r1',
                         'v_at_fault': '7.70', 'at_speed': 'True'})
        writer.writerow({**common, 'id': 'ekf_kill_v8_r2',
                         'v_at_fault': '5.30', 'at_speed': 'False'})
    monkeypatch.setattr(sys, 'argv', ['summarize.py', str(path)])
    summarize.main()
    out = capsys.readouterr().out
    assert '| `ekf_kill` | 8 | 6.50 | 2 | 2/2 |' in out
    slow = out.split('do not test their tier: ')[1].splitlines()[0]
    assert slow == 'ekf_kill_v8_r2 (5.30 m/s)'
