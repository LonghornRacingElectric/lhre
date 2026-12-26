"""The installed camera_color_classifier_cpp finds the C++ node in its library and builds it."""

import os
from pathlib import Path
import subprocess

from ament_index_python.packages import get_package_prefix


def test_the_executable_builds_the_node(tmp_path):
    # The executable looks for the node's class name at run time, so the build
    # accepts a missing or wrong registration. The node refuses this area in
    # its constructor, so the process ends without a wait.
    executable = (Path(get_package_prefix('lhr_camera_color_classifier'))
                  / 'lib/lhr_camera_color_classifier/camera_color_classifier_cpp')
    done = subprocess.run(
        [executable, '--ros-args', '-p', 'min_region_area:=0'], cwd=tmp_path,
        env={**os.environ, 'ROS_LOG_DIR': str(tmp_path)}, capture_output=True, text=True,
        timeout=60)
    assert done.returncode != 0
    assert 'min_region_area must be a positive integer' in done.stderr
