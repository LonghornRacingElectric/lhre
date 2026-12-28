"""The ROS domain that car_base.launch.py and car_env.sh give, and the car's Foxglove server."""

import base64
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time

import pytest

PACKAGE = Path(__file__).resolve().parents[1]
CAR_ENV = PACKAGE.parents[1] / 'scripts' / 'car_env.sh'

# A car launch file, with a node that prints its domain.
CAR_LAUNCH = """
import sys
from launch import LaunchDescription
from launch.actions import ExecuteProcess, IncludeLaunchDescription


def generate_launch_description():
    return LaunchDescription([
        IncludeLaunchDescription({base!r}, launch_arguments={{'foxglove': 'false'}}.items()),
        ExecuteProcess(cmd=[sys.executable, '-c', {code!r}], output='screen'),
    ])
"""
PRINT = 'import os; print("domain", os.environ.get("ROS_DOMAIN_ID"))'
# The repair of Fast DDS (lhr_vehicle/README.md) is in the memory of the process.
PRINT_REPAIR = 'print("repair", "liblhr_dds_port_lock.so" in open("/proc/self/maps").read())'


@pytest.fixture
def laptop(monkeypatch, tmp_path):
    """Give the environment of a new shell, which has no ROS domain."""
    monkeypatch.delenv('ROS_DOMAIN_ID', raising=False)
    monkeypatch.setenv('ROS_LOG_DIR', str(tmp_path))


def test_the_nodes_after_car_base_have_the_car_domain_and_the_repair(laptop, tmp_path):
    car = tmp_path / 'car.launch.py'
    car.write_text(CAR_LAUNCH.format(
        base=str(PACKAGE / 'launch' / 'car_base.launch.py'), code=f'{PRINT}; {PRINT_REPAIR}'))
    done = subprocess.run(
        ['ros2', 'launch', str(car)], capture_output=True, text=True, timeout=60)
    assert 'domain 227' in done.stdout, done.stdout + done.stderr
    assert 'repair True' in done.stdout, done.stdout + done.stderr


def test_a_shell_with_car_env_is_in_the_car_domain(laptop, tmp_path):
    done = subprocess.run(
        ['bash', '-c', 'source "$0" && "$1" -c "$2"', str(CAR_ENV), sys.executable, PRINT],
        cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert done.stdout == 'domain 227\n', done.stderr


def server_info(port, deadline):
    """Connect as a Foxglove viewer and return the first message of the server."""
    while True:
        try:
            viewer = socket.create_connection(('127.0.0.1', port), timeout=5)
            break
        except ConnectionRefusedError:
            assert time.monotonic() < deadline, 'the bridge did not start'
            time.sleep(0.1)
    with viewer, viewer.makefile('rb') as stream:
        viewer.sendall((
            f'GET / HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\n'
            'Connection: Upgrade\r\nSec-WebSocket-Version: 13\r\n'
            f'Sec-WebSocket-Key: {base64.b64encode(os.urandom(16)).decode()}\r\n'
            'Sec-WebSocket-Protocol: foxglove.sdk.v1\r\n\r\n').encode())
        assert b' 101 ' in stream.readline()
        while stream.readline() != b'\r\n':
            pass
        # A server frame has no mask. A length of 126 means that two bytes give the length.
        length = stream.read(2)[1]
        if length == 126:
            length = int.from_bytes(stream.read(2), 'big')
        return json.loads(stream.read(length))


def test_a_viewer_cannot_send_to_the_car(laptop, tmp_path):
    with socket.socket() as free:
        free.bind(('127.0.0.1', 0))
        port = free.getsockname()[1]
    with open(tmp_path / 'car.log', 'w') as log:
        car = subprocess.Popen(
            ['ros2', 'launch', str(PACKAGE / 'launch' / 'car_base.launch.py'),
             f'foxglove_port:={port}'],
            stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    try:
        info = server_info(port, time.monotonic() + 30)
    finally:
        os.killpg(car.pid, signal.SIGINT)
        try:
            car.wait(timeout=10)
        except subprocess.TimeoutExpired:
            # ros2 launch can hang when the SIGINT comes while the bridge starts.
            os.killpg(car.pid, signal.SIGKILL)
            car.wait()
    assert info['op'] == 'serverInfo'
    assert set(info['capabilities']) == {'connectionGraph', 'assets'}
