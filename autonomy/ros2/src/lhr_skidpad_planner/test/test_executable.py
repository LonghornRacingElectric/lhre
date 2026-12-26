"""The installed skidpad_planner_cpp finds the C++ node in its library and builds it."""

import os
from pathlib import Path
import subprocess

from ament_index_python.packages import get_package_prefix


def test_the_executable_builds_the_node(tmp_path):
    """Start the installed executable with a limit that the node refuses."""
    # The executable looks for the node's class name at run time, so the build
    # accepts a missing or wrong registration. The node refuses this gain in
    # its constructor, so the process ends without a wait.
    executable = (Path(get_package_prefix('lhr_skidpad_planner'))
                  / 'lib/lhr_skidpad_planner/skidpad_planner_cpp')
    done = subprocess.run(
        [executable, '--ros-args', '-p', 'refit_gain:=1.5'], cwd=tmp_path,
        env={**os.environ, 'ROS_LOG_DIR': str(tmp_path)}, capture_output=True, text=True,
        timeout=60)
    assert done.returncode != 0
    assert 'refit_gain' in done.stderr
