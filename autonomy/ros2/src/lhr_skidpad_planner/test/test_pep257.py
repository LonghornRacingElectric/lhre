"""Check Python docstrings in this package."""

from ament_pep257.main import main
import pytest


@pytest.mark.linter
@pytest.mark.pep257
def test_pep257():
    """Use the ROS 2 docstring checks."""
    assert main(argv=['.', 'test']) == 0
