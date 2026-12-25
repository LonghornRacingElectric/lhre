"""The harness uses the values that the Gazebo stack uses."""

from pathlib import Path

from ament_index_python.packages import get_package_share_directory
from launch import LaunchContext
from launch.actions import DeclareLaunchArgument
from launch.launch_description_sources import get_launch_description_from_python_launch_file
from lhr_stress.cores import DETECTOR, MISSION, PLANNER, PURSUIT
import pytest
import yaml

# These are fixed in the launch file, so it has no argument for them.
FIXED = {'max_range', 'min_range', 'cluster_radius', 'pairing_strategy', 'track_width_tolerance'}


@pytest.fixture(scope='module')
def defaults():
    path = Path(get_package_share_directory('lhr_gazebo')) / 'launch/gazebo_demo.launch.py'
    context = LaunchContext()
    for action in get_launch_description_from_python_launch_file(str(path)).entities:
        if isinstance(action, DeclareLaunchArgument):
            action.execute(context)
    return context.launch_configurations


@pytest.mark.parametrize(
    'values,prefix', [(DETECTOR, 'lidar_'), (PLANNER, ''), (PURSUIT, ''), (MISSION, '')])
def test_each_value_is_the_default_of_the_launch(defaults, values, prefix):
    checked = {name: value for name, value in values.items() if name not in FIXED}
    assert len(checked) >= 4
    for name, value in checked.items():
        assert yaml.safe_load(defaults[prefix + name]) == value, name
