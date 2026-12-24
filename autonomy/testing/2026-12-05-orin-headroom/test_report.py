"""Tests for the report's scan counts and command age, and for headroom.sh's failed starts."""

from contextlib import contextmanager
import csv
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from types import ModuleType, SimpleNamespace

from report import (
    age, cpp_path_and_command_links, cpp_scans, IDLE_TICK_NS, load_cb, run, scans_processed,
)


def test_missing_detector_trace_does_not_count_as_zero_scans():
    """Mark scan counts unavailable when there is no Python callback trace."""
    assert scans_processed({}) is None
    assert scans_processed({'lidar_cone_detector': {'timer:_process': []}}) is None


def test_detector_trace_distinguishes_idle_ticks_from_processed_scans():
    """Count each scan once, including when repeated ticks hold the same scan."""
    trace = {'lidar_cone_detector': {
        'sub:/lhr/lidar/points': [(0, 0, 0, 0, True)],
        'timer:_process': [(1, IDLE_TICK_NS - 1, 0, 0, True)],
    }}
    assert scans_processed(trace) == 0

    trace['lidar_cone_detector']['timer:_process'] += [
        (2, IDLE_TICK_NS, 0, 0, True), (3, IDLE_TICK_NS, 0, 0, True),
    ]
    assert scans_processed(trace) == 1


def test_cpp_scan_records_count_distinct_scans_inside_replay_window(tmp_path):
    """Count processed scans without requiring a cone map for each scan."""
    log = tmp_path / 'launch.log'
    log.write_text(
        '[lidar_cone_detector_cpp-1] [INFO] LHR_HEADROOM_SCAN scan_ns=9 map_ns=11\n'
        '[lidar_cone_detector_cpp-1] [INFO] LHR_HEADROOM_SCAN scan_ns=10 map_ns=20\n'
        '[lidar_cone_detector_cpp-1] [INFO] LHR_HEADROOM_SCAN scan_ns=10 map_ns=20\n'
        '[lidar_cone_detector_cpp-1] [INFO] LHR_HEADROOM_SCAN scan_ns=15 map_ns=0\x1b[0m\n'
        '[lidar_cone_detector_cpp-1] [INFO] LHR_HEADROOM_SCAN scan_ns=30 map_ns=40\n'
    )
    assert cpp_scans(log, 10, 30) == (2, {11: 9, 20: 10, 40: 30})
    assert cpp_scans(tmp_path / 'missing', 10, 30) == (None, {})
    log.write_text('LHR_HEADROOM_SCAN scan_ns=broken map_ns=20\n')
    assert cpp_scans(log, 10, 30) == (None, {})


def test_report_uses_cpp_counts_and_traces_only_uniquely_attributed_commands(tmp_path):
    """Join received cone maps to their scan and preserve missing measurements."""
    ms = 1_000_000

    def row(key, start, stamp=0):
        return f'{key},{start * ms},{5 * ms},0,{stamp * ms}\n'

    cb = tmp_path / 'cb'
    cb.mkdir()
    columns = 'key,start_ns,wall_ns,cpu_ns,stamp_ns\n'
    cones = 'sub:/lhr/perception/cones_classified'
    (cb / 'track_builder.csv').write_text(
        columns + row(cones, 30, 25) + row('timer:200:_on_timer', 40)
        + row(cones, 80, 75) + row('timer:200:_on_timer', 90)
    )
    path = 'sub:/lhr/track/centerline'
    (cb / 'pure_pursuit.csv').write_text(
        columns + row(path, 50, 42) + row('timer:50:_control_loop', 60)
        + row(path, 100, 92) + row('timer:50:_control_loop', 110)
    )
    (tmp_path / 'probe.json').write_text(json.dumps({
        'timed': {'/lhr/vehicle/cmd': [[64 * ms, 62 * ms], [114 * ms, 112 * ms]]},
    }))
    (tmp_path / 'player.json').write_text(json.dumps({
        'start_ns': 0, 'end_ns': 130 * ms,
        'sent': {'/lhr/lidar/points': 4}, 'late_ms': {},
    }))
    (tmp_path / 'proc.csv').write_text('t,name,pid,cpu_s,main_cpu_s,rss_mb\n')
    summary, _ = run(tmp_path)
    assert math.isnan(summary['kept'])
    assert math.isnan(summary['age_p50'])

    (tmp_path / 'launch.log').write_text(
        f'LHR_HEADROOM_SCAN scan_ns={10 * ms} map_ns={25 * ms}\n'
        f'LHR_HEADROOM_SCAN scan_ns={65 * ms} map_ns={75 * ms}\n'
        f'LHR_HEADROOM_SCAN scan_ns={70 * ms} map_ns={75 * ms}\n'
    )
    summary, _ = run(tmp_path)
    assert summary['kept'] == 0.75
    assert summary['age_p50'] == 52.0
    assert summary['cmds'] == 1


