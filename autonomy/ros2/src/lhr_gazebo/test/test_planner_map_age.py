"""The safety node judges the cone map that the planner has, on real nodes and topics (#353)."""

from contextlib import contextmanager
import importlib.util
import math
import os
from pathlib import Path
import struct
import subprocess
import time

from ackermann_msgs.msg import AckermannDriveStamped
from ament_index_python.packages import get_package_prefix
from diagnostic_msgs.msg import DiagnosticStatus
import domain_coordinator
from launch import LaunchContext
from launch.actions import DeclareLaunchArgument
from launch_ros.actions import Node
from launch_ros.utilities import evaluate_parameters
from lhr_trackgen.publish_cones import generate_skidpad_track
from nav_msgs.msg import Odometry
from nav_msgs.msg import Path as Centerline
import pytest
import rclpy
from rclpy.qos import DurabilityPolicy, QoSProfile
from rosgraph_msgs.msg import Clock
from sensor_msgs.msg import JointState, PointCloud2, PointField
from std_msgs.msg import Bool, String
from visualization_msgs.msg import Marker, MarkerArray
import yaml

PKG = Path(__file__).parents[1]
STEP_MS = 50  # The period of safety_node on the simulated clock.
# The planner reads its map here, so its input can stop while the source of the map goes on.
PLANNER_INPUT = '/test/planner_cone_map'
FUSION = {'enable_stereo_camera': 'true', 'enable_camera_lidar_fusion': 'true'}


@contextmanager
def running(context, action, directory, *arguments):
    """Run the executable of a launch action with its parameters."""
    (parameters,) = evaluate_parameters(context, action._Node__parameters)
    parameters = {name: value if isinstance(value, (bool, int, float, str)) else list(value)
                  for name, value in parameters.items()}
    file = directory / f'{action.node_executable}.yaml'
    file.write_text(yaml.safe_dump({'/**': {'ros__parameters': parameters}}))
    package = action.node_package
    with open(directory / f'{action.node_executable}.log', 'w') as log:
        process = subprocess.Popen(
            [Path(get_package_prefix(package)) / 'lib' / package / action.node_executable,
             '--ros-args', '--params-file', file, *arguments],
            cwd=directory, stdout=log, stderr=subprocess.STDOUT,
            env={**os.environ, 'ROS_LOG_DIR': str(directory)})
        try:
            yield process
        finally:
            process.terminate()
            try:
                process.wait(timeout=30)
            finally:
                process.kill()


