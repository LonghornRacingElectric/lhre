import numpy as np
import pytest

from beamng.generator import cockpit as C
from beamng.mesh import gltf, props


def volume(positions, triangles):
    p = np.asarray(positions)
    return float(np.einsum("ij,ij->i", p[triangles[:, 0]], np.cross(p[triangles[:, 1]], p[triangles[:, 2]])).sum() / 6)


def closed(triangles):
    edges = {}
    for a, b, c in triangles:
        for e in ((a, b), (b, c), (c, a)):
            edges[e] = edges.get(e, 0) + 1
    return all(edges.get((b, a)) == n for (a, b), n in edges.items())


@pytest.mark.parametrize("shape,want", [
    (lambda: props.box([1, 2, 3], [0.2, 0.1, 0.05]), 0.2 * 0.1 * 0.05),
    (lambda: props.cable([0, 0, 0], [0, 0.3, 0.4], 0.01, sides=64), np.pi * 0.01 ** 2 * 0.5),
    (lambda: props.ring([0, 0, 0], [0, -1, 0], 0.01, 0.03, segments=128), np.pi * (0.03 ** 2 - 0.01 ** 2) * 0.0005),
    (lambda: props.tube([[0, 0, 0], [0, 0.3, 0.4]], 0.01, sides=64), np.pi * 0.01 ** 2 * 0.5),
    (lambda: props.tube([[0, 0, 0], [0, 0, 0.5]], 0.01, sides=64, radius_end=0.002),
     np.pi * 0.5 * (0.01 ** 2 + 0.01 * 0.002 + 0.002 ** 2) / 3),
    (lambda: props.strap([[0, 0, 0], [0.4, 0, 0]], 0.05, 0.003, [0, 0, 1])[:2], 0.4 * 0.05 * 0.003),
])
def test_shapes_are_closed_with_outward_faces(shape, want):
    positions, triangles = shape()
    assert closed(triangles)
    assert volume(positions, triangles) == pytest.approx(want, rel=0.01)


def test_ring_lies_on_its_plane_round_its_centre():
    p, _ = props.ring([1, -0.3, 0.5], [0, -1, 0], 0.014, 0.029)
    r = np.linalg.norm((p - [1, -0.3, 0.5])[:, [0, 2]], axis=1)
    assert r.min() == pytest.approx(0.014) and r.max() == pytest.approx(0.029)
    assert p[:, 1].min() == pytest.approx(-0.3005) and p[:, 1].max() == pytest.approx(-0.3)


def test_tube_passes_through_its_points_with_a_round_section():
    control = [[0, 0, 0], [0.1, 0.05, 0.02], [0.2, 0.0, 0.1], [0.25, -0.05, 0.2]]
    centre = props.smooth(control, 4)
    assert all(np.min(np.linalg.norm(centre - c, axis=1)) < 1e-9 for c in control)
    positions, _ = props.tube(control, 0.005, sides=8, steps=4)
    rings = positions[:-2].reshape(len(centre), 8, 3)
    assert np.allclose(np.linalg.norm(rings - centre[:, None, :], axis=2), 0.005)


def test_strap_faces_its_normal_and_maps_u_along_it():
    positions, triangles, uvs = props.strap([[0, 0, 0], [0.2, 0, 0.05], [0.4, 0, 0]], 0.05, 0.004, [0, 0, 1])
    assert len(uvs) == len(positions)
    assert uvs[:, 0].min() == 0 and uvs[:, 0].max() == 1 and set(np.unique(uvs[:-2, 1])) == {0.0, 1.0}
    side = positions[:-2].reshape(-1, 4, 3)
    assert np.allclose(np.abs(side[:, 1, 1] - side[:, 0, 1]), 0.05), "the width lies across, along y"
    assert np.all(side[:, 0, 2] > side[:, 3, 2]), "the top face is toward the normal"


def test_belt_texture_is_black_webbing_with_a_yellow_label():
    img = props.belt_pixels().astype(int)
    yellow = (img[..., 0] > 180) & (img[..., 1] > 150) & (img[..., 2] < 60)
    dark = img.max(axis=2) < 40
    assert 0.1 < yellow.mean() < 0.3 and dark.mean() > 0.6


def test_unknown_kind_fails():
    with pytest.raises(ValueError, match="unknown kind"):
        props.mesh({"id": "x", "kind": "sphere"})