def test_python_age_uses_existing_callback_chain():
    """Preserve age reports for recordings made before C++ scan logs."""
    ms = 1_000_000

    def row(start, stamp=0):
        return start * ms, 5 * ms, 0, stamp * ms, True

    cb = {
        'lidar_cone_detector': {
            'sub:/lhr/lidar/points': [row(12, 10)],
            'timer:100:_process': [row(22)],
        },
        'skidpad_planner': {
            'sub:/lhr/sensor/cones_detected': [row(30, 25)],
            'timer:50:_tick': [row(40)],
        },
        'pure_pursuit': {
            'sub:/lhr/track/centerline': [row(50, 42)],
            'timer:50:_control_loop': [row(60)],
        },
    }
    assert age(cb, {'/lhr/vehicle/cmd': [(64 * ms, 62 * ms)]}) == [52.0]


def test_cpp_path_and_command_links_require_unique_ordered_stamps(tmp_path):
    """Follow C++ messages by stamp and reject ambiguous or empty links."""
    log = tmp_path / 'launch.log'
    assert cpp_path_and_command_links(log, 0, 90) == (None, None)
    log.write_text(
        'LHR_HEADROOM_PATH map_ns=20 path_ns=30\n'
        'LHR_HEADROOM_PATH map_ns=20 path_ns=30\n'
        'LHR_HEADROOM_PATH map_ns=20 path_ns=40\n'
        'LHR_HEADROOM_PATH map_ns=25 path_ns=40\n'
        'LHR_HEADROOM_PATH map_ns=0 path_ns=50\n'
        'LHR_HEADROOM_CMD path_ns=30 cmd_ns=65\n'
        'LHR_HEADROOM_CMD path_ns=40 cmd_ns=70\n'
        'LHR_HEADROOM_CMD path_ns=50 cmd_ns=75\n'
        'LHR_HEADROOM_CMD path_ns=80 cmd_ns=79\n'
        'LHR_HEADROOM_CMD path_ns=30 cmd_ns=90\n'
    )
    paths, commands = cpp_path_and_command_links(log, 0, 90)
    assert paths == {30: 20}
    assert commands == {65: 30, 70: 40, 75: 50}
    probe = {'/lhr/vehicle/cmd': [(66, 65), (71, 70), (76, 75), (91, 90)]}
    assert age({}, probe, {20: 10}, paths, commands) == [55 / 1e6]


def test_cpp_path_can_be_followed_from_python_pursuit():
    """Allow a traced C++ planner with the existing Python controller."""
    ms = 1_000_000
    cb = {'pure_pursuit': {
        'sub:/lhr/track/centerline': [(50 * ms, 0, 0, 42 * ms, True)],
        'timer:50:_control_loop': [(60 * ms, 5 * ms, 0, 0, True)],
    }}
    probe = {'/lhr/vehicle/cmd': [(64 * ms, 62 * ms)]}
    assert age(cb, probe, {25 * ms: 10 * ms}, {42 * ms: 25 * ms}) == [52.0]


def python_chain():
    """
    One command at 62 ms through three Python nodes, with two scans waiting.

    The detector tick at 22 ms has scans stamped 8 and 18 ms, and publishes
    its map at 25 ms. The planner ticks at 40 ms, pursuit at 60 ms.
    """
    ms = 1_000_000

    def row(start, stamp=0, wall=5):
        return start * ms, wall * ms, 0, stamp * ms, True

    return row, {
        'lidar_cone_detector': {
            'sub:/lhr/lidar/points': [row(10, 8, 0), row(20, 18, 0)],
            'timer:100:_process': [row(22)],
        },
        'skidpad_planner': {
            'sub:/lhr/sensor/cones_detected': [row(30, 25, 1)],
            'timer:50:_tick': [row(40)],
        },
        'pure_pursuit': {
            'sub:/lhr/track/centerline': [row(50, 42)],
            'timer:50:_control_loop': [row(60)],
        },
    }, {'/lhr/vehicle/cmd': [(64 * ms, 62 * ms)]}


def test_python_detector_is_followed_to_the_scan_it_processed():
    """The newest scan waits for its pose while the detector processes an older one."""
    row, cb, probe = python_chain()
    detector = cb['lidar_cone_detector']
    assert age(cb, probe) == [44.0]  # an old recording: the newest scan
    received = detector['pub:/lhr/sensor/cones_detected/scan_received'] = [row(26, 10, 0)]
    assert age(cb, probe) == [54.0]
    received[0] = row(26, 20, 0)
    assert age(cb, probe) == [44.0]
    # The next tick processes the scan that waited. No new scan arrived, but it counts.
    detector['timer:100:_process'] += [row(32)]
    received[:] = [row(26, 10, 0), row(36, 20, 0)]
    assert scans_processed(cb) == 2


