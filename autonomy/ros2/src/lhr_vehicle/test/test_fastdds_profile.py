"""The DDS profile that install/setup.bash gives to each program of the workspace."""

import contextlib
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from ament_index_python.packages import get_package_prefix
import domain_coordinator
import pytest

PACKAGE = Path(__file__).resolve().parents[1]
SCRIPTS = PACKAGE.parents[1] / 'scripts'
VARIABLE = 'FASTRTPS_DEFAULT_PROFILES_FILE'
PREFIX = Path(get_package_prefix('lhr_vehicle'))
PROFILE = PREFIX / 'share' / 'lhr_vehicle' / 'config' / 'fastdds_profile.xml'
# The setup file of the workspace. With colcon build --merge-install, both folders are one.
WORKSPACE = next(p / 'local_setup.bash' for p in (PREFIX.parent, PREFIX)
                 if (p / 'local_setup.bash').is_file())

# It ends when the test closes its input, so that it deletes its files in /dev/shm.
NODE = """
import sys
import rclpy
rclpy.init()
node = rclpy.create_node('profile_test')
print('ready', flush=True)
sys.stdin.read()
node.destroy_node()
rclpy.shutdown()
"""
LAUNCH = f"""
import sys
from launch import LaunchDescription
from launch.actions import ExecuteProcess


def generate_launch_description():
    code = 'import os; print("profile", os.environ.get("{VARIABLE}"))'
    return LaunchDescription([ExecuteProcess(cmd=[sys.executable, '-c', code], output='screen')])
"""


@pytest.fixture(autouse=True)
def new_shell(monkeypatch, tmp_path):
    """Give the environment of a new shell, which has no profile."""
    monkeypatch.delenv(VARIABLE, raising=False)
    monkeypatch.setenv('ROS_LOG_DIR', str(tmp_path))


def in_workspace(command, *args, setup=WORKSPACE, **options):
    """Run a command in a shell that sourced the workspace."""
    return subprocess.run(
        ['bash', '-c', f'source "$0" && {command}', str(setup), *args],
        capture_output=True, text=True, timeout=60, **options).stdout


@pytest.mark.parametrize('setup', [WORKSPACE, PROFILE.parents[1] / 'local_setup.bash'],
                         ids=['workspace', 'package'])
def test_a_shell_gets_the_profile_unless_it_has_one(setup, monkeypatch):
    echo = f'echo "${VARIABLE}"'
    assert in_workspace(echo, setup=setup) == f'{PROFILE}\n'
    monkeypatch.setenv(VARIABLE, '/home/me/my_profile.xml')
    assert in_workspace(echo, setup=setup) == '/home/me/my_profile.xml\n'


def test_a_launched_process_gets_the_profile(tmp_path):
    launch = tmp_path / 'one.launch.py'
    launch.write_text(LAUNCH)
    assert f'profile {PROFILE}\n' in in_workspace('ros2 launch "$1"', str(launch))


@pytest.mark.parametrize('script', ['run_demo.sh', 'run_gazebo_demo.sh', 'run_headless.sh'])
def test_a_start_script_gives_the_profile_to_ros2(script, monkeypatch, tmp_path):
    # A shell function comes before the real ros2, so nothing starts.
    monkeypatch.setenv('BASH_FUNC_ros2%%', f'() {{ echo "$1 ${VARIABLE}"; }}')
    monkeypatch.setenv('METRICS_CSV', str(tmp_path / 'metrics.csv'))
    done = subprocess.run([SCRIPTS / script], capture_output=True, text=True, timeout=60)
    assert done.stdout == f'launch {PROFILE}\n', done.stderr


@pytest.fixture
def new_domain(monkeypatch):
    """
    Give the node a domain with no ports, so that it makes its own.

    A node opens a port that is there with the size that it has. The port can come from
    a node without the profile that still runs, or that somebody killed.
    """
    with contextlib.ExitStack() as reserved:
        ports = [None]
        while ports:
            domain = reserved.enter_context(domain_coordinator.domain_id())
            first = 7400 + 250 * domain  # The rule for port numbers in DDS.
            ports = [port for port in range(first, first + 250)
                     if Path(f'/dev/shm/fastrtps_port{port}').exists()]
        monkeypatch.setenv('ROS_DOMAIN_ID', str(domain))
        yield


def wakes(pid):
    """Count how often each thread that reads shared memory went to sleep."""
    count = {}
    for task in Path(f'/proc/{pid}/task').iterdir():
        # The threads have the name of their port, for example dds.shm.7000.
        if re.match(r'dds\.shm\.\d', (task / 'comm').read_text()):
            status = (task / 'status').read_text().split()
            count[task.name] = int(status[status.index('voluntary_ctxt_switches:') + 1])
    return count


def shared_memory(pid):
    """Return the sizes of the message segments and of the ports that a process uses."""
    files = set(re.findall(r'/dev/shm/fastrtps_\S+', Path(f'/proc/{pid}/maps').read_text()))
    sizes = {f: os.stat(f).st_size for f in files}
    return ([s for f, s in sizes.items() if '_port' not in f],
            [s for f, s in sizes.items() if '_port' in f])


def udp_sockets(pid):
    """Count the UDP sockets of a process."""
    udp = {line.split()[9] for line in Path(f'/proc/{pid}/net/udp').read_text().splitlines()[1:]}
    links = [os.readlink(fd) for fd in Path(f'/proc/{pid}/fd').iterdir()]
    return sum(link.startswith('socket:[') and link[8:-1] in udp for link in links)


# LOCALHOST is a test of its own, because rmw_fastrtps then adds its own transports.
@pytest.mark.parametrize('discovery', ['LOCALHOST', 'OFF'])
def test_a_node_uses_the_profile(discovery, new_domain, tmp_path, monkeypatch):
    monkeypatch.setenv('ROS_AUTOMATIC_DISCOVERY_RANGE', discovery)
    monkeypatch.setenv('RMW_IMPLEMENTATION', 'rmw_fastrtps_cpp')
    with open(tmp_path / 'errors.txt', 'w+') as errors:
        node = subprocess.Popen(
            ['bash', '-c', 'source "$0" && exec "$1" -c "$2"',
             str(WORKSPACE), sys.executable, NODE],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors, text=True)
        try:
            assert node.stdout.readline() == 'ready\n'
            before, start = wakes(node.pid), time.monotonic()
            time.sleep(1.0)
            seconds = time.monotonic() - start
            rates = [(n - before.get(t, 0)) / seconds for t, n in wakes(node.pid).items()]
            segments, ports = shared_memory(node.pid)
            udp = udp_sockets(node.pid)
        finally:
            node.communicate(timeout=30)
        errors.seek(0)
        assert errors.read() == ''
    # The segment for the messages that the node sends. The default is 0.5 MB.
    assert max(segments) >= 32 * 1024 * 1024
    # A place in the queue of a port has more than 16 bytes. The default queue has 512 places.
    assert min(ports) > 8192 * 16
    # A reader wakes each healthy_check_timeout_ms / 3: 20 times in 1 s, and 3 times by default.
    assert min(rates) > 10
    # Nodes on other computers use UDP.
    assert udp > 0
