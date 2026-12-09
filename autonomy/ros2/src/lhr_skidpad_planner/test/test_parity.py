"""Compare the planners on simulated recordings of skidpad inputs."""

import math
from pathlib import Path
import random

from lhr_cpp import bags, parity
from lhr_skidpad_planner.parity import SkidpadAdapter
from lhr_track_builder.skidpad_planner import nose_m
from lhr_track_builder.skidpad_route import SEGMENTS
from lhr_trackgen.skidpad_geometry import route_points, skidpad_cones, staging_y
from lhr_vehicle import load_vehicle
from nav_msgs.msg import Odometry
import pytest
from rosgraph_msgs.msg import Clock
from visualization_msgs.msg import Marker, MarkerArray

TOLERANCES = Path(__file__).parents[1] / 'tolerances.yaml'
STEP_NS = 50_000_000


class _ObservedPlanner:
    """Record the C++ phases and final outputs during a parity run."""

    def __init__(self, planner, phases):
        self.feed = planner.feed
        self._tick = planner.tick
        self.phases = phases

    def tick(self, stamp_ns):
        """Capture each phase transition without changing the output."""
        output = self._tick(stamp_ns)
        phase = output['status']['phase']
        if not self.phases or phase != self.phases[-1]:
            self.phases.append(phase)
        self.last = output
        return output


class _ObservedAdapter(SkidpadAdapter):
    """Expose what the C++ planner reached during the comparison."""

    def __init__(self):
        super().__init__({'color_topic': '/test/colors'})
        self.phases = []

    def cpp(self):
        """Return the C++ planner with phase observation."""
        self.planner = _ObservedPlanner(super().cpp(), self.phases)
        return self.planner


def _cones(noisy):
    rng = random.Random(378)
    cones = MarkerArray()
    for kind, points in skidpad_cones().items():
        for x, y in points:
            marker = Marker(ns=f'{kind}_cones', id=len(cones.markers), action=Marker.ADD)
            marker.header.frame_id = 'map'
            if noisy:
                x += rng.uniform(-0.015, 0.015)
                y += rng.uniform(-0.015, 0.015)
            marker.pose.position.x, marker.pose.position.y = x, y
            cones.markers.append(marker)
    return cones


def _odom(pose):
    x, y, yaw = pose
    odom = Odometry()
    odom.header.frame_id = 'map'
    odom.pose.pose.position.x = x
    odom.pose.pose.position.y = y
    odom.pose.pose.orientation.z = math.sin(yaw / 2)
    odom.pose.pose.orientation.w = math.cos(yaw / 2)
    return odom


def _clock(stamp):
    clock = Clock()
    clock.clock.sec, clock.clock.nanosec = divmod(stamp, 1_000_000_000)
    return clock


def _record(adapter, recording, staging, poses=(), noisy=False):
    cones = _cones(noisy)
    start = 1_000_000_000
    messages = [('/clock', _clock(start), start),
                (adapter.inputs['colors'], cones, start + 1)]
    for index in range(7):
        stamp = start + STEP_NS * (index + 1)
        messages.extend([('/clock', _clock(stamp), stamp),
                         (adapter.inputs['odom'], _odom(staging), stamp + 1),
                         (adapter.inputs['cones'], cones, stamp + 2)])
    for pose in poses:
        stamp += STEP_NS
        messages.extend([('/clock', _clock(stamp), stamp),
                         (adapter.inputs['odom'], _odom(pose), stamp + 1)])
    stamp += STEP_NS
    messages.append(('/clock', _clock(stamp), stamp))
    bags.write_messages(recording, messages)
    return recording


def _compare(adapter, recording):
    return parity.run(adapter, [recording], parity.Tolerances.from_yaml(TOLERANCES), sim_time=True)


@pytest.fixture
def staging():
    """Return the odometry pose with the car staged before the timing line."""
    return (0.0, staging_y(nose_m(load_vehicle())), math.pi / 2)


def test_recorded_staging_and_acquisition(tmp_path, staging):
    """Require matching layout, path and status on the same messages."""
    adapter = _ObservedAdapter()
    recording = _record(adapter, tmp_path / 'staging', staging)
    report = _compare(adapter, recording)
    assert report.passed, report.summary()
    assert adapter.phases == ['WAIT', 'ACQUIRE', 'ENTRY']
    assert adapter.planner.last['path']


def test_recorded_noisy_drive_visits_every_segment(tmp_path, staging):
    """Require matching outputs through all four laps and the exit."""
    adapter = _ObservedAdapter()
    points, _ = route_points(staging[1], 15.0, spacing=0.5)
    poses = [(x, y, math.atan2(y - a[1], x - a[0]))
             for a, (x, y) in zip(points, points[1:])]
    recording = _record(adapter, tmp_path / 'drive', staging, poses, noisy=True)
    report = _compare(adapter, recording)
    assert report.passed, report.summary()
    assert adapter.phases == ['WAIT', 'ACQUIRE', *SEGMENTS, 'DONE']
    assert adapter.planner.last['status']['laps'] == ['right', 'right', 'left', 'left']
    assert not adapter.planner.last['emergency']


def test_recorded_route_fault_stays_latched(tmp_path, staging):
    """Require matching fault, empty path, and emergency after the car returns."""
    adapter = _ObservedAdapter()
    off_route = (2.0, staging[1] + 0.5, staging[2])
    recording = _record(adapter, tmp_path / 'fault', staging, [off_route, staging], noisy=True)
    report = _compare(adapter, recording)
    assert report.passed, report.summary()
    assert adapter.phases == ['WAIT', 'ACQUIRE', 'ENTRY', 'FAULT']
    assert 'off the route' in adapter.planner.last['status']['fault']
    assert adapter.planner.last['path'] == []
    assert adapter.planner.last['emergency']


def test_recorded_comparison_detects_drift(tmp_path, staging):
    """Reject the C++ core when its route window differs from Python's."""
    adapter = _ObservedAdapter()
    adapter.cpp_params['route_ahead_m'] += 1.0
    recording = _record(adapter, tmp_path / 'drift', staging)
    report = _compare(adapter, recording)
    assert not report.passed
    assert report.mismatched
    assert any(problem['path'] == 'path' for problem in report.problems), report.summary()
