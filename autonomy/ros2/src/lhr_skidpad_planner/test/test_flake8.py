"""Check Python style in this package."""

from ament_flake8.main import main_with_errors
import pytest


@pytest.mark.flake8
@pytest.mark.linter
def test_flake8():
    """Use the ROS 2 flake8 checks."""
    code, errors = main_with_errors(argv=[])
    assert code == 0, '\n'.join(errors)
