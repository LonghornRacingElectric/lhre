"""The gate scores the braking after an autocross finish, and stops on the way."""

import csv
import importlib.util
import math
from pathlib import Path
from types import SimpleNamespace

from lhr_metrics.reference import paired_centerline, world_geometry
import pytest

TOOLS = Path(__file__).parents[4]/'testing/tools/gate'
WORLD = Path(__file__).parents[1]/'worlds/autocross_seed1.sdf'
STEP_S = .02
SPEED = 4.
FINISH_S = 6.  # sim time of the scorer's lap


def load():
    spec = importlib.util.spec_from_file_location('stop_gate', TOOLS/'score_gate.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def odom(x, y, yaw, speed):
    position = SimpleNamespace(x=x, y=y)
    orientation = SimpleNamespace(x=0., y=0., z=math.sin(yaw/2), w=math.cos(yaw/2))
    return SimpleNamespace(
        pose=SimpleNamespace(pose=SimpleNamespace(position=position, orientation=orientation)),
        twist=SimpleNamespace(twist=SimpleNamespace(linear=SimpleNamespace(x=speed, y=0.))))


def lap_end(side_m=0., from_s=math.inf, to_s=math.inf):
    """
    Drive the center line past the finish at FINISH_S and brake to rest.

    Between from_s and to_s the car is side_m to the left of the line.
    """
    left, right, _ = world_geometry(str(WORLD))
    line = paired_centerline(left, right)
    truth, t, s, speed = [], 0., 0., SPEED
    lengths = [math.dist(a, b) for a, b in zip(line, line[1:])]
    while t < FINISH_S+5.:
        if t > FINISH_S+2.:  # the mission brakes a few metres after the line
            speed = max(0., speed-3.*STEP_S)
        s += speed*STEP_S
        k, rest = 0, s
        while rest > lengths[k]:
            rest -= lengths[k]
            k += 1
        (ax, ay), (bx, by) = line[k], line[k+1]
        yaw, f = math.atan2(by-ay, bx-ax), rest/lengths[k]
        side = side_m if from_s <= t < to_s else 0.
        truth.append((t, odom(ax+f*(bx-ax)-side*math.sin(yaw), ay+f*(by-ay)+side*math.cos(yaw),
                              yaw, speed)))
        t += STEP_S
    return {'/lhr/vehicle/odom_truth': truth,
            '/lhr/metrics/lap_complete': [(FINISH_S, SimpleNamespace(data=True))],
            '/lhr/mission/complete': [(FINISH_S+2., SimpleNamespace(data=True))],
            '/lhr/mission/status': [(0., SimpleNamespace(data='DRIVING')),
                                    (t, SimpleNamespace(data='FINISHED'))]}


def scored(tmp_path, monkeypatch, topics, world=str(WORLD)):
    """Score a one-run campaign; return its results row and its summary."""
    scorer = load()
    run = tmp_path/'runs/autocross_s1_r1'
    (run/'bag').mkdir(parents=True)
    (run/'args.txt').write_text('plant:=kinematic\n')
    (run/'launch.log').write_text('')
    fields = {'outcome': 'lap', 'lap_time_s': '34', 'max_cte': '0.1', 'off_track_count': '0',
              'cones_hit': '0', 'max_pos_error': '0.1', 'lap_invalid_reason': '',
              'reference_world': world, 'v_max': '5.0', 'v_min': '1.0', 'a_lat_max': '3.0',
              'max_accel': '1.0', 'max_decel': '2.0', 'lap_gate_x_m': '18.109467',
              'lap_gate_y_m': '-14.744176', 'lap_gate_tangent_x': '0.589390',
              'lap_gate_tangent_y': '0.807848'}
    (run/'metrics.csv').write_text(','.join(fields)+'\n'+','.join(fields.values())+'\n')
    monkeypatch.setattr(scorer, 'read', lambda bag: topics)
    scorer.main(str(tmp_path))
    with open(tmp_path/'results.csv', newline='') as stream:
        (row,) = csv.DictReader(stream)
    return row, (tmp_path/'summary.md').read_text()


def failed(row):
    return [check for check in load().CHECKS if row[check] != 'pass']


def test_a_stop_in_the_lane_passes(tmp_path, monkeypatch):
    row, summary = scored(tmp_path, monkeypatch, lap_end())
    assert (row['off_track_after_finish'], row['cones_hit_after_finish']) == ('0', '0')
    assert (row['stops_before_finish'], failed(row), row['passed']) == ('0', [], 'True')
    assert 'after the finish |' not in summary


def test_a_car_that_leaves_the_lane_while_it_brakes_fails(tmp_path, monkeypatch):
    """Metrics' own counts stay 0, because it ends its run at the line."""
    row, summary = scored(tmp_path, monkeypatch, lap_end(1.75, from_s=FINISH_S+1.))
    assert (row['outcome'], row['off_track_count'], row['cones_hit']) == ('lap', '0', '0')
    assert int(row['off_track_after_finish']) > 0
    hit = row['cone_ids_after_finish'].split(';')
    assert len(hit) == int(row['cones_hit_after_finish']) > 0
    assert all(name.startswith('cone_blue_') for name in hit)
    assert failed(row) == ['off_course', 'cones'] and row['passed'] == 'False'
    assert f'0 + {row["off_track_after_finish"]} after the finish (FAIL)' in summary
    assert f'cones hit after the finish: {row["cone_ids_after_finish"]}' in summary


def test_an_error_at_the_line_itself_is_not_lost(tmp_path, monkeypatch):
    """The lap message has no stamp, so the second score starts before the line."""
    row, _ = scored(tmp_path, monkeypatch, lap_end(1.75, FINISH_S-.1, FINISH_S-.02))
    assert int(row['off_track_after_finish']) > 0


def test_the_lap_before_the_line_stays_with_metrics(tmp_path, monkeypatch):
    """The scorer must not judge a lap twice, or an old campaign could change its verdict."""
    row, _ = scored(tmp_path, monkeypatch, lap_end(1.75, 1., FINISH_S-1.))
    assert row['off_track_after_finish'] == '0' and row['passed'] == 'True'


def test_a_stop_on_an_unknown_course_does_not_pass(tmp_path, monkeypatch):
    row, summary = scored(tmp_path, monkeypatch, lap_end(), world='/elsewhere/gone.sdf')
    assert (row['off_track_after_finish'], row['cones_hit_after_finish']) == ('', '')
    assert {'off_course', 'cones'} <= set(failed(row))
    assert '0 + unknown after the finish (FAIL)' in summary
    assert 'no course to score the stop on' in summary


def speeds(*parts):
    """Return truth samples with the given (seconds, speed) parts, one each 0.1 s."""
    values = [speed for seconds, speed in parts for _ in range(round(seconds*10))]
    return [(k*.1, 0., 0., speed) for k, speed in enumerate(values)]


@pytest.mark.parametrize('finish', [None, 9.])
@pytest.mark.parametrize(('parts', 'stops'), [
    # Staged, a small roll while the brake opens, the run, the stop at the end.
    (((2, 0.), (1, .3), (1, 0.), (6, 5.), (3, 0.)), []),
    # Two stops on the way. The time is the start of each one.
    (((1, 0.), (2, 5.), (1, 0.), (2, 5.), (1, .05), (3, 5.), (2, 0.)), [3., 6.]),
    # Slow is not a stop, and a stop with a rest of roll is one stop.
    (((1, 0.), (2, 5.), (1, .15), (6, 5.)), []),
    (((1, 0.), (2, 5.), (1, 0.), (1, .3), (1, 0.), (4, 5.)), [3.]),
])
def test_stops_on_the_way(parts, stops, finish):
    assert load().stops_on_the_way(speeds(*parts), finish) == pytest.approx(stops)


def test_a_stop_just_before_the_line_counts_when_the_car_creeps_over_it():
    gate, samples = load(), speeds((1, 0.), (5, 5.), (1, 0.), (2, .3))
    assert gate.stops_on_the_way(samples, 8.) == pytest.approx([6.])
    # With no finish, the car never drove on.
    assert gate.stops_on_the_way(samples, None) == []


@pytest.mark.parametrize(('speed', 'counted'), [(.09, True), (.11, False)])
def test_the_limit_of_a_stop(speed, counted):
    found = load().stops_on_the_way(speeds((1, 5.), (1, speed), (1, 5.)), None)
    assert bool(found) is counted


def test_a_car_that_stops_and_drives_on_fails(tmp_path, monkeypatch):
    topics = lap_end()
    for t, message in topics['/lhr/vehicle/odom_truth']:
        if 2. <= t < 3. or 4. <= t < 4.5:
            message.twist.twist.linear.x = 0.
    row, summary = scored(tmp_path, monkeypatch, topics)
    assert (row['stops_before_finish'], row['first_stop_s']) == ('2', '2.00')
    assert failed(row) == ['nonstop'] and row['passed'] == 'False'
    assert 'stood still on the way 2 times, first at 2.00 s' in summary
