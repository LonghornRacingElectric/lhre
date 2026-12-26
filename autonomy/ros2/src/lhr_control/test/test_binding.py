"""The binding: argument checks, the config fields and the hypot that rounds as Python's."""

import math
import random
import sys

from lhr_control.parity import PARAMETERS
import lhr_control_core
import pytest

# PursuitConfig's defaults. The shell fills in the two that are NaN.
DEFAULTS = {
    'lookahead_dist': 4.0, 'lookahead_min': 2.0, 'lookahead_curvature_gain': 9.0,
    'max_steer': math.nan, 'wheelbase': math.nan, 'control_hz': 20.0, 'closed_path': True,
    'path_timeout_sec': 1.0, 'wait_for_mission': False, 'a_lat_max': 6.0,
    'v_min': 2.0, 'v_max': 12.0, 'kappa_eps': 1e-3, 'curvature_window': 5,
    'max_accel': 2.0, 'max_decel': 3.0,
}


def test_python_hypot_matches_math_hypot_bit_for_bit():
    # The core measures lengths as CPython 3.12's math.hypot and math.dist do.
    assert sys.version_info[:2] == (3, 12), 'recheck python_hypot against this CPython'
    rng = random.Random(377)
    values = [0.0, -0.0, 5e-324, 2.2250738585072014e-308, 1e-300, 1e-160, 1.0, 3.0, 4.0,
              1e150, 1e300, 1.7976931348623157e308, math.inf, -math.inf, math.nan]
    pairs = [(a, b) for a in values for b in values]
    for _ in range(200_000):
        scale = 10.0 ** rng.uniform(-8, 4)
        pairs.append((rng.uniform(-scale, scale), rng.uniform(-scale, scale)))
    for x, y in pairs:
        want = math.hypot(x, y)
        got = lhr_control_core.python_hypot(x, y)
        if math.isnan(want):
            assert math.isnan(got), (x, y)
        else:
            assert got == want and math.copysign(1.0, got) == math.copysign(1.0, want), (x, y)


def test_config_has_the_fields_and_defaults():
    config = lhr_control_core.PursuitConfig()
    assert set(PARAMETERS) == set(DEFAULTS)
    for name, want in DEFAULTS.items():
        got = getattr(config, name)
        assert (math.isnan(want) and math.isnan(got)) or got == want, name
        assert type(got) is type(want), name
    changed = lhr_control_core.PursuitConfig(curvature_window=3, closed_path=False)
    assert (changed.curvature_window, changed.closed_path) == (3, False)
    with pytest.raises(TypeError, match='target_speed'):
        lhr_control_core.PursuitConfig(target_speed=5.0)


def test_the_core_refuses_a_missing_geometry():
    config = lhr_control_core.PursuitConfig
    with pytest.raises(ValueError, match='wheelbase'):
        lhr_control_core.PursuitCore(config(max_steer=0.4))
    with pytest.raises(ValueError, match='control_hz'):
        lhr_control_core.PursuitCore(config(max_steer=0.4, wheelbase=1.5, control_hz=0.0))


GEOMETRY = {'max_steer': 0.4, 'wheelbase': 1.5}
FLOATS = [name for name, default in DEFAULTS.items() if type(default) is float]
POSITIVE = ('max_steer', 'wheelbase', 'control_hz', 'a_lat_max', 'kappa_eps', 'max_accel',
            'max_decel')


def refusal(**values):
    """Return the core's error text for these parameters, or '' if it takes them."""
    config = lhr_control_core.PursuitConfig(**{**GEOMETRY, **values})
    try:
        lhr_control_core.PursuitCore(config)
    except ValueError as error:
        return str(error)
    return ''


@pytest.mark.parametrize('value', [math.nan, math.inf, -math.inf])
@pytest.mark.parametrize('name', FLOATS)
def test_refuses_a_non_finite_parameter_by_name(name, value):
    """A NaN a_lat_max passed the clamps, so the target speed was always v_max (#562)."""
    positive = 'positive ' if name in POSITIVE else ''
    assert refusal(**{name: value}) == f'Set {name} to a finite {positive}value.'


def test_every_float_parameter_is_in_the_non_finite_test():
    # 13 parameters. An empty list would pass without a check.
    assert len(FLOATS) == 13
    assert refusal() == ''


@pytest.mark.parametrize('value', [0.0, -3.0])
@pytest.mark.parametrize('name', POSITIVE)
def test_refuses_a_parameter_that_must_be_positive(name, value):
    """A negative a_lat_max made the core command v_max (#542)."""
    assert refusal(**{name: value}) == f'Set {name} to a finite positive value.'


@pytest.mark.parametrize('v_min, v_max, taken', [
    (0.0, 0.0, True), (0.0, 5.0, True), (5.0, 5.0, True),
    (5.0, 4.9, False), (-0.1, 5.0, False), (-2.0, -1.0, False),
])
def test_requires_ordered_speed_limits(v_min, v_max, taken):
    want = '' if taken else 'Require 0 <= v_min <= v_max.'
    assert refusal(v_min=v_min, v_max=v_max) == want


def test_refuses_a_closed_curvature_index_past_the_end():
    with pytest.raises(IndexError):
        lhr_control_core.estimate_curvature([(0., 0.), (1., 0.), (1., 1.)], 3, 1, True)


def test_points_must_be_pairs():
    core = lhr_control_core.PursuitCore(
        lhr_control_core.PursuitConfig(max_steer=0.4, wheelbase=1.5))
    with pytest.raises(RuntimeError):
        core.centerline([(0., 0., 0.)], 0)
