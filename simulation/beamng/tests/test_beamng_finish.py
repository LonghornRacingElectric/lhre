import io
import json
import math

import numpy as np
import pytest
from PIL import Image

from beamng.mesh import dae, finish, tire
from beamng.mesh.vehicle import VEHICLE_TO_BEAMNG

SPEC = finish.load_spec()
SIDE = SPEC["sidewall"]
RULES = json.loads((finish.SPEC.parent / "blend" / "part_rules.json").read_text(encoding="utf-8"))
CENTRE = np.array([0.0, 0.606, 0.2])  # the front left wheel, in the vehicle frame


def image(data):
    return np.asarray(Image.open(io.BytesIO(data)).convert("RGB"), dtype=float)


def on_wheel(phi, r, y, side, centre=CENTRE):
    """A point at the clockwise angle phi (as seen from the side's outside) and radius r, at lateral y."""
    return np.array([centre[0] - side * r * math.sin(phi), y, centre[2] + r * math.cos(phi)])


def wall_face(phi, r, side, centre=CENTRE, size=0.004):
    """A small face in the sidewall plane on one side, wound so that its normal points out of the wheel."""
    y = centre[1] + side * 0.1
    return np.array([on_wheel(phi, r, y, side, centre), on_wheel(phi, r - size, y, side, centre),
                     on_wheel(phi + size / r, r, y, side, centre)])


def tread_face(phi, r=0.203, centre=CENTRE):
    a = on_wheel(phi, r, centre[1] - 0.05, 1.0, centre)
    return np.array([a, on_wheel(phi, r, centre[1] + 0.05, 1.0, centre), on_wheel(phi + 0.02, r, centre[1], 1.0, centre)])


def row_of(r):
    top, bottom = tire.radii(SIDE)
    return int((top - r) / (top - bottom) * SIDE["px"][1])


# Spec


def test_every_finish_entry_names_a_part_rules_target():
    targets = set(RULES["materials"]["targets"])
    remapped = {rule["to"] for rule in SPEC["remap"]}
    assert {rule["from"] for rule in SPEC["remap"]} <= targets
    assert set(SPEC["materials"]) <= targets | remapped
    assert {SIDE["tire"], SIDE["rim"]} <= set(SPEC["materials"])
    # The frame keeps the Sable Purple of the scene.
    assert "frame" not in SPEC["materials"]


def test_no_material_is_too_shiny_for_the_game_light():
    for name, entry in SPEC["materials"].items():
        stage = entry["stage"]
        assert all(0.0 <= c <= 1.0 for c in stage["baseColorFactor"]), name
        # Below 0.25 the game's sun makes a bare metal or rubber a mirror.
        assert stage["roughnessFactor"] >= 0.25, name
        if stage["metallicFactor"] > 0.5:
            assert max(stage["baseColorFactor"][:3]) <= 0.7, name
    # Only the gloss clear coat of the carbon is smoother.
    coated = {name for name, entry in SPEC["materials"].items() if "clearCoatFactor" in entry["stage"]}
    assert coated == {"carbon"}


def test_the_rubber_is_matte_and_the_rims_satin():
    assert SPEC["materials"]["tire"]["stage"]["roughnessFactor"] >= 0.55
    assert SPEC["materials"]["tire"]["stage"]["metallicFactor"] == 0.0
    assert 0.35 <= SPEC["materials"]["rim"]["stage"]["roughnessFactor"] <= 0.6


# Twill


def test_twill_tile_matches_the_box_projection_and_a_3k_tow():
    twill = SPEC["twill"]
    assert twill["tile_m"] == RULES["materials"]["targets"]["carbon"]["bake"]["tile_m"]
    # The tows in IMG_2886 are about 2.2 mm wide.
    assert 2.0 <= twill["tile_m"] / twill["tows_per_tile"] * 1000 <= 2.5


