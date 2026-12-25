"""The gate scores every finish on truth, not on the EKF's completion."""

import csv
import importlib.util
import math
from pathlib import Path
from types import SimpleNamespace

from lhr_trackgen.skidpad_geometry import MID_RADIUS, route_points
import pytest

SCORER = Path(__file__).parents[4]/'testing/tools/gate/score_gate.py'
STEP_S = .02


def load():
    spec = importlib.util.spec_from_file_location('finish_gate', SCORER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def odom(x, y, yaw, speed):
    position = SimpleNamespace(x=x, y=y)
    orientation = SimpleNamespace(x=0., y=0., z=math.sin(yaw/2), w=math.cos(yaw/2))
    return SimpleNamespace(
        pose=SimpleNamespace(pose=SimpleNamespace(position=position, orientation=orientation)),
        twist=SimpleNamespace(twist=SimpleNamespace(linear=SimpleNamespace(x=speed, y=0.))))


def drive(path, complete_at_m, speed=10., decel=5., yaw=None):
    """
    Drive path at speed until truth has gone complete_at_m, then brake to rest.

    Returns bag-like topics. The mission completes there, as an EKF that
    over- or under-reads the distance would make it.
    """
    arcs = [0.]
    for a, b in zip(path, path[1:]):
        arcs.append(arcs[-1] + math.dist(a, b))

    def at(s):
        i = min(max(1, next((k for k, arc in enumerate(arcs) if arc >= s), len(arcs)-1)),
                len(arcs)-1)
        f = (s-arcs[i-1])/(arcs[i]-arcs[i-1])
        (ax, ay), (bx, by) = path[i-1], path[i]
        return ax+f*(bx-ax), ay+f*(by-ay), math.atan2(by-ay, bx-ax)

    truth, complete = [], []
    t, s, v = 1., 0., 0.
    x, y, heading = at(0.)
    for _ in range(50):  # staged, before the go
        truth.append((t, odom(x, y, heading if yaw is None else yaw, 0.)))
        t += STEP_S
    braking = False
    v = speed
    while True:
        s += v*STEP_S
        if not braking and s >= complete_at_m:
            braking = True
            complete.append((t, SimpleNamespace(data=True)))
        if braking:
            v = max(0., v-decel*STEP_S)
        x, y, heading = at(s)
        truth.append((t, odom(x, y, heading if yaw is None else yaw, v)))
        t += STEP_S
        if braking and v == 0.:
            break
    for _ in range(100):  # standing still after the stop
        truth.append((t, odom(x, y, heading if yaw is None else yaw, 0.)))
        t += STEP_S
    status = [(1., SimpleNamespace(data='DRIVING')), (t, SimpleNamespace(data='FINISHED'))]
    return {'/lhr/vehicle/odom_truth': truth, '/lhr/mission/complete': complete,
            '/lhr/mission/status': status}


def straight(staged_x=-2.5):
    return [(staged_x, 0.), (staged_x+200., 0.)]


def judged(scorer, result, event):
    row = {'id': f'{event}_r1', 'event': event, 'track_style': event, 'seed': '',
           'outcome': 'mission_finished', 'max_cte': '0.1', 'max_pos_error': '0.1',
           'off_track_count': '0', 'cones_hit': '0', 'early_exits': '',
           'ready_s': 5., 'still_s': 3., **result}
    scorer.judge(row, {})
    return row


@pytest.mark.parametrize('gap', [-2., 3.])
def test_acceleration_stop_is_measured_from_the_truth_finish(gap):
    """Slip moves the EKF's completion off the line; the stop distance must not move with it."""
    scorer = load()
    finish = scorer.ACCEL_FINISH_M
    assert finish == pytest.approx(75.3)
    result = scorer.finish_and_stop(drive(straight(), finish+gap), 'acceleration')
    # 10 m of braking from 10 m/s at 5 m/s², starting at the EKF's completion.
    assert result['stop_dist_m'] == pytest.approx(10.+gap, abs=.25)
    assert result['finish_gap_m'] == pytest.approx(gap, abs=.25)
    assert result['truth_finish_s'] == pytest.approx(
        1.+50*STEP_S+finish/10., abs=2*STEP_S)
    assert judged(scorer, result, 'acceleration')['passed']


def test_acceleration_heading_comes_from_the_staged_pose():
    scorer = load()
    yaw = .7
    path = [(3., 4.), (3.+200.*math.cos(yaw), 4.+200.*math.sin(yaw))]
    result = scorer.finish_and_stop(drive(path, scorer.ACCEL_FINISH_M-2.), 'acceleration')
    assert result['stop_dist_m'] == pytest.approx(8., abs=.25)


def test_acceleration_stopped_short_of_the_line_fails_on_truth():
    """The EKF says 75.3 m at 60.3 m: the car stops at 70.3 m and never reaches the line."""
    scorer = load()
    result = scorer.finish_and_stop(drive(straight(), scorer.ACCEL_FINISH_M-15.),
                                    'acceleration')
    assert 'truth_finish_s' not in result and 'stop_dist_m' not in result
    assert result['mission_finish_s'] > 0
    row = judged(scorer, result, 'acceleration')
    assert (row['completes'], row['stops'], row['passed']) == ('FAIL', 'FAIL', False)


def skidpad_path():
    points, ends = route_points(-15., 30.)
    return points, ends[-2]  # the arc length at the crossing that ends lap four


@pytest.mark.parametrize('gap', [-1.5, 2.])
def test_skidpad_stop_is_measured_from_the_truth_count(gap):
    scorer = load()
    path, finish = skidpad_path()
    result = scorer.finish_and_stop(drive(path, finish+gap, speed=8.), 'skidpad')
    # 6.4 m of braking from 8 m/s at 5 m/s².
    assert result['stop_dist_m'] == pytest.approx(6.4+gap, abs=.25)
    assert result['finish_gap_m'] == pytest.approx(gap, abs=.25)
    assert judged(scorer, result, 'skidpad')['passed']


def test_skidpad_that_stops_before_its_fourth_lap_fails_on_truth():
    scorer = load()
    path, finish = skidpad_path()
    # Completion half a circle early: the car stops in the last left circle.
    early = finish - math.pi*MID_RADIUS
    result = scorer.finish_and_stop(drive(path, early, speed=8.), 'skidpad')
    assert 'truth_finish_s' not in result
    row = judged(scorer, result, 'skidpad')
    assert (row['completes'], row['stops']) == ('FAIL', 'FAIL')


def autocross(finish_at_m, complete_at_m):
    """Return topics where the scorer counts the lap at finish_at_m on truth."""
    topics = drive(straight(), complete_at_m, speed=5.)
    # drive() stands still for 50 samples first.
    topics['/lhr/metrics/lap_complete'] = [
        (1.+50*STEP_S+finish_at_m/5., SimpleNamespace(data=True))]
    return topics


def test_autocross_stop_and_finished_are_measured_from_the_scorers_lap():
    """The mission ends its own run 10 m on, and only the scorer's lap sets the line."""
    scorer = load()
    result = scorer.finish_and_stop(autocross(80., 90.), 'autocross')
    # 2.5 m of braking from 5 m/s at 5 m/s², starting at the mission's completion.
    assert result['stop_dist_m'] == pytest.approx(12.5, abs=.25)
    assert result['finish_gap_m'] == pytest.approx(10., abs=.25)
    # 2 s to the mission's completion, 1 s of braking and 2 s until the status says it.
    assert result['finished_after_s'] == pytest.approx(5., abs=.1)


def test_a_mission_that_ends_without_the_scorers_lap_is_no_finish():
    scorer = load()
    topics = autocross(80., 60.)
    del topics['/lhr/metrics/lap_complete']
    result = scorer.finish_and_stop(topics, 'autocross')
    assert result['finished'] and result['mission_finish_s'] > 0
    assert not {'truth_finish_s', 'stop_dist_m', 'finish_gap_m', 'finished_after_s'} & set(result)
    row = judged(scorer, {**result, 'outcome': 'invalid_completion'}, 'autocross')
    assert (row['completes'], row['stops'], row['passed']) == ('FAIL', 'FAIL', False)


def test_the_summary_lists_every_autocross_finish(tmp_path, monkeypatch):
    scorer = load()
    run = tmp_path/'runs/autocross_s1_r1'
    (run/'bag').mkdir(parents=True)
    monkeypatch.setattr(scorer, 'read', lambda bag: autocross(80., 90.))
    scorer.main(str(tmp_path))
    with open(tmp_path/'results.csv', newline='') as stream:
        (row,) = csv.DictReader(stream)
    assert float(row['finish_gap_m']) == pytest.approx(10., abs=.25)
    assert float(row['finished_after_s']) == pytest.approx(5., abs=.1)
    summary = (tmp_path/'summary.md').read_text()
    assert '## Finish on truth' in summary
    line = next(x for x in summary.splitlines()
                if x.startswith('| autocross_s1_r1 |') and x.endswith(
                    f'| {row["finish_gap_m"]} | {row["finished_after_s"]} |'))
    assert row['mission_finish_s'] in line


def test_a_safety_trip_fails_health_and_names_its_check():
    """A frozen cone map's PERCEPTION_STALE reads as that, not as a bare emergency."""
    scorer = load()

    def status(name, latched):
        return SimpleNamespace(message=name, values=[
            SimpleNamespace(key='latched', value=str(latched))])
    topics = drive(straight(), scorer.ACCEL_FINISH_M)
    clean = scorer.finish_and_stop(topics, 'acceleration')
    assert 'tripped' not in clean and judged(scorer, clean, 'acceleration')['passed']
    topics['/lhr/safety/status'] = [
        (1., status('NONE', False)), (2., status('PERCEPTION_STALE', True)),
        (2.05, status('PERCEPTION_STALE', True))]
    topics['/lhr/mission/status'].insert(1, (2.1, SimpleNamespace(data='EMERGENCY')))
    result = scorer.finish_and_stop(topics, 'acceleration')
    assert (result['tripped'], result['emergency']) == ('PERCEPTION_STALE', True)
    row = judged(scorer, result, 'acceleration')
    assert row['health'] == 'FAIL' and not row['passed']
