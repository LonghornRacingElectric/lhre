"""Check scan-time transforms, ground rejection, and missing-TF handling."""

from builtin_interfaces.msg import Time
from geometry_msgs.msg import TransformStamped
from lhr_lidar_cone_detector.replay import DetectorReplay
from lhr_perception_common_core import rigid_transform_matrix
from lhr_vehicle import load_vehicle
from nav_msgs.msg import Odometry
import numpy as np
import pytest
from scipy.spatial.transform import Rotation
from sensor_msgs.msg import PointField
from sensor_msgs_py import point_cloud2
from std_msgs.msg import Header, String


@pytest.fixture
def detector():
    # The subject of these tests is one scan, so the map takes its cones at once.
    return DetectorReplay({'min_cluster_points': 1, 'min_cone_sightings': 1})


def mount_transform(stamp=10, angles=(0.15, 0.3, -0.2)):
    tf = TransformStamped()
    tf.header.frame_id = 'base_link'
    tf.header.stamp.sec = stamp
    tf.child_frame_id = 'lidar'
    tf.transform.translation.x, tf.transform.translation.y, tf.transform.translation.z = (
        load_vehicle().lidar_position_m)
    q = Rotation.from_euler('xyz', angles).as_quat()
    tf.transform.rotation.x, tf.transform.rotation.y = float(q[0]), float(q[1])
    tf.transform.rotation.z, tf.transform.rotation.w = float(q[2]), float(q[3])
    return tf


def odometry(stamp=10, x=3.0, y=-2.0, yaw=0.7):
    msg = Odometry()
    msg.header.frame_id = 'map'
    msg.header.stamp.sec = stamp
    msg.child_frame_id = 'base_link'
    msg.pose.pose.position.x = x
    msg.pose.pose.position.y = y
    q = Rotation.from_euler('z', yaw).as_quat()
    msg.pose.pose.orientation.z, msg.pose.pose.orientation.w = float(q[2]), float(q[3])
    # These explain every step between the poses of the tests, so none is a jump.
    msg.twist.twist.linear.x, msg.twist.twist.angular.z = 300., 4.
    return msg


def cloud_in_sensor(base_points, mount, stamp=10):
    q = mount.transform.rotation
    rotation = Rotation.from_quat([q.x, q.y, q.z, q.w])
    t = mount.transform.translation
    points = rotation.inv().apply(np.asarray(base_points) - [t.x, t.y, t.z])
    header = Header(frame_id='lidar')
    header.stamp.sec = stamp
    return point_cloud2.create_cloud_xyz32(header, points)


def test_full_transform_matches_independent_rotation():
    tf = mount_transform()
    points = np.array([[1.0, 2.0, 3.0], [-2.0, 1.0, 0.0]])
    expected = Rotation.from_euler('xyz', (0.15, 0.3, -0.2)).apply(points)
    expected += load_vehicle().lidar_position_m
    matrix = np.array(rigid_transform_matrix(tf.transform))
    assert np.allclose(points @ matrix[:3, :3].T + matrix[:3, 3], expected)


def test_pitched_mount_filters_ground_body_and_out_of_range_returns(detector):
    mount = mount_transform()
    detector.tf_buffer.set_transform(mount, 'test')
    detector.on_odom(odometry())
    base_points = [[7.0, 2.0, 0.25], [7.05, 2.0, 0.27],
                   [7.0, 1.0, 0.0], [0.0, 0.0, 0.25], [50.0, 2.0, 0.25]]
    cloud = cloud_in_sensor(base_points, mount)
    detector.on_cloud(cloud)
    detector.process()
    assert len(detector.core.cone_map) == 1
    expected = Rotation.from_euler('z', 0.7).apply([7.025, 2.0, 0.26])[:2] + [3., -2.]
    assert detector.core.cone_map[0][:2] == pytest.approx(expected, abs=1e-5)


