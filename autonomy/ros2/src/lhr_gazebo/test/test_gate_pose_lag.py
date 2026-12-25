"""
The gate scores FMU pose lag itself (Sim v2 criteria: at most 100 ms).

The 11/30 campaign read it by hand from fmu_pose's log lines because the bags
did not record /lhr/sim/fmu_pose_lag. The scorer now reads those per-frame
records, and the log lines for a bag recorded without them.
"""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

SCORER = Path(__file__).parents[4]/'testing/tools/gate/score_gate.py'
LIDAR = '/lhr/lidar/gazebo_points'
LEFT = '/lhr/sensor/zed2i/left/image_rect'
RUN = 'rules_autocross_s2_r2'
# fmu_pose's lines from the 11/30 run of that name, before the matching fix.
OFFICIAL_LOG = """\
[fmu_pose-5] [INFO] [1796025358.205090620] [fmu_pose]: FMU pose lag \
sensor=/lhr/sensor/zed2i/left/image_rect samples=1 mean_s=0.032000 max_s=0.032000 \
latest_s=0.032000 observation_age_s=0.013000 unmatched=0
[fmu_pose-5] [INFO] [1796025594.884534958] [fmu_pose]: FMU pose lag \
sensor=/lhr/lidar/gazebo_points samples=259 mean_s=0.019000 max_s=0.019000 \
latest_s=0.019000 observation_age_s=0.000000 unmatched=0
[sim_node-4] [INFO] [1796025598.610365123] [sim_fmu]: FMU step timing samples=1323 \
step_ms=20.000 mean_ms=116.054 max_ms=449.386 overruns=1313
[fmu_pose-5] [INFO] [1796025605.467675558] [fmu_pose]: FMU pose lag \
sensor=/lhr/lidar/gazebo_points samples=267 mean_s=0.019449 max_s=0.139000 \
latest_s=0.019000 observation_age_s=0.000000 unmatched=0
[fmu_pose-5] [INFO] [1796025610.564093832] [fmu_pose]: FMU pose lag \
sensor=/lhr/sensor/zed2i/left/image_rect samples=760 mean_s=0.028850 max_s=0.167000 \
latest_s=0.019000 observation_age_s=0.000000 unmatched=0
"""


