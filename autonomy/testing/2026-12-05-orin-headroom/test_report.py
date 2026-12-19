"""Tests for missing and empty detector telemetry."""

from report import IDLE_TICK_NS, scans_processed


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