def test_delayed_cloud_uses_old_pose_and_old_mount(detector):
    detector.tf_buffer.set_transform(mount_transform(), 'test')
    detector.tf_buffer.set_transform(mount_transform(stamp=11, angles=(0., 0., 0.)), 'test')
    detector.on_odom(odometry())
    detector.on_odom(odometry(stamp=11, x=100., y=100., yaw=-1.))
    detector.on_cloud(cloud_in_sensor([[7., 2., 0.25]], mount_transform()))
    detector.process()
    expected = Rotation.from_euler('z', 0.7).apply([7., 2., 0.25])[:2] + [3., -2.]
    assert detector.core.cone_map[0][:2] == pytest.approx(expected, abs=1e-5)


def test_a_jump_of_the_odometry_clears_the_map_the_queue_and_the_poses(detector):
    mount = mount_transform(angles=(0., 0., 0.))
    detector.tf_buffer.set_transform_static(mount, 'test')
    assert not detector.on_odom(odometry())
    detector.on_cloud(cloud_in_sensor([[7., 2., 0.25]], mount))
    detector.process()
    assert len(detector.core.cone_map) == 1
    # This scan waits for its pose, and the EKF starts again at its origin.
    detector.on_cloud(cloud_in_sensor([[7., 2., 0.25]], mount, stamp=11))
    restarted = odometry(stamp=12, x=0., y=0., yaw=0.)
    still = odometry(stamp=10)
    still.twist = restarted.twist = Odometry().twist
    detector.on_odom(still)
    assert detector.on_odom(restarted)
    assert not detector.core.cone_map
    assert not detector.pending
    # Without the clear, tf2 would find a pose at 11 s between the two origins.
    detector.on_cloud(cloud_in_sensor([[7., 2., 0.25]], mount, stamp=11))
    assert not detector.process()
    detector.on_cloud(cloud_in_sensor([[7., 2., 0.25]], mount, stamp=12))
    assert detector.process()
    assert detector.core.cone_map[0][:2] == pytest.approx([7., 2.], abs=1e-5)


def test_a_mission_reset_clears_the_map(detector):
    mount = mount_transform(angles=(0., 0., 0.))
    detector.tf_buffer.set_transform_static(mount, 'test')
    detector.on_odom(odometry())
    detector.on_cloud(cloud_in_sensor([[7., 2., 0.25]], mount))
    detector.process()
    for state in ('OFF', 'READY', 'DRIVING', 'EMERGENCY'):
        assert not detector.on_mission(String(data=state))
    assert len(detector.core.cone_map) == 1
    assert detector.on_mission(String(data='OFF'))
    assert not detector.core.cone_map


def pending(detector):
    return [cloud for cloud, _ in detector.pending]


def set_stamp(header, stamp_ns):
    header.stamp.sec, header.stamp.nanosec = divmod(stamp_ns, 10**9)


def test_missing_transform_retries_then_processes(detector):
    cloud = cloud_in_sensor([[7., 2., 0.25]], mount_transform())
    detector.on_cloud(cloud)
    detector.process()
    assert not detector.core.cone_map
    assert pending(detector) == [cloud]
    detector.tf_buffer.set_transform(mount_transform(), 'test')
    detector.on_odom(odometry())
    detector.process()
    assert len(detector.core.cone_map) == 1
    assert not detector.pending


@pytest.mark.parametrize('field', ['position', 'orientation'])
@pytest.mark.parametrize('value', [np.nan, np.inf, -np.inf])
def test_a_non_finite_pose_puts_no_cone_on_the_map(detector, field, value):
    """An infinite pose must not raise from the node's timer (#564)."""
    mount = mount_transform(angles=(0., 0., 0.))
    detector.tf_buffer.set_transform_static(mount, 'test')
    bad = odometry(stamp=10)
    getattr(bad.pose.pose, field).x = value
    detector.on_odom(bad)
    detector.on_cloud(cloud_in_sensor([[7., 2., 0.25]], mount, stamp=10))
    assert not detector.process()
    assert not detector.core.cone_map
    # The next scan with a finite pose is processed as usual.
    detector.on_odom(odometry(stamp=11))
    detector.on_cloud(cloud_in_sensor([[7., 2., 0.25]], mount, stamp=11))
    assert detector.process()
    assert len(detector.core.cone_map) == 1
    assert np.isfinite(detector.core.cone_map).all()


