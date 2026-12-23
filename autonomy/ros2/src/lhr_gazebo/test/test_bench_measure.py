"""
Score made-up bench recordings with the live sensor bench's measure.py.

measure.py (testing/2026-12-06-bench-session) scores a session against the
#358 and #359 Bench Prep pass lines. These tests feed it messages built in
memory, so each verdict and each edge is pinned without a sensor or a bag.
"""

import importlib.util
import json
import math
from pathlib import Path
from types import SimpleNamespace

from lhr_perception.lidar_cone_detector import car_box
from lhr_perception.mount_check import gravity_up
from lhr_vehicle import load_vehicle
import numpy as np
import pytest

MEASURE = Path(__file__).resolve().parents[4] / 'testing/2026-12-06-bench-session/measure.py'
SCAN_NS = 100_000_000  # the Mid-360's 10 Hz
T0 = 1_800_000_000 * 1_000_000_000  # a host-clock time, nanoseconds


@pytest.fixture(scope='module')
def measure():
    spec = importlib.util.spec_from_file_location('bench_measure', MEASURE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _stamp(ns):
    return SimpleNamespace(sec=ns // 1_000_000_000, nanosec=ns % 1_000_000_000)


def _map(cones, stamp_ns=0):
    """Return a MarkerArray-like cone map: one ADD marker per (x, y) or (ns, x, y)."""
    markers = []
    for i, cone in enumerate(cones):
        ns, x, y = cone if len(cone) == 3 else ('cones', *cone)
        markers.append(SimpleNamespace(
            ns=ns, id=i, action=0, header=SimpleNamespace(stamp=_stamp(stamp_ns)),
            pose=SimpleNamespace(position=SimpleNamespace(x=x, y=y))))
    return SimpleNamespace(markers=markers)


def _bag(measure, scans=600, delay_ns=30_000_000, period_ns=SCAN_NS, cones=((5.0, 0.0),),
         status=(), ground=()):
    """
    Return a bag dict as read_bag makes it.

    One scan every period_ns, stamped on the host clock and received 5 ms
    later. One cone map each, published delay_ns after its scan's stamp.
    """
    bag = {topic: [] for topic in (measure.CLOUD, measure.MAP, measure.FUSED, measure.STATUS,
                                   measure.GROUND, measure.IMU, measure.IMAGE, measure.INFO,
                                   '/tf_static')}
    for k in range(scans):
        stamp = T0 + k * period_ns
        bag[measure.CLOUD].append((stamp + 5_000_000, stamp))
        bag[measure.MAP].append((stamp + delay_ns, _map(cones, stamp + delay_ns)))
    bag[measure.STATUS] = [(T0, SimpleNamespace(values=[SimpleNamespace(key='live', value=v)]))
                           for v in status]
    bag[measure.GROUND] = [(T0, SimpleNamespace(data=json.dumps(r))) for r in ground]
    return bag


def _args():
    """Return measure.py's command-line defaults."""
    return SimpleNamespace(skip_s=0.0, match_m=0.5, image='/lhr/sensor/zed2i/left/image_rect',
                           info='/lhr/sensor/zed2i/left/camera_info')


def _verdicts(rep):
    return {what: (value, verdict) for _, what, value, verdict in rep.lines}


def _lidar(measure, bag, cones):
    rep = measure.Report()
    measure.lidar_lines(bag, [{'id': name, 'x': x, 'y': y, 'colour': ''}
                              for name, (x, y) in cones.items()], rep, _args())
    return rep, _verdicts(rep)


def test_the_car_box_is_the_detectors_from_vehicle_yaml(measure):
    """A taped cone inside the car's own body is dropped by the detector, so it is not scored."""
    x_min, x_max, half_width = car_box(load_vehicle())
    assert measure.CAR_BOX == (x_min, x_max, half_width)
    # The CAD body (12/7) put the nose at 2.55 m, so the box ends past 2.5 m.
    assert x_max > 2.5
    for x, y, why in ((x_max - 0.05, 0.0, 'inside the car box'),
                      (x_max + 0.05, 0.0, ''),
                      (1.0, half_width + 0.05, ''),
                      (0.5, 0.0, 'out of range (0.50 m)'),
                      (20.5, 0.0, 'out of range (20.50 m)')):
        assert measure.countable({'x': x, 'y': y}) == why, (x, y)


def test_a_clean_ten_minute_session_passes_every_lidar_line(measure):
    rep, lines = _lidar(measure, _bag(measure, scans=6001, status=['STEER_TRACKING'] * 20),
                        {'c1': (5.0, 0.0)})
    assert {verdict for _, verdict in lines.values()} == {'PASS'}
    assert lines['latency p95 <= 150 ms'][0] == '30 to 130 ms'
    assert rep.numbers['latency_ms']['how'] == 'scan stamp to map stamp'
    assert rep.numbers['cones']['c1'] == {'rate': 1.0, 'median_error_m': 0.0}


@pytest.mark.parametrize('delay_ms,period_ms,p95', [
    (30, 100, '30 to 130 ms PASS'), (100, 100, '100 to 200 ms UNSURE'),
    (160, 400, '160 to 560 ms FAIL')])
def test_latency_is_a_range_between_two_scans(measure, delay_ms, period_ms, p95):
    """The map may come from either of the two newest scans, so the line can be unsure."""
    _, lines = _lidar(measure, _bag(measure, delay_ns=delay_ms * 1_000_000,
                                    period_ns=period_ms * 1_000_000), {'c1': (5.0, 0.0)})
    assert ' '.join(lines['latency p95 <= 150 ms']) == p95


@pytest.mark.parametrize('lag,p95', [(0, '100 to 100 ms PASS'), (1, '200 to 200 ms FAIL')])
def test_a_map_that_names_its_scan_has_one_latency(measure, lag, p95):
    """The detector's scan_received tag (#417) settles which of the two scans it was."""
    bag = _bag(measure, delay_ns=100_000_000)
    scans = bag[measure.CLOUD]
    bag[measure.SCAN] = [(recv, SimpleNamespace(stamp=_stamp(scans[max(0, k - lag)][0])))
                         for k, (recv, _) in enumerate(bag[measure.MAP])]
    _, lines = _lidar(measure, bag, {'c1': (5.0, 0.0)})
    assert ' '.join(lines['latency p95 <= 150 ms']) == p95


def test_a_slow_session_fails_the_maximum_latency(measure):
    """With scans 0.5 s apart and maps 0.4 s late, even the newer scan is over 300 ms."""
    _, lines = _lidar(measure, _bag(measure, scans=1300, delay_ns=400_000_000,
                                    period_ns=500_000_000), {'c1': (5.0, 0.0)})
    assert lines['latency max <= 300 ms'] == ('400 to 900 ms', 'FAIL')


def test_scan_stamps_off_the_host_clock_score_receive_times(measure):
    """If scan stamps are on another clock, such as time since power-on, receive times are used."""
    bag = _bag(measure)
    bag[measure.CLOUD] = [(recv, stamp - T0) for recv, stamp in bag[measure.CLOUD]]
    rep, lines = _lidar(measure, bag, {'c1': (5.0, 0.0)})
    assert rep.numbers['latency_ms']['how'] == 'scan receive to map receive'
    assert lines['latency p95 <= 150 ms'][0] == '25 to 125 ms'


def test_maps_from_before_the_first_recorded_scan_are_not_counted(measure):
    """The recorder can subscribe to the cloud late. Those maps have no scan in the bag."""
    bag = _bag(measure)
    del bag[measure.CLOUD][:30]
    _, lines = _lidar(measure, bag, {'c1': (5.0, 0.0)})
    assert lines['detector handles >= 99% of scans'] == (
        '100.0% (570 maps / 570 scans)', 'PASS')


def test_missed_scans_short_sessions_and_missing_cones_fail(measure):
    bag = _bag(measure, scans=100, cones=((5.0, 0.0), (8.0, 4.0)))
    del bag[measure.MAP][::10]  # every tenth scan gets no map
    rep, lines = _lidar(measure, bag, {'c1': (5.0, 0.0), 'gone': (4.0, -1.5)})
    assert lines['session at least 10 min'] == ('0.2 min', 'FAIL')
    assert lines['detector handles >= 99% of scans'][1] == 'FAIL'
    assert lines['cone c1 in >= 95% of ticks'] == ('100.0%', 'PASS')
    assert lines['cone gone in >= 95% of ticks'] == ('0.0%', 'FAIL')
    assert lines['cone gone median error <= 0.20 m'] == ('-', 'FAIL')
    # The cone at (8, 4) is not taped: it counts once however many maps hold it.
    assert lines['no map cone > 0.5 m from a taped one'] == ('1 cones', 'FAIL')


def test_safety_lines_count_only_lidar_stale(measure):
    _, lines = _lidar(measure, _bag(measure, status=['STEER_TRACKING', 'LIDAR_STALE', '']),
                      {'c1': (5.0, 0.0)})
    assert lines['safety_node never LIDAR_STALE'] == ('1 of 3 ticks', 'FAIL')
    _, lines = _lidar(measure, _bag(measure), {'c1': (5.0, 0.0)})
    assert lines['safety_node never LIDAR_STALE'] == ('no status recorded', 'SKIP')


def test_no_cone_maps_fail_without_a_crash(measure):
    bag = _bag(measure)
    bag[measure.MAP] = []
    _, lines = _lidar(measure, bag, {'c1': (5.0, 0.0)})
    assert lines == {'scans and cone maps': ('600 scans, 0 maps', 'FAIL')}


def test_the_ground_fit_report_shows_the_floor_and_the_fallbacks(measure, capsys):
    def record(reason, roll=0.0, pitch=0.0, offset=0.0):
        return {'reason': reason, 'roll_rad': roll, 'pitch_rad': pitch, 'offset_m': offset}

    records = [record('ok', 0.0, math.radians(1.0), -0.02)] * 3 + [
        record('ok', math.radians(0.5), math.radians(1.2), -0.03), record('too_few_inliers')]
    rep = measure.Report()
    measure.ground_lines(_bag(measure, scans=0, ground=records), rep)
    numbers = rep.numbers['ground_fit']
    assert numbers['scans'] == 5 and numbers['fitted'] == 4
    assert numbers['rejected'] == {'too_few_inliers': 1}
    assert numbers['pitch_deg'] == pytest.approx(1.0)
    assert numbers['offset_m'] == pytest.approx(-0.02)
    assert not rep.lines  # a report, not a pass line
    assert '4 of 5 scans on the fitted floor' in capsys.readouterr().out

    rep = measure.Report()
    measure.ground_lines(_bag(measure, scans=0), rep)
    assert 'ground_fit' not in rep.numbers
    assert 'ground_model band' in capsys.readouterr().out


def _imu_bag(measure, mount_rpy, accel, frame='livox_frame', period_ns=5_000_000):
    """Return a bag with a Mid-360 taped at this URDF roll, pitch, yaw and these IMU samples."""
    bag = _bag(measure, scans=0)
    (cr, sr), (cp, sp), (cy, sy) = ((math.cos(a / 2), math.sin(a / 2)) for a in mount_rpy)
    mount = SimpleNamespace(
        child_frame_id='livox_frame', header=SimpleNamespace(frame_id='base_link'),
        transform=SimpleNamespace(
            translation=SimpleNamespace(x=1.0, y=0.0, z=0.5),
            rotation=SimpleNamespace(
                x=sr * cp * cy - cr * sp * sy, y=cr * sp * cy + sr * cp * sy,
                z=cr * cp * sy - sr * sp * cy, w=cr * cp * cy + sr * sp * sy)))
    bag['/tf_static'] = [(T0, SimpleNamespace(transforms=[mount]))]
    bag[measure.IMU] = [(T0 + k * period_ns, SimpleNamespace(
        header=SimpleNamespace(frame_id=frame),
        linear_acceleration=SimpleNamespace(x=x, y=y, z=z))) for k, (x, y, z) in enumerate(accel)]
    return bag


def _imu(measure, bag, skip_s=0.0):
    rep = measure.Report()
    args = _args()
    args.skip_s = skip_s
    measure.imu_lines(bag, rep, args)
    (line,) = _verdicts(rep).items()
    return rep, line


def test_the_imu_line_passes_when_gravity_matches_the_taped_mount(measure):
    pitch = math.radians(5.0)
    up = 9.81 * gravity_up(0.0, pitch)
    # Small noise about the taped mount: its mean is still on the mount.
    accel = [up + [0.02, -0.02, 0.0], up + [-0.02, 0.02, 0.0]] * 50
    rep, (what, value) = _imu(measure, _imu_bag(measure, (0.0, pitch, 0.0), accel))
    assert what == 'IMU tilt vs taped mount <= 1 deg'
    assert value == ('0.00 deg', 'PASS')
    tilt = rep.numbers['imu_tilt']
    assert set(tilt) == {'roll_deg', 'pitch_deg', 'error_deg'}
    assert tilt['pitch_deg'] == pytest.approx(5.0)
    assert tilt['roll_deg'] == pytest.approx(0.0, abs=1e-9)
    assert tilt['error_deg'] == pytest.approx(0.0, abs=1e-6)


def test_a_tilt_past_the_limit_warns_on_the_imu_line(measure):
    accel = [9.81 * gravity_up(0.0, math.radians(2.0))] * 10
    rep, (_, value) = _imu(measure, _imu_bag(measure, (0.0, 0.0, 0.0), accel))
    assert value == ('2.00 deg', 'WARN')
    assert rep.numbers['imu_tilt']['error_deg'] == pytest.approx(2.0)


def test_an_upside_down_mount_with_yaw_reads_the_mount_row_not_its_column(measure):
    # Roll 180 deg, pitch 7 deg, yaw 90 deg. Base up in the sensor frame is
    # (-sin 7, 0, -cos 7) for any yaw. The third column (sensor z in base) is
    # (0, -sin 7, -cos 7) here, about 9.9 deg away, so a column read warns.
    pitch = math.radians(7.0)
    accel = [9.81 * np.array([-math.sin(pitch), 0.0, -math.cos(pitch)])] * 10
    bag = _imu_bag(measure, (math.pi, pitch, math.pi / 2), accel)
    rep, (_, value) = _imu(measure, bag)
    assert value == ('0.00 deg', 'PASS')
    assert rep.numbers['imu_tilt']['roll_deg'] == pytest.approx(180.0)
    assert rep.numbers['imu_tilt']['pitch_deg'] == pytest.approx(7.0)


def test_non_finite_imu_samples_are_dropped_and_the_report_continues(measure, capsys):
    up = [0.0, 0.0, 9.81]
    accel = [up] * 10 + [[math.nan, 0.0, 9.81], [0.0, math.inf, 9.81]]
    rep, (_, value) = _imu(measure, _imu_bag(measure, (0.0, 0.0, 0.0), accel))
    assert value == ('0.00 deg', 'PASS')
    assert 'dropped 2 non-finite samples' in capsys.readouterr().out


def test_only_non_finite_imu_samples_skip_the_imu_line(measure):
    accel = [[math.nan, 0.0, 9.81]] * 10
    rep, (_, value) = _imu(measure, _imu_bag(measure, (0.0, 0.0, 0.0), accel))
    assert value == ('no finite /livox/imu samples after --skip-s', 'SKIP')
    assert 'imu_tilt' not in rep.numbers


def test_a_push_during_the_window_skips_the_imu_line(measure):
    # 3.5 s at 200 Hz, with a 0.3 g push along x for 0.5 s. Spread is about 0.105.
    still = 9.81 * np.array([0.0, 0.0, 1.0])
    accel = [still] * 600 + [still + [0.3 * 9.81, 0.0, 0.0]] * 100
    rep, (_, value) = _imu(measure, _imu_bag(measure, (0.0, 0.0, 0.0), accel))
    assert value[1] == 'SKIP'
    assert value[0].startswith('sensor not still: spread 0.10')
    assert 'imu_tilt' not in rep.numbers


def test_a_still_sensor_with_bench_noise_is_not_refused(measure):
    # 12/8 bench: about 0.01 g of noise on each axis. Spread is about 0.017.
    noise = np.random.default_rng(0).normal(0.0, 0.01 * 9.81, (700, 3))
    accel = 9.81 * np.array([0.0, 0.0, 1.0]) + noise
    _, (_, value) = _imu(measure, _imu_bag(measure, (0.0, 0.0, 0.0), accel))
    assert value[1] == 'PASS'


def test_the_imu_line_starts_after_skip_s(measure):
    # A tilted first second, then still on the mount. 200 Hz.
    accel = [9.81 * gravity_up(0.0, math.radians(3.0))] * 200 + [[0.0, 0.0, 9.81]] * 200
    bag = _imu_bag(measure, (0.0, 0.0, 0.0), accel)
    assert _imu(measure, bag, skip_s=1.0)[1][1] == ('0.00 deg', 'PASS')
    assert _imu(measure, bag)[1][1][1] == 'WARN'


@pytest.mark.parametrize('samples, frame', [(0, 'livox_frame'), (10, 'imu_link')])
def test_no_imu_or_no_mount_transform_skips_the_imu_line(measure, samples, frame):
    bag = _imu_bag(measure, (0.0, 0.0, 0.0), [(0.0, 0.0, 9.81)] * samples, frame)
    rep, (_, value) = _imu(measure, bag)
    assert value == ('no /livox/imu or no transform for its frame', 'SKIP')
    assert 'imu_tilt' not in rep.numbers


def _camera_bag(measure, frames, period_ns, fused):
    """Return a bag with images at these frames, one fused map and a ZED 1 m up facing x."""
    bag = _bag(measure, scans=0)
    bag[measure.IMAGE] = [(T0 + k * period_ns, T0 + k * period_ns) for k in frames]
    bag[measure.FUSED] = [(T0, _map(fused))]
    optical = SimpleNamespace(
        child_frame_id='zed_left_optical', header=SimpleNamespace(frame_id='base_link'),
        transform=SimpleNamespace(
            translation=SimpleNamespace(x=0.0, y=0.0, z=1.0),
            # x forward to z forward: optical x is base -y, optical y is base -z.
            rotation=SimpleNamespace(x=-0.5, y=0.5, z=-0.5, w=0.5)))
    bag['/tf_static'] = [(T0, SimpleNamespace(transforms=[optical]))]
    info = SimpleNamespace(header=SimpleNamespace(frame_id='zed_left_optical'),
                           p=[500.0, 0, 640.0, 0, 0, 500.0, 360.0, 0, 0, 0, 1, 0],
                           width=1280, height=720)
    bag[measure.INFO] = [(T0, info)]
    return bag


def test_camera_lines_score_rate_drops_and_colours_in_view(measure):
    cones = [{'id': 'b1', 'x': 5.0, 'y': 1.0, 'colour': 'blue'},
             {'id': 'y1', 'x': 5.0, 'y': -1.0, 'colour': 'yellow'},
             {'id': 'o1', 'x': 8.0, 'y': 0.0, 'colour': 'orange'},
             {'id': 'behind', 'x': -5.0, 'y': 0.0, 'colour': 'blue'}]
    fused = [('blue_cones', 5.0, 1.0), ('yellow_cones', 5.02, -1.0), ('unknown_cones', 8.0, 0.0),
             ('orange_cones', 6.5, 3.0)]
    rep = measure.Report()
    measure.camera_lines(_camera_bag(measure, range(161), 62_500_000, fused), cones, rep,
                         _args())
    lines = _verdicts(rep)
    assert lines['images >= 15 Hz'] == ('16.0 Hz (161 frames)', 'PASS')
    assert lines['dropped frames < 1%'] == ('0.00% (0 missing)', 'PASS')
    # The cone behind the camera is not counted; o1 is in view but not coloured.
    assert lines['colours >= 90% correct (final map)'] == ('67% (2 of 3)', 'FAIL')
    assert lines['no coloured cone that is not there'] == ('1 cones', 'FAIL')


def test_dropped_frames_are_counted_from_gaps(measure):
    frames = [k for k in range(161) if k not in (40, 80, 81)]
    rep = measure.Report()
    measure.camera_lines(_camera_bag(measure, frames, 62_500_000, []), [], rep, _args())
    assert _verdicts(rep)['dropped frames < 1%'] == ('1.86% (3 missing)', 'FAIL')


def test_no_camera_skips_every_camera_line(measure):
    rep = measure.Report()
    measure.camera_lines(_bag(measure, scans=0), [], rep, _args())
    assert {verdict for _, verdict in _verdicts(rep).values()} == {'SKIP'}
    assert len(rep.lines) == 4


def test_the_layout_takes_either_spelling_of_colour(measure, tmp_path):
    (tmp_path / 'a.csv').write_text('id,x,y,colour\nb1, 3.0 ,1.5,Blue\n')
    (tmp_path / 'b.csv').write_text('id,x,y,color\no1,10,-1.5,orange\n')
    assert measure.read_layout(tmp_path / 'a.csv') == [
        {'id': 'b1', 'x': 3.0, 'y': 1.5, 'colour': 'blue'}]
    assert measure.read_layout(tmp_path / 'b.csv')[0]['colour'] == 'orange'
