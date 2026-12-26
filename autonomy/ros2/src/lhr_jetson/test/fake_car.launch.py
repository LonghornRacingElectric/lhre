"""Send the sensor topics of a car at the start of a course. For test_car_launch.py only."""

import math
from pathlib import Path
import sys

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, ExecuteProcess, OpaqueFunction
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from lhr_skidpad_planner.parity import nose_m
from lhr_trackgen.publish_cones import ACCEL_STAGING_M
from lhr_trackgen.skidpad_geometry import staging_y
from lhr_vehicle import load_vehicle

# The stack makes its own pose and frames. These are the true ones.
TRUTH = [('/lhr/vehicle/odom', '/lhr/vehicle/odom_truth'), ('/tf', '/tf_truth')]


def _car(context):
    course = LaunchConfiguration('course').perform(context)
    nose = nose_m(load_vehicle())
    x, y, yaw = {
        'acceleration': (-(nose + ACCEL_STAGING_M), 0.0, 0.0),
        'skidpad': (0.0, staging_y(nose), math.pi / 2),
        # A lap of 128 m. The start is on the middle line.
        'oval': (25.0, 0.0, math.pi / 2),
        'supports': (0.0, 0.0, 0.0),
    }[course]
    on_supports = course == 'supports'
    car = [
        ExecuteProcess(cmd=[
            sys.executable, str(Path(__file__).with_name('fake_plant.py')), '--ros-args',
            *(part for topics in TRUTH for part in ('-r', ':='.join(topics))),
            *(part for name, value in (
                  ('init_x', x), ('init_y', y), ('init_yaw', yaw), ('on_supports', on_supports))
              for part in ('-p', f'{name}:={value}'))]),
        Node(package='lhr_sensor_sim', executable='inertial_sim'),
    ]
    if on_supports:
        # In the garage there are no cones, and the inspection needs no LiDAR.
        return car
    return car + [
        Node(package='lhr_trackgen', executable='publish_cones',
             parameters=[{'track_style': course}]),
        # The points and the scans per second are those of the sensor. The detector uses each scan
        # alone, so with smaller scans it does not see most of the cones in some runs. safety_node
        # trips after 0.3 s without a scan, also when it is this simulator that is late. So the
        # simulator casts no car body.
        Node(package='lhr_lidar_sim', executable='lidar_sim', remappings=TRUTH, parameters=[{
            'self_occlusion': 'none', 'point_rate_hz': 200000.0, 'frame_rate_hz': 10.0}]),
    ]


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument('course', default_value='acceleration'),
        OpaqueFunction(function=_car),
    ])
