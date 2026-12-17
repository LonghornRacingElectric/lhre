"""
The node's Python tests, run again on the C++ core through its binding.

test_camera_lidar_geometry.py and test_camera_lidar_fusion.py in lhr_perception
stay the one copy of the cases. The geometry file is loaded a second time with
its fusion() helper returning the binding, lhr_camera_lidar_fusion_core, which
has the same names. The node file is loaded a second time with its node fixture
building CppFusion: the original node with CppMethods in front, so every
callback, queue, snapshot and reset runs in the C++ core while TF, publishers
and the clock stay rclpy's. A case added to those files later runs on both.
"""

import importlib.util
from pathlib import Path
import types

from lhr_camera_lidar_fusion.parity import CppMethods
import lhr_camera_lidar_fusion_core
from lhr_perception import camera_lidar_fusion
import pytest

HERE = Path(__file__).parents[2] / 'lhr_perception' / 'test'
NAMES = ('FUSION_DEFAULTS', 'validate_settings', 'validate_calibration', 'project_cones',
         'associate_regions', 'resolve_cone_namespace', 'ColorEvidence')


class CppFusion(CppMethods, camera_lidar_fusion.CameraLidarFusion):
    """Use the C++ core with the original node's ROS seams."""


def _load(name):
    spec = importlib.util.spec_from_file_location(f'{name}_on_cpp', HERE / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_geometry = _load('test_camera_lidar_geometry')
_stand_in = types.SimpleNamespace(
    **{name: getattr(lhr_camera_lidar_fusion_core, name) for name in NAMES})
_geometry.fusion = lambda: _stand_in
_fusion = _load('test_camera_lidar_fusion')


@pytest.fixture
def node(monkeypatch):
    """Build the original fixture's node with the C++ core in front."""
    monkeypatch.setattr(camera_lidar_fusion, 'CameraLidarFusion', CppFusion)
    yield from _fusion.node.__wrapped__()


# The cases look their fixtures up here: node is the one above, monkeypatch is pytest's.
for _module in (_geometry, _fusion):
    for _attr, _value in vars(_module).items():
        if _attr.startswith('test_') and callable(_value):
            globals()[f'{_attr}_on_cpp'] = _value


def test_every_case_also_runs_on_cpp():
    # A file left out of the loop above, or a load that found no tests,
    # would quietly test the C++ core on nothing.
    on_cpp = [name for name in globals()
              if name.endswith('_on_cpp') and name != 'test_every_case_also_runs_on_cpp']
    # 16 geometry and 20 node cases, 82 with their parameters.
    assert len(on_cpp) == 36
    assert _geometry.fusion().ColorEvidence is lhr_camera_lidar_fusion_core.ColorEvidence
    assert CppFusion._process is CppMethods._process
    assert CppFusion._map_cb is CppMethods._map_cb
    assert CppFusion._output_snapshot is CppMethods._output_snapshot
