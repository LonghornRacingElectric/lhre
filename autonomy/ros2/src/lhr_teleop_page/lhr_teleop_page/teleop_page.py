"""
Serve the page of the remote operator, and send their commands (#437).

It checks that a command is one, and nothing more. teleop_bridge holds the
limits: the speed cap, the steering rate and the stop for old commands.
"""

import asyncio
import logging
import math
from pathlib import Path
import threading
import time

from ackermann_msgs.msg import AckermannDriveStamped
from ament_index_python.packages import get_package_share_directory
from av import VideoFrame
from diagnostic_msgs.msg import DiagnosticStatus
from lhr_teleop_page.server import HOST, PageServer
from lhr_vehicle import load_vehicle
from nav_msgs.msg import Odometry
import numpy as np
import rclpy
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from rclpy.time import Time
from sensor_msgs.msg import Image
from std_msgs.msg import String

# A value of the car that is older than this is unknown to the page.
STALE_S = 1.0
FORMATS = {'rgb8': 'rgb24', 'bgr8': 'bgr24', 'rgba8': 'rgba', 'bgra8': 'bgra'}


def to_frame(msg: Image) -> VideoFrame:
    """Return the picture for the encoder. It raises ValueError for one that it cannot read."""
    if msg.encoding not in FORMATS:
        raise ValueError(f'the encoding {msg.encoding} is not one of {", ".join(FORMATS)}')
    channels = len(msg.encoding) - 1
    rows = np.frombuffer(msg.data, np.uint8).reshape(msg.height, msg.step)
    pixels = rows[:, :msg.width * channels].reshape(msg.height, msg.width, channels)
    # The encoder halves the color planes, so it needs an even size.
    even = pixels[:msg.height // 2 * 2, :msg.width // 2 * 2]
    return VideoFrame.from_ndarray(np.ascontiguousarray(even), format=FORMATS[msg.encoding])


class TeleopPage(Node):
    """The ROS side of the page."""

    def __init__(self, **kwargs):
        super().__init__('teleop_page', **kwargs)
        port = self.declare_parameter('port', 8790).value
        max_speed = self.declare_parameter('max_speed', 1.4).value
        self._image_topic = self.declare_parameter(
            'image_topic', '/lhr/sensor/zed2i/left/image_rect').value
        video_url = self.declare_parameter('video_url', '').value

        self._seen = {}  # name -> (value, arrival)
        self._command_pub = self.create_publisher(
            AckermannDriveStamped, '/lhr/teleop/command', 1)
        for kind, topic, name, value in (
                (String, '/lhr/mission/selected', 'selected', lambda m: m.data),
                (String, '/lhr/mission/status', 'mission', lambda m: m.data),
                (String, '/lhr/teleop/state', 'bridge', lambda m: m.data),
                (DiagnosticStatus, '/lhr/safety/status', 'fault', lambda m: m.message),
                (Odometry, '/lhr/vehicle/odom', 'speed', lambda m: m.twist.twist.linear.x),
                (AckermannDriveStamped, '/lhr/vehicle/cmd', 'steer',
                 lambda m: m.drive.steering_angle)):
            self.create_subscription(
                kind, topic, lambda msg, name=name, value=value: self._see(name, value(msg)), 1)

        self.server = PageServer(
            Path(get_package_share_directory('lhr_teleop_page')) / 'web',
            {'max_speed': max_speed, 'max_steer': load_vehicle().max_steer_rad,
             'video': video_url or '/video'},
            self._command, self._state)
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._thread.start()
        # A port that is in use must end the node, not a thread of it.
        self._in_loop(self.server.start(port))
        self._image_sub = None
        self.create_timer(0.2, self._watch_camera)
        self.get_logger().info(f'Operator page on http://{HOST}:{self.server.port}')

    def _in_loop(self, coroutine):
        return asyncio.run_coroutine_threadsafe(coroutine, self._loop).result(timeout=10)

    def destroy_node(self):
        self._in_loop(self.server.stop())
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join()
        super().destroy_node()

    # ------------------------------------------------------------------
    def _see(self, name, value):
        self._seen[name] = (value, time.monotonic())

    def _state(self) -> dict:
        now = time.monotonic()
        # JSON has no NaN, and the browser would drop the whole message.
        return {name: value for name, (value, arrival) in self._seen.copy().items()
                if now - arrival <= STALE_S
                and (isinstance(value, str) or math.isfinite(value))}

    def _command(self, sent_s, speed, steer):
        msg = AckermannDriveStamped()
        # teleop_bridge only compares the stamps with each other. The monotonic clock does not
        # step when the car gets the time of day.
        msg.header.stamp = Time(nanoseconds=max(0, int(sent_s * 1e9))).to_msg()
        msg.drive.speed = speed
        msg.drive.steering_angle = steer
        self._command_pub.publish(msg)

    # ------------------------------------------------------------------
    def _watch_camera(self):
        """Read the pictures only while somebody looks. They cost a core."""
        if self.server.watched and self._image_sub is None:
            self._image_sub = self.create_subscription(
                Image, self._image_topic, self._image, qos_profile_sensor_data)
        elif not self.server.watched and self._image_sub is not None:
            self.destroy_subscription(self._image_sub)
            self._image_sub = None

    def _image(self, msg: Image):
        try:
            frame = to_frame(msg)
        except ValueError as error:
            self.get_logger().error(
                f'Cannot show {self._image_topic}: {error}', throttle_duration_sec=5.0)
            return
        self.server.show(frame)


def main(args=None):
    logging.basicConfig(level=logging.WARNING)
    logging.getLogger('teleop_page').setLevel(logging.INFO)
    rclpy.init(args=args)
    node = TeleopPage()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
