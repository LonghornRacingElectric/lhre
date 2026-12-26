"""
The skidpad planner's parameter defaults, for the launch file and the parity adapter.

The Gazebo launch file declares a ``skidpad_<name>`` argument for each one. The
numbers come from the C++ PlannerConfig, so they have one source. The topics
are the node's own (skidpad_shell.cpp). test_defaults.py and
test_skidpad_shell.cpp pin both to the same values.
"""

from lhr_skidpad_planner_core import planner_defaults

PLANNER_DEFAULTS = planner_defaults()
TOPIC_DEFAULTS = {
    'cone_topic': '/lhr/sensor/cones_detected',
    # Empty: no camera color check. Fusion's measured colors are on cones_fused.
    'color_topic': '',
}
