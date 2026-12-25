"""The installed ekf_node_cpp finds the C++ node in its library and builds it."""

import os
from pathlib import Path
import subprocess

from ament_index_python.packages import get_package_prefix
import pytest


@pytest.mark.parametrize('name, value', [('publish_hz', '0.0'), ('speed_variance', '-0.01')])
def test_the_executable_builds_the_node(tmp_path, name, value):
    # The executable looks for the node's class name at run time, so the build
    # accepts a missing or wrong registration. The node refuses this value in
    # its constructor, so the process ends without a wait.
    executable = (Path(get_package_prefix('lhr_state_estimation'))
                  / 'lib/lhr_state_estimation/ekf_node_cpp')
    done = subprocess.run(
        [executable, '--ros-args', '-p', f'{name}:={value}'], cwd=tmp_path,
        env={**os.environ, 'ROS_LOG_DIR': str(tmp_path)}, capture_output=True, text=True,
        timeout=60)
    assert done.returncode != 0
    assert name in done.stderr
