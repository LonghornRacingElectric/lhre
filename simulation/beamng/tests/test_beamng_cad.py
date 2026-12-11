import re
import json
import zipfile

import numpy as np
import pytest

from beamng.generator import cockpit as C
from beamng.mesh import cad, gltf
from beamng.mesh.blend import __main__ as blend_main

TETRA = [(0, 0, 0), (10, 0, 0), (0, 10, 0), (0, 0, 10)]
TETRA_TRIS = [(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)]


def write_3mf(path, unit="millimeter"):
    # An assembly "Asm" with the body "Pin" twice: once moved 100 mm along x, once mirrored in y.
    verts = "".join(f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in TETRA)
    tris = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in TETRA_TRIS)
    model = (
        '<?xml version="1.0"?><model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
        f'unit="{unit}"><resources>'
        f'<object id="2" name="Pin" type="model"><mesh><vertices>{verts}</vertices><triangles>{tris}</triangles>'
        '</mesh></object>'
        '<object id="1" name="Asm" type="model"><components>'
        '<component objectid="2" transform="1 0 0 0 1 0 0 0 1 100 0 0"/>'
        '<component objectid="2" transform="1 0 0 0 -1 0 0 0 1 0 0 0"/>'
        '</components></object></resources>'
        '<build><item objectid="1" transform="1 0 0 0 1 0 0 0 1 0 0 5"/></build></model>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("3D/3dmodel.model", model)
    return path


def signed_volume(body):
    a, b, c = (body.positions[body.triangles[:, i]] for i in range(3))
    return float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6)


def test_3mf_bodies_take_the_component_and_build_transforms_in_metres(tmp_path):
    moved, mirrored = sorted(cad.read_3mf(write_3mf(tmp_path / "a.3mf")), key=lambda b: -b.positions[:, 0].max())
    assert moved.path == mirrored.path == "Asm / Pin"
    assert moved.positions[1] == pytest.approx([0.11, 0.0, 0.005])
    assert mirrored.positions[2] == pytest.approx([0.0, -0.01, 0.005])
    # A mirrored component keeps its faces pointing out.
    assert signed_volume(moved) == pytest.approx(signed_volume(mirrored)) and signed_volume(moved) > 0


def test_3mf_units_and_bad_files(tmp_path):
    body = cad.read_3mf(write_3mf(tmp_path / "a.3mf", unit="inch"))[0]
    assert body.positions[:, 2].min() == pytest.approx(5 * 0.0254)
    with pytest.raises(cad.CadError, match="unknown unit"):
        cad.read_3mf(write_3mf(tmp_path / "b.3mf", unit="cubit"))
    with zipfile.ZipFile(tmp_path / "c.3mf", "w") as z:
        z.writestr("readme.txt", "no model")
    with pytest.raises(cad.CadError, match="no 3D model"):
        cad.read_3mf(tmp_path / "c.3mf")


def test_to_vehicle_turns_then_moves_and_refuses_a_mirror():
    body = cad.Body("p", np.array([[1.0, 0.0, 0.0]]), np.zeros((0, 3), dtype=np.int64))
    turned = cad.to_vehicle([body], [[0, -1, 0], [1, 0, 0], [0, 0, 1]], [0, 0, 1])[0]
    assert turned.positions[0] == pytest.approx([0.0, 1.0, 1.0])
    with pytest.raises(cad.CadError, match="proper rotation"):
        cad.to_vehicle([body], [[1, 0, 0], [0, -1, 0], [0, 0, 1]], [0, 0, 0])


def box(path, centre):
    return cad.Body(path, np.array(centre) + np.array([[-0.01, -0.01, -0.01], [0.01, 0.01, 0.01]]),
                    np.zeros((0, 3), dtype=np.int64))


def test_classify_takes_the_first_rule_that_matches_by_name_and_place():
    rules = [{"match": "Board", "group": "drop"},
             {"match": "Lamp", "side": "left", "group": "dash", "material": "imd"},
             {"match": "Lamp", "above": {"z": 0.5}, "group": "dash", "material": "upper"},
             {"match": "Lamp", "below": {"x": -1.0}, "group": "dash", "material": "rear"},
             {"match": ".", "group": "dash", "material": "body"}]
    bodies = [box("Asm / Board", [0, 0, 0]), box("Asm / Lamp", [0, 0.1, 0]), box("Asm / Lamp", [0, -0.1, 0.6]),
              box("Asm / Lamp", [-1.5, -0.1, 0]), box("Asm / Lamp", [0, -0.1, 0]), box("Asm / Case", [0, 0, 0])]
    out = cad.classify(bodies, rules)
    assert list(out) == ["dash"]
    assert {m: len(b) for m, b in out["dash"].items()} == {"imd": 1, "upper": 1, "rear": 1, "body": 2}
    with pytest.raises(cad.CadError, match="catch-all"):
        cad.classify(bodies, rules[:1])


