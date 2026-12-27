"""Scan a track through the topics, as the cone detector does."""

import math

from lhr_cpp.topic_test import running
from lhr_lidar_sim.lidar_sim_node import LidarSimNode
from lhr_vehicle import load_vehicle
from nav_msgs.msg import Odometry
import numpy as np
import pytest
from rclpy.parameter import Parameter
from rclpy.qos import DurabilityPolicy, QoSProfile
from sensor_msgs.msg import PointCloud2
from sensor_msgs_py import point_cloud2
from tf2_msgs.msg import TFMessage
from visualization_msgs.msg import Marker, MarkerArray

LATCHED = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
# The car's own body hides some points and takes seconds to load. Other tests cover it.
FAST = {'self_occlusion': 'none', 'range_noise_std_m': 0.}


def odometry(x, y, yaw, t=5.):
    """Return the pose of the car on flat ground."""
    message = Odometry()
    message.header.stamp.sec = int(t)
    message.pose.pose.position.x, message.pose.pose.position.y = x, y
    message.pose.pose.orientation.z = math.sin(yaw / 2.)
    message.pose.pose.orientation.w = math.cos(yaw / 2.)
    return message


def cone(x, y):
    """Return a track with one blue cone."""
    marker = Marker()
    marker.ns, marker.text = 'left_cones', 'blue'
    marker.pose.position.x, marker.pose.position.y = x, y
    return MarkerArray(markers=[marker])


def on_the_map(cloud, transform, pose):
    """Return the points of a scan on the map, from the published transform."""
    points = point_cloud2.read_points_numpy(cloud, ('x', 'y', 'z')).astype(float)
    move, turn = transform.transform.translation, transform.transform.rotation
    vector, w = np.array([turn.x, turn.y, turn.z]), turn.w
    cross = 2. * np.cross(vector, points)
    points = points + w * cross + np.cross(vector, cross) + [move.x, move.y, move.z]
    yaw = 2. * math.atan2(pose.pose.pose.orientation.z, pose.pose.pose.orientation.w)
    east = points[:, 0] * math.cos(yaw) - points[:, 1] * math.sin(yaw)
    north = points[:, 0] * math.sin(yaw) + points[:, 1] * math.cos(yaw)
    return np.column_stack([east + pose.pose.pose.position.x,
                            north + pose.pose.pose.position.y, points[:, 2]])


def scan(track, pose, **parameters):
    """Return one scan and the transform of the sensor on the car."""
    with running(LidarSimNode, {**FAST, **parameters}) as graph:
        clouds = graph.listen(PointCloud2, '/lhr/lidar/points')
        transforms = graph.listen(TFMessage, '/tf')
        graph.publish(MarkerArray, '/lhr/track/cones', track, LATCHED)
        graph.publish(Odometry, '/lhr/vehicle/odom', pose)
        graph.wait_for(lambda: clouds and transforms)
        return clouds[0], transforms[-1].transforms[0]


@pytest.mark.parametrize('yaw', [0., 2.5])
def test_the_scan_shows_the_cone_where_it_stands_on_the_track(yaw):
    pose = odometry(10., -5., yaw)
    x, y = 10. + 2.5 * math.cos(yaw + .3), -5. + 2.5 * math.sin(yaw + .3)
    cloud, transform = scan(cone(x, y), pose)
    assert cloud.header.frame_id == transform.child_frame_id == 'lidar'
    assert transform.header.frame_id == 'base_link'
    assert cloud.header.stamp == pose.header.stamp
    points = on_the_map(cloud, transform, pose)
    above_ground = points[points[:, 2] > .05]
    assert len(above_ground) > 10
    assert np.hypot(above_ground[:, 0] - x, above_ground[:, 1] - y).max() < .2
    assert above_ground[:, 2].max() < .35


