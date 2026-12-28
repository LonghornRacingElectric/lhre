"""Send the simulated sensors a car and a track, and read what the car's software gets."""

import math

from lhr_cpp.topic_test import running
from lhr_sensor_sim.inertial_sim_node import InertialSim
from lhr_sensor_sim.sensor_sim_node import SensorSim
from lhr_vehicle import load_vehicle
from nav_msgs.msg import Odometry
import pytest
from rclpy.qos import DurabilityPolicy, QoSProfile
from sensor_msgs.msg import Imu, JointState
from visualization_msgs.msg import Marker, MarkerArray

LATCHED = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
NO_NOISE = {'gyro_noise_std': 0., 'accel_noise_std': 0., 'wheel_speed_noise_std': 0.}


def odometry(x=0., y=0., yaw=0., t=1.):
    """Return the true pose of the car at a time in seconds."""
    message = Odometry()
    message.header.stamp.sec = int(t)
    message.header.stamp.nanosec = round((t - int(t)) * 1e9)
    message.pose.pose.position.x, message.pose.pose.position.y = x, y
    message.pose.pose.orientation.z = math.sin(yaw / 2.)
    message.pose.pose.orientation.w = math.cos(yaw / 2.)
    return message


def cones(*positions):
    """Return a track with a cone at each position, numbered from 0."""
    track = MarkerArray()
    for number, (x, y) in enumerate(positions):
        cone = Marker()
        cone.ns, cone.id = 'left_cones', number
        cone.pose.position.x, cone.pose.position.y = x, y
        track.markers.append(cone)
    return track


def detected(track, pose, **parameters):
    """Return the numbers of the cones that the sensor reports from one pose."""
    with running(SensorSim, parameters) as graph:
        reports = graph.listen(MarkerArray, '/lhr/sensor/cones_detected', LATCHED)
        graph.publish(MarkerArray, '/lhr/track/cones', track, LATCHED)
        graph.publish(Odometry, '/lhr/vehicle/odom', pose)
        graph.wait_for(lambda: reports)
        return [cone.id for cone in reports[-1].markers]


def test_the_sensor_sees_cones_between_its_nearest_and_farthest_range():
    track = cones((.4, 0.), (.6, 0.), (19.9, 0.), (20.1, 0.))
    assert detected(track, odometry()) == [1, 2]


@pytest.mark.parametrize('yaw', [0., 3., -3.])
def test_the_sensor_sees_100_degrees_to_each_side_of_where_the_car_points(yaw):
    def at(degrees):
        angle = yaw + math.radians(degrees)
        return 7. + 5. * math.cos(angle), -2. + 5. * math.sin(angle)
    track = cones(at(0.), at(99.), at(-99.), at(101.), at(-101.), at(180.))
    assert detected(track, odometry(7., -2., yaw)) == [0, 1, 2]


def test_a_sensor_that_misses_every_cone_reports_none():
    assert detected(cones((5., 0.)), odometry(), false_negative_rate=1.) == []


def test_the_sensor_says_nothing_until_it_knows_where_the_car_is():
    with running(SensorSim) as graph:
        reports = graph.listen(MarkerArray, '/lhr/sensor/cones_detected', LATCHED)
        graph.publish(MarkerArray, '/lhr/track/cones', cones((5., 0.)), LATCHED)
        graph.run(.5)
        assert reports == []
        graph.publish(Odometry, '/lhr/vehicle/odom', odometry())
        graph.wait_for(lambda: reports)


def test_a_planner_that_starts_late_still_gets_the_cones():
    with running(SensorSim) as graph:
        graph.publish(MarkerArray, '/lhr/track/cones', cones((5., 0.)), LATCHED)
        graph.publish(Odometry, '/lhr/vehicle/odom', odometry())
        view = graph.listen(MarkerArray, '/lhr/sensor/fov_viz')
        graph.wait_for(lambda: view)
        reports = graph.listen(MarkerArray, '/lhr/sensor/cones_detected', LATCHED)
        graph.wait_for(lambda: reports)
    assert [(c.pose.position.x, c.pose.position.y) for c in reports[0].markers] == [(5., 0.)]


def test_the_drawing_of_the_view_starts_at_the_car_and_reaches_the_range():
    with running(SensorSim) as graph:
        view = graph.listen(MarkerArray, '/lhr/sensor/fov_viz')
        graph.publish(MarkerArray, '/lhr/track/cones', cones((5., 0.)), LATCHED)
        graph.publish(Odometry, '/lhr/vehicle/odom', odometry(3., 4., math.pi / 2.))
        graph.wait_for(lambda: view)
    outline = view[-1].markers[0]
    first, *arc, last = [(p.x, p.y) for p in outline.points]
    assert outline.header.frame_id == 'map'
    assert first == last == (3., 4.)
    assert {round(math.dist(p, first), 6) for p in arc} == {20.}
    bearings = [math.degrees(math.atan2(y - 4., x - 3.)) for x, y in (arc[0], arc[15], arc[-1])]
    assert bearings == pytest.approx([-10., 90., -170.])


def sense(*poses, **parameters):
    """Return the wheel speeds and the IMU message after the last of these true poses."""
    with running(InertialSim, {**NO_NOISE, **parameters}) as graph:
        wheels = graph.listen(JointState, '/lhr/sensor/wheel_speeds', 50)
        imu = graph.listen(Imu, '/lhr/imu/data', 50)
        for pose in poses:
            graph.publish(Odometry, '/lhr/vehicle/odom_truth', pose, 50)
        graph.wait_for(lambda: len(wheels) == len(poses) - 1 == len(imu))
        return wheels[-1], imu[-1]