def test_twill_is_a_2x2_twill_that_tiles():
    twill = dict(SPEC["twill"], px=128, tows_per_tile=8)
    colour, normal = (image(data) for data in finish.twill(twill))
    assert colour.shape == normal.shape == (128, 128, 3)
    per = 128 // 8
    tone = colour[..., 0].reshape(8, per, 8, per).mean(axis=(1, 3))
    i, j = np.meshgrid(np.arange(8), np.arange(8))
    warp = ((i - j) % 4) < 2
    # The over-under blocks are two tows long and step one tow each row.
    assert tone[warp].min() > tone[~warp].max()
    # The last column runs into the first, as in the next tile: the step is the same as at the same tow edge
    # inside the tile.
    seam = np.abs(colour[:, 0] - colour[:, -1]).mean()
    inside = np.abs(colour[:, 4 * per] - colour[:, 4 * per - 1]).mean()
    assert seam <= 1.5 * inside + 2
    # Flat on average: the normal map adds relief, not a tilt.
    mean = (normal / 255.0).reshape(-1, 3).mean(axis=0)
    assert np.allclose(mean[:2], 0.5, atol=0.01) and mean[2] > 0.85


def test_twill_needs_a_whole_number_of_repeats():
    with pytest.raises(ValueError, match="multiple of 4"):
        finish.twill(dict(SPEC["twill"], px=96, tows_per_tile=6))


# Sidewall texture


def test_sidewall_texture_has_cream_letters_on_rubber_and_white_print_on_the_rim():
    colour, normal = (image(data) for data in tire.textures(SIDE))
    assert colour.shape[:2] == (SIDE["px"][1], SIDE["px"][0])
    rubber = colour[row_of(SIDE["tread_m"])]
    rim = colour[row_of(SIDE["rim_plain_m"])]
    assert np.allclose(rubber, SIDE["rubber_srgb"], atol=2)
    assert np.allclose(rim, SIDE["rim_srgb"], atol=2)
    letters = colour[row_of(0.184):row_of(0.158)]
    print_band = colour[row_of(0.142):row_of(0.130)]
    assert np.allclose(letters.reshape(-1, 3).max(axis=0), SIDE["paint_srgb"], atol=12)
    assert np.allclose(print_band.reshape(-1, 3).max(axis=0), SIDE["print_srgb"], atol=12)
    # The moulded letters stand proud. The rim print is flat.
    assert np.abs(normal[row_of(0.184):row_of(0.158), :, :2] - 127.5).max() > 20
    assert np.abs(normal[row_of(0.142):row_of(0.130), :, :2] - 127.5).max() <= 1


def test_marking_art_and_licence_note():
    art = Image.open(tire.ART)
    assert art.size == (1800, SIDE["art_rows"]) and art.mode == "L"
    # 1800 columns of 0.1 deg are half a turn, so two repeats make a full turn.
    assert SIDE["repeats"] == 2
    licence = (tire.ART.parent / "LICENSE.md").read_text(encoding="utf-8")
    assert tire.ART.name in licence and "Hoosier" in licence and "OZ" in licence


# Wheel UVs


@pytest.mark.parametrize(("side", "rear_u"), [(1.0, 1.5), (-1.0, 0.5)])
def test_sidewall_angle_runs_clockwise_seen_from_outside(side, rear_u):
    def u(point):
        return tire.polar_uvs(np.array([[point] * 3]), CENTRE, side, SIDE)[0, 0, 0]
    y = CENTRE[1] + side * 0.1
    assert u(CENTRE + [0, y - CENTRE[1], 0.17]) == pytest.approx(SIDE["repeats"] / 2)
    # Seen from the left, clockwise from the top goes to the rear: a quarter turn on. Seen from the right, it goes
    # to the front, so the rear is a quarter turn back.
    assert u(CENTRE + [-0.17, y - CENTRE[1], 0]) == pytest.approx(rear_u)


def test_sidewall_radius_maps_to_the_texture_rows():
    top, bottom = tire.radii(SIDE)
    uv = tire.polar_uvs(np.array([[on_wheel(0.5, top, 0.7, 1.0), on_wheel(0.5, bottom, 0.7, 1.0),
                                   on_wheel(0.5, 0.17, 0.7, 1.0)]]), CENTRE, 1.0, SIDE)[0]
    assert uv[:, 1] == pytest.approx([1.0, 0.0, (0.17 - bottom) / (top - bottom)])


