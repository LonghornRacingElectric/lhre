"""The ROS side of the page: the stamps, the state of the car and the camera."""

import asyncio
import math
import threading
import time

from ackermann_msgs.msg import AckermannDriveStamped
from diagnostic_msgs.msg import DiagnosticStatus
from lhr_teleop_page.client import PageClient, until
from lhr_teleop_page.teleop_page import TeleopPage, to_frame
from lhr_vehicle import load_vehicle
from nav_msgs.msg import Odometry
import numpy as np
import pytest
import rclpy
from rclpy.executors import SingleThreadedExecutor
from rclpy.parameter import Parameter
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import Image
from std_msgs.msg import String


@pytest.fixture
def car(monkeypatch):
    """Give the page, and a node with what the rest of the stack sends and gets."""
    monkeypatch.setenv('ROS_AUTOMATIC_DISCOVERY_RANGE', 'OFF')
    rclpy.init()
    page = TeleopPage(parameter_overrides=[Parameter('port', value=0)])
    stack = rclpy.create_node('stack')
    stack.commands = []
    stack.create_subscription(
        AckermannDriveStamped, '/lhr/teleop/command', stack.commands.append, 10)
    executor = SingleThreadedExecutor()
    executor.add_node(page)
    executor.add_node(stack)
    thread = threading.Thread(target=executor.spin)
    thread.start()
    yield page, stack
    executor.shutdown()
    thread.join()
    page.destroy_node()
    stack.destroy_node()
    rclpy.shutdown()


def drive(page, body):
    """Run the coroutine with a connected operator."""
    async def run():
        operator = PageClient(page.server.port)
        try:
            await asyncio.wait_for(body(operator), 40)
        finally:
            await operator.close()
    asyncio.run(run())


def image(width=6, height=4, encoding='bgr8', step=None):
    channels = len(encoding) - 1
    step = step or width * channels
    pixels = np.zeros((height, step), np.uint8)
    pixels[:, 0:width * channels:channels] = 200  # the first color of each pixel
    return Image(width=width, height=height, encoding=encoding, step=step,
                 data=pixels.tobytes())


def test_a_command_gets_a_stamp_that_keeps_the_times_of_the_page(car):
    page, stack = car

    async def body(operator):
        await operator.connect()
        await until(lambda: page._command_pub.get_subscription_count())
        operator.send(5000, 0.5, -0.25)
        operator.send(5040, 0.6, 0.25)
        await until(lambda: len(stack.commands) == 2)
    drive(page, body)
    first, second = stack.commands
    assert (first.drive.speed, first.drive.steering_angle) == (0.5, -0.25)
    stamps = [msg.header.stamp.sec + msg.header.stamp.nanosec * 1e-9 for msg in stack.commands]
    assert stamps[1] - stamps[0] == pytest.approx(0.04, abs=1e-6)


def test_the_page_shows_what_the_car_says_now(car):
    page, stack = car
    odometry = stack.create_publisher(Odometry, '/lhr/vehicle/odom', 1)
    senders = [(stack.create_publisher(kind, topic, 1), message) for kind, topic, message in (
        (String, '/lhr/mission/selected', String(data='teleop')),
        (String, '/lhr/mission/status', String(data='DRIVING')),
        (String, '/lhr/teleop/state', String(data='WAITING')),
        (DiagnosticStatus, '/lhr/safety/status', DiagnosticStatus(message='CMD_STALE')),
        (AckermannDriveStamped, '/lhr/vehicle/cmd', AckermannDriveStamped()))]
    senders[-1][1].drive.steering_angle = 0.25

    def send(speed):
        moving = Odometry()
        moving.twist.twist.linear.x = speed
        for publisher, message in (*senders, (odometry, moving)):
            publisher.publish(message)

    async def body(operator):
        await operator.connect()

        async def shown(speed, wanted):
            for _ in range(100):
                send(speed)
                await asyncio.sleep(0.05)
                if operator.states and {
                        key: value for key, value in operator.states[-1].items()
                        if key != 'echo'} == wanted:
                    return
            raise AssertionError(operator.states[-1:])
        words = {'selected': 'teleop', 'mission': 'DRIVING', 'bridge': 'WAITING',
                 'fault': 'CMD_STALE', 'steer': 0.25}
        await shown(0.75, {**words, 'speed': 0.75})
        # A number that is not one is unknown. It must not break the message.
        await shown(math.nan, words)
        # Silence is unknown too.
        await asyncio.sleep(1.3)
        assert set(operator.states[-1]) == {'echo'}
    drive(page, body)


def test_the_camera_is_read_only_while_somebody_looks(car):
    page, stack = car
    camera = stack.create_publisher(
        Image, '/lhr/sensor/zed2i/left/image_rect', qos_profile_sensor_data)
    for _ in range(50):
        assert camera.get_subscription_count() == 0
        time.sleep(0.02)

    async def body(operator):
        viewer = await operator.watch()
        await until(lambda: camera.get_subscription_count() == 1)
        # A picture that it cannot read does not end the node.
        camera.publish(image(encoding='yuv422'))
        for _ in range(200):
            camera.publish(image(64, 48))
            await asyncio.sleep(0.03)
            if operator.frames > 5:
                break
        assert operator.frames > 5 and operator.size == (64, 48)
        await viewer.close()
        await until(lambda: camera.get_subscription_count() == 0)
    drive(page, body)


@pytest.mark.parametrize('encoding, color', [
    ('rgb8', (200, 0, 0)), ('bgr8', (0, 0, 200)),
    ('rgba8', (200, 0, 0)), ('bgra8', (0, 0, 200))])
def test_the_colors_of_the_picture(encoding, color):
    assert (to_frame(image(encoding=encoding)).to_ndarray(format='rgb24') == color).all()


def test_the_size_of_the_picture():
    # A row can have bytes behind its last pixel.
    padded = to_frame(image(6, 4, step=32))
    assert (padded.width, padded.height) == (6, 4)
    assert (padded.to_ndarray(format='bgr24')[..., 0] == 200).all()
    odd = to_frame(image(7, 5))
    assert (odd.width, odd.height) == (6, 4)


@pytest.mark.parametrize('broken', [
    Image(width=6, height=4, encoding='mono8', step=6, data=bytes(24)),
    Image(width=6, height=4, encoding='', step=18, data=bytes(72)),
    Image(width=6, height=4, encoding='bgr8', step=18, data=bytes(10)),
    Image(width=6, height=4, encoding='bgr8', step=5, data=bytes(20)),
])
def test_a_picture_that_is_not_one(broken):
    with pytest.raises(ValueError):
        to_frame(broken)


def test_the_page_knows_the_limits_of_the_car(car):
    page, _ = car
    config = page.server._config
    assert config == {'max_speed': 1.4, 'max_steer': load_vehicle().max_steer_rad,
                      'video': '/video'}


def test_the_picture_can_come_from_another_server(car):
    url = 'http://localhost:8889/zed/whep'
    other = TeleopPage(parameter_overrides=[
        Parameter('port', value=0), Parameter('video_url', value=url)])
    assert other.server._config['video'] == url
    other.destroy_node()


def test_a_port_that_is_in_use_ends_the_node(car):
    page, _ = car
    with pytest.raises(OSError):
        TeleopPage(parameter_overrides=[Parameter('port', value=page.server.port)])
