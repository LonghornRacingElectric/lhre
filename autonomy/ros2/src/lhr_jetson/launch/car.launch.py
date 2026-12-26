"""
Start the driverless stack of the car. The README has the steps, and what a dead node does.

    ros2 launch lhr_jetson car.launch.py

One start is enough for each run of the day. In OFF, /lhr/mission/select selects the mission. The
planners of all missions run, and only the one of the selected mission sends a path. With
teleop:=true, a person can also drive the car from the pits, in the teleop mission.

The nodes get the values of a gate run, which are gazebo_demo.launch.py with the gate's
stack.args. A parameter that is not here keeps the default of its node. test_car_launch.py
compares each parameter of each node, and fails for a difference that is not in DIFFERENCES.
"""

import socket

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription, OpaqueFunction
from launch.logging import get_logger
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node

# The missions of mission_manager. In the first group, it never leaves OFF. In inspection, the
# car stands on supports and needs no planner.
STAY_OFF = ('manual', 'ebs_test')
INSPECTION = ('inspection',)
DRIVE = ('acceleration', 'skidpad', 'autocross')

# The speed cap of teleop, 5 km/h. teleop_bridge keeps it, and safety_node checks it.
TELEOP_MAX_SPEED = 1.4

# Each parameter with another value than in a gate run, and the reason.
DIFFERENCES = {
    ('*', 'use_sim_time'): 'The car has no /clock.',
    ('ekf_node', 'init_pose_topic'):
        'In the gate, the true pose gives the start. On the car, the start is the origin of map.',
    ('mission_manager', 'auto_go'): 'A person gives the go. Nobody stands beside a simulated car.',
}

# What the stack reads, but no node of this launch sends. Delete a line when you add its node.
# Without one of the first four, safety_node sends no heartbeat and the car stays in OFF.
NO_SOURCE = {
    '/lhr/lidar/points': 'driver of the Mid-360 (#358)',
    '/lhr/imu/data': 'IMU of the Mid-360, in m/s2 and not in g (#358)',
    '/lhr/sensor/wheel_speeds': 'vehicle_interface (#429)',
    '/lhr/vehicle/steering_measured': 'vehicle_interface (#429)',
    # Without these two, the car stays in OFF.
    '/lhr/vehicle/shutdown_closed': 'vehicle_interface (#429)',
    '/lhr/vehicle/brake_applied': 'vehicle_interface (#429)',
    # Without it, the car keeps the mission of the launch argument for one run.
    '/lhr/mission/select': 'vehicle_interface (#429), from the mission selector on the car (#653)',
    # Without these three, the sides of the cones come from the LiDAR.
    '/lhr/sensor/zed2i/left/image_rect': 'driver of the ZED 2i (#359)',
    '/lhr/sensor/zed2i/left/camera_info': 'driver of the ZED 2i (#359)',
    '/tf_static': 'position of the ZED 2i on the car (#435)',
    '/lhr/teleop/ready': 'teleop_bridge, which runs only with teleop:=true (#438)',
}
# What the stack sends, but no node of this launch reads.
NO_READER = {
    '/lhr/vehicle/cmd': 'vehicle_interface (#429)',
    '/lhr/safety/heartbeat': 'vehicle_interface (#429). The car must brake when this stops',
    '/lhr/mission/hold_brake':
        'vehicle_interface (#429). It must open the shutdown circuit, which holds a finished car',
}
# The same with teleop:=true.
TELEOP_NO_SOURCE = {topic: who for topic, who in NO_SOURCE.items() if topic != '/lhr/teleop/ready'}


# The name of a socket that one car stack holds. The kernel frees it when the launch ends, also
# after a crash.
LOCK = '\0lhr_car_stack'
_lock = socket.socket(socket.AF_UNIX)


def _only_one_stack(context):
    """
    Refuse to start beside another car stack on this computer.

    With two in one domain, the heartbeat of one safety_node hides that the other one tripped.
    That is easy to do: the service starts one after power on, and a person one in a shell.
    """
    try:
        _lock.bind(LOCK)
    except OSError as error:
        raise RuntimeError(
            'The car stack already runs on this computer. Stop it before you start another one: '
            'sudo systemctl stop lhr-car') from error


def _node(package, executable, name, **parameters):
    return Node(package=package, executable=executable, name=name, output='screen',
                parameters=[{'use_sim_time': False, **parameters}])