def test_written_glb_keeps_positions_and_materials(tmp_path):
    bodies = cad.read_3mf(write_3mf(tmp_path / "a.3mf"))
    materials = {"red": {"color": [0.5, 0.0, 0.0], "metallic": 0.0, "roughness": 0.3, "double_sided": True}}
    cad.write_glb(tmp_path / "x.glb", {"red": bodies}, materials)
    g = gltf.read_glb(tmp_path / "x.glb")
    assert [m.name for m in g.materials] == ["red"] and g.materials[0].double_sided
    assert g.materials[0].color[:3] == pytest.approx((0.5, 0.0, 0.0))
    assert sum(len(p.triangles) for p in g.primitives) == 8
    positions = np.vstack([b.positions for b in g.blocks])
    assert positions.max(axis=0) == pytest.approx([0.11, 0.01, 0.015], abs=1e-6)
    with pytest.raises(cad.CadError, match="not in the materials"):
        cad.write_glb(tmp_path / "y.glb", {"blue": bodies}, materials)


def test_convert_writes_one_glb_per_group(tmp_path):
    write_3mf(tmp_path / "dash.3mf")
    spec = {"materials": {"m": {"color": [0.1, 0.1, 0.1]}}, "sources": {"d": {
        "file": "dash.3mf", "rotation": [[1, 0, 0], [0, 1, 0], [0, 0, 1]], "translation_m": [0, 0, 0],
        "rules": [{"match": ".", "side": "left", "group": "dash", "material": "m"},
                  {"match": ".", "group": "dash_screen", "material": "m"}]}}}
    counts = cad.convert(tmp_path, "d", tmp_path / "parts", spec)
    assert counts == {"dash": 4, "dash_screen": 4}
    assert (tmp_path / "parts" / "dash_screen.glb").exists()
    with pytest.raises(cad.CadError, match="no CAD source"):
        cad.convert(tmp_path, "x", tmp_path / "parts", spec)
    with pytest.raises(cad.CadError, match="does not exist"):
        cad.convert(tmp_path / "empty", "d", tmp_path / "parts", spec)


def test_committed_cad_spec_is_consistent():
    spec = json.loads(cad.SPEC.read_text(encoding="utf-8"))
    glow = {t for t, _, _ in C.LAMPS}
    for key, s in spec["sources"].items():
        r = np.asarray(s["rotation"], dtype=float)
        assert r @ r.T == pytest.approx(np.eye(3)) and np.linalg.det(r) == pytest.approx(1.0), key
        assert s["rules"][-1]["match"] == ".", f"{key} ends with a catch-all"
        for rule in s["rules"]:
            assert rule["group"] == cad.DROP or rule["material"] in spec["materials"], (key, rule)
            assert set(rule) <= {"match", "group", "material", "reason", "side", "above", "below", "cut"}, (key, rule)
    # The cockpit glow map switches lamps by material name, so the lamp materials must keep the cockpit's names.
    assert {m for m in spec["materials"] if m.startswith("lamp_")} <= glow
    groups = {r["group"] for r in spec["sources"]["25-BDY-1700-R3"]["rules"]} - {cad.DROP}
    assert groups == {"dash", "dash_screen", "anim_estop"}