def test_a_face_across_the_bottom_seam_keeps_its_uvs_together():
    face = wall_face(math.pi - 0.005, 0.17, 1.0, size=0.003)
    phi = tire.angles(face, CENTRE, 1.0)
    assert phi.max() - phi.min() > math.pi  # the face spans the seam
    u = tire.polar_uvs(face[None], CENTRE, 1.0, SIDE)[0, :, 0]
    assert u.max() - u.min() < 0.01


def test_tire_faces_split_into_marked_walls_and_plain_rubber():
    faces = np.array([wall_face(0.4, 0.17, 1.0), wall_face(0.4, 0.17, -1.0), tread_face(0.4),
                      wall_face(0.4, 0.13, 1.0), wall_face(0.4, 0.2005, 1.0)])
    uv = tire.tire_uvs(faces, CENTRE, SIDE)
    plain = tire.plain_uvs(1, SIDE["tread_m"], SIDE)[0]
    assert uv[0, 0, 0] != pytest.approx(0.5) and uv[1, 0, 0] != pytest.approx(0.5)
    # Tread, bead and shoulder take the plain rubber row.
    for k in (2, 3, 4):
        assert np.allclose(uv[k], plain), k


def test_only_the_outer_rim_lip_takes_the_print():
    outer = wall_face(0.4, 0.14, 1.0)
    inner = wall_face(0.4, 0.14, -1.0)
    hub = wall_face(0.4, 0.06, 1.0)
    uv = tire.rim_uvs(np.array([outer, inner, hub]), CENTRE, SIDE)
    plain = tire.plain_uvs(1, SIDE["rim_plain_m"], SIDE)[0]
    assert not np.allclose(uv[0], plain)
    assert np.allclose(uv[1], plain) and np.allclose(uv[2], plain)
    # The right wheel's outside faces -y.
    right = CENTRE * [1, -1, 1]
    uv = tire.rim_uvs(np.array([wall_face(0.4, 0.14, -1.0, right)]), right, SIDE)
    assert not np.allclose(uv[0], plain)


