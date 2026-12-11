import json
import math

import pytest

from beamng.generator import build as b
from beamng.paths import VEHICLE

JBEAM = f"vehicles/{VEHICLE}/{VEHICLE}.jbeam"
# 25-BDY-1200-11 (2015 Helmet) in computa's GLB of 2026-12-09, in metres.
HELMET_MIN = (-1.0385, -0.1421, 0.6434)
HELMET_MAX = (-0.7142, 0.1421, 0.9289)
STEERING_PIVOT_X = -0.322


@pytest.fixture(scope="module", params=["core", "frame"])
def model(request):
    return b.build(with_meshes=False, chassis=request.param)


@pytest.fixture(scope="module")
def cams(model):
    return json.loads(model.files[JBEAM])[VEHICLE]["camerasInternal"]


def test_driver_camera_sits_at_the_eye_inside_the_helmet(cams):
    row = cams[-1]
    bx, by, bz = row[1:4]
    eye = (-by, bx, bz)
    assert all(lo < c < hi for c, lo, hi in zip(eye, HELMET_MIN, HELMET_MAX, strict=True)), eye
    assert eye[0] < STEERING_PIVOT_X - 0.4, "the eye is behind the wheel, not over it"
    assert row[4] == 65


def test_driver_camera_rides_on_heavy_nodes_mostly_behind_the_eye(model, cams):
    mounts = cams[-1][5:11]
    assert len(set(mounts)) == 6 and set(mounts) <= model.nodes.keys()
    assert all(model.nodes[n].mass >= b.CAMERA_MOUNT_MIN_KG for n in mounts)
    behind = [n for n in mounts if model.nodes[n].pos[0] <= b.CAMERA_POSITION[0] + 0.05]
    assert len(behind) >= 4, mounts


def test_camera_beams_stay_inside_the_explicit_step_and_the_frequency_cap(model, cams):
    # 6 beams of 250 N s/m on a 0.25 kg camera node gave 3.0 m / dt, and the car blew up 1 s after spawn.
    beams = cams[4]
    k, c = beams["beamSpring"], beams["beamDamp"]
    mounts = cams[-1][5:11]
    assert len(mounts) * c * b.PHYSICS_DT / b.CAMERA_WEIGHT <= 0.4
    assert math.sqrt(len(mounts) * k / b.CAMERA_WEIGHT) <= b.OMEGA_MAX
    load = b.node_spring_load(model.nodes, model.beams)
    for n in mounts:
        node = model.nodes[n]
        damp = sum(x.damp for x in model.beams if n in (x.a, x.b)) + c
        assert damp * b.PHYSICS_DT / node.mass < 0.4, n
        assert load.get(n, 0.0) + k <= node.mass * b.OMEGA_MAX ** 2, n


def test_too_few_heavy_nodes_fail(model, monkeypatch):
    monkeypatch.setattr(b, "CAMERA_MOUNT_MIN_KG", 1e6)
    with pytest.raises(ValueError, match="can carry the driver camera"):
        b.camera_mounts(model.nodes, model.beams, model.derived["carrier_nodes"])


def test_driver_model_is_hidden_only_in_the_driver_camera(model):
    # The eye is inside the helmet, so the driver view hides the driver mesh. The names in the Lua must match.
    view = model.files["lua/ge/extensions/lhr_orion/driver_view.lua"]
    meshes = json.loads((b.BEAMNG / "mesh" / "meshes.json").read_text(encoding="utf-8"))["meshes"]
    driver = next(m["mesh"] for m in meshes if m["source"] == "driver.glb")
    assert f'local MESH = "{driver}"' in view
    camera = json.loads(model.files[JBEAM])[VEHICLE]["camerasInternal"][-1][0]
    assert f'local CAMERA = "{camera}"' in view
    assert "setMeshHiddenInRenderView(MESH, PLAYER, value)" in view
    assert 'getJBeamFilename() ~= "lhr_orion"' in view and VEHICLE == "lhr_orion"
    rtd = model.files["lua/vehicle/controller/lhr_orion_cockpit/rtd.lua"]
    assert "extensions.load('lhr_orion/driver_view')" in rtd