def test_blend_run_converts_the_chosen_cad_variants(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(blend_main.cad, "convert", lambda *a: calls.append(a) or {"dash": 1})
    plan = {"cad": {"dash": {"source": "25-BDY-1700-R3", "groups": ["dash", "dash_screen"]}}}
    blend_main.cad_parts(plan, "exports", tmp_path)
    assert calls == [("exports", "25-BDY-1700-R3", tmp_path)]


def lid_bodies():
    from beamng.mesh import props
    tray, tris = props.box([-0.125, 0.0, 0.05], [0.15, 0.1, 0.1])
    tray[[1, 3], 0] = -0.15  # the rim slopes back toward the top
    plate, ptris = props.box([-0.19, 0.0, 0.05], [0.002, 0.08, 0.06])
    front, ftris = props.box([-0.205, 0.0, 0.05], [0.01, 0.08, 0.06])
    return [cad.Body("a / Dash Body Respin", tray, tris), cad.Body("a / DST.stp", plate, ptris),
            cad.Body("a / RVT50 / glass", front, ftris)]


LID = {"id": "lid", "plane_of": "DST", "front_of": "RVT50", "rim_of": "Dash Body Respin", "toward": [-1, 0, 0],
       "inset_m": 0.001, "min_depth_m": 0.002, "corner_m": 0.01, "bins": 10}


def test_lid_closes_the_tray_from_its_sloped_rim_to_the_display_front():
    body = cad.cover(lid_bodies(), LID)
    p, t = body.positions, body.triangles
    n = len(p) // 2
    assert np.allclose(p[n:, 0], -0.209), "the front face is 1 mm behind the display front"
    low, high = p[:n][p[:n, 2] < 0.002], p[:n][p[:n, 2] > 0.098]
    assert np.allclose(low[:, 0], -0.2) and np.allclose(high[:, 0], -0.15), "the back follows the rim"
    assert p[:, 1].min() == pytest.approx(-0.05) and p[:, 2].max() == pytest.approx(0.1)
    vol = float(np.einsum("ij,ij->i", p[t[:, 0]], np.cross(p[t[:, 1]], p[t[:, 2]])).sum() / 6)
    assert vol > 0, "outward faces"


def test_lid_needs_its_bodies(tmp_path):
    with pytest.raises(cad.CadError, match="no body matches 'nothing'"):
        cad.cover(lid_bodies(), {**LID, "rim_of": "nothing"})


def test_committed_r3_lid_uses_bodies_of_its_own_rules():
    s = cad.load_spec()["sources"]["25-BDY-1700-R3"]
    lid = s["covers"][0]
    assert lid["group"] == "dash" and lid["material"] in cad.load_spec()["materials"]
    names = {"plane_of": "a / FRAME_stp / DST.stp", "front_of": "a / 3D_RVT50 / FRAME_stp", "rim_of": "a / Dash Body Respin"}
    for key, name in names.items():
        assert re.search(lid[key], name), key
        assert cad.classify([cad.Body(name, np.zeros((3, 3)), np.array([[0, 1, 2]]))], s["rules"]), "a kept body"


def test_cut_rule_takes_the_front_of_a_body_and_passes_the_rest_on():
    pts = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 2], [1, 0, 2], [0, 1, 2]], dtype=float)
    body = cad.Body("part / knob", pts, np.array([[0, 1, 2], [3, 4, 5]]))
    rules = [{"match": "knob", "cut": {"normal": [0, 0, 1], "offset_m": 1.0}, "group": "cap", "material": "red"},
             {"match": "knob", "group": "dash", "material": "yellow"}]
    out = cad.classify([body], rules)
    for group, material, tri in (("cap", "red", [3, 4, 5]), ("dash", "yellow", [0, 1, 2])):
        piece = out[group][material][0]
        assert piece.positions[piece.triangles].tolist() == [pts[tri].tolist()]
    dropped = cad.classify([body], [{**rules[0], "group": cad.DROP}, rules[1]])
    assert set(dropped) == {"dash"}


def test_cut_closes_both_pieces_over_the_cut():
    from beamng.mesh import props
    from beamng.mesh.blend import geometry
    positions, triangles = props.cable([0, 0, 0], [0, 0, 2], 0.5, sides=16)
    whole = cad.Body("part / knob", np.asarray(positions), np.asarray(triangles))
    front, rest = cad._cut(whole, {"normal": [0, 0, 1], "offset_m": 1.0})

    def volume(b):
        p = b.positions[b.triangles]
        return float(np.einsum("ij,ij->i", p[:, 0], np.cross(p[:, 1], p[:, 2])).sum() / 6)
    for piece in (front, rest):
        assert geometry.topology(piece.positions, piece.triangles) | {"edges": 0} == {"edges": 0, "open": 0,
                                                                                      "conflicts": 0}
        assert volume(piece) > 0
    assert volume(front) + volume(rest) == pytest.approx(volume(whole))
    assert all(np.unique(b.triangles).tolist() == list(range(len(b.positions))) for b in (front, rest))


def test_r3_estop_cap_is_cut_from_its_base():
    spec = cad.load_spec()
    rules = spec["sources"]["25-BDY-1700-R3"]["rules"]
    cap = next(r for r in rules if r.get("group") == "anim_estop")
    base = rules[rules.index(cap) + 1]
    assert cap["match"] == base["match"] == "Estop" and "cut" not in base
    assert base["material"] == "cad_estop_yellow" and cap["material"] == "cad_estop_red"
