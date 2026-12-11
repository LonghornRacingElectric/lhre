import json
import math
import xml.etree.ElementTree as ET

import numpy as np
import pytest
from test_beamng_camera import GOPRO_POS, camera_frame, roll_hoop

from beamng.generator import build as b
from beamng.generator import jbeam_doc
from beamng.mesh import gopro
from beamng.paths import VEHICLE

SPEC = gopro.load_spec()
JBEAM = f"vehicles/{VEHICLE}/{VEHICLE}.jbeam"


@pytest.fixture(scope="module", params=["core", "frame"])
def model(request):
    return b.build(with_meshes=True, chassis=request.param)


@pytest.fixture(scope="module")
def doc(model):
    return json.loads(model.files[JBEAM])


def points(names=None):
    return np.vstack([p for name, p, _, _ in gopro.parts(SPEC) if names is None or name in names])


def test_lens_is_where_the_camera_is():
    assert np.linalg.norm(np.array(SPEC["pose"]["lens_m"]) - GOPRO_POS) < 0.001
    f, left, up = gopro.axes(SPEC)
    assert abs(f @ left) < 1e-9 and abs(f @ up) < 1e-9 and np.allclose(np.cross(f, left), up)


def test_body_has_the_size_of_a_hero10():
    f, left, up = gopro.axes(SPEC)
    body = points({"body", "bezel", "glass"})
    lens = np.array(SPEC["pose"]["lens_m"])
    extent = [np.ptp(body @ axis) * 1000 for axis in (left, up)]
    assert extent == pytest.approx(SPEC["body_mm"][:2], abs=0.1)
    # The depth with the lens is the body's 33.6 mm: from the glass, 0.2 mm behind the lens point, to the back.
    assert -((body - lens) @ f).min() * 1000 == pytest.approx(SPEC["body_mm"][2], abs=0.1)
    assert SPEC["body_mm"] == [71.8, 50.8, 33.6]


def test_mount_runs_from_the_hoop_tube_to_the_body():
    pieces = {name: p for name, p, _, _ in gopro.parts(SPEC)}
    tube = np.array(SPEC["hoop"]["centre_m"])
    radius = SPEC["hoop"]["tube_od_mm"] / 2000
    clamp = pieces["clamp"]
    # The band wraps the tube: its axis is the tube's (y) and it is wider than the tube.
    off_axis = np.hypot(clamp[:, 0] - tube[0], clamp[:, 2] - tube[2])
    assert off_axis.max() > radius and abs(np.ptp(clamp[:, 1]) - SPEC["clamp_mm"]["width"] / 1000) < 1e-6
    arm = pieces["arm"]
    start, end = arm[-2], arm[-1]
    assert np.hypot(start[0] - tube[0], start[2] - tube[2]) < off_axis.max()
    _, _, up = gopro.axes(SPEC)
    buckle = pieces["buckle"]
    assert np.linalg.norm(end - (buckle.mean(axis=0) - up * SPEC["buckle_mm"][2] / 2000)) < 1e-6
    # The fingers touch the bottom of the body.
    body_bottom = (pieces["body"] @ up).min()
    for name in ("finger0", "finger1"):
        assert (pieces[name] @ up).max() == pytest.approx(body_bottom, abs=1e-6)


def test_roll_hoop_camera_does_not_see_the_gopro(model, doc):
    row, options = roll_hoop(doc[VEHICLE]["camerasInternal"])
    eye, look, up = camera_frame(model, options)
    right = np.cross(look, up)
    half_v = math.radians(row[4] / 2)
    half_h = math.atan(math.tan(half_v) * 16 / 9)

    def seen(p):
        v = p - eye
        depth = v @ look
        return (depth > 1e-4) & (np.abs(v @ up) < depth * math.tan(half_v)) & (np.abs(v @ right) < depth * math.tan(half_h))
    assert not seen(points()).any()
    # The check works: the nose ahead of the camera is in view, the hoop tube below it is not.
    assert seen(np.array([[0.4, 0.0, 0.5]])).all()
    assert not seen(np.array([SPEC["hoop"]["centre_m"]])).any()


def test_gopro_is_a_visual_part_in_its_own_slot(model, doc):
    part = doc[jbeam_doc.GOPRO_PART]
    assert set(part) == {"information", "slotType", "flexbodies"}
    assert part["slotType"] == jbeam_doc.GOPRO_SLOT
    assert part["flexbodies"][1] == [SPEC["mesh"], [jbeam_doc.GOPRO_GROUP]]
    # The flexbody follows the hoop nodes.
    near = sorted(model.nodes.values(), key=lambda n: np.linalg.norm(n.pos - SPEC["pose"]["lens_m"]))[:3]
    assert all(jbeam_doc.GOPRO_GROUP in n.groups for n in near)
    slots = {row[0]: row for row in doc[VEHICLE]["slots"][1:]}
    assert slots[jbeam_doc.GOPRO_SLOT][1:] == ["", "Roll Hoop Camera"]


def test_comp_configs_have_no_gopro_and_drive_day_has_it(model):
    base = f"vehicles/{VEHICLE}"
    for name in ("base", jbeam_doc.ROAD_GRIP_CONFIG):
        assert jbeam_doc.GOPRO_SLOT not in json.loads(model.files[f"{base}/{name}.pc"])["parts"]
    drive = json.loads(model.files[f"{base}/{jbeam_doc.DRIVE_DAY_CONFIG}.pc"])
    assert drive["parts"] == {jbeam_doc.GOPRO_SLOT: jbeam_doc.GOPRO_PART}
    assert json.loads(model.files[f"{base}/info_{jbeam_doc.DRIVE_DAY_CONFIG}.json"])["Configuration"] == "Drive day"


def test_no_meshes_build_gives_the_part_no_flexbody():
    doc = json.loads(b.build(with_meshes=False, chassis="frame").files[JBEAM])
    assert "flexbodies" not in doc[jbeam_doc.GOPRO_PART]


def test_build_writes_the_dae_and_its_materials(tmp_path):
    result = gopro.build(tmp_path)
    folder = tmp_path / "vehicles" / SPEC["vehicle"]
    names = {p.name for p in result.files}
    assert names == {f"{SPEC['dae']}.dae", SPEC["materials_file"]}
    root = ET.parse(folder / f"{SPEC['dae']}.dae").getroot()
    ns = {"c": "http://www.collada.org/2005/11/COLLADASchema"}
    assert [g.get("name") for g in root.iterfind(".//c:geometry", ns)] == [SPEC["mesh"]]
    materials = json.loads((folder / SPEC["materials_file"]).read_text(encoding="utf-8"))
    assert set(materials) == {f"{SPEC['mesh']}_mat_{m}" for m in SPEC["materials"]}
    # Low poly: a few hundred triangles.
    assert result.triangles < 500


def test_gopro_goes_with_the_main_mesh_build_only(tmp_path):
    main, cockpit, other = tmp_path / "m.json", tmp_path / "c.json", tmp_path / "o.json"
    main.write_text(json.dumps({"vehicle": VEHICLE, "meshes": []}), encoding="utf-8")
    cockpit.write_text(json.dumps({"vehicle": VEHICLE, "dae": f"{VEHICLE}_cockpit", "meshes": []}), encoding="utf-8")
    other.write_text(json.dumps({"vehicle": "lhr_test", "meshes": []}), encoding="utf-8")
    assert gopro.goes_with(main) and not gopro.goes_with(cockpit) and not gopro.goes_with(other)
