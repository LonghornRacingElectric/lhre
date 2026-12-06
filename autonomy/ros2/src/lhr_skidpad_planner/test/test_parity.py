"""Compare the planners on a recorded staging and acquisition sequence."""

import math
from pathlib import Path

from lhr_cpp import bags, parity
from lhr_skidpad_planner.parity import SkidpadAdapter
from lhr_track_builder.skidpad_planner import nose_m
from lhr_trackgen.skidpad_geometry import skidpad_cones, staging_y
from lhr_vehicle import load_vehicle
from nav_msgs.msg import Odometry
from rosgraph_msgs.msg import Clock
from visualization_msgs.msg import Marker, MarkerArray


def test_recorded_staging_and_acquisition(tmp_path):
    """Require matching layout, path, and decoded status on the same messages."""
    adapter = SkidpadAdapter({'color_topic': '/test/colors'})
    odom = Odometry()
    odom.header.frame_id = 'map'
    odom.pose.pose.position.y = staging_y(nose_m(load_vehicle()))
    odom.pose.pose.orientation.z = math.sqrt(0.5)
    odom.pose.pose.orientation.w = math.sqrt(0.5)
    cones = MarkerArray()
    for kind, points in skidpad_cones().items():
        for x, y in points:
            marker = Marker(ns=f'{kind}_cones', id=len(cones.markers), action=Marker.ADD)
            marker.header.frame_id = 'map'
            marker.pose.position.x, marker.pose.position.y = x, y
            cones.markers.append(marker)
    clock = Clock()
    clock.clock.sec = 1
    messages = [('/clock', clock, 1_000_000_000),
                (adapter.inputs['colors'], cones, 1_000_000_001)]
    for index in range(7):
        stamp = 1_010_000_000 + index * 100_000_000
        clock = Clock()
        clock.clock.sec, clock.clock.nanosec = divmod(stamp, 1_000_000_000)
        messages.extend([('/clock', clock, stamp),
                         (adapter.inputs['odom'], odom, stamp + 1),
                         (adapter.inputs['cones'], cones, stamp + 10_000_000)])
    recording = tmp_path / 'staging'
    bags.write_messages(recording, messages)
    tolerances = parity.Tolerances.from_yaml(Path(__file__).parents[1] / 'tolerances.yaml')
    report = parity.run(adapter, [recording], tolerances, sim_time=True)
    assert report.passed, report.summary()
    assert report.ticks >= 10

    cpp = adapter.cpp()
    assert cpp.feed('odom', adapter.decode('odom', odom), 1_000_000_000) is None
    cpp.feed('colors', adapter.decode('colors', cones), 1_000_000_000)
    for index in range(7):
        cpp.feed('cones', adapter.decode('cones', cones), 1_000_000_000)
    assert cpp.tick(1_000_000_000)['path']
