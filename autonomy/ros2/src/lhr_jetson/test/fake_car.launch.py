"""Send the sensor topics of a car on the acceleration course. For test_car_launch.py only."""

from launch import LaunchDescription
from launch_ros.actions import Node
from lhr_trackgen.publish_cones import ACCEL_STAGING_M
from lhr_vehicle import load_vehicle

# The stack makes its own pose and frames. These are the true ones.
TRUTH = [('/lhr/vehicle/odom', '/lhr/vehicle/odom_truth'), ('/tf', '/tf_truth')]


def generate_launch_description():
    start_x = -(load_vehicle().body_front_x_m + ACCEL_STAGING_M)
    return LaunchDescription([
        Node(package='lhr_trackgen', executable='publish_cones',
             parameters=[{'track_style': 'acceleration'}]),
        Node(package='lhr_sim_kinematic', executable='sim_node', remappings=TRUTH,
             parameters=[{'init_x': start_x}]),
        Node(package='lhr_sensor_sim', executable='inertial_sim'),
        # safety_node trips after 0.3 s without a cloud, also when it is this simulator that is
        # late. So it casts no car body, and sends small clouds at twice the rate of the sensor.
        Node(package='lhr_lidar_sim', executable='lidar_sim', remappings=TRUTH, parameters=[{
            'self_occlusion': 'none', 'point_rate_hz': 100000.0, 'frame_rate_hz': 20.0}]),
    ])
