"""Check that unlabeled LiDAR output keeps the corrected cone map."""

from lhr_lidar_cone_detector.replay import DetectorReplay
from lhr_perception_common_core import UNKNOWN
from nav_msgs.msg import Odometry
from sensor_msgs_py import point_cloud2
from std_msgs.msg import Header


def _scan(sec, nanosec, x_offset=0.0):
    header = Header()
    header.stamp.sec = sec
    header.stamp.nanosec = nanosec
    header.frame_id = 'base_link'
    return point_cloud2.create_cloud_xyz32(header, [
        (5.0 + x_offset, 2.0, 0.25),
        (5.0 + x_offset, -2.0, 0.25),
    ])


def test_unclassified_scans_still_deduplicate_all_cones():
    """Turning off side inference must preserve the map. The C++ test checks marker IDs."""
    detector = DetectorReplay({
        'classify_sides': False, 'min_cluster_points': 1, 'min_cone_sightings': 1,
        'stack_window_sec': 0.0})
    for sec in (0, 2):
        odom = Odometry()
        odom.header.frame_id = 'map'
        odom.child_frame_id = 'base_link'
        odom.header.stamp.sec = sec
        odom.pose.pose.orientation.w = 1.0
        detector.on_odom(odom)

    detector.on_cloud(_scan(1, 0))
    detector.process()
    first_positions = [entry[:2] for entry in detector.core.cone_map]
    assert len(first_positions) == 2
    assert [entry[2] for entry in detector.core.cone_map] == [1.0, 1.0]

    detector.on_cloud(_scan(1, 500_000_000, x_offset=0.04))
    detector.process()
    assert len(detector.core.cone_map) == 2
    assert [entry[2] for entry in detector.core.cone_map] == [2.0, 2.0]
    assert all(entry[0] > previous[0] for entry, previous in zip(
        detector.core.cone_map, first_positions))
    assert detector.core.cone_sides == [UNKNOWN, UNKNOWN]
    assert detector.core.side_votes == []
