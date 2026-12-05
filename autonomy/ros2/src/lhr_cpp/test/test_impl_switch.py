"""The launch switch resolves each implementation and refuses unknown ones."""

from launch import LaunchContext
from launch.utilities import perform_substitutions
from lhr_cpp.impl_switch import impl_argument, impl_executable
import pytest

PYTHON = ('lhr_perception', 'lidar_cone_detector')
CPP = ('lhr_lidar_cone_detector', 'lidar_cone_detector_cpp')


def _resolve(context):
    package, executable = impl_executable('detector', PYTHON, CPP)
    return (perform_substitutions(context, [package]),
            perform_substitutions(context, [executable]))


def _context_after_declaring(value=None):
    context = LaunchContext()
    if value is not None:
        context.launch_configurations['detector_impl'] = value
    impl_argument('detector').execute(context)
    return context


@pytest.mark.parametrize('value, expected', [('python', PYTHON), ('cpp', CPP)])
def test_picks_each_implementation(value, expected):
    assert _resolve(_context_after_declaring(value)) == expected


def test_defaults_to_python():
    assert _resolve(_context_after_declaring()) == PYTHON


def test_names_the_argument_after_the_node():
    argument = impl_argument('detector')
    assert argument.name == 'detector_impl'
    assert argument.choices == ['python', 'cpp']


def test_rejects_an_unknown_implementation():
    with pytest.raises(RuntimeError):
        _context_after_declaring('rust')
