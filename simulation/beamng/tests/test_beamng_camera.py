import json
import math

import numpy as np
import pytest

from beamng.generator import build as b
from beamng.generator import jbeam_doc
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


def driver_row(cams):
    return next(row for row in cams if isinstance(row, list) and row[0] == "driver")


def test_driver_camera_sits_at_the_eye_inside_the_helmet(cams):
    row = driver_row(cams)
    bx, by, bz = row[1:4]
    eye = (-by, bx, bz)
    assert all(lo < c < hi for c, lo, hi in zip(eye, HELMET_MIN, HELMET_MAX, strict=True)), eye
    assert eye[0] < STEERING_PIVOT_X - 0.4, "the eye is behind the wheel, not over it"
    assert row[4] == 65


def test_driver_camera_rides_on_heavy_nodes_mostly_behind_the_eye(model, cams):
    mounts = driver_row(cams)[5:11]
    assert len(set(mounts)) == 6 and set(mounts) <= model.nodes.keys()
    assert all(model.nodes[n].mass >= b.CAMERA_MOUNT_MIN_KG for n in mounts)
    behind = [n for n in mounts if model.nodes[n].pos[0] <= b.CAMERA_POSITION[0] + 0.05]
    assert len(behind) >= 4, mounts


def test_camera_beams_stay_inside_the_explicit_step_and_the_frequency_cap(model, cams):
    # 6 beams of 250 N s/m on a 0.25 kg camera node gave 3.0 m / dt, and the car blew up 1 s after spawn.
    beams = cams[4]
    k, c = beams["beamSpring"], beams["beamDamp"]
    mounts = driver_row(cams)[5:11]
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
    # The eye is inside the helmet, so the driver view hides the mannequin and the driver model's head. The arms and
    # the hands stay. The names in the Lua must match.
    view = model.files["lua/ge/extensions/lhr_orion/driver_view.lua"]
    meshes = json.loads((b.BEAMNG / "mesh" / "meshes.json").read_text(encoding="utf-8"))["meshes"]
    mannequin = next(m["mesh"] for m in meshes if m["source"] == "driver.glb")
    model_meshes = json.loads((b.BEAMNG / "mesh" / "driver_meshes.json").read_text(encoding="utf-8"))["meshes"]
    head = next(m["mesh"] for m in model_meshes if m.get("prop") == "head")
    assert f'local MESHES = {{"{mannequin}", "{head}"}}' in view
    camera = driver_row(json.loads(model.files[JBEAM])[VEHICLE]["camerasInternal"])[0]
    assert f'local CAMERA = "{camera}"' in view
    assert "veh:setMeshHiddenInRenderView(mesh, PLAYER, value)" in view
    assert 'getJBeamFilename() ~= "lhr_orion"' in view and VEHICLE == "lhr_orion"
    rtd = model.files["lua/vehicle/controller/lhr_orion_cockpit/rtd.lua"]
    assert "extensions.load('lhr_orion/driver_view')" in rtd


# The GoPro pose solved from the parked frame of GX010162 at 100 s (12/08 COTA): a PnP fit of seven car points, 3.9 px
# RMS, with the focal length that puts the horizon where the frame shows it (1550 px at 2704 x 1520, the Linear lens
# after the HyperSmooth crop). Vehicle frame: x forward, y left, z up, in m.
GOPRO_POS = (-1.0118, 0.0346, 1.2082)
GOPRO_FWD = (0.9302, 0.0016, -0.367)
GOPRO_UP = (0.3667, 0.0353, 0.9297)
GOPRO_VFOV_DEG = 52.2


def unit(v):
    v = np.asarray(v, float)
    return v / np.linalg.norm(v)


def deg(a, b):
    return math.degrees(math.acos(np.clip(unit(a) @ unit(b), -1.0, 1.0)))


def roll_hoop(cams):
    row = next(r for r in cams if isinstance(r, list) and r[0] == jbeam_doc.ROLL_HOOP_CAMERA["name"])
    options = cams[cams.index(row) - 1]
    return row, options


def camera_frame(model, options):
    """Position, look and up of the camera as the game's onboard camera works them out from its nodes."""
    pos = {k: model.nodes[options[k]].pos for k in ("idCam:", "idBack:", "idRef:", "idUp:")}
    look = unit(pos["idRef:"] - pos["idBack:"])
    right = unit(np.cross(look, pos["idUp:"] - pos["idRef:"]))  # the game calls it camLeft
    up = unit(np.cross(right, look))
    off = options["offset"]
    eye = pos["idCam:"] + look * off["x"] - right * off["y"] + up * off["z"]
    return eye, look, up


def test_roll_hoop_camera_adds_no_node(cams):
    row, options = roll_hoop(cams)
    # A row with numbers for x, y and z makes the game add a node and beams. This one rides on idCam.
    assert not any(isinstance(v, (int, float)) for v in row[1:4])
    assert isinstance(options, dict) and not any(k.startswith("id") and k[2:3].isdigit() for k in options)


def test_roll_hoop_camera_matches_the_gopro_pose(model, cams):
    row, options = roll_hoop(cams)
    assert set(options[k] for k in ("idCam:", "idBack:", "idRef:", "idUp:")) <= model.nodes.keys()
    eye, look, up = camera_frame(model, options)
    assert np.linalg.norm(eye - GOPRO_POS) < 0.01
    assert deg(look, GOPRO_FWD) < 2.0
    # The horizon shows a pitch error, and the car's position in the view shows a yaw error.
    assert abs(math.degrees(math.asin(-look[2])) - math.degrees(math.asin(-GOPRO_FWD[2]))) < 1.5
    assert abs(math.degrees(math.atan2(look[1], look[0]) - math.atan2(GOPRO_FWD[1], GOPRO_FWD[0]))) < 1.5
    assert deg(up, GOPRO_UP) < 2.0
    # BeamNG's fov is the vertical one.
    assert abs(row[4] - GOPRO_VFOV_DEG) < 1.0
    # The camera is on the main hoop, above the helmet.
    assert eye[2] > HELMET_MAX[2] + 0.15


def test_driver_camera_stays_the_first_onboard_camera(cams):
    rows = [r for r in cams if isinstance(r, list) and r[0] != "type"]
    assert rows[0][0] == "driver"
    assert [r[0] for r in rows] == ["driver", jbeam_doc.ROLL_HOOP_CAMERA["name"]]


def test_orbit_and_chase_cameras_frame_the_whole_car(model):
    doc = json.loads(model.files[JBEAM])[VEHICLE]
    xs = [n.pos[0] for n in model.nodes.values()]
    ref = model.nodes["ref"].pos
    for name in ("cameraExternal", "cameraChase"):
        cam = doc[name]
        # The offset's y points to the rear of the car, so the target is ahead of the ref node.
        target_x = ref[0] - cam["offset"]["y"]
        assert min(xs) < target_x < max(xs), name
        assert abs(target_x - (min(xs) + max(xs)) / 2) < 0.4, name
        # Closer than a road car, and the minimum keeps the camera outside the body.
        assert cam["distanceMin"] < cam["distance"] < 4.8, name
        assert cam["distanceMin"] > (max(xs) - min(xs)) / 2, name