def _stack(context):
    mission = LaunchConfiguration('mission').perform(context)
    teleop = LaunchConfiguration('teleop').perform(context) == 'true'
    log = get_logger('car').warning
    for topic, who in (TELEOP_NO_SOURCE if teleop else NO_SOURCE).items():
        log(f'NOTHING SENDS {topic}: {who}')
    for topic, who in NO_READER.items():
        log(f'NOTHING READS {topic}: {who}')
    log(f'Mission {mission}. ' + (
        'The car stays in OFF. To drive, select a mission on /lhr/mission/select.'
        if mission in STAY_OFF else 'The wheels turn only after a go in READY.'))
    if teleop:
        log('A person can drive the car in the teleop mission. Not at a competition (DO.2.2).')

    def track_builder(name, mission, track_width):
        return _node('lhr_track_builder', 'track_builder_cpp', name, mission=mission,
                     cone_topic='/lhr/perception/cones_classified', pairing_strategy='boundary',
                     boundary_use_color=True, chaining_alg='constrained_greedy',
                     track_width=track_width, track_width_tolerance=1.0)

    # No node starts again after it dies, and the launch goes on without it. The README says why.
    return [
        _node('lhr_state_estimation', 'ekf_node_cpp', 'ekf_node'),
        _node('lhr_lidar_cone_detector', 'lidar_cone_detector_cpp', 'lidar_cone_detector',
              sensor_transform_source='vehicle_config', min_range=0.8, ground_z_min=0.15,
              ground_z_max=1.05, stack_window_sec=0.0, cluster_radius=0.5, min_cluster_points=1,
              max_cluster_points=50, dedup_radius=1.5, classify_sides=True),
        _node('lhr_camera_lidar_fusion', 'camera_lidar_fusion_cpp', 'camera_lidar_fusion'),
        # One planner for each mission in DRIVE. A second path for one mission must not exist.
        track_builder('track_builder', 'autocross', 3.5),
        # From cone centre to cone centre. The rules give 4.9 m between the bases for
        # acceleration, and a base is 0.228 m wide.
        track_builder('track_builder_acceleration', 'acceleration', 5.128),
        # It fits the plain positions. The measured colors only check the fit.
        _node('lhr_skidpad_planner', 'skidpad_planner_cpp', 'skidpad_planner', mission='skidpad',
              cone_topic='/lhr/sensor/cones_detected', color_topic='/lhr/perception/cones_fused'),
        _node('lhr_control', 'pursuit_node_cpp', 'pure_pursuit', lookahead_dist=5.0,
              a_lat_max=3.0, v_min=1.0, v_max=5.0, max_accel=1.0, max_decel=2.0,
              closed_path=False, wait_for_mission=True),
        _node('lhr_mission_manager', 'mission_manager_cpp', 'mission_manager', mission=mission,
              auto_go=False, require_safety_heartbeat=True, require_shutdown_circuit=True),
        _node('lhr_safety', 'safety_node_cpp', 'safety_node',
              monitor_lidar=True, monitor_imu=True, monitor_wheels=True, monitor_perception=True,
              # pure_pursuit and teleop_bridge. Only one of them commands in a mission.
              **({'command_publishers': 2, 'teleop_max_speed_mps': TELEOP_MAX_SPEED}
                 if teleop else {})),
        *([_node('lhr_teleop', 'teleop_bridge_cpp', 'teleop_bridge', max_speed=TELEOP_MAX_SPEED),
           _node('lhr_teleop_page', 'teleop_page', 'teleop_page', max_speed=TELEOP_MAX_SPEED)]
          if teleop else []),
    ]


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument(
            'mission', default_value='manual', choices=STAY_OFF + INSPECTION + DRIVE,
            description='The mission that is selected at the start. In manual and ebs_test the '
                        'car stays in OFF until another one is selected'),
        DeclareLaunchArgument(
            'teleop', default_value='false', choices=['true', 'false'],
            description='Run teleop_bridge and the page of the operator, so that a person can '
                        'drive the car from the pits after the selection of teleop'),
        OpaqueFunction(function=_only_one_stack),
        # Before the first node, because a node that starts earlier is not in the car's network.
        IncludeLaunchDescription(
            f'{get_package_share_directory("lhr_jetson")}/launch/car_base.launch.py'),
        OpaqueFunction(function=_stack),
    ])
