"""scripts/run_control.sh starts a controller that waits for the mission."""

import os
from pathlib import Path as FilePath
import signal
import subprocess
import time

from ackermann_msgs.msg import AckermannDriveStamped
import domain_coordinator
from geometry_msgs.msg import PoseStamped
from nav_msgs.msg import Odometry, Path
import pytest
import rclpy
from std_msgs.msg import String

SCRIPT = FilePath(__file__).resolve().parents[3] / 'scripts' / 'run_control.sh'


@pytest.fixture
def drive(monkeypatch, tmp_path):
    """Run the script with a path and odometry, and return a function that reads the speeds."""
    with domain_coordinator.domain_id() as domain:
        monkeypatch.setenv('ROS_DOMAIN_ID', str(domain))
        monkeypatch.setenv('ROS_AUTOMATIC_DISCOVERY_RANGE', 'LOCALHOST')
        monkeypatch.setenv('ROS_LOG_DIR', str(tmp_path))
        rclpy.init()
        node = rclpy.create_node('run_control_test')
        path = node.create_publisher(Path, '/lhr/track/centerline', 10)
        odom = node.create_publisher(Odometry, '/lhr/vehicle/odom', 10)
        status = node.create_publisher(String, '/lhr/mission/status', 10)
        speeds = []
        node.create_subscription(
            AckermannDriveStamped, '/lhr/vehicle/cmd',
            lambda command: speeds.append(command.drive.speed), 10)
        straight = Path()
        straight.header.frame_id = 'map'
        for x in range(50):
            pose = PoseStamped()
            pose.pose.position.x = float(x)
            straight.poses.append(pose)
        here = Odometry()
        here.pose.pose.orientation.w = 1.0
        script = []

        def read(*args, state=None, until=None):
            if not script:
                script.append(subprocess.Popen(
                    ['bash', str(SCRIPT), *args], start_new_session=True))
            del speeds[:]
            deadline = time.monotonic() + 30
            # In DRIVING the car stands still for 3 s first, so with a condition
            # the count of 20 does not end the wait.
            while (until or len(speeds) < 20) and time.monotonic() < deadline:
                path.publish(straight)
                odom.publish(here)
                if state:
                    status.publish(String(data=state))
                rclpy.spin_once(node, timeout_sec=0.05)
                if until and any(map(until, speeds)):
                    break
            return list(speeds)

        try:
            yield read
        finally:
            for process in script:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
            node.destroy_node()
            rclpy.shutdown()


def test_the_car_waits_for_the_mission(drive):
    assert drive() == [0.0] * 20
    # The path and the odometry were good, so only the mission held the car.
    assert any(drive(state='DRIVING', until=lambda speed: speed > 0.0))


def test_an_argument_can_let_it_drive_with_no_mission(drive):
    assert any(drive('-p', 'wait_for_mission:=false', until=lambda speed: speed > 0.0))
