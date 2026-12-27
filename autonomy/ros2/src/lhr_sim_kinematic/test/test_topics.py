"""Drive the simulated car through its topics, as the controller does."""

import math

from ackermann_msgs.msg import AckermannDriveStamped
from lhr_cpp.topic_test import running
from lhr_sim_kinematic.sim_node import SimKinematic
from lhr_vehicle import load_vehicle
from nav_msgs.msg import Odometry
import pytest
from rosgraph_msgs.msg import Clock
from tf2_msgs.msg import TFMessage

DT = .02


def command(speed, steering_angle=0.):
    """Return a drive command."""
    message = AckermannDriveStamped()
    message.drive.speed, message.drive.steering_angle = speed, steering_angle
    return message


def yaw(orientation):
    """Return the heading of a car on flat ground."""
    return 2. * math.atan2(orientation.z, orientation.w)


def seconds(stamp):
    """Return a stamp in seconds."""
    return stamp.sec + stamp.nanosec * 1e-9


def drive(speed, steering_angle=0., steps=25, **parameters):
    """Return the odometry from the first step at this command, one message for each step."""
    with running(SimKinematic, parameters) as graph:
        odom = graph.listen(Odometry, '/lhr/vehicle/odom', 1000)
        graph.publish(AckermannDriveStamped, '/lhr/vehicle/cmd', command(speed, steering_angle))
        graph.wait_for(lambda: odom and odom[-1].twist.twist.linear.x != 0.)
        first = next(i for i, m in enumerate(odom) if m.twist.twist.linear.x != 0.)
        graph.wait_for(lambda: len(odom) > first + steps)
        return odom[first:first + steps + 1]


def test_the_car_waits_where_it_starts_until_a_command_arrives():
    parameters = {'init_x': 3., 'init_y': -4., 'init_yaw': 1.}
    with running(SimKinematic, parameters) as graph:
        odom = graph.listen(Odometry, '/lhr/vehicle/odom')
        graph.wait_for(lambda: len(odom) >= 5)
    pose = odom[-1].pose.pose
    assert (pose.position.x, pose.position.y) == (3., -4.)
    assert yaw(pose.orientation) == pytest.approx(1.)
    assert (odom[-1].header.frame_id, odom[-1].child_frame_id) == ('map', 'base_link')


@pytest.mark.parametrize('heading', [0., 2., -2.])
def test_a_straight_command_moves_the_car_along_its_heading(heading):
    odom = drive(5., init_yaw=heading)
    start, end = odom[0].pose.pose.position, odom[-1].pose.pose.position
    assert end.x - start.x == pytest.approx(25 * DT * 5. * math.cos(heading))
    assert end.y - start.y == pytest.approx(25 * DT * 5. * math.sin(heading))
    assert odom[-1].twist.twist.linear.x == 5.
    assert odom[-1].twist.twist.angular.z == 0.


@pytest.mark.parametrize('speed, angle', [(4., .2), (4., -.2), (-4., .2)])
def test_a_steered_car_turns_on_the_radius_of_a_bicycle(speed, angle):
    odom = drive(speed, angle)
    rate = speed * math.tan(angle) / load_vehicle().wheelbase_m
    assert odom[-1].twist.twist.angular.z == pytest.approx(rate)
    turned = yaw(odom[-1].pose.pose.orientation) - yaw(odom[0].pose.pose.orientation)
    assert turned == pytest.approx(25 * DT * rate)


def test_commands_past_the_limits_of_the_car_are_cut():
    vehicle = load_vehicle()
    fast = drive(1000., 3., steps=1)[-1].twist.twist
    assert fast.linear.x == pytest.approx(vehicle.max_speed_mps)
    assert fast.angular.z == pytest.approx(
        vehicle.max_speed_mps * math.tan(vehicle.max_steer_rad) / vehicle.wheelbase_m)
    back = drive(-1000., -3., steps=1)[-1].twist.twist
    assert back.linear.x == pytest.approx(-vehicle.max_speed_mps)
    assert back.angular.z == pytest.approx(fast.angular.z)


def test_the_transform_agrees_with_the_odometry():
    with running(SimKinematic, {'init_yaw': .5}) as graph:
        odom = graph.listen(Odometry, '/lhr/vehicle/odom', 1000)
        transforms = graph.listen(TFMessage, '/tf', 1000)
        graph.publish(AckermannDriveStamped, '/lhr/vehicle/cmd', command(5., .1))
        graph.wait_for(lambda: odom and odom[-1].pose.pose.position.x > .5)
        graph.wait_for(lambda: transforms and seconds(
            transforms[-1].transforms[0].header.stamp) >= seconds(odom[-1].header.stamp))
    by_time = {seconds(m.header.stamp): m for m in odom}
    shared = [m.transforms[0] for m in transforms
              if seconds(m.transforms[0].header.stamp) in by_time]
    assert shared
    transform = shared[-1]
    pose = by_time[seconds(transform.header.stamp)].pose.pose
    assert (transform.header.frame_id, transform.child_frame_id) == ('map', 'base_link')
    assert transform.transform.translation.x == pose.position.x
    assert transform.transform.translation.y == pose.position.y
    assert transform.transform.rotation == pose.orientation


def test_the_simulated_clock_steps_with_the_car():
    with running(SimKinematic, {'publish_clock': True, 'update_hz': 100.}) as graph:
        clocks = graph.listen(Clock, '/clock', 1000)
        odom = graph.listen(Odometry, '/lhr/vehicle/odom', 1000)
        graph.wait_for(lambda: len(clocks) > 10 and len(odom) > 10)
    times = [round(seconds(m.clock), 6) for m in clocks]
    assert [round(b - a, 6) for a, b in zip(times, times[1:])] == [.01] * (len(times) - 1)
    assert times[0] >= 1.  # A stamp of zero means that the time is not set.
    assert {round(seconds(m.header.stamp), 6) for m in odom} & set(times)


def test_there_is_no_simulated_clock_unless_asked():
    with running(SimKinematic) as graph:
        graph.listen(Odometry, '/lhr/vehicle/odom')
        assert '/clock' not in dict(graph.node.get_topic_names_and_types())