def test_python_skidpad_path_is_followed_to_the_map_that_set_the_layout():
    """A map that does not fit leaves the layout, and so the path, on an older map."""
    row, cb, probe = python_chain()
    planner = cb['skidpad_planner']
    cb['lidar_cone_detector']['sub:/lhr/lidar/points'].insert(0, row(1, 0.5, 0))
    cb['lidar_cone_detector']['timer:100:_process'].insert(0, row(2))
    planner['sub:/lhr/sensor/cones_detected'].insert(0, row(9, 5, 1))
    assert age(cb, probe) == [44.0]
    planner['pub:/lhr/skidpad/layout'] = [row(9.5, 9.5, 0)]
    assert age(cb, probe) == [61.5]
    planner['pub:/lhr/skidpad/layout'] += [row(30.5, 30.5, 0)]
    assert age(cb, probe) == [44.0]


def test_python_stop_without_a_target_has_no_age():
    """A stop does not follow the path that pursuit still holds, as in the C++ trace."""
    row, cb, probe = python_chain()
    pursuit = cb['pure_pursuit']
    pursuit['pub:/lhr/control/lookahead'] = [row(12, 12, 0)]
    assert age(cb, probe) == []
    pursuit['pub:/lhr/control/lookahead'] += [row(63, 62, 0)]
    assert age(cb, probe) == [44.0]


def test_scan_received_with_an_earlier_map_does_not_name_a_later_scan():
    """A tick that published no map keeps the newest scan, not the last map's scan."""
    row, cb, _ = python_chain()
    detector = cb['lidar_cone_detector']
    detector['pub:/lhr/sensor/cones_detected/scan_received'] = [row(26, 10, 0)]
    detector['timer:100:_process'] += [row(32)]
    assert scans_processed(cb) == 2


def test_cbtime_marks_a_python_run_that_never_follows_a_path(tmp_path, monkeypatch):
    """Tell a new recording with no target from an old one, so that a stop has no age."""
    _, cb, probe = python_chain()
    with recorded_node(tmp_path, monkeypatch) as node:
        node.create_publisher(object, '/lhr/control/lookahead', 1)
        node.create_publisher(object, '/lhr/vehicle/cmd', 1).publish(object())
    assert age(cb, probe) == [44.0]
    cb['pure_pursuit'].update(load_cb(tmp_path / 'node.csv', 0, 1))
    assert age(cb, probe) == []


@contextmanager
def recorded_node(tmp_path, monkeypatch, sent=None):
    """Give a fake rclpy node that cbtime wraps, and write its node.csv at the end."""
    sent = [] if sent is None else sent
    exits = []

    class Node:
        def create_publisher(self, _type, topic, _qos):
            return SimpleNamespace(publish=lambda msg: sent.append((topic, msg)))

        def create_subscription(self, _type, _topic, callback, _qos):
            return callback

        def create_timer(self, _period, callback):
            return callback

    fake = ModuleType('rclpy.node')
    fake.Node = Node
    monkeypatch.setitem(sys.modules, 'rclpy', ModuleType('rclpy'))
    monkeypatch.setitem(sys.modules, 'rclpy.node', fake)
    sys.modules['rclpy'].node = fake
    monkeypatch.setattr('atexit.register', exits.append)
    monkeypatch.setattr(sys, 'argv', ['node', '--ros-args', '-r', '__node:=node'])
    monkeypatch.setenv('LHR_CBTIME_DIR', str(tmp_path))
    path = Path(__file__).parent / 'cbtime' / 'sitecustomize.py'
    spec = importlib.util.spec_from_file_location('cbtime_sitecustomize', path)
    spec.loader.exec_module(importlib.util.module_from_spec(spec))
    yield Node()
    (dump,) = exits
    dump()


def test_cbtime_records_the_messages_that_name_a_stage_input(tmp_path, monkeypatch):
    """Record lineage publishes with their stamps, and still publish every message."""
    sent = []
    stamp = SimpleNamespace(sec=2, nanosec=3)
    header = SimpleNamespace(stamp=stamp)
    marker = SimpleNamespace(header=header)
    received = '/lhr/sensor/cones_detected/scan_received'
    published = [
        (received, header), ('/lhr/control/lookahead', marker),
        ('/lhr/sensor/cones_detected', SimpleNamespace(markers=[marker])),
    ]
    with recorded_node(tmp_path, monkeypatch, sent) as node:
        for topic, msg in published:
            node.create_publisher(object, topic, 1).publish(msg)
        node.create_subscription(object, '/map', lambda msg: None, 1)(published[2][1])
        node.create_subscription(object, '/text', lambda msg: None, 1)(SimpleNamespace(data='x'))
    assert sent == published
    with (tmp_path / 'node.csv').open() as file:
        rows = [(r['key'], r['stamp_ns']) for r in csv.DictReader(file)]
    assert rows == [
        # The first row of each topic marks the creation of its publisher.
        (f'pub:{received}', '0'), (f'pub:{received}', '2000000003'),
        ('pub:/lhr/control/lookahead', '0'), ('pub:/lhr/control/lookahead', '2000000003'),
        ('sub:/map', '2000000003'), ('sub:/text', '0'),
    ]


