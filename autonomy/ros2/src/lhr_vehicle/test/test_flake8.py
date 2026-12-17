from pathlib import Path

from ament_flake8.main import main_with_errors
import pytest

# The shared Python loader in the repo's vehicle/loader. The dev container
# mounts the repo at /opt/lhr.
LOADER = (Path.cwd().parents[3] / 'vehicle' / 'loader' / 'python',
          Path('/opt/lhr/vehicle/loader/python'))


@pytest.mark.flake8
@pytest.mark.linter
def test_flake8():
    loader = next((path for path in LOADER if path.is_dir()), None)
    assert loader is not None, \
        'Found no vehicle/loader/python in %s. Lint from an lhre checkout ' \
        'or the dev container.' % ', '.join(map(str, LOADER))
    rc, errors = main_with_errors(argv=['.', str(loader)])
    assert rc == 0, \
        'Found %d code style errors / warnings:\n' % len(errors) + \
        '\n'.join(errors)
