from pathlib import Path

from ament_pep257.main import main
import pytest

# The shared Python loader in the repo's vehicle/loader. The dev container
# mounts the repo at /opt/lhr.
LOADER = (Path.cwd().parents[3] / 'vehicle' / 'loader' / 'python',
          Path('/opt/lhr/vehicle/loader/python'))


@pytest.mark.linter
def test_pep257():
    loader = next(path for path in LOADER if path.is_dir())
    rc = main(argv=['.', 'test', str(loader)])
    assert rc == 0, 'Found code style errors / warnings'
