"""
The gate flags a body tilt the FMU held with the car stopped (#462).

On 12/8 two FMU gate runs held 0.69 deg of pitch at standstill after a step
in the FMU's suspension state, and passed every check. sim_fmu now counts
those episodes on /lhr/sim/stuck_tilt, and the scorer fails a run with one.
"""

import importlib.util
import json
import math
from pathlib import Path
from types import SimpleNamespace

import pytest

SCORER = Path(__file__).parents[4]/'testing/tools/gate/score_gate.py'
RUN = 'autocross_s1_r1'


def load():
    spec = importlib.util.spec_from_file_location('stuck_tilt_gate', SCORER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


scorer = load()


def record(episodes, worst, time=1.):
    """Build one /lhr/sim/stuck_tilt sample as the bag reader returns it."""
    data = {'episodes': episodes, 'worst_deg': worst, 'fmu_time_sec': time,
            'roll_deg': 0., 'pitch_deg': -worst, 'tilt_deg': .25, 'speed_mps': .1,
            'hold_s': 2.}
    return time, SimpleNamespace(data=json.dumps(data))


def topics(records):
    return {scorer.STUCK_TILT_TOPIC: records}


def stamp(t):
    return SimpleNamespace(sec=int(t), nanosec=int(round((t - int(t)) * 1e9)))


def joints_and_truth(pitch_deg, speed, seconds=6., start=0.):
    """Body joints and truth odometry at 20 ms, as a bag from before the record holds them."""
    joints, truth = [], []
    for k in range(int(round(seconds / .02))):
        t = start + .02 * k
        header = SimpleNamespace(stamp=stamp(t))
        joints.append((t, SimpleNamespace(header=header, name=['body_roll', 'body_pitch'],
                                          position=[0., math.radians(pitch_deg)])))
        twist = SimpleNamespace(linear=SimpleNamespace(x=speed, y=0.))
        truth.append((t, SimpleNamespace(header=header, twist=SimpleNamespace(twist=twist))))
    return joints, truth


def judged(fields):
    row = {'id': RUN, 'event': 'autocross', 'track_style': 'autocross', 'seed': '1',
           'outcome': 'lap', 'lap_time_s': '30', 'reference_lap_s': '30',
           'ready_s': 5., 'still_s': 3.,
           'stop_dist_m': 1., 'finished': True, 'max_v_after_stop': 0., 'max_cte': '0.1',
           'max_pos_error': '0.1', 'off_track_count': '0', 'cones_hit': '0',
           'early_exits': '', 'pose_lag_source': 'n/a', **fields}
    scorer.judge(row, {})
    return row


def test_a_healthy_fmu_run_passes():
    fields = scorer.stuck_tilt(topics([record(0, 0., t) for t in (0., 1., 2.)]), 'fmu')
    assert fields == {'stuck_tilt_episodes': 0, 'stuck_tilt_max_deg': 0.,
                      'stuck_tilt_source': 'bag'}
    row = judged(fields)
    assert (row['stuck_tilt'], row['passed']) == ('pass', True)


def test_one_episode_fails_the_run_and_the_last_record_counts():
    fields = scorer.stuck_tilt(
        topics([record(0, 0., 1.), record(1, .693, 30.), record(1, .693, 31.)]), 'fmu')
    assert (fields['stuck_tilt_episodes'], fields['stuck_tilt_max_deg']) == (1, .693)
    row = judged(fields)
    assert (row['stuck_tilt'], row['passed']) == ('FAIL', False)


@pytest.mark.parametrize('plant, verdict', [('fmu', 'FAIL'), (None, 'FAIL'), ('gazebo', 'pass')])
def test_only_a_run_off_the_fmu_plant_has_nothing_to_score(plant, verdict):
    fields = scorer.stuck_tilt({}, plant)
    assert judged(fields)['stuck_tilt'] == verdict


@pytest.mark.parametrize('pitch_deg, speed, episodes', [
    (-.693, 0., 1),    # the 12/8 stuck state, at rest
    (-.044, 0., 0),    # the most a healthy run tilted at rest
    (-.693, 5., 0),    # the same tilt while driving
])
def test_an_older_bag_is_scored_from_the_body_joints(pitch_deg, speed, episodes):
    joints, truth = joints_and_truth(pitch_deg, speed)
    fields = scorer.stuck_tilt({scorer.JOINTS_TOPIC: joints,
                                '/lhr/vehicle/odom_truth': truth}, 'fmu')
    assert (fields['stuck_tilt_episodes'], fields['stuck_tilt_source']) == (episodes, 'joints')
    assert fields['stuck_tilt_max_deg'] == pytest.approx(.693 if episodes else 0.)
    assert judged(fields)['stuck_tilt'] == ('FAIL' if episodes else 'pass')


def campaign(tmp_path, args):
    run = tmp_path/'runs'/RUN
    (run/'bag').mkdir(parents=True)
    (run/'args.txt').write_text('\n'.join(['ros2', 'launch', *args]) + '\n')
    (run/'launch.log').write_text('')
    return run


def test_score_reads_the_record_from_the_bag(tmp_path, monkeypatch):
    run = campaign(tmp_path, ['plant:=fmu'])
    monkeypatch.setattr(scorer, 'read', lambda bag: topics([record(0, 0.), record(2, .81, 40.)]))
    row = scorer.score(str(run), RUN)
    assert (row['stuck_tilt_episodes'], row['stuck_tilt_max_deg'],
            row['stuck_tilt_source']) == (2, .81, 'bag')
    run = campaign(tmp_path/'gazebo', ['plant:=gazebo'])
    monkeypatch.setattr(scorer, 'read', lambda bag: {})
    assert scorer.score(str(run), RUN)['stuck_tilt_source'] == 'n/a'


def test_summary_names_the_episodes_and_the_worst_tilt(tmp_path, monkeypatch):
    campaign(tmp_path, ['plant:=fmu'])
    monkeypatch.setattr(scorer, 'read', lambda bag: topics([record(1, .693, 40.)]))
    assert scorer.main(str(tmp_path)) == 1
    summary = (tmp_path/'summary.md').read_text()
    assert '| Stuck tilt |' in summary
    assert '| 1, 0.69 deg (FAIL) |' in summary
    assert '1 stuck-tilt episodes, worst 0.69 deg at standstill' in summary
    with open(tmp_path/'results.csv') as f:
        header = f.readline().strip().split(',')
    assert {'stuck_tilt_episodes', 'stuck_tilt_max_deg', 'stuck_tilt_source',
            'stuck_tilt'} <= set(header)
