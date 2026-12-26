"""
A run ends soon after metrics invalidates its lap, and the scorers say why (#352).

After an invalid lap metrics_node exits, and the mission does not know it and
drives on. watch_run.py used to keep such a run going to its cap (900 s on the
extremes), and score_gate.py then failed stops with "never stopped" on top of
the real failure.
"""

import csv
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace as NS

import pytest

TOOLS = Path(__file__).parents[4] / 'testing/tools'
SETTLE = 5.
CAP = 180.
STEP = .01  # sim seconds between /clock samples


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


watch = _load(TOOLS / 'gate/watch_run.py', 'run_end_watch_run')
gate = _load(TOOLS / 'gate/score_gate.py', 'run_end_score_gate')
analyze = _load(TOOLS / 'fault_injection/analyze_run.py', 'run_end_analyze_run')


def drive(events, settle=SETTLE, until=CAP + 1., wall_per_sim=1.):
    """
    Feed a RunState /clock every STEP and events [(sim s, kind, value)] until it ends.

    Wall time runs wall_per_sim seconds per sim second, as on a machine that
    runs the sim at 1/wall_per_sim of real time. Return the reason, the sim
    time and the state, or None at until.
    """
    run = watch.RunState(0.)
    pending = sorted(events, key=lambda event: event[0])
    k = 0
    while True:
        sim = round(k * STEP, 6)
        wall = sim * wall_per_sim
        run.on_clock(sim, wall)
        while pending and pending[0][0] <= sim:
            _, kind, value = pending.pop(0)
            getattr(run, f'on_{kind}')(value)
        reason = watch.end_reason(run, wall, CAP, settle)
        if reason or sim >= until:
            return reason, sim, run
        k += 1


DRIVING = (1., 'status', 'DRIVING')


def at(sim):
    """Match a sim time to within the /clock step."""
    return pytest.approx(sim, abs=1.5 * STEP)


# --- watch_run.py ---

@pytest.mark.parametrize('outcome', ['invalid_lap', 'timeout', 'interrupted'])
@pytest.mark.parametrize('wall_per_sim', [.1, 1., 20.])
def test_an_outcome_other_than_a_lap_ends_the_run_settle_sim_seconds_later(
        outcome, wall_per_sim):
    """At 0.05x the 5 sim seconds take 100 wall seconds, past --hang, and still end the run."""
    reason, sim, run = drive([DRIVING, (40., 'outcome', outcome)], wall_per_sim=wall_per_sim)
    assert (reason, run.state) == ('metrics', 'DRIVING')
    assert sim == at(40. + SETTLE)
    assert watch.end_line(reason, run, 12.34) == (
        f'reason=metrics mission=DRIVING sim_s=45.0 wall_s=12.3 metrics={outcome}')


def test_the_run_goes_on_until_settle_has_passed():
    run = watch.RunState(0.)
    run.on_clock(0., 0.)
    run.on_status('DRIVING')
    run.on_clock(40., 400.)
    run.on_outcome('invalid_lap')
    run.on_clock(44.99, 1300.)
    assert watch.end_reason(run, 1300., CAP, SETTLE) is None
    run.on_clock(45., 1300.2)
    assert watch.end_reason(run, 1300.2, CAP, SETTLE) == 'metrics'


def test_a_lap_never_ends_the_run_so_the_stop_after_finished_is_recorded():
    reason, _, run = drive([DRIVING, (40., 'outcome', 'lap')], until=150.)
    assert reason is None and run.scored is None
    reason, sim, run = drive([DRIVING, (40., 'outcome', 'lap'), (46., 'status', 'FINISHED')])
    assert (reason, sim) == ('finished', at(46. + SETTLE))
    assert watch.end_line(reason, run, 60.).endswith(' metrics=lap')


@pytest.mark.parametrize('outcome, state, ended', [
    # The mission's own end comes a moment after metrics saw it.
    ('emergency', 'EMERGENCY', 40.05),
    ('mission_finished', 'FINISHED', 40.05),
    # A trip after the invalid lap, inside the settle time.
    ('invalid_lap', 'EMERGENCY', 43.),
])
def test_the_mission_end_keeps_its_settle_after_an_earlier_outcome(outcome, state, ended):
    reason, sim, run = drive([DRIVING, (40., 'outcome', outcome), (ended, 'status', state)])
    assert (reason, run.state) == ('finished', state)
    assert sim == at(ended + SETTLE)


