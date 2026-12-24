"""The component starter runs the real node and reports what it declared."""

import os

from lhr_cpp import component
import pytest

DEFAULTS = {'rate_hz': 20.0, 'count': 3, 'enabled': True, 'mode': 'tf', 'gains': [1.0, 2.0]}


@pytest.fixture(autouse=True)
def fixture_package(monkeypatch):
    """Register the test library as the only component of any package."""
    library = os.environ['LHR_CPP_COMPONENT_FIXTURE']
    monkeypatch.setattr(component, 'registered',
                        lambda package: {'lhr_cpp_test::Fixture': library})


def _own(started):
    return {name: started.parameters[name] for name in DEFAULTS}


def test_reads_every_default_with_its_type():
    started = component.start('fixture')
    assert started.name == '/fixture'
    assert _own(started) == DEFAULTS
    assert {type(value) for value in _own(started).values()} == {float, int, bool, str, list}


def test_overrides_reach_the_node_with_their_types():
    overrides = {'rate_hz': 5.0, 'count': 7, 'enabled': False, 'mode': 'x', 'gains': [3.0]}
    started = component.start('fixture', overrides)
    assert _own(started) == overrides
    assert type(started.parameters['rate_hz']) is float
    # The next start sees the defaults again.
    assert _own(component.start('fixture')) == DEFAULTS


@pytest.mark.parametrize('name, value', [
    ('rate_hz', 5), ('count', 7.0), ('enabled', 'true'), ('mode', 1)])
def test_a_mistyped_override_is_refused_as_ros_refuses_it(name, value):
    with pytest.raises(RuntimeError, match=name):
        component.start('fixture', {name: value})


def test_an_exception_from_the_constructor_reaches_the_test():
    with pytest.raises(ValueError, match='rate_hz must be positive'):
        component.start('fixture', {'rate_hz': 0.0})
    # The failed start closed its context, so another one still works.
    assert component.start('fixture').name == '/fixture'


def test_an_undeclared_override_is_refused():
    with pytest.raises(ValueError, match='does not declare rate$'):
        component.start('fixture', {'rate': 5.0})


def test_sim_time_from_a_launch_file_does_not_hold_the_node():
    started = component.start('fixture', {'use_sim_time': True})
    assert started.parameters['use_sim_time'] is False


def test_topics_follow_the_remappings():
    started = component.start('fixture', remappings=[('/fixture/in', '/bench/in')])
    assert '/bench/in' in started.subscriptions
    assert '/fixture/in' not in started.subscriptions
    assert '/fixture/out' in started.publishers


def test_a_package_with_more_components_needs_the_plugin(monkeypatch):
    library = os.environ['LHR_CPP_COMPONENT_FIXTURE']
    monkeypatch.setattr(component, 'registered',
                        lambda package: {'lhr_cpp_test::Fixture': library, 'Other': library})
    with pytest.raises(ValueError, match='name the plugin'):
        component.start('fixture')
    assert component.start('fixture', plugin='lhr_cpp_test::Fixture').name == '/fixture'
