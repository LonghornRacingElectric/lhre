"""Check that the lint tests run where they can see the sources they check."""
from pathlib import Path


def test_lint_runs_in_package_source():
    """Fail when pytest runs where flake8 and pep257 would check nothing."""
    assert (Path.cwd() / 'lhr_vehicle' / '__init__.py').is_file(), Path.cwd()


def test_lint_finds_the_shared_loader():
    """Fail when flake8 and pep257 cannot find vehicle/loader's Python."""
    candidates = (Path.cwd().parents[3] / 'vehicle' / 'loader' / 'python',
                  Path('/opt/lhr/vehicle/loader/python'))
    assert any((path / 'vehicle_loader' / '__init__.py').is_file()
               for path in candidates), candidates