def test_finished_cap_and_exit_are_unchanged():
    reason, sim, run = drive([DRIVING, (30., 'status', 'FINISHED')])
    assert (reason, sim, run.outcome) == ('finished', at(35.), '')
    reason, sim, run = drive([DRIVING])
    assert (reason, sim) == ('cap', at(CAP))
    # Without an outcome the line is the one the scorers always read.
    assert watch.end_line(reason, run, 900.) == (
        'reason=cap mission=DRIVING sim_s=180.0 wall_s=900.0')
    # A launch that exited wins, even after metrics' settle has passed.
    run = drive([DRIVING, (40., 'outcome', 'invalid_lap')])[2]
    assert watch.end_reason(run, 50., CAP, SETTLE, launch_alive=False) == 'exited'


def test_without_settle_the_outcome_is_ignored_as_in_fault_trials():
    reason, sim, _ = drive([DRIVING, (40., 'outcome', 'invalid_lap'),
                            (41., 'status', 'EMERGENCY')], settle=None)
    assert (reason, sim) == ('cap', at(CAP))


def test_a_stopped_clock_is_hung_whatever_metrics_said():
    run = watch.RunState(0.)
    run.on_clock(0., 0.)
    run.on_clock(10., 5.)
    run.on_outcome('invalid_lap')
    assert watch.end_reason(run, 64.9, CAP, SETTLE, hang=60.) is None
    assert watch.end_reason(run, 65., CAP, SETTLE, hang=60.) == 'hung'
    # A sim that never starts is hung too.
    assert watch.end_reason(watch.RunState(0.), 60., CAP, SETTLE, hang=60.) == 'hung'


def test_only_the_first_outcome_counts():
    run = watch.RunState(0.)
    run.on_clock(3., 0.)
    run.on_outcome('invalid_lap')
    run.on_clock(4., 1.)
    run.on_outcome('lap')
    assert (run.outcome, run.scored) == ('invalid_lap', 3.)


# --- score_gate.py ---

def judged(event, outcome, **result):
    row = {'id': f'{event}_r1', 'event': event, 'track_style': event, 'seed': '',
           'outcome': outcome, 'lap_time_s': '30', 'reference_lap_s': '30', 'max_cte': '0.1',
           'max_pos_error': '0.1', 'off_track_count': '0', 'cones_hit': '1',
           'early_exits': '', 'end': 'metrics', 'ready_s': 5., 'still_s': 3., **result}
    gate.judge(row, {})
    return row


# A truth finish and a short stop, which an invalid run can still have: the
# car can cross acceleration's line before the run is cut.
STOPPED = {'truth_finish_s': 8.5, 'stop_dist_m': 10., 'max_v_after_stop': 0., 'finished': True}


@pytest.mark.parametrize('event', ['autocross', 'acceleration', 'skidpad'])
@pytest.mark.parametrize('result', [{}, STOPPED])
def test_an_invalid_lap_has_no_stop_to_score_and_fails(event, result):
    row = judged(event, 'invalid_lap', **result)
    assert (row['stops'], row['completes'], row['passed']) == ('n/a', 'FAIL', False)


@pytest.mark.parametrize('outcome', ['invalid_completion', 'emergency', 'no_metrics'])
def test_other_failures_still_score_the_stop(outcome):
    assert judged('autocross', outcome)['stops'] == 'FAIL'


def test_an_n_a_never_passes_a_run(monkeypatch):
    """Even if completes passed an invalid lap, its n/a stop must not."""
    monkeypatch.setitem(gate.COMPLETE, 'acceleration', 'invalid_lap')
    row = judged('acceleration', 'invalid_lap', cones_hit='0', **STOPPED)
    assert {check: row[check] for check in gate.CHECKS if row[check] != 'pass'} == {'stops': 'n/a'}
    assert row['passed'] is False


def campaign(tmp_path, outcome, reason, end):
    """Write one autocross run folder as run_gate.sh leaves it, without a bag (so no start)."""
    run = tmp_path / 'runs' / 'autocross_s1_r1'
    run.mkdir(parents=True)
    with open(run / 'metrics.csv', 'w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=[
            'outcome', 'lap_time_s', 'max_cte', 'off_track_count', 'cones_hit',
            'max_pos_error', 'lap_invalid_reason'])
        writer.writeheader()
        writer.writerow({'outcome': outcome, 'lap_time_s': '', 'max_cte': '0.2',
                         'off_track_count': '0', 'cones_hit': '1', 'max_pos_error': '0.1',
                         'lap_invalid_reason': reason})
    (run / 'end.txt').write_text(end + '\n')
    (run / 'launch.log').write_text('')
    (run / 'args.txt').write_text('ros2\nlaunch\nplant:=gazebo\n')
    gate.main(str(tmp_path))
    with open(tmp_path / 'results.csv', newline='') as f:
        (row,) = csv.DictReader(f)
    return row, (tmp_path / 'summary.md').read_text().splitlines()


