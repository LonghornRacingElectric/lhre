"""
The gate wants the spring brake once in a run: at the finish, to hold the car (#650).

mission_manager asks for the brake when the finished car stands still, and
FINISHED follows. A run that ends without it fails, and so does a run in which
the brake fires at any other time or for any other reason.
"""

import csv
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

SCORER = Path(__file__).parents[4]/'testing/tools/gate/score_gate.py'
RUN = 'acceleration_r1'
COMPLETE_S, BRAKE_S, FINISHED_S = 40., 44.6, 45.1


def load():
    spec = importlib.util.spec_from_file_location('brake_gate', SCORER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


scorer = load()


def record(time, reason):
    """Build one /lhr/sim/ebs sample; no reason is a release."""
    data = {'engaged': reason is not None, 'reason': reason, 'fmu_time_sec': time-1.,
            'speed_mps': 0.}
    return time, SimpleNamespace(data=json.dumps(data))


def topics(*records, complete=COMPLETE_S, finished=FINISHED_S):
    """Build a run's mission topics as the bag reader returns them, with the brake's records."""
    out = {'/lhr/mission/complete': [(1., SimpleNamespace(data=False))],
           '/lhr/mission/status': [(1., SimpleNamespace(data='DRIVING'))]}
    if complete is not None:
        out['/lhr/mission/complete'].append((complete, SimpleNamespace(data=True)))
    if finished is not None:
        out['/lhr/mission/status'] += [(finished, SimpleNamespace(data='FINISHED')),
                                       (finished+.1, SimpleNamespace(data='FINISHED'))]
    if records:
        out[scorer.EBS_TOPIC] = list(records)
    return out


def judged(fields, outcome='mission_finished'):
    row = {'id': RUN, 'event': 'acceleration', 'track_style': 'acceleration', 'seed': '',
           'outcome': outcome, 'ready_s': 5., 'still_s': 3.,
           'truth_finish_s': 39.9, 'stop_dist_m': 1., 'finished': True,
           'max_v_after_stop': 0., 'max_cte': '0.1', 'max_pos_error': '0.1',
           'off_track_count': '0', 'cones_hit': '0', 'early_exits': '',
           'pose_lag_source': 'n/a', **fields}
    scorer.judge(row, {})
    return row


def test_the_brake_at_the_finish_passes():
    fields = scorer.finish_brake(topics(record(BRAKE_S, 'mission_finished')), 'fmu')
    assert fields == {'ebs': 'mission_finished at 44.60 s', 'ebs_at_finish': True}
    row = judged(fields)
    assert (row['brake'], row['passed']) == ('pass', True)


@pytest.mark.parametrize('case', [
    # The run ends with only a speed 0 command, as before #650.
    topics(),
    # The brake fires during the run, also when the run then ends well.
    topics(record(20., 'heartbeat_lost')),
    topics(record(20., 'mission_finished')),
    topics(record(20., 'safety_latch'), record(BRAKE_S, 'mission_finished')),
    # A trip while the car brakes behind the line, or while it waits there.
    topics(record(BRAKE_S, 'safety_latch')),
    topics(record(BRAKE_S, 'mission_emergency')),
    # FINISHED came first.
    topics(record(FINISHED_S+.2, 'mission_finished')),
    # The brake let go again.
    topics(record(BRAKE_S, 'mission_finished'), record(FINISHED_S+5., None)),
    topics(record(BRAKE_S, None)),
    # The mission never got there.
    topics(record(BRAKE_S, 'mission_finished'), complete=None),
    topics(record(BRAKE_S, 'mission_finished'), finished=None),
])
def test_any_other_brake_history_fails(case):
    row = judged(scorer.finish_brake(case, 'fmu'))
    assert (row['brake'], row['passed']) == ('FAIL', False)


@pytest.mark.parametrize('plant, verdict', [('fmu', 'FAIL'), (None, 'FAIL'), ('gazebo', 'pass')])
def test_only_the_fmu_plant_has_a_brake_to_score(plant, verdict):
    # A run without args.txt names no plant, so it cannot pass.
    assert judged(scorer.finish_brake(topics(), plant))['brake'] == verdict


def test_an_invalid_lap_has_no_finish_to_score():
    row = judged(scorer.finish_brake(topics(complete=None, finished=None), 'fmu'), 'invalid_lap')
    assert (row['brake'], row['passed']) == ('n/a', False)


def test_the_times_are_sim_seconds():
    # The bag stores wall times. This sim ran at a tenth of real time.
    def wall(samples):
        return [(1000.+10.*t, m) for t, m in samples]
    case = {name: wall(samples) for name, samples in topics(
        record(BRAKE_S, 'mission_finished')).items()}
    case['/clock'] = wall([(t, SimpleNamespace(clock=SimpleNamespace(sec=t, nanosec=0)))
                           for t in range(60)])
    assert scorer.finish_brake(case, 'fmu')['ebs'] == 'mission_finished at 44.60 s'


@pytest.mark.parametrize('records, cell, why', [
    ([record(BRAKE_S, 'mission_finished')], 'mission_finished at 44.60 s (pass)', None),
    ([], 'never on (FAIL)', 'spring brake: never on'),
    ([record(20., 'heartbeat_lost')], 'heartbeat_lost at 20.00 s (FAIL)',
     'spring brake: heartbeat_lost at 20.00 s')])
def test_the_summary_and_the_results_name_every_record(tmp_path, monkeypatch, records, cell, why):
    run = tmp_path/'runs'/RUN
    (run/'bag').mkdir(parents=True)
    (run/'args.txt').write_text('ros2\nlaunch\nplant:=fmu\n')
    (run/'launch.log').write_text('')
    monkeypatch.setattr(scorer, 'read', lambda bag: topics(*records))
    assert scorer.main(str(tmp_path)) == 1  # the other checks have no data here
    summary = (tmp_path/'summary.md').read_text()
    assert '| Brake |' in summary and f'| {cell} |' in summary
    assert (why is None) == ('spring brake:' not in summary)
    if why:
        assert why in summary
    with open(tmp_path/'results.csv', newline='') as f:
        row, = csv.DictReader(f)
    assert row['brake'] == ('FAIL' if why else 'pass')
    assert row['ebs_at_finish'] == str(why is None)
