"""The library that repairs the port locks of Fast DDS in the processes of a launch."""

import ctypes
import os
from pathlib import Path
import re
import subprocess
import sys

from ament_index_python.packages import get_package_prefix
from launch import LaunchContext
from lhr_vehicle import dds
import pytest

LIBRARY = Path(get_package_prefix('lhr_vehicle')) / 'lib' / 'liblhr_dds_port_lock.so'
SHM = Path('/dev/shm')

# It prints the ports that it reads, and ends when the test closes its input.
NODE = r"""
import re
import sys
import rclpy
rclpy.init()
node = rclpy.create_node('lock_test')
maps = open('/proc/self/maps').read()
print(*{int(port) for port in re.findall(r'/dev/shm/fastrtps_port(\d+)\b', maps)}, flush=True)
sys.stdin.read()
node.destroy_node()
rclpy.shutdown()
"""
# It makes each lock, deletes it, and prints the names that are left.
DELETE = """
import ctypes, os, sys
library = ctypes.CDLL(None)
library.sem_open.restype = ctypes.c_void_p
for name in sys.argv[1:]:
    assert library.sem_open(b'/' + name.encode(), os.O_CREAT, 0o600, 1)
    assert library.sem_unlink(b'/' + name.encode()) == 0
    if os.path.exists(f'/dev/shm/sem.{name}'):
        print(name)
"""


@pytest.fixture
def locks(new_domain, monkeypatch, tmp_path):
    """Return a function that gives the ports of the new domain that have a lock."""
    monkeypatch.setenv('ROS_LOG_DIR', str(tmp_path))
    monkeypatch.setenv('RMW_IMPLEMENTATION', 'rmw_fastrtps_cpp')
    monkeypatch.setenv('ROS_AUTOMATIC_DISCOVERY_RANGE', 'LOCALHOST')

    def find():
        return {port for port in new_domain if lock_file(port).exists()}

    def delete():
        for port in find():
            lock_file(port).unlink()

    # A test that was stopped can have left some.
    delete()
    yield find
    delete()


def lock_file(port):
    """Return the file of the lock of a port."""
    return SHM / f'sem.fastrtps_port{port}_mutex'


def run_node(new_domain, library=LIBRARY):
    """Start a node, end it normally, and return the ports of the domain that it read."""
    done = subprocess.run(
        [sys.executable, '-c', NODE], input='', capture_output=True, text=True, timeout=60,
        env={**os.environ, 'LD_PRELOAD': str(library)})
    assert done.returncode == 0, done.stderr
    return {int(port) for port in done.stdout.split()} & set(new_domain)


def test_the_locks_stay_when_a_node_ends(locks, new_domain):
    ports = run_node(new_domain)
    assert ports
    assert locks() == ports


def test_fast_dds_still_has_the_fault(locks, new_domain):
    # If this fails after an update of Fast DDS, the car may not need the library any more.
    assert run_node(new_domain, library='')
    assert locks() == set()


def test_a_node_starts_when_the_owner_of_its_locks_died(locks, new_domain):
    ports = run_node(new_domain)
    library = ctypes.CDLL(None, use_errno=True)
    library.sem_open.restype = ctypes.c_void_p
    library.sem_trywait.argtypes = [ctypes.c_void_p]
    for port in locks():
        # Nobody gives the lock back, as after the death of a process that had it.
        lock = library.sem_open(f'/fastrtps_port{port}_mutex'.encode(), 0)
        assert lock and library.sem_trywait(lock) == 0, os.strerror(ctypes.get_errno())
    assert run_node(new_domain) == ports


def test_only_the_locks_of_ports_stay(new_domain):
    port = f'fastrtps_port{new_domain[-1]}_mutex'
    names = [port, 'fastrtps_00000000000000aa_mutex', f'{port}2', f'my_{port}']
    try:
        left = subprocess.run(
            [sys.executable, '-c', DELETE, *names], capture_output=True, text=True, timeout=60,
            env={**os.environ, 'LD_PRELOAD': str(LIBRARY)}, check=True).stdout.split()
    finally:
        for name in names:
            (SHM / f'sem.{name}').unlink(missing_ok=True)
    assert left == [port]


@pytest.mark.parametrize('before, after', [
    (None, str(LIBRARY)), ('/opt/mine.so', f'{LIBRARY}:/opt/mine.so')])
def test_a_launch_adds_the_library(before, after, monkeypatch):
    monkeypatch.setenv('LD_PRELOAD', before or '')
    context = LaunchContext()
    dds.keep_port_locks().execute(context)
    assert context.environment['LD_PRELOAD'] == after


def test_a_launch_does_not_start_without_the_library(monkeypatch, tmp_path):
    monkeypatch.setattr(dds, 'get_package_prefix', lambda _: str(tmp_path))
    with pytest.raises(FileNotFoundError, match=re.escape('build lhr_vehicle again')):
        dds.keep_port_locks()
