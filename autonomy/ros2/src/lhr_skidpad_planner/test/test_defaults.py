"""The defaults that the Gazebo launch file declares for the skidpad planner."""

from lhr_skidpad_planner.defaults import PLANNER_DEFAULTS, TOPIC_DEFAULTS


def test_defaults_are_what_the_node_declares():
    """
    Pin the same values as the shell's own test.

    SkidpadShellTest.DeclaresItsParametersWithTheirTypesAndDefaults in
    test_skidpad_shell.cpp has the node's side. Change both together.
    """
    expected = {
        'fit_inlier_distance': 0.3, 'fit_rms_limit': 0.15, 'fit_min_cones_per_circle': 6,
        'fit_min_arc_deg': 60.0, 'fit_max_offset_m': 1.5, 'fit_max_heading_deg': 10.0,
        'fit_stable_frames': 5, 'fit_stable_m': 0.1, 'fit_range_m': 20.0,
        'refit_max_step_m': 0.3, 'refit_max_step_deg': 2.0, 'refit_gain': 0.3,
        'route_ahead_m': 10.0, 'exit_distance_m': 15.0, 'max_cte_m': 1.0, 'odom_timeout_s': 0.5,
    }
    assert PLANNER_DEFAULTS == expected
    # The launch file casts each argument to the type of its default.
    assert ({name: type(value) for name, value in PLANNER_DEFAULTS.items()}
            == {name: type(value) for name, value in expected.items()})
    assert TOPIC_DEFAULTS == {'cone_topic': '/lhr/sensor/cones_detected', 'color_topic': ''}
