"""The library that repairs the port locks of Fast DDS in the processes of a launch."""

import ctypes
import os
from pathlib import Path
import re
import signal
import subprocess
import sys

from ament_index_python.packages import get_package_prefix
from launch import LaunchContext
from lhr_vehicle import dds
import pytest

LIBRARY = Path(get_package_prefix('lhr_vehicle')) / 'lib' / 'liblhr_dds_port_lock.so'
# CMakeLists.txt builds it from lock_hook.cpp.
LOCK_HOOK = os.environ.get('LHR_LOCK_HOOK')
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
# It prints a line when it can get a message, and dies at the first one. Fast DDS calls the
# function in the thread that reads the port, before it is done with the message.
READER = """
import ctypes, os, signal, sys, time
import rclpy
from std_msgs.msg import Empty
die = {'message': lambda *_: os.kill(os.getpid(), signal.SIGKILL),
       'lock': lambda *_: ctypes.CDLL(None).die_with_lock()}[sys.argv[1]]
die = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_size_t)(die)
rclpy.init()
node = rclpy.create_node('reader')
subscription = node.create_subscription(Empty, 'topic', print, 1)
assert ctypes.CDLL('librcl.so').rcl_subscription_set_on_new_message_callback(
    ctypes.c_void_p(subscription.handle.pointer), die, None) == 0
while not subscription.get_publisher_count():
    time.sleep(0.01)
print(flush=True)
signal.pause()
"""
# It prints the longest time of publish() after the message that kills the reader. Two threads
# send, because the first one that finds a dead owner must not keep the lock.
SENDER = """
import concurrent.futures, ctypes, sys, time
import rclpy
from std_msgs.msg import Empty
rclpy.init()
node = rclpy.create_node('sender')
publisher = node.create_publisher(Empty, 'topic', 1)
sys.stdin.readline()
while not publisher.get_subscription_count():
    time.sleep(0.01)
publisher.publish(Empty())
if sys.argv[1] == 'message':
    # Before each message, Fast DDS forgets the ports that are broken. This message gets past
    # that check, and then the port breaks, because the reader died.
    ctypes.CDLL(None).wait_before_lock()
    publisher.publish(Empty())


def send(_):
    start = time.monotonic()
    publisher.publish(Empty())
    seconds = time.monotonic() - start
    time.sleep(0.01)
    return seconds


with concurrent.futures.ThreadPoolExecutor(2) as pool:
    print(max(pool.map(send, range(200))))
"""
# It prints the type of a lock for one process, then of a lock for more than one.
KINDS = """
import ctypes
library = ctypes.CDLL(None)
for shared in range(2):
    attributes, kind, robust = ctypes.create_string_buffer(64), ctypes.c_int(), ctypes.c_int()
    library.pthread_mutexattr_init(attributes)
    assert library.pthread_mutexattr_setpshared(attributes, shared) == 0
    library.pthread_mutexattr_gettype(attributes, ctypes.byref(kind))
    library.pthread_mutexattr_getrobust(attributes, ctypes.byref(robust))
    print(kind.value, robust.value)
"""
# A process takes a lock and dies. This one then tries two times to take it.
DEAD_OWNER = """
import ctypes, errno, mmap, os, time
library = ctypes.CDLL(None)
attributes = ctypes.create_string_buffer(64)
library.pthread_mutexattr_init(attributes)
library.pthread_mutexattr_setpshared(attributes, 1)
memory = mmap.mmap(-1, 4096)
lock = ctypes.byref(ctypes.c_char.from_buffer(memory))
library.pthread_mutex_init(lock, attributes)
end = (ctypes.c_long * 2)(int(time.time()) + 5, 0)
if not os.fork():
    os._exit(library.pthread_mutex_timedlock(lock, end))
assert os.wait()[1] == 0
for _ in range(2):
    print(errno.errorcode.get(library.pthread_mutex_timedlock(lock, end)))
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


def send_to_a_reader_that_dies(moment, library=LIBRARY):
    """Return the longest time of publish() in s, or None if a call did not end."""
    # The hook comes first, so that it sees each lock.
    env = {**os.environ, 'LD_PRELOAD': f'{LOCK_HOOK}:{library}'}
    with subprocess.Popen(
            [sys.executable, '-c', READER, moment], stdout=subprocess.PIPE, env=env) as reader:
        try:
            sent = subprocess.run(
                [sys.executable, '-c', SENDER, moment], stdin=reader.stdout, capture_output=True,
                text=True, timeout=60 if library else 10, env=env)
        except subprocess.TimeoutExpired:
            return None
        finally:
            died = reader.poll()
            reader.kill()
    assert died == -signal.SIGKILL
    assert sent.returncode == 0, sent.stderr
    return float(sent.stdout)


@pytest.mark.parametrize('moment', ['message', 'lock'])
def test_a_reader_that_dies_does_not_block_the_sender(moment, locks):
    # Each wait of Fast DDS for the lock of a dead process takes 1 s.
    assert send_to_a_reader_that_dies(moment) < 0.9


def test_fast_dds_still_waits_for_a_dead_reader(locks):
    # If this fails after an update of Fast DDS, see test_fast_dds_still_has_the_fault.
    assert send_to_a_reader_that_dies('message', library='') is None
    assert send_to_a_reader_that_dies('lock', library='') >= 0.9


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


@pytest.mark.parametrize('code, lines', [
    # 0 is a normal lock. PTHREAD_MUTEX_RECURSIVE and PTHREAD_MUTEX_ROBUST are 1.
    pytest.param(KINDS, ['0 0', '1 1'], id='only the locks of more than one process change'),
    # Fast DDS must get an error each time. If not, it uses the port of the dead process.
    pytest.param(DEAD_OWNER, ['EOWNERDEAD', 'ENOTRECOVERABLE'], id='nobody gets a dead lock')])
def test_the_locks_in_shared_memory(code, lines):
    printed = subprocess.run(
        [sys.executable, '-c', code], capture_output=True, text=True, timeout=60,
        env={**os.environ, 'LD_PRELOAD': str(LIBRARY)}, check=True).stdout
    assert printed.splitlines() == lines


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