def load():
    spec = importlib.util.spec_from_file_location('pose_lag_gate', SCORER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


scorer = load()


def record(topic, stamp, lag=None):
    """Build one /lhr/sim/fmu_pose_lag sample as the bag reader returns it."""
    data = {'topic': topic, 'sensor_stamp_sec': stamp, 'matched': lag is not None,
            'lockstep': True}
    if lag is not None:
        data.update(state_stamp_sec=stamp-lag, lag_sec=lag, observation_age_sec=0.)
    return 0., SimpleNamespace(data=json.dumps(data))


def clean_run():
    """Return a LiDAR at 19 ms and a camera at 19 to 38 ms after one bootstrap frame."""
    return [record(LIDAR, .002),
            *(record(LIDAR, .1 + .1*k, .019) for k in range(20)),
            *(record(LEFT, .05 + .0333*k, .019 + .001*(k % 20)) for k in range(60))]


def judged(fields):
    row = {'id': RUN, 'event': 'autocross', 'track_style': 'rules_autocross',
           'seed': '2', 'outcome': 'lap', 'lap_time_s': '30', 'reference_lap_s': '30',
           'ready_s': 5., 'still_s': 3.,
           'stop_dist_m': 1., 'finished': True, 'max_v_after_stop': 0., 'max_cte': '0.1',
           'max_pos_error': '0.1', 'off_track_count': '0', 'cones_hit': '0',
           'early_exits': '', **fields}
    scorer.judge(row, {})
    return row


def from_bag(records, plant='fmu'):
    return scorer.pose_lag(records, '/no/launch.log', plant)


def test_clean_fmu_run_passes_and_skips_bootstrap_frames():
    fields = from_bag(clean_run())
    assert fields == {'max_pose_lag_s': .038, 'pose_lag_frames': 80,
                      'pose_lag_unmatched': 0, 'pose_lag_source': 'bag'}
    row = judged(fields)
    assert (row['pose_lag'], row['passed']) == ('pass', True)


@pytest.mark.parametrize('lag, verdict', [(.1, 'pass'), (.101, 'FAIL'), (.139, 'FAIL')])
def test_one_frame_over_100_ms_fails_the_run(lag, verdict):
    fields = from_bag([*clean_run(), record(LIDAR, 5., lag)])
    assert fields['max_pose_lag_s'] == lag
    assert judged(fields)['pose_lag'] == verdict


def test_frame_that_matched_no_fmu_pose_after_start_fails():
    fields = from_bag([*clean_run(), record(LEFT, 3.)])
    assert fields['pose_lag_unmatched'] == 1
    assert judged(fields)['pose_lag'] == 'FAIL'


def test_records_with_no_match_at_all_fail():
    fields = from_bag([record(LIDAR, 1.), record(LIDAR, 1.1)])
    assert (fields['max_pose_lag_s'], fields['pose_lag_unmatched']) == (None, 2)
    assert judged(fields)['pose_lag'] == 'FAIL'


@pytest.mark.parametrize('plant, verdict', [('fmu', 'FAIL'), (None, 'FAIL'), ('gazebo', 'pass')])
def test_only_a_run_off_the_fmu_plant_has_nothing_to_score(plant, verdict):
    fields = scorer.pose_lag(None, '/no/launch.log', plant)
    assert judged(fields)['pose_lag'] == verdict


def test_an_older_bag_is_scored_from_the_log(tmp_path):
    log = tmp_path/'launch.log'
    log.write_text(OFFICIAL_LOG)
    fields = scorer.pose_lag(None, str(log), 'fmu')
    assert fields == {'max_pose_lag_s': .167, 'pose_lag_frames': 1027,
                      'pose_lag_unmatched': 0, 'pose_lag_source': 'log'}
    assert judged(fields)['pose_lag'] == 'FAIL'


def test_log_counts_unmatched_frames_after_the_first_line(tmp_path):
    log = tmp_path/'launch.log'
    lines = OFFICIAL_LOG.replace('max_s=0.139000', 'max_s=0.019000').replace(
        'max_s=0.167000', 'max_s=0.038000').splitlines()
    lines[-1] = lines[-1].replace('unmatched=0', 'unmatched=2')
    log.write_text('\n'.join(lines) + '\n')
    fields = scorer.pose_lag(None, str(log), 'fmu')
    assert (fields['max_pose_lag_s'], fields['pose_lag_unmatched']) == (.038, 2)
    assert judged(fields)['pose_lag'] == 'FAIL'


def campaign(tmp_path, args, log=''):
    run = tmp_path/'runs'/RUN
    (run/'bag').mkdir(parents=True)
    (run/'args.txt').write_text('\n'.join(['ros2', 'launch', *args]) + '\n')
    (run/'launch.log').write_text(log)
    return run


def test_score_prefers_the_bag_and_reads_the_plant_from_args(tmp_path, monkeypatch):
    run = campaign(tmp_path, ['plant:=gazebo', 'plant:=fmu'], OFFICIAL_LOG)
    monkeypatch.setattr(scorer, 'read', lambda bag: {scorer.POSE_LAG_TOPIC: clean_run()})
    row = scorer.score(str(run), RUN)
    assert (row['max_pose_lag_s'], row['pose_lag_source']) == (.038, 'bag')
    monkeypatch.setattr(scorer, 'read', lambda bag: {})
    row = scorer.score(str(run), RUN)
    assert (row['max_pose_lag_s'], row['pose_lag_source']) == (.167, 'log')
    run = campaign(tmp_path/'gazebo', ['plant:=fmu', 'plant:=gazebo'])
    assert scorer.score(str(run), RUN)['pose_lag_source'] == 'n/a'


def test_summary_names_the_lag_and_the_failure(tmp_path):
    campaign(tmp_path, ['plant:=fmu'], OFFICIAL_LOG)
    (tmp_path/'runs'/RUN/'bag').rmdir()
    assert scorer.main(str(tmp_path)) == 1
    summary = (tmp_path/'summary.md').read_text()
    assert '| Max pose lag |' in summary
    assert '| 0.167 s (FAIL) |' in summary
    run = campaign(tmp_path/'empty', ['plant:=fmu'])
    (run/'bag').rmdir()
    scorer.main(str(tmp_path/'empty'))
    assert 'no FMU pose-lag records or log lines' in (tmp_path/'empty/summary.md').read_text()
