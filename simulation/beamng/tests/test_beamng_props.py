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
