"""Tests for scan counts and command age from both detector implementations."""

import json
import math

from report import (
    age, cpp_path_and_command_links, cpp_scans, IDLE_TICK_NS, run, scans_processed,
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
