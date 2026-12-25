"""
The gate fails a fusion run whose camera colors too few cones (#619).

camera_lidar_fusion gives the planner one map. A cone without a color from the
camera gets its side from the LiDAR, on the same topic. So a run without a
working camera drove the same lap and passed. Its other map, cones_fused, has
only the colors of the camera.
"""

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

SCORER = Path(__file__).parents[4]/'testing/tools/gate/score_gate.py'
RUN = 'autocross_s1_r1'
FUSION = ['plant:=gazebo', 'enable_camera_lidar_fusion:=true']


def load():
    spec = importlib.util.spec_from_file_location('camera_gate', SCORER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


scorer = load()


def snapshot(namespaces, time=1.):
    """Build one cones_fused message: a namespace for each cone, with its index as the id."""
    marker = SimpleNamespace(ADD=0, action=3, ns='', id=0)  # the DELETEALL that starts each one
    return time, SimpleNamespace(markers=[marker] + [
        SimpleNamespace(ADD=0, action=0, ns=ns, id=i) for i, ns in enumerate(namespaces)])


def judged(fields):
    row = {'id': RUN, 'event': 'autocross', 'track_style': 'autocross', 'seed': '1',
           'outcome': 'lap', 'lap_time_s': '30', 'reference_lap_s': '30',
           'ready_s': 5., 'still_s': 3.,
           'stop_dist_m': 1., 'finished': True, 'max_v_after_stop': 0., 'max_cte': '0.1',
           'max_pos_error': '0.1', 'off_track_count': '0', 'cones_hit': '0',
           'early_exits': '', 'pose_lag_source': 'n/a', **fields}
    scorer.judge(row, {})
    return row


UNKNOWN, BLUE, YELLOW, ORANGE = (f'{c}_cones' for c in ('unknown', 'blue', 'yellow', 'orange'))


@pytest.mark.parametrize(('last', 'colored', 'verdict'), [
    ([BLUE, YELLOW, ORANGE, BLUE, YELLOW], 5, 'pass'),
    ([BLUE, YELLOW, ORANGE, BLUE, UNKNOWN], 4, 'pass'),     # just the limit
    ([BLUE, YELLOW, ORANGE, UNKNOWN, UNKNOWN], 3, 'FAIL'),
    ([UNKNOWN] * 5, 0, 'FAIL'),
])
def test_the_camera_colors_most_of_the_cones(last, colored, verdict):
    fields = scorer.camera([snapshot([UNKNOWN] * 2), snapshot(last, 9.)], 'true')
    assert fields == {'cones_mapped': 5, 'cones_colored': colored, 'camera_source': 'bag'}
    row = judged(fields)
    assert (row['camera'], row['passed']) == (verdict, verdict == 'pass')


def test_a_color_counts_when_the_cone_loses_it_or_leaves_the_map():
    """A cone keeps its id in each namespace, and one that is gone was still seen."""
    records = [snapshot([BLUE, YELLOW, BLUE]), snapshot([UNKNOWN, YELLOW]), snapshot([])]
    assert scorer.camera(records, 'true') == {
        'cones_mapped': 3, 'cones_colored': 3, 'camera_source': 'bag'}


def test_a_camera_that_stops_on_the_way_fails():
    records = [snapshot([BLUE] * min(n, 50) + [UNKNOWN] * max(0, n - 50), n) for n in range(100)]
    row = judged(scorer.camera(records, 'true'))
    assert (row['cones_colored'], row['cones_mapped'], row['camera']) == (50, 99, 'FAIL')


@pytest.mark.parametrize(('fusion', 'records', 'verdict'), [
    ('false', [], 'pass'),                  # no camera in this stack
    ('true', None, 'FAIL'),                 # recorded before this check
    (None, None, 'FAIL'),                   # cut short: args.txt is written last
    ('true', [snapshot([])], 'FAIL'),       # no cone at all
])
def test_only_a_run_without_fusion_has_nothing_to_score(fusion, records, verdict):
    assert judged(scorer.camera(records, fusion))['camera'] == verdict


def campaign(tmp_path, args):
    run = tmp_path/'runs'/RUN
    (run/'bag').mkdir(parents=True)
    (run/'args.txt').write_text('\n'.join(['ros2', 'launch', *args]) + '\n')
    (run/'launch.log').write_text('')
    return run


def test_score_reads_fusion_from_the_launch_arguments(tmp_path, monkeypatch):
    monkeypatch.setattr(scorer, 'read', lambda bag: {
        '/lhr/perception/cones_fused': [snapshot([BLUE, UNKNOWN])]})
    row = scorer.score(str(campaign(tmp_path/'on', FUSION)), RUN)
    assert (row['cones_colored'], row['cones_mapped'], row['camera_source']) == (1, 2, 'bag')
    # ros2 launch keeps the last value, and the launch's own default is false.
    for name, args in (('off', [*FUSION, 'enable_camera_lidar_fusion:=false']), ('default', [])):
        assert scorer.score(str(campaign(tmp_path/name, args)), RUN)['camera_source'] == 'n/a'


@pytest.mark.parametrize(('topics', 'cell', 'why'), [
    ({'/lhr/perception/cones_fused': [snapshot([BLUE] + [UNKNOWN] * 9)]},
     '| 1 of 10 (FAIL) |', 'the camera colored 1 of 10 cones'),
    ({}, '| no data (FAIL) |', 'no /lhr/perception/cones_fused in the bag'),
])
def test_summary_names_the_count(tmp_path, monkeypatch, topics, cell, why):
    campaign(tmp_path, FUSION)
    monkeypatch.setattr(scorer, 'read', lambda bag: topics)
    assert scorer.main(str(tmp_path)) == 1
    summary = (tmp_path/'summary.md').read_text()
    assert cell in summary and why in summary
    table = [line for line in summary.splitlines() if line.startswith('|')][:3]
    assert len({line.count('|') for line in table}) == 1
    with open(tmp_path/'results.csv') as f:
        header = f.readline().strip().split(',')
    assert {'cones_mapped', 'cones_colored', 'camera_source', 'camera'} <= set(header)