def test_each_map_names_its_scan_by_receive_time(detector):
    received_ns = 10 * 10**9 + 30_000_000
    detector.on_cloud(cloud_in_sensor([[7., 2., 0.25]], mount_transform()), received_ns)
    detector.process(received_ns)  # no pose yet, so no map and no tag
    assert detector.map_received_ns is None
    detector.tf_buffer.set_transform(mount_transform(), 'test')
    detector.on_odom(odometry())
    detector.process(received_ns + 100_000_000)
    assert detector.map_received_ns == received_ns


def test_scan_waiting_for_its_pose_is_not_replaced_by_the_next_scan(detector):
    # Every tick lands after its scan but before that scan's pose (#402).
    # One pending slot let each new scan replace the one whose pose had just
    # arrived, so no scan was ever processed. Now each is processed a tick late.
    mount = mount_transform(angles=(0., 0., 0.))
    detector.tf_buffer.set_transform_static(mount, 'test')
    detector.on_odom(odometry())
    scans = [10 * 10**9 + k * 100_000_000 for k in range(1, 6)]
    processed = []
    for scan_ns in scans:
        cloud = cloud_in_sensor([[7., 2., 0.25]], mount)
        set_stamp(cloud.header, scan_ns)
        detector.on_cloud(cloud)
        detector.process()
        processed.append(detector.core.last_scan_ns)
        pose = odometry()
        set_stamp(pose.header, scan_ns + 20_000_000)
        detector.on_odom(pose)
    assert processed == [None] + scans[:-1]
    assert len(detector.core.cone_map) == 1


def test_newest_scan_with_its_pose_wins_and_older_ones_leave(detector):
    mount = mount_transform(angles=(0., 0., 0.))
    detector.tf_buffer.set_transform_static(mount, 'test')
    for pose_ns in (10 * 10**9, 11 * 10**9):
        pose = odometry()
        set_stamp(pose.header, pose_ns)
        detector.on_odom(pose)
    for scan_ns in (10_200_000_000, 10_500_000_000):
        cloud = cloud_in_sensor([[7., 2., 0.25]], mount)
        set_stamp(cloud.header, scan_ns)
        detector.on_cloud(cloud)
    detector.process()
    assert detector.core.last_scan_ns == 10_500_000_000
    assert not detector.pending


def test_missing_transform_expires_without_latest_pose_fallback(detector):
    detector.on_cloud(cloud_in_sensor([[7., 2., 0.25]], mount_transform()))
    detector.transform_wait_sec = -1.0
    detector.process()
    assert not detector.pending
    assert not detector.core.cone_map


def test_zero_stamp_is_rejected_instead_of_using_latest_transform(detector):
    detector.on_cloud(cloud_in_sensor([[7., 2., 0.25]], mount_transform(), stamp=0))
    detector.process()
    assert not detector.pending
    assert not detector.core.cone_map


def test_vehicle_roll_and_pitch_are_preserved_in_map_transform(detector):
    mount = mount_transform()
    detector.tf_buffer.set_transform(mount, 'test')
    pose = odometry()
    rotation = Rotation.from_euler('xyz', (0.1, -0.15, 0.7))
    q = rotation.as_quat()
    orientation = pose.pose.pose.orientation
    orientation.x, orientation.y = float(q[0]), float(q[1])
    orientation.z, orientation.w = float(q[2]), float(q[3])
    detector.on_odom(pose)
    detector.on_cloud(cloud_in_sensor([[7., 2., 0.25]], mount))
    detector.process()
    expected = rotation.apply([7., 2., 0.25])[:2] + [3., -2.]
    assert detector.core.cone_map[0][:2] == pytest.approx(expected, abs=1e-5)


def test_nonfinite_returns_do_not_poison_clustering(detector):
    mount = mount_transform(angles=(0., 0., 0.))
    detector.tf_buffer.set_transform(mount, 'test')
    detector.on_odom(odometry())
    x, y, z = load_vehicle().lidar_position_m
    header = Header(frame_id='lidar')
    header.stamp.sec = 10
    points = [[7. - x, 2. - y, 0.25 - z], [np.inf, 0., 0.], [np.nan, 0., 0.]]
    detector.on_cloud(point_cloud2.create_cloud_xyz32(header, points))
    detector.process()
    assert len(detector.core.cone_map) == 1
    assert np.isfinite(detector.core.cone_map).all()