def test_write_makes_one_mesh_for_each_material(tmp_path):
    spec = {"materials": {"black": {"color": [0, 0, 0]}, "steel": {"color": [0.2, 0.2, 0.2], "metallic": 1.0}},
            "props": [{"id": "a", "kind": "box", "material": "black", "centre": [0, 0, 0], "size": [1, 1, 1]},
                      {"id": "b", "kind": "box", "material": "black", "centre": [2, 0, 0], "size": [1, 1, 1]},
                      {"id": "c", "kind": "cable", "material": "steel", "from": [0, 0, 0], "to": [0, 0, 1],
                       "radius_m": 0.01}]}
    count = props.write(tmp_path, spec)
    doc = gltf.read_glb(tmp_path / props.OUT)
    assert sorted(m.name for m in doc.materials) == ["black", "steel"]
    assert count == sum(len(p.triangles) for p in doc.primitives) == 24 + 32


def test_write_puts_each_part_in_its_own_glb_and_embeds_textures(tmp_path):
    spec = {"materials": {"black": {"color": [0, 0, 0]}, "belt": {"color": [1, 1, 1], "texture": "belt"}},
            "props": [{"id": "a", "kind": "box", "material": "black", "centre": [0, 0, 0], "size": [1, 1, 1]},
                      {"id": "b", "kind": "strap", "material": "belt", "width_m": 0.05, "thickness_m": 0.003,
                       "normal": [0, 0, 1], "points": [[0, 0, 0], [1, 0, 0]]},
                      {"id": "c", "kind": "tube", "material": "black", "radius_m": 0.01, "part": "brake_fl",
                       "points": [[0, 0, 0], [0, 1, 0]]}]}
    assert props.stems(spec) == ["props", "props_brake_fl"]
    count = props.write(tmp_path, spec)
    main, part = gltf.read_glb(tmp_path / "props.glb"), gltf.read_glb(tmp_path / "props_brake_fl.glb")
    assert count == sum(len(p.triangles) for d in (main, part) for p in d.primitives)
    belt = next(m for m in main.materials if m.name == "belt")
    assert belt.texture.startswith(b"\x89PNG") and next(m for m in main.materials if m.name == "black").texture is None
    block = main.blocks[next(p.block for p in main.primitives if main.materials[p.material].name == "belt")]
    assert block.uvs is not None and block.uvs[:, 0].max() == pytest.approx(1.0)
    assert [m.name for m in part.materials] == ["black"]


def committed_cockpit_meshes():
    import json

    from beamng.paths import BEAMNG
    return json.loads((BEAMNG / "mesh" / "cockpit_meshes.json").read_text(encoding="utf-8"))["meshes"]


def test_committed_prop_parts_have_cockpit_meshes_on_their_upright_and_the_frame():
    spec = props.load_spec()
    meshes = {m["source"]: m for m in committed_cockpit_meshes()}
    stems = props.stems(spec)
    assert {f"{s}.glb" for s in stems} <= set(meshes)
    for stem in stems[1:]:
        if stem.startswith("props_harness"):
            # The harness rides the chassis and belongs to one driver part (generator/driver.py).
            assert meshes[f"{stem}.glb"]["groups"] == ["lhr_orion_chassis"] and "driver" in meshes[f"{stem}.glb"]
            continue
        corner = stem.rsplit("_", 1)[1]
        assert meshes[f"{stem}.glb"]["groups"] == [f"lhr_orion_upright_{corner}", "lhr_orion_body"]


@pytest.mark.parametrize("corner,side", [("fl", 1), ("fr", -1)])
def test_committed_brake_hoses_run_from_the_frame_to_the_caliper_and_move_with_the_upright(corner, side):
    by_id = {p["id"]: p for p in props.load_spec()["props"]}
    hose, line = by_id[f"brake_hose_{corner}"], by_id[f"brake_line_{corner}"]
    assert hose["part"] == f"brake_{corner}" and "part" not in line, "the hard line is on the frame"
    start, end = np.array(hose["points"][0]), np.array(hose["points"][-1])
    # The front caliper (Brembo P2.34) on the upright: x -0.119 to -0.038 m, |y| 0.556 to 0.629 m, z 0.12 to 0.238 m.
    assert side * start[1] < 0.3 and 0.55 < side * end[1] < 0.63 and -0.119 < end[0] < -0.038
    assert np.linalg.norm(np.array(line["points"][-1]) - start) < 0.015, "the hose starts at the bulkhead"


