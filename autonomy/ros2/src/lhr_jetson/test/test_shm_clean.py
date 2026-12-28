"""The files of killed nodes go before the car starts, and those of running nodes stay."""

import contextlib
import fcntl
import os
from pathlib import Path
import signal
import subprocess
import sys

import domain_coordinator
from lhr_jetson import shm_clean
import pytest

PACKAGE = Path(__file__).resolve().parents[1]
SHM = Path('/dev/shm')
# It answers each line with the messages that it got from its own publisher.
NODE = """
import sys
import time
import rclpy
from std_msgs.msg import String
rclpy.init()
talker, listener = rclpy.create_node('talker'), rclpy.create_node('listener')
got = []
listener.create_subscription(String, 'shm_clean_test', lambda msg: got.append(msg.data), 10)
publisher = talker.create_publisher(String, 'shm_clean_test', 10)
for line in sys.stdin:
    end = time.monotonic() + 20
    while line.strip() not in got and time.monotonic() < end:
        publisher.publish(String(data=line.strip()))
        rclpy.spin_once(listener, timeout_sec=0.1)
    print(line.strip() in got, flush=True)
"""
# The process after car_base prints what is left when the first node starts.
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
LEFT = """
import os
now = dict((file.name, file.inode()) for file in os.scandir('/dev/shm'))
print('left', sorted(now.items() & {files!r}.items()))
"""


def files_in_shm():
    """Return the inode of each segment and port."""
    # Another test can take the port of a killed node again. Fast DDS then makes a new port
    # file, but it can keep the mutex and the lock file.
    return {file.name: file.inode() for file in os.scandir(SHM)
            if not file.name.endswith(('_mutex', '_el'))}


def file_id(path):
    """Return what identifies an open file or a file in a folder, or None if it is gone."""
    with contextlib.suppress(FileNotFoundError):
        stat = path.stat()
        return stat.st_dev, stat.st_ino


class Node:
    """A process that publishes to itself, and its own files in /dev/shm."""

    def __init__(self):
        self.process = subprocess.Popen(
            [sys.executable, '-c', NODE], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            text=True)
        assert self.hears('hello')
        # Its locks show which files are its own. Other tests make and delete files at the
        # same time.
        opened = {file_id(fd) for fd in Path(f'/proc/{self.process.pid}/fd').iterdir()} - {None}
        self.files = {name: inode for name, inode in files_in_shm().items()
                      if file_id(SHM / f'{name}_el') in opened}

    def hears(self, word):
        self.process.stdin.write(f'{word}\n')
        self.process.stdin.flush()
        return self.process.stdout.readline() == 'True\n'

    def left(self):
        return dict(self.files.items() & files_in_shm().items())

    def close(self):
        self.process.kill()
        self.process.communicate()


@pytest.fixture
def start_node(monkeypatch, tmp_path):
    monkeypatch.setenv('ROS_AUTOMATIC_DISCOVERY_RANGE', 'LOCALHOST')
    monkeypatch.setenv('RMW_IMPLEMENTATION', 'rmw_fastrtps_cpp')
    monkeypatch.setenv('ROS_LOG_DIR', str(tmp_path))
    nodes = []

    def start():
        nodes.append(Node())
        return nodes[-1]

    # In a domain of their own, no other test shares their ports.
    with domain_coordinator.domain_id() as domain:
        monkeypatch.setenv('ROS_DOMAIN_ID', str(domain))
        yield start
        for node in nodes:
            node.close()
            for name in node.left():
                (SHM / name).unlink()


def test_a_clean_takes_the_files_of_a_killed_node_and_no_others(start_node):
    killed, running = start_node(), start_node()
    assert any('port' in name for name in killed.files)
    assert any('port' not in name for name in killed.files)
    killed.process.send_signal(signal.SIGKILL)
    killed.process.wait()
    assert killed.left(), 'Fast DDS now deletes them itself'
    assert shm_clean.clean() > 0
    assert killed.left() == {}
    assert running.left() == running.files
    assert running.hears('again')


def test_the_car_cleans_before_its_first_node(start_node, tmp_path):
    killed = start_node()
    killed.close()
    assert killed.left()
    car = tmp_path / 'car.launch.py'
    car.write_text(CAR_LAUNCH.format(
        base=str(PACKAGE / 'launch' / 'car_base.launch.py'),
        code=LEFT.format(files=killed.files)))
    done = subprocess.run(
        ['ros2', 'launch', str(car)], capture_output=True, text=True, timeout=60)
    assert 'left []' in done.stdout, done.stdout + done.stderr


def make(folder, name, size=4096):
    for file in (name, f'sem.{name}_mutex', f'{name}_el'):
        (folder / file).write_bytes(b'x' * (0 if file.endswith('_el') else size))


@contextlib.contextmanager
def held(path):
    with open(path) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def test_only_files_with_a_free_lock_go(tmp_path):
    make(tmp_path, 'fastrtps_port7411')
    make(tmp_path, 'fastrtps_0123456789abcdef')
    make(tmp_path, 'fastrtps_port7413')
    make(tmp_path, 'another_program')
    # The reader of this port ended, but a node that sent to it may still run.
    (tmp_path / 'fastrtps_port7415').write_bytes(b'x')
    with held(tmp_path / 'fastrtps_port7413_el'):
        # A port and a segment, each with 4096 bytes and the same for its mutex.
        assert shm_clean.clean(tmp_path) == 4 * 4096
    assert sorted(file.name for file in tmp_path.iterdir()) == [
        'another_program', 'another_program_el',
        'fastrtps_port7413', 'fastrtps_port7413_el', 'fastrtps_port7415',
        'sem.another_program_mutex', 'sem.fastrtps_port7413_mutex']


@pytest.mark.parametrize('new_file', [False, True])
def test_a_node_that_takes_its_lock_during_the_clean_keeps_its_files(
        tmp_path, monkeypatch, new_file):
    # Fast DDS makes the lock file first and locks it a moment later.
    make(tmp_path, 'fastrtps_port7411')
    lock = tmp_path / 'fastrtps_port7411_el'
    with contextlib.ExitStack() as node:

        def starts(_):
            if new_file:
                # The other order: the node replaced the file and has no lock yet.
                (tmp_path / 'new').touch()
                (tmp_path / 'new').replace(lock)
            else:
                node.enter_context(held(lock))

        monkeypatch.setattr(shm_clean.time, 'sleep', starts)
        assert shm_clean.clean(tmp_path) == 0
    assert len(list(tmp_path.iterdir())) == 3


def test_a_clean_that_fails_does_not_stop_the_start(tmp_path, capsys):
    shm_clean.main(tmp_path / 'missing')
    assert 'cannot clean' in capsys.readouterr().err


def test_the_files_of_another_user_do_not_stop_the_clean(tmp_path, monkeypatch):
    make(tmp_path, 'fastrtps_port7411')
    make(tmp_path, 'fastrtps_port7413')
    unlink = Path.unlink

    def refuse(path, *args, **kwargs):
        if '7411' in path.name:
            raise PermissionError(path)
        unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'unlink', refuse)
    assert shm_clean.clean(tmp_path) == 2 * 4096
    assert len(list(tmp_path.iterdir())) == 3