def test_the_ground_is_flat_at_height_zero():
    pose = odometry(0., 0., 0.)
    cloud, transform = scan(cone(500., 0.), pose)
    points = on_the_map(cloud, transform, pose)
    assert len(points) > 1000
    assert np.abs(points[:, 2]).max() < .01


def test_the_sensor_sits_where_the_vehicle_file_puts_it():
    _, transform = scan(cone(5., 0.), odometry(0., 0., 0.))
    move = transform.transform.translation
    assert (move.x, move.y, move.z) == pytest.approx(load_vehicle().lidar_position_m)


def test_each_pose_is_scanned_once():
    with running(LidarSimNode, FAST) as graph:
        clouds = graph.listen(PointCloud2, '/lhr/lidar/points')
        graph.publish(MarkerArray, '/lhr/track/cones', cone(5., 0.), LATCHED)
        graph.run(.3)
        assert clouds == []  # Nothing to scan from before the first pose.
        graph.publish(Odometry, '/lhr/vehicle/odom', odometry(0., 0., 0., t=5.))
        graph.wait_for(lambda: clouds)
        graph.run(.5)
        assert len(clouds) == 1
        graph.publish(Odometry, '/lhr/vehicle/odom', odometry(0., 0., 0., t=6.))
        graph.wait_for(lambda: len(clouds) == 2)
    assert [c.header.stamp.sec for c in clouds] == [5, 6]


def test_the_trackside_boxes_are_in_the_scan_where_the_markers_show_them():
    """Someone who looks at the 3D view sees the same boxes as the cone detector."""
    left, right = cone(5., 1.5).markers[0], cone(5., -1.5).markers[0]
    right.ns, right.text = 'right_cones', 'yellow'
    pose = odometry(0., 0., 0.)
    with running(LidarSimNode, {**FAST, 'clutter_profile': 'trackside'}) as graph:
        clouds = graph.listen(PointCloud2, '/lhr/lidar/points')
        transforms = graph.listen(TFMessage, '/tf')
        boxes = graph.listen(MarkerArray, '/lhr/scene/clutter', LATCHED)
        graph.publish(MarkerArray, '/lhr/track/cones', MarkerArray(markers=[left, right]), LATCHED)
        graph.wait_for(lambda: boxes)
        graph.publish(Odometry, '/lhr/vehicle/odom', pose)
        graph.wait_for(lambda: clouds and transforms)
    points = on_the_map(clouds[0], transforms[-1].transforms[0], pose)
    shown = [(m.pose.position.x, m.pose.position.y) for m in boxes[-1].markers]
    # Each box stands .8 m outside its cone.
    assert shown == [pytest.approx((5., 2.3)), pytest.approx((5., -2.3))]
    for box, (x, y) in zip(boxes[-1].markers, shown):
        near = np.abs(points[:, :2] - (x, y)).max(axis=1) < box.scale.x / 2. + .01
        assert points[near, 2].max() == pytest.approx(box.scale.z, abs=.1)


def test_a_new_mount_moves_the_next_scan_and_its_frame():
    pose = odometry(0., 0., 0.)
    with running(LidarSimNode, FAST) as graph:
        clouds = graph.listen(PointCloud2, '/lhr/lidar/points')
        transforms = graph.listen(TFMessage, '/tf')
        graph.publish(MarkerArray, '/lhr/track/cones', cone(500., 0.), LATCHED)
        refused, = graph.node.set_parameters([Parameter('mount_z_m', value=math.nan)])
        accepted, = graph.node.set_parameters([Parameter('mount_z_m', value=1.5)])
        assert not refused.successful
        assert accepted.successful
        graph.publish(Odometry, '/lhr/vehicle/odom', pose)
        graph.wait_for(lambda: clouds and transforms)
    transform = transforms[-1].transforms[0]
    assert transform.transform.translation.z == 1.5
    # The ground is still at height zero, so the scan is from the new height too.
    assert np.abs(on_the_map(clouds[0], transform, pose)[:, 2]).max() < .01