def launched(monkeypatch, **configs):
    """Return the context and the nodes of the Gazebo launch file with these arguments."""
    spec = importlib.util.spec_from_file_location(
        'gazebo_map_age', PKG / 'launch/gazebo_demo.launch.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    world = PKG / f"worlds/{'skidpad' if 'track_style' in configs else 'autocross_seed1'}.sdf"
    monkeypatch.setattr(module, '_find_world', lambda _: str(world))
    monkeypatch.setattr(module, 'get_package_share_directory', lambda _: str(PKG))
    context = LaunchContext()
    context.launch_configurations.update(configs, safety='true', perception='lidar')
    for action in module.generate_launch_description().entities:
        if isinstance(action, DeclareLaunchArgument):
            action.execute(context)
    return context, {n.node_executable: n for n in module._launch_setup(context)
                     if isinstance(n, Node)}


class Car:
    """All that the two nodes read from a car that drives, on a clock that the test moves."""

    def __init__(self, cone_topic, cones, pose, mission):
        self.node = rclpy.create_node('map_age_test')
        self.cones = cones
        self.pose = pose
        self.mission = mission
        self.ms = 10_000
        self.state = 'OFF'
        self.sources = {PLANNER_INPUT, cone_topic}
        self.faults = []
        self.paths = []
        latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.maps = {name: self.node.create_publisher(MarkerArray, name, latched)
                     for name in self.sources}
        self.pubs = {name: self.node.create_publisher(kind, name, 10) for name, kind in (
            ('/clock', Clock), ('/lhr/vehicle/odom', Odometry),
            ('/lhr/lidar/points', PointCloud2), ('/lhr/vehicle/cmd', AckermannDriveStamped),
            ('/lhr/vehicle/steering_measured', JointState), ('/lhr/mission/status', String),
            ('/lhr/mission/selected', String), ('/lhr/mission/reset', Bool))}
        self.node.create_subscription(
            DiagnosticStatus, '/lhr/safety/status', lambda m: self.faults.append(m.message), 10)
        self.node.create_subscription(Centerline, '/lhr/track/centerline', self.paths.append, 10)

    def stamped(self, message):
        message.header.stamp.sec, ms = divmod(self.ms, 1000)
        message.header.stamp.nanosec = ms * 1_000_000
        return message

    def cone_map(self):
        markers = []
        for number, (x, y, namespace) in enumerate(self.cones):
            marker = self.stamped(Marker(id=number, ns=namespace, type=Marker.SPHERE))
            marker.header.frame_id = 'map'
            marker.pose.position.x, marker.pose.position.y = x, y
            marker.pose.orientation.w = 1.0
            markers.append(marker)
        return MarkerArray(markers=markers)

    def step(self, wait_s=10.0):
        """Move the clock by one tick of the safety node, and wait for both nodes."""
        self.ms += STEP_MS
        if self.ms % 100 == 0:
            for name in self.sources:
                self.maps[name].publish(self.cone_map())
            data = struct.pack('<3f', 10.0, 0.0, 0.0) * 1000
            self.pubs['/lhr/lidar/points'].publish(self.stamped(PointCloud2(
                height=1, width=1000, point_step=12, row_step=len(data), data=data,
                fields=[PointField(name=name, offset=4 * i, datatype=PointField.FLOAT32, count=1)
                        for i, name in enumerate('xyz')])))
        odom = self.stamped(Odometry())
        odom.header.frame_id = 'map'
        odom.pose.pose.position.x, odom.pose.pose.position.y, yaw = self.pose
        odom.pose.pose.orientation.z = math.sin(yaw / 2)
        odom.pose.pose.orientation.w = math.cos(yaw / 2)
        self.pubs['/lhr/vehicle/odom'].publish(odom)
        self.pubs['/lhr/vehicle/cmd'].publish(AckermannDriveStamped())
        self.pubs['/lhr/vehicle/steering_measured'].publish(JointState(position=[0.0]))
        self.pubs['/lhr/mission/status'].publish(String(data=self.state))
        # The planner is quiet until its mission is selected.
        self.pubs['/lhr/mission/selected'].publish(String(data=self.mission))
        # The sensor messages arrive before the tick that must judge them.
        rclpy.spin_once(self.node, timeout_sec=0.005)
        clock = Clock()
        clock.clock.sec, ms = divmod(self.ms, 1000)
        clock.clock.nanosec = ms * 1_000_000
        ticks = len(self.faults)
        self.pubs['/clock'].publish(clock)
        # On a busy computer the nodes and the messages can be late. Thus wait for the planner
        # too, which has a period of 0.2 s or less, and run at most 2.5 times real time.
        start = time.monotonic()
        deadline = start + wait_s
        while time.monotonic() < deadline and (
                time.monotonic() < start + 0.02 or len(self.faults) == ticks
                or self.ms - self.path_ms() > 250):
            rclpy.spin_once(self.node, timeout_sec=0.005)

    def drive(self, **steps):
        """Do this number of steps in each mission state."""
        for self.state, number in steps.items():
            for _ in range(number):
                self.step()

    def settle(self):
        """Stop the clock until the nodes have each message and no more ticks come."""
        ticks = -1
        while ticks != len(self.faults):
            ticks = len(self.faults)
            quiet = time.monotonic() + 0.5
            while time.monotonic() < quiet:
                rclpy.spin_once(self.node, timeout_sec=0.05)

    def path_ms(self):
        """Return the time of the last path in ms."""
        if not self.paths:
            return 0
        stamp = self.paths[-1].header.stamp
        return stamp.sec * 1000 + stamp.nanosec // 1_000_000


GATES = [(6.0 + 3.5 * i, side * 1.75, name) for i in range(3)
         for side, name in ((1.0, 'left_cones'), (-1.0, 'right_cones'))]
FIGURE_EIGHT = [(x, y, 'cones') for side in generate_skidpad_track() for x, y in side]
PLANNERS = {
    'cones': ('track_builder_cpp', {}, GATES, (0.0, 0.0, 0.0)),
    'fused_cones': ('track_builder_cpp', FUSION, GATES, (0.0, 0.0, 0.0)),
    'skidpad': ('skidpad_planner_cpp', {'track_style': 'skidpad'}, FIGURE_EIGHT,
                (0.0, -17.0, math.pi / 2)),
}


@pytest.mark.parametrize('stalled', ['planner_input', 'source'])
@pytest.mark.parametrize('planner', sorted(PLANNERS))
def test_a_planner_without_a_new_cone_map_trips(monkeypatch, tmp_path, planner, stalled):
    """
    A stall of only the link to the planner stops the car as fast as a stall of the source.

    The planner goes on with its path from the old map, so PATH_STALE cannot see this.
    """
    executable, configs, cones, pose = PLANNERS[planner]
    context, nodes = launched(monkeypatch, **configs)
    (parameters,) = evaluate_parameters(context, nodes[executable]._Node__parameters)
    cone_topic = parameters.get('cone_topic', '/lhr/sensor/cones_detected')
    with domain_coordinator.domain_id() as domain:
        # A ROS domain on this machine only, so that no other node hears these topics.
        monkeypatch.setenv('ROS_DOMAIN_ID', str(domain))
        monkeypatch.setenv('ROS_AUTOMATIC_DISCOVERY_RANGE', 'LOCALHOST')
        rclpy.init()
        car = Car(cone_topic, cones, pose, parameters['mission'])
        try:
            with running(context, nodes[executable], tmp_path,
                         '-r', f'{cone_topic}:={PLANNER_INPUT}') as planner_node, \
                    running(context, nodes['safety_node_cpp'], tmp_path) as safety_node:
                deadline = time.monotonic() + 60.0
                # Until the safety node has each stream, and the planner has a path.
                while not (car.faults[-1:] == ['NONE'] and car.paths and car.paths[-1].poses):
                    assert time.monotonic() < deadline, f'{len(car.paths)} paths, {car.faults}'
                    assert planner_node.poll() is None and safety_node.poll() is None
                    car.step(wait_s=0.05)
                # In READY too: a go must not start a car whose map is old (#684).
                for steps in {'READY': 10, 'DRIVING': 40}, {'OFF': 10, 'READY': 20}:
                    car.settle()
                    car.drive(**steps)
                    assert set(car.faults[-sum(steps.values()):]) == {'NONE'}

                    car.settle()
                    car.sources -= {PLANNER_INPUT} if stalled == 'planner_input' else car.sources
                    last_map_ms = car.ms - car.ms % 100
                    paths = len(car.paths)
                    while car.faults[-1] == 'NONE' and car.ms - last_map_ms < 3000:
                        car.step()
                    assert car.faults[-1] == 'PERCEPTION_STALE'
                    # The limit is 1 s from the last map to the newest cloud, and there is a
                    # cloud each 0.1 s. The rest is for a message that comes some ticks late.
                    assert 1000 <= car.ms - last_map_ms <= 1300
                    assert len(car.paths) > paths and car.paths[-1].poses

                    # The map comes back, so one reset must let the car drive again.
                    car.sources = {PLANNER_INPUT, cone_topic}
                    car.drive(EMERGENCY=10)
                    assert set(car.faults[-10:]) == {'PERCEPTION_STALE'}
                    car.pubs['/lhr/mission/reset'].publish(Bool(data=True))
                car.settle()
                car.drive(OFF=10, READY=10, DRIVING=40)
                assert set(car.faults[-60:]) == {'NONE'}
        finally:
            # Without this, the latched map of this car also goes to the planner of the next case.
            car.node.destroy_node()
            rclpy.shutdown()
