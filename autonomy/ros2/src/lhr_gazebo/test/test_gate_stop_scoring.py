"""The gate scores the start, stops on the way, and the braking after an autocross finish."""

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
READY_AT, GO_AT = -8.1, -3.1  # the car starts to move at 0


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
    Stand at the start, drive the center line past the finish at FINISH_S and brake to rest.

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
    staged = [(READY_AT+k*STEP_S, odom(*line[0], 0., 0.)) for k in range(round(-READY_AT/STEP_S))]
    return {'/lhr/vehicle/odom_truth': staged+truth,
            '/lhr/metrics/lap_complete': [(FINISH_S, SimpleNamespace(data=True))],
            '/lhr/mission/complete': [(FINISH_S+2., SimpleNamespace(data=True))],
            '/lhr/mission/status': [(READY_AT, SimpleNamespace(data='READY')),
                                    (GO_AT, SimpleNamespace(data='DRIVING')),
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


@pytest.mark.parametrize(('pause', 'failures'), [(.17, []), (1., ['health']), (1.5, ['health'])])
def test_a_run_fails_when_the_clock_of_the_simulation_stops(
        tmp_path, monkeypatch, pause, failures):
    """Every time of the run is in sim time, so no other check shows the pause (#715)."""
    topics = lap_end()
    end = topics['/lhr/mission/status'][-1][0]
    times = [k/100 for k in range(round(READY_AT*100), round(end*100)+1)]
    topics['/clock'] = [
        (t, SimpleNamespace(clock=SimpleNamespace(sec=math.floor(t), nanosec=round(t % 1*1e9))))
        for t in times if not 2. < t < 2.+pause]
    row, summary = scored(tmp_path, monkeypatch, topics)
    assert (row['clock_pause_s'], failed(row)) == (f'{pause:.3f}', failures)
    assert (f'sim clock paused for {pause:.3f} s' in summary) is bool(failures)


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


def start(states, moves_at, speed=5.):
    """Return the topics of a start: the mission states, and a car that moves at one time."""
    truth = [(k*.02, odom(0., 0., 0., speed if k*.02 >= moves_at else 0.)) for k in range(1000)]
    return {'/lhr/vehicle/odom_truth': truth, '/lhr/mission/status': [
        (t, SimpleNamespace(data=state)) for t, state in states]}


@pytest.mark.parametrize(('states', 'moves_at', 'ready_s', 'still_s'), [
    ([(1., 'IDLE'), (2., 'READY'), (4., 'READY'), (7., 'DRIVING'), (8., 'DRIVING')], 10., 5., 3.),
    # Only the READY just before the go counts.
    ([(1., 'READY'), (6., 'IDLE'), (7., 'READY'), (8., 'DRIVING')], 11., 1., 3.),
    ([(1., 'IDLE'), (2., 'DRIVING')], 5., 0., 3.),
    # The car rolled away in READY.
    ([(1., 'READY'), (6., 'DRIVING')], 4., 5., -2.),
])
def test_the_times_of_a_start(states, moves_at, ready_s, still_s):
    assert load().start_timing(start(states, moves_at)) == {
        'ready_s': pytest.approx(ready_s), 'still_s': pytest.approx(still_s, abs=.021)}


def test_a_push_to_the_line_before_ready_is_not_the_start():
    topics = start([(1., 'IDLE'), (3., 'READY'), (8., 'DRIVING')], 11.)
    topics['/lhr/vehicle/odom_truth'][50] = (1., odom(0., 0., 0., 1.))
    assert load().start_timing(topics)['still_s'] == pytest.approx(3., abs=.021)


def test_a_start_that_never_was_has_no_times():
    gate = load()
    assert gate.start_timing(start([(1., 'READY')], 4.)) == {}
    assert gate.start_timing({}) == {}
    assert gate.start_timing(start([(1., 'READY'), (6., 'DRIVING')], 99.)) == {
        'ready_s': pytest.approx(5.)}


@pytest.mark.parametrize(('ready_at', 'go_at', 'passes'), [
    (-8., -3., True),
    # One period of the mission status short, which its receive time can be.
    (-7.91, -2.91, True),
    (-7.91, -3., True),
    (-7.8, -3., False),
    (-7.8, -2.8, False),
    (-8., .5, False),
])
def test_a_start_that_is_too_early_fails(tmp_path, monkeypatch, ready_at, go_at, passes):
    topics = lap_end()
    ready, driving, finished = topics['/lhr/mission/status']
    topics['/lhr/mission/status'] = [(ready_at, ready[1]), (go_at, driving[1]), finished]
    row, summary = scored(tmp_path, monkeypatch, topics)
    assert failed(row) == ([] if passes else ['start'])
    assert row['passed'] == str(passes)
    times = f'{go_at-ready_at:.2f} s in READY, first motion {-go_at:.2f} s after DRIVING'
    assert (times in summary) is not passes


def test_a_run_without_a_start_fails_it(tmp_path, monkeypatch):
    topics = lap_end()
    topics['/lhr/mission/status'] = topics['/lhr/mission/status'][-1:]
    row, _ = scored(tmp_path, monkeypatch, topics)
    assert (row['start'], row['ready_s'], row['still_s']) == ('FAIL', '', '')