def test_orions_nose_and_front_wing_are_part_of_the_car(detector):
    # A Mid-360 that sees its own car (lhr_lidar_sim's self-occlusion): returns
    # on the nose and the front wing tips, 2.1 to 2.55 m ahead of base_link
    # in the CAD, must not become cones. A cone farther out still must.
    mount = mount_transform()
    detector.tf_buffer.set_transform(mount, 'test')
    detector.on_odom(odometry())
    car = [[2.50, 0.0, 0.30], [2.20, 0.0, 0.40], [2.15, 0.67, 0.20], [2.15, -0.67, 0.20]]
    cone = [[5.0, 1.8, 0.25]]
    detector.on_cloud(cloud_in_sensor(car + cone, mount))
    detector.process()
    assert len(detector.core.cone_map) == 1
    expected = Rotation.from_euler('z', 0.7).apply([5.0, 1.8, 0.25])[:2] + [3., -2.]
    assert detector.core.cone_map[0][:2] == pytest.approx(expected, abs=1e-5)


def test_last_scan_holds_the_scans_detections_before_the_map_merges_them(detector):
    # evaluate_recordings scores these, so the map's running average must not
    # stand in for what one scan saw.
    mount = mount_transform(angles=(0., 0., 0.))
    detector.tf_buffer.set_transform_static(mount, 'test')
    assert detector.core.last_scan is None
    for stamp_ns, x in ((10 * 10**9, 7.0), (10 * 10**9 + 100_000_000, 7.2)):
        pose = odometry(x=0., y=0., yaw=0.)
        set_stamp(pose.header, stamp_ns)
        detector.on_odom(pose)
        cloud = cloud_in_sensor([[x, 2., .25]], mount)
        set_stamp(cloud.header, stamp_ns)
        detector.on_cloud(cloud)
        detector.process()
        assert detector.core.last_scan[0] == stamp_ns
    # The 0.5 s stack holds both scans' returns: one cluster at their mean,
    # 7.1 m. The map averages that with the first scan's 7.0 m.
    assert np.array(detector.core.last_scan[1]) == pytest.approx(
        np.array([[7.1, 2.]]), abs=1e-5)
    assert len(detector.core.cone_map) == 1
    assert detector.core.cone_map[0][:2] == pytest.approx([7.05, 2.], abs=1e-5)


def timed_cloud(sensor_points, times_ns, stamp_ns):
    """Return a cloud with the Mid-360 driver's float64 per-point time in ns."""
    fields = [PointField(name=name, offset=4 * index, datatype=PointField.FLOAT32, count=1)
              for index, name in enumerate('xyz')]
    fields.append(PointField(name='timestamp', offset=12, datatype=PointField.FLOAT64, count=1))
    header = Header(frame_id='lidar')
    set_stamp(header, stamp_ns)
    return point_cloud2.create_cloud(
        header, fields, [(*point, time) for point, time in zip(sensor_points, times_ns)])


def arc_pose(time_s, speed=10., yaw_rate=1.):
    """Return (x, y, yaw) of a car that drives a circle at gate speed."""
    yaw = yaw_rate * time_s
    radius = speed / yaw_rate
    return radius * np.sin(yaw), radius * (1. - np.cos(yaw)), yaw


@pytest.mark.parametrize('stamp_ns', [
    99 * 10**8, 10 * 10**9], ids=['stamped at first point', 'stamped at last point'])
