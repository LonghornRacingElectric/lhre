"""Check that the lint tests run where they can see this package's sources."""
from pathlib import Path


def test_lint_runs_in_package_source():
    """Fail when pytest runs where flake8 and pep257 would check nothing."""
    assert (Path.cwd() / 'lhr_state_estimation' / '__init__.py').is_file(), Path.cwd()
