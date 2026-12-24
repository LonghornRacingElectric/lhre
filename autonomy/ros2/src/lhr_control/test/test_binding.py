"""What the binding adds beyond the shared cases: argument checks and Python's hypot."""

from dataclasses import fields
import math
import random
import sys

from lhr_control import pursuit
import lhr_control_core
import pytest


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


def test_config_has_the_dataclass_fields_and_defaults():
    names = [field.name for field in fields(pursuit.PursuitConfig)]
    python, cpp = pursuit.PursuitConfig(), lhr_control_core.PursuitConfig()
    for name in names:
        want, got = getattr(python, name), getattr(cpp, name)
        assert (math.isnan(want) and math.isnan(got)) or got == want, name
        assert type(got) is type(want), name
    changed = lhr_control_core.PursuitConfig(curvature_window=3, closed_path=False)
    assert (changed.curvature_window, changed.closed_path) == (3, False)
    with pytest.raises(TypeError, match='target_speed'):
        lhr_control_core.PursuitConfig(target_speed=5.0)


@pytest.mark.parametrize('module', [pursuit, lhr_control_core])
def test_both_cores_refuse_a_missing_geometry(module):
    with pytest.raises(ValueError, match='wheelbase'):
        module.PursuitCore(module.PursuitConfig(max_steer=0.4))
    with pytest.raises(ValueError, match='control_hz'):
        module.PursuitCore(module.PursuitConfig(max_steer=0.4, wheelbase=1.5, control_hz=0.0))


GEOMETRY = {'max_steer': 0.4, 'wheelbase': 1.5}
FLOATS = [field.name for field in fields(pursuit.PursuitConfig) if field.type is float]
POSITIVE = ('max_steer', 'wheelbase', 'control_hz', 'a_lat_max', 'kappa_eps', 'max_accel',
            'max_decel')


def refusal(module, **values):
    """Return the core's error text for these parameters, or '' if it takes them."""
    try:
        module.PursuitCore(module.PursuitConfig(**{**GEOMETRY, **values}))
    except ValueError as error:
        return str(error)
    return ''


@pytest.mark.parametrize('value', [math.nan, math.inf, -math.inf])
@pytest.mark.parametrize('name', FLOATS)
def test_both_cores_refuse_a_non_finite_parameter_by_name(name, value):
    """A NaN a_lat_max passed the clamps, so the target speed was always v_max (#562)."""
    text = refusal(pursuit, **{name: value})
    assert text.startswith(f'Set {name} to a finite ')
    assert refusal(lhr_control_core, **{name: value}) == text


def test_every_float_parameter_is_in_the_non_finite_test():
    # 13 parameters. An empty list would pass without a check.
    assert len(FLOATS) == 13
    assert refusal(pursuit) == refusal(lhr_control_core) == ''


@pytest.mark.parametrize('value', [0.0, -3.0])
@pytest.mark.parametrize('name', POSITIVE)
def test_both_cores_refuse_a_parameter_that_must_be_positive(name, value):
    """A negative a_lat_max made C++ command v_max, and stopped the Python node (#542)."""
    text = refusal(pursuit, **{name: value})
    assert text == f'Set {name} to a finite positive value.'
    assert refusal(lhr_control_core, **{name: value}) == text


@pytest.mark.parametrize('v_min, v_max, taken', [
    (0.0, 0.0, True), (0.0, 5.0, True), (5.0, 5.0, True),
    (5.0, 4.9, False), (-0.1, 5.0, False), (-2.0, -1.0, False),
])
def test_both_cores_require_ordered_speed_limits(v_min, v_max, taken):
    want = '' if taken else 'Require 0 <= v_min <= v_max.'
    for module in (pursuit, lhr_control_core):
        assert refusal(module, v_min=v_min, v_max=v_max) == want


@pytest.mark.parametrize('module', [pursuit, lhr_control_core])
def test_both_refuse_a_closed_curvature_index_past_the_end(module):
    with pytest.raises(IndexError):
        module.estimate_curvature([(0., 0.), (1., 0.), (1., 1.)], 3, 1, True)


def test_points_must_be_pairs():
    core = lhr_control_core.PursuitCore(
        lhr_control_core.PursuitConfig(max_steer=0.4, wheelbase=1.5))
    with pytest.raises(RuntimeError):
        core.centerline([(0., 0., 0.)], 0)


def test_remaining_distance_is_equal_to_the_bit():
    """Random turns, sharp and flat, with repeated points and one-point paths (#617)."""
    rng = random.Random(617)
    for _ in range(20_000):
        path = [(rng.uniform(-20., 20.), rng.uniform(-20., 20.))]
        for _ in range(rng.randrange(8)):
            x, y = path[-1]
            path.append(rng.choice([
                (x, y), (x + rng.uniform(0., 4.), y),
                (x + rng.gauss(0., 2.), y + rng.gauss(0., 2.))]))
        x, y = rng.choice(path)
        x, y = x + rng.gauss(0., 1.), y + rng.gauss(0., 1.)
        closest = pursuit.closest_index(path, x, y)
        assert lhr_control_core.closest_index(path, x, y) == closest
        expected = pursuit.remaining_distance(path, closest, x, y)
        assert lhr_control_core.remaining_distance(path, closest, x, y) == expected, (path, x, y)
