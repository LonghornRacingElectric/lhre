"""The installed mission_manager_cpp finds the C++ node in its library and builds it."""

import os
from pathlib import Path
import subprocess

from ament_index_python.packages import get_package_prefix


def test_the_executable_builds_the_node(tmp_path):
    # The executable looks for the node's class name at run time, so the build
    # accepts a missing or wrong registration. The node refuses this rate in
    # its constructor, so the process ends without a wait.
    executable = (Path(get_package_prefix('lhr_mission_manager'))
                  / 'lib/lhr_mission_manager/mission_manager_cpp')
    done = subprocess.run(
        [executable, '--ros-args', '-p', 'status_hz:=0.0'], cwd=tmp_path,
        env={**os.environ, 'ROS_LOG_DIR': str(tmp_path)}, capture_output=True, text=True,
        timeout=60)
    assert done.returncode != 0
    assert 'status_hz' in done.stderr