def test_the_summary_leads_with_the_invalidation_not_a_missing_stop(tmp_path):
    row, summary = campaign(
        tmp_path, 'invalid_lap', 'cone_contact',
        'reason=metrics mission=DRIVING sim_s=169.0 wall_s=2100.0 metrics=invalid_lap')
    assert (row['end'], row['stops'], row['health'], row['passed']) == (
        'metrics', 'n/a', 'pass', 'False')
    table = next(line for line in summary if line.startswith('| autocross_s1_r1 |'))
    assert '| n/a (n/a) |' in table
    assert not [line for line in summary if 'never stopped' in line]
    failures = summary[summary.index('## Failures') + 2:]
    assert failures == [
        '- autocross_s1_r1: invalid lap (cone_contact), fails completes, start, cones, lap_time']


def test_a_run_that_never_stopped_still_says_so(tmp_path):
    row, summary = campaign(
        tmp_path, 'invalid_completion', '',
        'reason=finished mission=FINISHED sim_s=60.0 wall_s=600.0')
    assert row['stops'] == 'FAIL'
    table = next(line for line in summary if line.startswith('| autocross_s1_r1 |'))
    assert '| never stopped (FAIL) |' in table
    failures = summary[summary.index('## Failures') + 2:]
    assert failures == ['- autocross_s1_r1: completes, start, stops, cones, lap_time']


# --- analyze_run.py ---

def _odom(x, v):
    return NS(pose=NS(pose=NS(position=NS(x=x, y=0.))), twist=NS(twist=NS(linear=NS(x=v, y=0.))))


UNLATCHED = NS(message='NONE', values=[NS(key='latched', value='False')])
CLEAN = {
    '/lhr/mission/status': [(1., NS(data='READY')), (2., NS(data='DRIVING'))],
    '/lhr/safety/status': [(1.5, UNLATCHED)],
    '/lhr/vehicle/odom_truth': [(2., _odom(0., 5.)), (6., _odom(20., 5.)), (8., _odom(30., 5.))],
}
FAULT = {
    '/lhr/mission/status': [(1., NS(data='DRIVING'))],
    '/lhr/vehicle/odom_truth': [(1., _odom(0., 5.)), (5., _odom(20., 5.)),
                                (6., _odom(24., 0.)), (7., _odom(24., 0.))],
    '/lhr/sim/fault': [(5., NS(data='start ekf_kill ODOM_STALE'))],
    '/lhr/safety/status': [(5.05, NS(message='ODOM_STALE',
                                     values=[NS(key='latched', value='True')]))],
}


@pytest.mark.parametrize('case, data, end, result', [
    # A clean lap that metrics invalidated: the run ends soon after, and
    # the bag still shows a drive without a completed lap.
    ('clean', CLEAN,
     'reason=metrics mission=DRIVING sim_s=40.0 wall_s=400.0 metrics=invalid_lap',
     'incomplete_lap'),
    # Only a run whose bag proves nothing is replaced by its end reason.
    ('clean', CLEAN, 'reason=hung mission=DRIVING sim_s=10.0 wall_s=400.0', 'hung'),
    # Fault trials launch without metrics and without --settle: unchanged.
    ('ekf_kill', FAULT, 'reason=cap mission=EMERGENCY sim_s=60.0 wall_s=600.0', 'caught'),
])
def test_analysis_of_a_run_that_metrics_ended(tmp_path, monkeypatch, case, data, end, result):
    end_file = tmp_path / 'run.end.txt'
    end_file.write_text(end + '\n')
    out = tmp_path / 'results.csv'
    monkeypatch.setattr(analyze, 'read', lambda bag: data)
    monkeypatch.setattr(sys, 'argv', [
        'analyze_run.py', str(tmp_path / 'bag'), '--id', 'run_1', '--case', case,
        '--v-max', '5', '--end', str(end_file), '--csv', str(out)])
    assert analyze.main() == 0
    with out.open(newline='') as f:
        (row,) = csv.DictReader(f)
    assert row['result'] == result
    if case == 'clean':
        assert row['passed'] == 'False'
