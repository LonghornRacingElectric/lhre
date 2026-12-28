"""
The gate and fault scorers time a run in sim seconds, whatever the sim's speed.

The fault that prompted this: on red-mesa at about 0.13x, /clock stood
still for 0.33 wall seconds while a braking truth sample (stamped 32.981 s,
0.518 m/s) was in flight. Carrying the last /clock forward by wall seconds
put that sample at 33.245 s, after the standstill at 33.063 s, so "stays
stopped" saw 0.52 m/s against a 0.5 limit and failed imu_drop_v3_r2. By its
stamps the car never went above 0.165 m/s after stopping.
"""

import importlib.util
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

TOOLS = Path(__file__).parents[4] / 'testing/tools'
WALL0 = 1796024900.0  # the recorder's wall clock at sim 0
CLOCK_S = .001  # /clock every sim millisecond, as Gazebo publishes it
TRUTH_S = .02  # ground truth at 50 Hz
BRAKE_S = 5.4
# 6 m/s² from 3 m/s, then the FMU's wheels settling: the speeds red-mesa's
# imu_drop_v3_r2 recorded from 0.642 m/s on. Index 21 is the 0.518 sample.
SPEEDS = [3. - .12 * k for k in range(20)] + [
    .642, .518, .391, .270, .147, .022, .091, .159, .165, .141, .111, .064, .029]
LATE_STAMP = BRAKE_S + 21 * TRUTH_S
STALL_AT = LATE_STAMP + CLOCK_S  # the /clock sample the stall holds on
STALL_WALL_S = .335
LATE_WALL_S = .263  # into the stall, when the 0.518 sample arrives
END_S = 7.


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


analyze = _load(TOOLS / 'fault_injection/analyze_run.py', 'sim_time_analyze_run')
gate = _load(TOOLS / 'gate/score_gate.py', 'sim_time_score_gate')


def _time(seconds):
    sec = int(seconds)
    return NS(sec=sec, nanosec=round((seconds - sec) * 1e9))


def _odom(stamp, x, v):
    return NS(header=NS(stamp=_time(stamp)),
              pose=NS(pose=NS(position=NS(x=x, y=0.), orientation=NS(x=0., y=0., z=0., w=1.))),
              twist=NS(twist=NS(linear=NS(x=v, y=0.))))


def _wall(sim, rtf, stall):
    """Return when the recorder received a message published at sim."""
    late = STALL_WALL_S if stall and sim > STALL_AT + 1e-9 else 0.
    return WALL0 + sim / rtf + late


def run(rtf, stall=False, events=None):
    """
    Return a bag's topics for a 3 m/s car that brakes to rest from 5.4 s.

    Receive times are on a wall clock running at rtf times sim speed, each
    message arriving as its sim time comes round. With stall, /clock stands
    still at STALL_AT for STALL_WALL_S wall seconds and the 0.518 m/s truth
    sample, stamped just before, arrives LATE_WALL_S into it. events adds
    headerless topics as {topic: [(sim time, msg)]}.
    """
    clock = [(_wall(k * CLOCK_S, rtf, stall), NS(clock=_time(k * CLOCK_S)))
             for k in range(round(END_S / CLOCK_S) + 1)]
    if stall:
        clock.append((_wall(STALL_AT, rtf, stall) + STALL_WALL_S, NS(clock=_time(STALL_AT))))
        clock.sort(key=lambda sample: sample[0])
    truth, x = [], 0.
    for k in range(round(1. / TRUTH_S), round(END_S / TRUTH_S) + 1):
        stamp = k * TRUTH_S
        step = round((stamp - BRAKE_S) / TRUTH_S)
        v = 3. if step < 0 else SPEEDS[step] if step < len(SPEEDS) else 0.
        received = _wall(stamp, rtf, stall)
        if stall and step == 21:
            received = _wall(STALL_AT, rtf, stall) + LATE_WALL_S
        truth.append((received, _odom(stamp, x, v)))
        x += v * TRUTH_S
    truth.sort(key=lambda sample: sample[0])
    topics = {'/clock': clock, '/lhr/vehicle/odom_truth': truth}
    for topic, samples in (events or {}).items():
        topics[topic] = [(_wall(t, rtf, stall), m) for t, m in samples]
    return topics