def test_report_traces_cpp_command_back_to_the_scan(tmp_path):
    """Measure only observed commands with a complete C++ source chain."""
    ms = 1_000_000
    (tmp_path / 'player.json').write_text(json.dumps({
        'start_ns': 0, 'end_ns': 100 * ms,
        'sent': {'/lhr/lidar/points': 1}, 'late_ms': {},
    }))
    (tmp_path / 'probe.json').write_text(json.dumps({
        'timed': {'/lhr/vehicle/cmd': [[62 * ms, 61 * ms], [71 * ms, 70 * ms]]},
    }))
    (tmp_path / 'proc.csv').write_text('t,name,pid,cpu_s,main_cpu_s,rss_mb\n')
    (tmp_path / 'launch.log').write_text(
        f'LHR_HEADROOM_SCAN scan_ns={11 * ms} map_ns={21 * ms}\n'
        f'LHR_HEADROOM_PATH map_ns={21 * ms} path_ns={31 * ms}\n'
        f'LHR_HEADROOM_CMD path_ns={31 * ms} cmd_ns={61 * ms}\n'
        f'LHR_HEADROOM_CMD path_ns=0 cmd_ns={70 * ms}\n'
        f'LHR_HEADROOM_CMD path_ns={31 * ms} cmd_ns={75 * ms}\n'
    )
    summary, _ = run(tmp_path)
    assert summary['kept'] == 1
    assert summary['cmds'] == 1
    assert summary['age_p50'] == 50


HERE = Path(__file__).resolve().parent
SLEEP = 'import time\ntime.sleep(60)\n'


def _script(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)


def _headroom(root, detector):
    """Run headroom.sh on the bare detector in a workspace of stand-in programs."""
    here = root / 'autonomy/testing/headroom'
    for name in ('procsample.py', 'probe.py'):
        _script(here / name, SLEEP)
    _script(here / 'player.py', 'import sys\nopen(sys.argv[2], "w").close()\n')
    for name in ('headroom.sh', 'lock.sh'):
        shutil.copy(HERE / name, here)
    for name in ('scripts/_ros_env.sh', 'install/setup.bash'):
        _script(root / 'autonomy/ros2' / name, '')
    if detector:
        _script(root / 'autonomy/ros2' / _detector_path(), f'#!/bin/bash\n{detector}\n')
    for name, body in {'jetperf': 'echo clocks: stock', 'nvpmodel': 'echo NV Power Mode: MAXN',
                       'tegrastats': 'exec sleep 60'}.items():
        _script(root / 'bin' / name, f'#!/bin/bash\n{body}\n')
    environment = {**os.environ, 'PATH': f'{root}/bin:{os.environ["PATH"]}',
                   'OUT_ROOT': str(root / 'runs'), 'BENCH_LOCK': str(root / 'lock'),
                   'SETTLE_S': '1', 'STACK': 'detector-defaults'}
    return subprocess.run(['bash', here / 'headroom.sh', 'label', 'bag'], env=environment,
                          capture_output=True, text=True, timeout=60)


def _detector_path():
    """Return the detector that STACK=detector-defaults starts, from the workspace."""
    return re.search(r'"\$WS/(install/[^"]+)"', (HERE / 'headroom.sh').read_text()).group(1)


def test_headroom_starts_a_detector_that_the_workspace_builds():
    """The script named the Python detector until #382 removed it."""
    _, package, _, folder, executable = _detector_path().split('/')
    assert package == folder
    cmake = (HERE.parents[1] / 'ros2/src' / package / 'CMakeLists.txt').read_text()
    assert f'EXECUTABLE {executable} ' in cmake


def test_headroom_fails_when_the_stack_does_not_run(tmp_path):
    """A stack that is missing, or that stops, must not look like a finished run."""
    for name, detector, reason in (('missing', None, 'lidar_cone_detector'),
                                   ('stopped', 'echo no pose; exit 3', 'no pose')):
        result = _headroom(tmp_path / name, detector)
        assert result.returncode == 1, result
        assert 'the stack stopped in its first 1 s' in result.stderr
        assert reason in result.stderr
        assert 'done' not in result.stdout
        assert not (tmp_path / name / 'runs/label/player.json').exists()


def test_headroom_finishes_when_the_stack_runs(tmp_path):
    result = _headroom(tmp_path, 'exec sleep 60')
    assert result.returncode == 0, result
    assert 'run label done' in result.stdout