def test_committed_hv_cables_and_belts_use_their_materials():
    spec = props.load_spec()
    hv = [p for p in spec["props"] if p["id"].startswith("hv_")]
    assert len(hv) == 5 and {p["material"] for p in hv} == {"hv_orange"}
    belts = [p for p in spec["props"] if p["id"].split("_")[:2] in (["belt", "shoulder"], ["belt", "lap"], ["belt", "sub"])]
    # One harness for each driver part: the driver model's and the mannequin's.
    for part in ("harness", "harness_mannequin"):
        mine = [p for p in belts if p["part"] == part]
        assert len(mine) == 6 and {p["material"] for p in mine} == {"belt"} and {p["kind"] for p in mine} == {"strap"}
    assert len(belts) == 12
    assert spec["materials"]["belt"]["texture"] in props.TEXTURES


def test_committed_props_face_the_right_way():
    spec = props.load_spec()
    assert {p["material"] for p in spec["props"]} <= set(spec["materials"])
    by_id = {p["id"]: p for p in spec["props"]}
    lens, housing = by_id["brake_light_lens"], by_id["brake_light_housing"]
    assert lens["material"] in {t for t, *_ in C.LAMPS}, "the cockpit part switches the lens with the brake light"
    assert lens["centre"][0] - lens["size"][0] / 2 < housing["centre"][0] - housing["size"][0] / 2, "lens on the rear"
    cables = [p for p in spec["props"] if p["kind"] == "cable"]
    assert len(cables) == 2 and all(np.sign(c["from"][1]) != np.sign(c["to"][1]) for c in cables), "the tethers cross"
    rings = [p for p in spec["props"] if p["kind"] == "ring"]
    assert all(r["centre"][1] < 0 and r["normal"][1] < 0 for r in rings), "on the right face of the fuse box"
    for p in spec["props"]:
        positions, triangles = props.mesh(p)
        assert volume(positions, triangles) > 0, p["id"]


def x_span(prop):
    half = prop["size"][0] / 2
    return prop["centre"][0] - half, prop["centre"][0] + half


def test_tssi_glow_blocks_sit_on_the_board_faces_and_switch_with_the_tssi():
    # The TSSI board on the main hoop: front face at x = -1.002 m, rear face at x = -1.005 m, 96 mm wide.
    front, rear = -1.002, -1.005
    by_id = {p["id"]: p for p in props.load_spec()["props"]}
    lamps = {t: e for t, e, _ in C.LAMPS}
    green, red = by_id["tssi_green_glow"], by_id["tssi_red_glow"]
    assert lamps[green["material"]] == "lhr_tssi_green" and lamps[red["material"]] == "lhr_tssi_red"
    assert front < x_span(green)[0] < front + 0.001, "on the front face"
    assert rear - 0.001 < x_span(red)[1] < rear, "on the rear face"
    for block in (green, red):
        assert block["size"][1] <= 0.096 and block["centre"][1] == 0.0


def test_brake_strip_sits_on_the_top_rear_frame_member():
    # The top of the tube is at x = -1.495 m, z = 0.3927 m in the scene. The board on it has its rear face there.
    by_id = {p["id"]: p for p in props.load_spec()["props"]}
    housing, lens = by_id["brake_light_housing"], by_id["brake_light_lens"]
    bottom = housing["centre"][2] - housing["size"][2] / 2
    assert 0.3927 - 0.003 < bottom < 0.3927, "seated on the tube, not above it"
    assert x_span(housing)[1] == pytest.approx(-1.497, abs=0.002), "against the board"
    assert lens["centre"][2] == housing["centre"][2]
    lights = [point for value, point, *_ in C.LIGHTS if value == "lhr_brake_light"]
    assert lights and all(p[2] == housing["centre"][2] for p in lights)


def test_master_switch_rings_lie_flush_on_the_fuse_box_face_round_their_keys():
    # Each key turns about a point on the right face of the fuse box. That face was fitted to ray hits round the
    # switch. The flange of each switch stands 0.6 mm to 0.9 mm out of it, so a ring 1 mm out lies on the flange.
    keys = C.spec()["animations"]
    normal = np.asarray(C.spec()["frames"]["fuse_box"]["axis"], dtype=float)
    normal /= np.linalg.norm(normal)
    by_id = {p["id"]: p for p in props.load_spec()["props"]}
    for ring, key in (("lv_master_ring", "key_lv"), ("ts_master_ring", "key_ts")):
        r = by_id[ring]
        off = np.asarray(r["centre"]) - keys[key]["point_m"]
        assert np.asarray(r["normal"]) / np.linalg.norm(r["normal"]) == pytest.approx(normal, abs=1e-3)
        assert off @ normal == pytest.approx(0.001, abs=0.0002), ring
        assert np.linalg.norm(off - (off @ normal) * normal) < 0.001, ring