def test_moving_scan_puts_its_cone_in_the_right_place(detector, stamp_ns):
    # At 10 m/s and 1 rad/s the car moves 1 m and turns 6 deg in one 100 ms
    # frame. Each return of one cone carries its own time in the frame. Only
    # with the pose at each return's time do the returns stack at the cone.
    # livox_ros_driver2 stamps a frame at its first point, and lhr_lidar_sim
    # at its last.
    mount = mount_transform(angles=(0., 0., 0.))
    detector.tf_buffer.set_transform_static(mount, 'test')
    end_ns = 10 * 10**9
    for step in range(-20, 2):
        x, y, yaw = arc_pose(step * 0.01)
        pose = odometry(x=x, y=y, yaw=yaw)
        set_stamp(pose.header, end_ns + step * 10_000_000)
        detector.on_odom(pose)
    cone = np.array([7., 5.])
    angles = np.linspace(0., 2. * np.pi, 36, endpoint=False)
    times_s = np.linspace(-0.1, 0., len(angles))
    sensor_points = []
    for angle, time_s in zip(angles, times_s):
        x, y, yaw = arc_pose(time_s)
        surface = [*(cone + 0.1 * np.array([np.cos(angle), np.sin(angle)])), 0.25]
        base = Rotation.from_euler('z', yaw).inv().apply(np.subtract(surface, [x, y, 0.]))
        sensor_points.append(base - load_vehicle().lidar_position_m)
    detector.on_cloud(timed_cloud(sensor_points, end_ns + times_s * 1e9, stamp_ns))
    detector.process()
    assert detector.core.last_scan_ns == stamp_ns
    assert len(detector.core.cone_map) == 1
    # A straight line between the poses at the frame's ends misses the arc by
    # 1.25 cm at most.
    assert detector.core.cone_map[0][:2] == pytest.approx(cone, abs=0.03)


def test_cloud_waits_for_the_pose_at_its_last_point_then_expires(detector):
    # The driver's stamp is the first point's time. The pose at the stamp is
    # here, but the one at the last point never comes, so no pose stands in.
    detector.tf_buffer.set_transform_static(mount_transform(angles=(0., 0., 0.)), 'test')
    detector.on_odom(odometry())
    cloud = timed_cloud([[5., 2., 0.], [5., 2., 0.]], [10e9, 10.1e9], 10 * 10**9)
    detector.on_cloud(cloud)
    detector.transform_wait_sec = 60.
    detector.process()
    assert pending(detector) == [cloud]
    assert detector.core.last_scan_ns is None
    detector.transform_wait_sec = -1.
    detector.process()
    assert not detector.pending
    assert detector.core.last_scan_ns is None
    assert not detector.core.cone_map


@pytest.mark.parametrize('bad_time', ['first', 'last'])
def test_an_infinite_pose_at_a_point_time_puts_no_cone_on_the_map(detector, bad_time):
    """Deskewing looks up two more poses, and an infinite one stopped the node (#564)."""
    mount = mount_transform(angles=(0., 0., 0.))
    detector.tf_buffer.set_transform_static(mount, 'test')
    stamp_ns, step_ns = 10 * 10**9, 10_000_000
    bad_ns = stamp_ns + {'first': -2, 'last': 2}[bad_time] * step_ns
    # tf2 interpolates, so the good poses next to the stamp keep its pose finite.
    for step in range(-2, 3):
        odom = odometry()
        set_stamp(odom.header, stamp_ns + step * step_ns)
        if stamp_ns + step * step_ns == bad_ns:
            odom.pose.pose.position.x = np.inf
        detector.on_odom(odom)
    times = np.array([stamp_ns - 2 * step_ns, stamp_ns + 2 * step_ns], dtype=float)
    point = np.subtract([7., 2., 0.25], load_vehicle().lidar_position_m)
    detector.on_cloud(timed_cloud([point, point], times, stamp_ns))
    assert np.isfinite(detector.tf_buffer.lookup_transform_core(
        'map', 'base_link', Time(sec=10)).transform.translation.x)
    detector.process()
    assert not detector.core.cone_map and pending(detector)


def test_cloud_with_point_times_far_from_its_stamp_is_dropped(detector):
    mount = mount_transform(angles=(0., 0., 0.))
    detector.tf_buffer.set_transform_static(mount, 'test')
    detector.on_odom(odometry())
    detector.on_cloud(timed_cloud([[5., 2., 0.]], [8e9], 10 * 10**9))
    detector.process()
    assert not detector.pending
    assert detector.core.last_scan_ns is None


def test_parameter_overrides_reach_the_detector():
    config = DetectorReplay({'min_cluster_points': 4, 'stack_window_sec': 0.}).core.config
    assert config.min_cluster_points == 4
    assert config.stack_window_sec == 0.