def wheel_mesh(prefix="lhr_t", with_tire=True):
    # A whole tread ring, so the wheel centre from the tire's bounds is CENTRE.
    faces = [wall_face(0.4, 0.17, 1.0)] + [tread_face(k * math.pi / 18) for k in range(36)] if with_tire else []
    rim = [wall_face(0.4, 0.14, 1.0)]
    other = [wall_face(2.0, 0.05, 1.0)]
    vehicle = np.concatenate(faces + rim + other).reshape(-1, 3)
    positions = vehicle @ VEHICLE_TO_BEAMNG.T
    n = len(positions)
    corners = np.zeros((n // 3, 3, 3), dtype=np.int64)
    corners[..., 0] = np.arange(n).reshape(-1, 3)
    corners[..., 2] = np.arange(n).reshape(-1, 3)
    groups, start = [], 0
    for name, count in ((f"{prefix}_mat_tire", len(faces)), (f"{prefix}_mat_rim", 1), (f"{prefix}_mat_steel", 1)):
        if count:
            groups.append((name, corners[start:start + count]))
            start += count
    uvs = np.random.default_rng(1).random((n, 2))
    return dae.DaeMesh(f"{prefix}_wheel_fl", positions, np.zeros_like(positions), uvs, groups, uvs * 2.0)


def test_wheel_uvs_change_only_tire_and_rim_corners():
    mesh = wheel_mesh()
    out = tire.add_wheel_uvs(mesh, "lhr_t_mat_tire", "lhr_t_mat_rim", SIDE, VEHICLE_TO_BEAMNG)
    before, after = dict(mesh.groups), dict(out.groups)
    assert np.array_equal(after["lhr_t_mat_steel"], before["lhr_t_mat_steel"])
    for name in ("lhr_t_mat_tire", "lhr_t_mat_rim"):
        assert np.array_equal(after[name][..., 0], before[name][..., 0])
        # Each corner keeps its livery UV.
        assert np.allclose(out.uvs1[after[name][..., 2]], mesh.uvs1[before[name][..., 2]])
    wall = out.uvs[after["lhr_t_mat_tire"][0, :, 2]]
    assert np.allclose(wall, tire.polar_uvs(wall_face(0.4, 0.17, 1.0)[None], CENTRE, 1.0, SIDE)[0], atol=1e-6)


def test_a_mesh_without_a_tire_is_unchanged():
    mesh = wheel_mesh(with_tire=False)
    assert tire.add_wheel_uvs(mesh, "lhr_t_mat_tire", "lhr_t_mat_rim", SIDE, VEHICLE_TO_BEAMNG) is mesh


# The finish layer


def material(name, **kw):
    return dae.DaeMaterial(name, (0.5, 0.5, 0.5, 1.0), 0.0, 0.5, **kw)


def build_inputs():
    wheel = wheel_mesh("lhr_orion")
    wheel.groups = [("lhr_orion_mat_aluminum" if name.endswith("_rim") else name, c) for name, c in wheel.groups]
    upright = dae.DaeMesh("lhr_orion_upright_fl", wheel.positions, wheel.normals, wheel.uvs,
                          [("lhr_orion_mat_aluminum", wheel.groups[0][1])])
    materials = [material("lhr_orion_mat_aluminum"), material("lhr_orion_mat_tire"),
                 material("lhr_orion_mat_steel"), material("lhr_orion_mat_frame"),
                 material("lhr_orion_mat_carbon", texture_file="lhr_orion_mat_carbon.color.png"),
                 material("lhr_orion_mat_carbon_2s", texture_file="lhr_orion_mat_carbon.color.png")]
    return [wheel, upright], materials, {"lhr_orion_mat_carbon.color.png": b"old"}


def test_other_vehicles_keep_their_materials():
    meshes, materials, textures = build_inputs()
    assert finish.apply(meshes, materials, textures, "lhr_orion_cockpit_x", "lhr_orion",
                        VEHICLE_TO_BEAMNG) == (meshes, materials, textures)


def test_the_rims_get_their_own_material_and_the_uprights_stay_aluminium():
    meshes, materials, _ = build_inputs()
    out, mats = finish.remap(meshes, materials, SPEC, "lhr_orion")
    assert "lhr_orion_mat_rim" in dict(out[0].groups)
    assert "lhr_orion_mat_aluminum" not in dict(out[0].groups)
    assert dict(out[1].groups).keys() == {"lhr_orion_mat_aluminum"}
    rim = next(m for m in mats if m.name == "lhr_orion_mat_rim")
    assert rim.texture_file is None
    assert [m.name for m in mats[:len(materials)]] == [m.name for m in materials]


def test_finish_reaches_the_materials_json():
    meshes, materials, textures = build_inputs()
    meshes, materials, textures = finish.apply(meshes, materials, textures, "lhr_orion", "lhr_orion",
                                               VEHICLE_TO_BEAMNG)
    data = json.loads(dae.materials_json(materials, "lhr_orion"))
    for name in ("lhr_orion_mat_carbon", "lhr_orion_mat_carbon_2s"):
        stage = data[name]["Stages"][0]
        assert stage["baseColorMap"] == "/vehicles/lhr_orion/lhr_orion_twill.color.png"
        assert stage["normalMap"] == "/vehicles/lhr_orion/lhr_orion_twill.normal.png"
        assert stage["clearCoatFactor"] == SPEC["materials"]["carbon"]["stage"]["clearCoatFactor"]
    for name in ("lhr_orion_mat_tire", "lhr_orion_mat_rim"):
        assert data[name]["Stages"][0]["baseColorMap"] == "/vehicles/lhr_orion/lhr_orion_sidewall.color.png"
    assert data["lhr_orion_mat_aluminum"]["Stages"][0]["baseColorFactor"] == \
        SPEC["materials"]["aluminum"]["stage"]["baseColorFactor"]
    # The frame keeps its GLB colour.
    assert data["lhr_orion_mat_frame"]["Stages"][0]["baseColorFactor"] == [0.5, 0.5, 0.5, 1.0]
    assert "lhr_orion_mat_carbon.color.png" not in textures
    assert {"lhr_orion_twill.color.png", "lhr_orion_twill.normal.png", "lhr_orion_sidewall.color.png",
            "lhr_orion_sidewall.normal.png"} <= textures.keys()


def test_unknown_maps_fail():
    with pytest.raises(ValueError, match="unknown maps"):
        finish.maps("plaid", SPEC)