def wheel_speeds(wheels):
    """Return the speed over the ground at each wheel, in m/s."""
    return {name: speed * load_vehicle().wheel_radius_m
            for name, speed in zip(wheels.name, wheels.velocity)}


@pytest.mark.parametrize('yaw', [0., 2., math.pi])
@pytest.mark.parametrize('speed', [8., -8.])
def test_all_wheels_turn_at_the_speed_of_a_car_that_drives_straight(yaw, speed):
    step = speed * .1
    wheels, imu = sense(
        odometry(1., 1., yaw, 1.),
        odometry(1. + step * math.cos(yaw), 1. + step * math.sin(yaw), yaw, 1.1))
    assert wheel_speeds(wheels) == pytest.approx(dict.fromkeys(['fl', 'fr', 'rl', 'rr'], speed))
    assert imu.angular_velocity.z == pytest.approx(0.)
    assert imu.linear_acceleration.y == pytest.approx(0.)


def test_in_a_left_turn_the_right_wheels_are_faster_and_the_force_is_to_the_left():
    # 1 rad/s through the +/- 180 degree line, at about 5 m/s.
    wheels, imu = sense(
        odometry(0., 0., math.pi - .05, 1.), odometry(-.5, 0., -math.pi + .05, 1.1))
    speed, half_track = wheel_speeds(wheels), load_vehicle().track_m / 2.
    assert speed['fl'] == speed['rl'] == pytest.approx(5. - half_track)
    assert speed['fr'] == speed['rr'] == pytest.approx(5. + half_track)
    assert imu.angular_velocity.z == pytest.approx(1.)
    assert imu.linear_acceleration.y == pytest.approx(5.)
    assert imu.header.frame_id == wheels.header.frame_id == 'base_link'
    assert imu.orientation_covariance[0] == -1.  # The sensor gives no orientation.


def test_the_imu_feels_the_change_of_speed():
    _, imu = sense(odometry(0., t=1.), odometry(.5, t=1.1), odometry(1.2, t=1.2))
    assert imu.linear_acceleration.x == pytest.approx(20.)


def test_sensor_errors_move_the_readings_by_what_was_asked():
    wheels, imu = sense(odometry(0., t=1.), odometry(.5, t=1.1),
                        wheel_scale_error=1.1, gyro_bias=.3, accel_bias=-2.)
    assert wheel_speeds(wheels)['rl'] == pytest.approx(5.5)
    assert imu.angular_velocity.z == pytest.approx(.3)
    assert imu.linear_acceleration.x == pytest.approx(50. - 2.)


def test_noise_has_the_size_that_was_asked_and_the_imu_states_it():
    with running(InertialSim, {'gyro_noise_std': .2, 'accel_noise_std': .5,
                               'wheel_speed_noise_std': .4, 'seed': 3}) as graph:
        wheels = graph.listen(JointState, '/lhr/sensor/wheel_speeds', 50)
        imu = graph.listen(Imu, '/lhr/imu/data', 50)
        for step in range(301):
            graph.publish(Odometry, '/lhr/vehicle/odom_truth', odometry(t=1. + step * .1), 50)
            graph.wait_for(lambda: len(wheels) >= step and len(imu) >= step)

    def spread(values):
        mean = sum(values) / len(values)
        return math.sqrt(sum((v - mean) ** 2 for v in values) / len(values))
    assert spread([m.angular_velocity.z for m in imu]) == pytest.approx(.2, rel=.15)
    assert spread([m.linear_acceleration.x for m in imu]) == pytest.approx(.5, rel=.15)
    assert spread([m.linear_acceleration.y for m in imu]) == pytest.approx(.5, rel=.15)
    assert spread([m.velocity[2] for m in wheels]) == pytest.approx(.4, rel=.15)
    assert imu[0].angular_velocity_covariance[8] == pytest.approx(.04)
    assert imu[0].linear_acceleration_covariance[0] == pytest.approx(.25)


def test_a_pose_with_an_old_time_is_ignored():
    wheels, _ = sense(odometry(0., t=1.), odometry(.5, t=1.1))
    with running(InertialSim, NO_NOISE) as graph:
        messages = graph.listen(JointState, '/lhr/sensor/wheel_speeds', 50)
        for x, t in ((0., 1.), (9., 1.), (9., .5), (.5, 1.1)):
            graph.publish(Odometry, '/lhr/vehicle/odom_truth', odometry(x, t=t), 50)
        graph.wait_for(lambda: messages)
        graph.run(.2)
    assert [list(m.velocity) for m in messages] == [list(wheels.velocity)]


def test_a_plant_with_its_own_imu_turns_this_one_off():
    with running(InertialSim, {**NO_NOISE, 'publish_imu': False}) as graph:
        wheels = graph.listen(JointState, '/lhr/sensor/wheel_speeds', 50)
        imu = graph.listen(Imu, '/lhr/imu/data', 50)
        for pose in (odometry(0., t=1.), odometry(.5, t=1.1)):
            graph.publish(Odometry, '/lhr/vehicle/odom_truth', pose, 50)
        graph.wait_for(lambda: wheels)
        graph.run(.2)
    assert imu == []