def fault_run(rtf, stall=False):
    """Add an IMU dropout at 5.005 s, caught 0.28 s later, to run()."""
    latched = NS(message='IMU_STALE', values=[NS(key='latched', value='True')])
    return run(rtf, stall, {
        '/lhr/mission/status': [(.505, NS(data='READY')), (1.005, NS(data='DRIVING')),
                                (5.385, NS(data='EMERGENCY'))],
        '/lhr/sim/fault': [(5.005, NS(data='start imu_drop IMU_STALE'))],
        '/lhr/safety/status': [(4.995, NS(message='NONE', values=[])), (5.285, latched)],
    })


def lap_run(rtf, stall=False):
    """Add a completed lap at 5.005 s to run(), with the mission FINISHED once stopped."""
    return run(rtf, stall, {
        '/lhr/metrics/lap_complete': [(5.005, NS(data=True))],
        '/lhr/mission/status': [(1.005, NS(data='DRIVING')), (6.205, NS(data='FINISHED'))],
    })


def fault_row(topics):
    return analyze.score(topics, 'imu_drop', 20.)


def gate_row(topics):
    result = gate.finish_and_stop(topics, 'autocross')
    row = {'id': 'autocross_s1_r1', 'event': 'autocross', 'track_style': 'autocross',
           'seed': '1', 'outcome': 'lap', 'lap_time_s': '30', 'reference_lap_s': '30',
           'max_cte': '0.1', 'max_pos_error': '0.1', 'off_track_count': '0',
           'cones_hit': '0', 'early_exits': '', 'ready_s': 5., 'still_s': 3., **result}
    gate.judge(row, {})
    return row


# What the scorers gave at 1x before the fix, which it must not move. A slow
# sim with a /clock stall has to give the same.
FAULT_1X = {
    'case': 'imu_drop', 'result': 'caught', 'expected': 'IMU_STALE', 'tripped': 'IMU_STALE',
    'drove_m': '11.9', 'match': 'True', 'false_trip': 'False', 'v_at_fault': '3.00',
    'trip_latency_s': '0.280', 'emergency_latency_s': '0.100', 'mission_stops': 'True',
    'last_drive_cmd_s': '0.000', 'commands_stop': 'False', 'within_trip_limit': 'True',
    'within_pdr': 'True', 'trip_limit_s': '0.450', 'pdr_dist_m': '2.70', 'stop_time_s': '0.90',
    'stop_dist_m': '1.92', 'max_v_after_stop': '0.17',
}
GATE_1X = {'finished': True, 'emergency': False, 'truth_finish_s': pytest.approx(5.005),
           'finished_after_s': pytest.approx(1.2),
           'stop_dist_m': pytest.approx(1.92336), 'stop_time_s': pytest.approx(.895),
           'max_v_after_stop': pytest.approx(.165), 'stops_before_finish': 0}


def test_fault_score_at_real_time_is_unchanged():
    assert fault_row(fault_run(1.)) == {
        **FAULT_1X, 'clock_pause_s': '0.001', 'clock_ran': 'True'}


def test_gate_score_at_real_time_is_unchanged():
    topics = lap_run(1.)
    assert gate.finish_and_stop(topics, 'autocross') == GATE_1X
    assert gate_row(topics)['passed']


def test_a_clock_stall_at_slow_speed_does_not_move_a_braking_sample_past_the_stop():
    """imu_drop_v3_r2: the 0.518 m/s sample's stamp keeps it before the standstill."""
    row = fault_row(fault_run(.13, stall=True))
    # Mapped by wall seconds it read 0.52 and failed.
    assert (row['max_v_after_stop'], row['within_pdr']) == ('0.17', 'True')
    # The stall is normal for a slow computer, so it does not fail the run either.
    assert row == {**FAULT_1X, 'clock_pause_s': '0.335', 'clock_ran': 'True'}


def test_the_gate_stop_survives_the_same_stall():
    topics = lap_run(.13, stall=True)
    assert gate.finish_and_stop(topics, 'autocross') == GATE_1X
    row = gate_row(topics)
    assert (row['stops'], row['passed']) == ('pass', True)


@pytest.mark.parametrize('rtf', [.05, .13, 1.])
def test_headerless_messages_are_timed_between_clock_samples(rtf):
    """A trip received 0.9 of a /clock step late is 0.9 ms of sim late, not 0.9 of a wall step."""
    topics = fault_run(rtf)
    received, status = topics['/lhr/safety/status'][-1]
    topics['/lhr/safety/status'][-1] = (received + .9 * CLOCK_S / rtf, status)
    assert fault_row(topics)['trip_latency_s'] == '0.281'
