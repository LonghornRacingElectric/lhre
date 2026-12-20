import json
import xml.etree.ElementTree as ET
from pathlib import Path

import matplotlib
import numpy as np
import pytest
from PIL import Image
from test_beamng_mesh import make_glb

from beamng.generator import jbeam_doc
from beamng.mesh import dae, livery, livery_art, tire, vehicle
from beamng.mesh.__main__ import main as mesh_main

RULES = Path(livery.__file__).parent / "blend" / "part_rules.json"
NS = {"c": "http://www.collada.org/2005/11/COLLADASchema"}
# matplotlib is in the simulation image and ships DejaVu, so the text tests need no system fonts.
FONTS = Path(matplotlib.get_data_path()) / "fonts" / "ttf"
R = vehicle.VEHICLE_TO_BEAMNG


def small_spec(**panel):
    """One panel on the left side: 1 artwork px is 1 mm, and the 200 x 100 px artwork covers
    x 0.3 to 0.5 m and z 0.3 to 0.4 m."""
    side = {"art": "side.png", "size_px": [200, 100], "view": "left", "box": [[-1, 1], [0, 1], [0, 1]],
            "normal": [0, 1, 0], "min_dot": 0.5, "anchor_m": [-0.5, -0.4], "scale": 1.0}
    side.update(panel)
    return {"vehicle": "lhr_test", "materials": ["carbon"], "art_mm_per_px": 1.0,
            "atlas": {"size": 512, "max_px_per_art_px": 1.0}, "vinyl_roughness": 0.3, "panels": {"side": side},
            "skins": {"race": {"name": "Race", "panels": ["side"],
                               "configs": [{"file": "race", "name": "Race", "description": "A test skin.",
                                            "parts": {"paint_design": "lhr_test_skin_race",
                                                      "lhr_test_side_wings": ""}}]}}}


def left_triangle(y=0.5):
    """Corners at art px (0, 0), (0, 100) and (200, 0) of small_spec, facing +y."""
    return np.array([[[0.5, y, 0.4], [0.5, y, 0.3], [0.3, y, 0.4]]])


def atlas_uv(px, py, size=512):
    return [px / size, 1.0 - py / size]


def write_art(folder, name, size, rect=None, colour=(200, 0, 0, 255)):
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    if rect:
        img.paste(colour, rect)
    folder.mkdir(parents=True, exist_ok=True)
    img.save(folder / name)
    return folder / name


def test_frame_colour_is_pinned_to_its_source():
    frame = json.loads(RULES.read_text(encoding="utf-8"))["materials"]["targets"]["frame"]
    source = livery.frame_colour()
    assert frame["source"] == "livery/frame_colour.json"
    assert {key: frame[key] for key in source} == source
    assert "PMB-4253" in json.loads(livery.FRAME_COLOUR.read_text(encoding="utf-8"))["powder"]


def test_srgb_to_linear_edges():
    np.testing.assert_allclose(livery.srgb_to_linear([0, 10, 255]), [0.0, 10 / 255 / 12.92, 1.0])
    # Above the linear toe the curve is the 2.4 power law: sRGB 128 is linear 0.2158.
    assert livery.srgb_to_linear([128])[0] == pytest.approx(0.2158, abs=1e-4)


def test_panel_takes_faces_by_box_normal_and_material():
    spec = small_spec()
    inside = left_triangle()
    facing_away = inside[:, ::-1]
    outside = left_triangle(y=-0.5)
    points = np.vstack([inside, facing_away, outside])
    uv, owner = livery.livery_uvs(points, spec, "carbon")
    assert owner.tolist() == [0, -1, -1]
    pad, clear = livery.PAD_PX, livery.CLEAR_PX
    np.testing.assert_allclose(uv[0], [atlas_uv(clear + pad, pad), atlas_uv(clear + pad, pad + 100),
                                       atlas_uv(clear + pad + 200, pad)])
    np.testing.assert_allclose(uv[1:], np.broadcast_to(livery.clear_uv(spec), (2, 3, 2)))
    # A panel takes only faces of its own materials.
    _, owner = livery.livery_uvs(points, small_spec(materials=["carbon_2s"]), "carbon")
    assert (owner == -1).all()


def test_first_panel_in_spec_order_wins():
    spec = small_spec()
    spec["panels"]["second"] = dict(spec["panels"]["side"])
    _, owner = livery.livery_uvs(left_triangle(), spec, "carbon")
    assert owner.tolist() == [0]


def test_a_panel_yields_the_faces_in_its_yield_box_to_the_panels_it_names():
    spec = small_spec()
    spec["panels"]["second"] = dict(spec["panels"]["side"])
    spec["panels"]["side"]["yield"] = {"to": ["second"], "box": [[0.25, 0.55], [0, 1], [0, 1]]}
    rear = left_triangle() - [0.6, 0, 0]
    _, owner = livery.livery_uvs(np.vstack([left_triangle(), rear]), spec, "carbon")
    # Inside the box the second panel takes the face. Outside it the first panel keeps it.
    assert owner.tolist() == [1, 0]
    # A face that the named panel does not select stays with the first panel.
    spec["panels"]["second"]["normal"] = [0, -1, 0]
    _, owner = livery.livery_uvs(left_triangle(), spec, "carbon")
    assert owner.tolist() == [0]


def test_custom_axes_are_normalised_and_a_canvas_moves_the_faces():
    panel = small_spec(axes=[[0, 2, 0], [0, 0, -3]])["panels"]["side"]
    u, v = livery.view_axes(panel)
    np.testing.assert_allclose([u, v], [[0, 1, 0], [0, 0, -1]])
    spec = small_spec(canvas_px=[-20, -10, 200, 100])
    uv, _ = livery.livery_uvs(left_triangle(), spec, "carbon")
    pad, clear = livery.PAD_PX, livery.CLEAR_PX
    np.testing.assert_allclose(uv[0, 0], atlas_uv(clear + pad + 20, pad + 10))


def test_layout_shrinks_to_fit_and_fails_when_it_cannot():
    spec = small_spec(size_px=[1000, 100])
    placements, k = livery.layout(spec)
    place = placements["side"]
    assert k < 1.0
    assert place.x + place.w + livery.PAD_PX <= 512
    spec["atlas"]["size"] = 4
    with pytest.raises(ValueError, match="does not fit"):
        livery.layout(spec)


def test_mesh_gets_uv1_only_where_a_livery_material_is():
    spec = small_spec()
    corners_vehicle = left_triangle()[0]
    positions = corners_vehicle @ R.T
    corners = np.array([[[0, 0, 0], [1, 0, 0], [2, 0, 0]]])
    mesh = dae.DaeMesh("lhr_test_body", positions, np.array([[0.0, 0.0, 1.0]]), np.array([[0.25, 0.75]]),
                       [("lhr_test_mat_carbon", corners), ("lhr_test_mat_paint", corners.copy())])
    out = livery.add_mesh_uvs(mesh, "lhr_test", spec)
    carbon, paint = out.groups[0][1], out.groups[1][1]
    np.testing.assert_allclose(out.uvs[carbon[..., 2]], np.full((1, 3, 2), [0.25, 0.75]))
    np.testing.assert_allclose(out.uvs[paint[..., 2]], np.full((1, 3, 2), [0.25, 0.75]))
    pad, clear = livery.PAD_PX, livery.CLEAR_PX
    np.testing.assert_allclose(out.uvs1[carbon[0, :, 2]], [atlas_uv(clear + pad, pad),
                                                          atlas_uv(clear + pad, pad + 100),
                                                          atlas_uv(clear + pad + 200, pad)], atol=1e-6)
    # The shared vertices carry a second UV pair for the paint faces, which sample the clear square.
    np.testing.assert_allclose(out.uvs1[paint[0, :, 2]], np.broadcast_to(livery.clear_uv(spec), (3, 2)))
    assert len(out.uvs) == 4
    plain = dae.DaeMesh("lhr_test_rim", positions, mesh.normals, mesh.uvs, [("lhr_test_mat_paint", corners)])
    assert livery.add_mesh_uvs(plain, "lhr_test", spec) is plain


def test_a_taken_double_sided_face_shows_the_livery_outside_only():
    spec = small_spec()
    spec["materials"] = ["carbon", "carbon_2s"]
    positions = np.vstack([left_triangle()[0], left_triangle(y=0.5)[0] + [0.0, 0.0, 0.5]]) @ R.T
    taken = np.array([[[0, 0, 0], [1, 0, 0], [2, 0, 0]]])
    # The second face is above the panel's artwork but in its box, so a panel takes it. Make it face -y instead,
    # so no panel takes it and it stays double-sided.
    free = np.array([[[3, 1, 0], [5, 1, 0], [4, 1, 0]]])
    normals = np.array([[0.0, 1.0, 0.0], [0.0, -1.0, 0.0]]) @ R.T
    mesh = dae.DaeMesh("lhr_test_body", positions, normals, np.array([[0.25, 0.75]]),
                       [("lhr_test_mat_carbon_2s", np.concatenate([taken, free]))])
    names = {"lhr_test_mat_carbon", "lhr_test_mat_carbon_2s"}
    # Without the single-sided twin in the DAE, nothing moves.
    same = livery.add_mesh_uvs(mesh, "lhr_test", spec, materials={"lhr_test_mat_carbon_2s"})
    assert [name for name, _ in same.groups] == ["lhr_test_mat_carbon_2s"]
    out = livery.add_mesh_uvs(mesh, "lhr_test", spec, materials=names)
    groups = dict(out.groups)
    assert set(groups) == names
    # The free face stays double-sided with the clear UV1.
    np.testing.assert_array_equal(groups["lhr_test_mat_carbon_2s"][..., 0], free[..., 0])
    np.testing.assert_allclose(out.uvs1[groups["lhr_test_mat_carbon_2s"][0, :, 2]],
                               np.broadcast_to(livery.clear_uv(spec), (3, 2)))
    outer, inner = groups["lhr_test_mat_carbon"]
    np.testing.assert_array_equal(outer[:, 0], taken[0, :, 0])
    np.testing.assert_array_equal(inner[:, 0], taken[0, ::-1, 0])
    assert not np.allclose(out.uvs1[outer[:, 2]], livery.clear_uv(spec))
    np.testing.assert_allclose(out.uvs1[inner[:, 2]], np.broadcast_to(livery.clear_uv(spec), (3, 2)))
    # The inside copy winds the other way and its normals point the other way.
    p = out.positions @ R
    winding = [np.cross(p[c[1, 0]] - p[c[0, 0]], p[c[2, 0]] - p[c[0, 0]])[1] for c in (outer, inner)]
    assert winding[0] > 0 > winding[1]
    np.testing.assert_allclose(out.normals[inner[:, 1]] @ R, np.tile([0.0, -1.0, 0.0], (3, 1)), atol=1e-12)
    np.testing.assert_allclose(out.normals[outer[:, 1]] @ R, np.tile([0.0, 1.0, 0.0], (3, 1)), atol=1e-12)


def test_dae_writes_uv1_as_texcoord_set_1():
    positions = left_triangle()[0] @ R.T
    corners = np.array([[[0, 0, 0], [1, 0, 0], [2, 0, 0]]])
    mesh = dae.DaeMesh("lhr_test_body", positions, np.array([[0.0, 0.0, 1.0]]), np.array([[0.25, 0.75]]),
                       [("lhr_test_mat_carbon", corners)])
    without = dae.write_dae([mesh], [dae.DaeMaterial("lhr_test_mat_carbon", (0.1, 0.1, 0.1, 1.0), 0.0, 0.3)])
    assert "map-1" not in without and "UV2" not in without
    text = dae.write_dae([livery.add_mesh_uvs(mesh, "lhr_test", small_spec())],
                         [dae.DaeMaterial("lhr_test_mat_carbon", (0.1, 0.1, 0.1, 1.0), 0.0, 0.3)])
    root = ET.fromstring(text)
    inputs = root.findall(".//c:triangles/c:input[@semantic='TEXCOORD']", NS)
    assert [(i.get("set"), i.get("offset")) for i in inputs] == [("0", "2"), ("1", "2")]
    assert root.find(".//c:source[@id='lhr_test_body-mesh-map-1']", NS) is not None
    binds = root.findall(".//c:bind_vertex_input", NS)
    assert {(b.get("semantic"), b.get("input_set")) for b in binds} >= {("UV2", "1")}


def test_vehicle_build_maps_the_real_panels(tmp_path):
    """A carbon_2s box on the left of the nose: its outward left face takes the nose_left artwork,
    its right face takes the clear square."""
    half, centre = 0.02, np.array([0.3, 0.2, 0.2])
    cube = np.array([[x, y, z] for x in (-1.0, 1.0) for y in (-1.0, 1.0) for z in (-1.0, 1.0)]) * half + centre
    left = [[2, 3, 7], [2, 7, 6]]
    right = [[0, 4, 5], [0, 5, 1]]
    materials = [{"name": "carbon_2s", "pbrMetallicRoughness": {"baseColorFactor": [0.1, 0.1, 0.1, 1.0]}},
                 {"name": "carbon", "pbrMetallicRoughness": {"baseColorFactor": [0.1, 0.1, 0.1, 1.0]}}]
    make_glb(tmp_path / "parts" / "body.glb", cube, [(left + right, 0)], materials=materials)
    spec = tmp_path / "meshes.json"
    spec.write_text(json.dumps({"vehicle": "lhr_orion", "source_dir": "unused",
                                "meshes": [{"source": "body.glb", "mesh": "lhr_orion_body", "groups": ["g"]}]}))
    result = vehicle.build_vehicle(spec, tmp_path / "out", parts_dir=tmp_path / "parts")
    root = ET.parse(result.directory / "lhr_orion.dae").getroot()
    uv1 = np.array(root.find(".//c:source[@id='lhr_orion_body-mesh-map-1']/c:float_array", NS).text.split(),
                   dtype=float).reshape(-1, 2)
    p = np.array(root.find(".//c:triangles/c:p", NS).text.split(), dtype=int).reshape(-1, 3, 3)
    positions = np.array(root.find(".//c:source[@id='lhr_orion_body-mesh-positions']/c:float_array", NS)
                         .text.split(), dtype=float).reshape(-1, 3) @ R
    real = livery.load_spec()
    placements, k = livery.layout(real)
    place = placements["nose_left"]
    size = real["atlas"]["size"]
    for tri in p:
        uv = uv1[tri[:, 2]]
        if positions[tri[:, 0], 1].mean() > centre[1]:
            px = uv[:, 0] * size, (1.0 - uv[:, 1]) * size
            assert ((place.x - 1 <= px[0]) & (px[0] <= place.x + place.w + 1)).all()
            assert ((place.y - 1 <= px[1]) & (px[1] <= place.y + place.h + 1)).all()
        else:
            np.testing.assert_allclose(uv, np.broadcast_to(livery.clear_uv(real), (3, 2)), atol=1e-6)


def test_real_spec_is_consistent():
    spec = livery.load_spec()
    placements, k = livery.layout(spec)
    size = spec["atlas"]["size"]
    rects = []
    for name, panel in spec["panels"].items():
        assert "axes" in panel or panel["view"] in livery.VIEWS
        assert set(panel.get("materials", spec["materials"])) <= set(spec["materials"])
        w, h = panel["size_px"]
        assert (w > 0 and h > 0) == bool(panel.get("art"))
        x0, y0, x1, y1 = livery.canvas(panel)
        assert x0 <= 0 and y0 <= 0 and x1 >= w and y1 >= h
        place = placements[name]
        assert place.x >= 0 and place.y >= 0 and place.x + place.w <= size and place.y + place.h <= size
        rects.append((place.x - livery.PAD_PX, place.y - livery.PAD_PX, place.x + place.w + livery.PAD_PX,
                      place.y + place.h + livery.PAD_PX))
    for i, a in enumerate(rects):
        assert a[0] >= livery.CLEAR_PX or a[1] >= livery.CLEAR_PX
        for b in rects[i + 1:]:
            assert a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]
    targets = json.loads(RULES.read_text(encoding="utf-8"))["materials"]["targets"]
    assert {m.removesuffix("_2s") for m in spec["materials"]} <= set(targets)
    for skin in spec["skins"].values():
        assert set(skin["panels"]) <= set(spec["panels"])
        assert set(skin.get("edits", {})) <= set(skin["panels"])


def test_skin_materials_resolve_and_the_comp_config_uses_the_generator_slots():
    spec = livery.load_spec()
    folder = f"/vehicles/{spec['vehicle']}"
    base = {f"lhr_orion_mat_{t}": {"name": f"lhr_orion_mat_{t}", "mapTo": f"lhr_orion_mat_{t}",
                                   "class": "Material", "version": 1.5, "doubleSided": t.endswith("_2s"),
                                   "Stages": [{"baseColorMap": f"{folder}/lhr_orion_mat_{t}.color.png"}, {}, {}, {}]}
            for t in spec["materials"]}
    base["lhr_orion_mat_frame"] = dict(base["lhr_orion_mat_carbon"])
    files = livery.skin_files(spec, "orion_comp", base, "lhr_orion")
    part_name = livery.skin_part(spec, "orion_comp")
    colour, opacity = livery.texture_names(spec, "orion_comp")
    materials = json.loads(files[f"vehicles/lhr_orion/{part_name}.materials.json"])
    assert sorted(materials) == sorted(f"lhr_orion_mat_{t}.skin.orion_comp" for t in spec["materials"])
    for name, material in materials.items():
        source = base[name.split(".skin.")[0]]
        assert material["mapTo"] == material["name"] == name
        assert material["doubleSided"] == source["doubleSided"]
        assert material["activeLayers"] == 2
        assert material["Stages"][0] == source["Stages"][0]
        layer = material["Stages"][1]
        assert (layer["baseColorMap"], layer["opacityMap"]) == (f"{folder}/{colour}", f"{folder}/{opacity}")
        assert layer["diffuseMapUseUV"] == layer["opacityMapUseUV"] == 1
    part = json.loads(files[f"vehicles/lhr_orion/{part_name}.jbeam"])[part_name]
    assert (part["slotType"], part["globalSkin"]) == (jbeam_doc.PAINT_SLOT, "orion_comp")
    # base.pc is the generator's: no parts, so the slot defaults give the comp skin and no side wings.
    assert "vehicles/lhr_orion/comp.pc" not in files and "vehicles/lhr_orion/base.pc" not in files
    plain = json.loads(files["vehicles/lhr_orion/plain_carbon.pc"])
    assert plain["parts"] == {jbeam_doc.PAINT_SLOT: "", jbeam_doc.SIDE_WINGS_SLOT: ""}
    unveiling = json.loads(files["vehicles/lhr_orion/unveiling.pc"])
    assert unveiling["parts"] == {jbeam_doc.PAINT_SLOT: part_name,
                                  jbeam_doc.SIDE_WINGS_SLOT: jbeam_doc.SIDE_WINGS_SLOT}
    assert json.loads(files["vehicles/lhr_orion/info_plain_carbon.json"])["Configuration"] == "Plain carbon"
    info = json.loads(files["vehicles/lhr_orion/info_unveiling.json"])
    assert info["Configuration"] == "Unveiling" and "competition livery" in info["Description"]


def test_text_ink_is_exactly_the_asked_height():
    img = livery_art.text_image("97", FONTS / "DejaVuSans-Bold.ttf", 150, "#111111")
    rows = np.nonzero(np.asarray(img.getchannel("A")).max(axis=1) > 127)[0]
    assert abs(rows[-1] - rows[0] + 1 - 150) <= 2
    pixels = np.asarray(img)
    assert {tuple(px) for px in pixels[pixels[..., 3] == 255][:, :3]} == {(17, 17, 17)}
    narrow = livery_art.text_image("97", FONTS / "DejaVuSans-Bold.ttf", 150, "#111111", condense=0.5)
    assert abs(narrow.width - img.width * 0.5) <= 2


def test_find_font_reports_where_it_looked(tmp_path):
    assert livery_art.find_font("DejaVuSans-Bold.ttf", [FONTS]).name == "DejaVuSans-Bold.ttf"
    with pytest.raises(FileNotFoundError, match="--fonts"):
        livery_art.find_font("NoSuchFont.ttf", [tmp_path])


def test_edits_draw_at_their_mm_position(tmp_path):
    write_art(tmp_path, "logo.png", (10, 10), (0, 0, 10, 10), (0, 0, 255, 255))
    canvas = Image.new("RGBA", (120, 70), (0, 0, 0, 0))
    edits = [{"op": "rect", "centre_mm": [50, 30], "size_mm": [20, 10], "fill": "#ffffff"},
             {"op": "ellipse", "centre_mm": [90, 30], "size_mm": [10, 10], "fill": "#ff0000"},
             {"op": "image", "file": "logo.png", "centre_mm": [20, 50], "scale": 2.0},
             {"op": "text", "text": "UT", "font": "DejaVuSans-Bold.ttf", "height_mm": 10, "fill": "#000000",
              "centre_mm": [80, 55], "max_width_mm": 8}]
    for edit in edits:
        canvas = livery_art.apply_edit(canvas, edit, 1.0, [FONTS], origin=(10, 5), art_dir=tmp_path)
    assert canvas.getpixel((60, 35)) == (255, 255, 255, 255)
    assert canvas.getpixel((100, 35)) == (255, 0, 0, 255)
    assert canvas.getpixel((30, 55)) == (0, 0, 255, 255)
    assert canvas.getpixel((19, 55))[3] == 0 and canvas.getpixel((21, 55))[3] == 255
    ink = np.nonzero(np.asarray(canvas.getchannel("A"))[55:70, 80:100].max(axis=0) > 0)[0]
    assert ink[-1] - ink[0] + 1 <= 9
    assert canvas.getpixel((5, 5))[3] == 0
    with pytest.raises(ValueError, match="Unknown livery edit"):
        livery_art.apply_edit(canvas, {"op": "star", "centre_mm": [0, 0]}, 1.0)


def test_atlas_holds_the_artwork_and_the_clear_square_stays_clear(tmp_path):
    spec = small_spec()
    write_art(tmp_path, "side.png", (200, 100), (0, 0, 200, 50))
    spec["skins"]["race"]["edits"] = {"side": [{"op": "rect", "centre_mm": [100, 75], "size_mm": [20, 10],
                                                "fill": "#ffffff"}]}
    colour, opacity = livery_art.build_atlas(spec, "race", tmp_path)
    place = livery.layout(spec)[0]["side"]
    assert colour.getpixel((place.x + 5, place.y + 5)) == (200, 0, 0)
    assert opacity.getpixel((place.x + 5, place.y + 5)) == 255
    assert colour.getpixel((place.x + 100, place.y + 75)) == (255, 255, 255)
    assert opacity.getpixel((place.x + 5, place.y + 90)) == 0
    assert np.asarray(opacity)[:livery.CLEAR_PX, :livery.CLEAR_PX].max() == 0
    spec["panels"]["side"]["size_px"] = [100, 100]
    with pytest.raises(ValueError, match="Fit the panel again"):
        livery_art.build_atlas(spec, "race", tmp_path)


def test_write_skin_needs_the_meshes_first_then_writes_every_file(tmp_path):
    spec = small_spec()
    write_art(tmp_path / "art", "side.png", (200, 100), (0, 0, 200, 50))
    with pytest.raises(FileNotFoundError, match="Build the meshes first"):
        livery_art.write_skin(spec, "race", tmp_path / "art", tmp_path / "mod")
    folder = tmp_path / "mod" / "vehicles" / "lhr_test"
    folder.mkdir(parents=True)
    (folder / "main.materials.json").write_text(json.dumps({"lhr_test_mat_carbon": {
        "name": "lhr_test_mat_carbon", "mapTo": "lhr_test_mat_carbon", "Stages": [{}, {}, {}, {}]}}))
    written = livery_art.write_skin(spec, "race", tmp_path / "art", tmp_path / "mod")
    assert sorted(p.name for p in written) == sorted([
        "lhr_test_skin_race.materials.json", "lhr_test_skin_race.jbeam", "race.pc", "info_race.json",
        "lhr_test_skin_race.color.png", "lhr_test_skin_race_o.data.png"])
    assert all(p.is_file() for p in written)


def quad(u0, u1, v0, v1, y=0.5):
    """Two faces facing +y that cover image x u0..u1 and image y v0..v1 (m) of the left view."""
    a, b, c, d = ([-u0, y, -v0], [-u0, y, -v1], [-u1, y, -v0], [-u1, y, -v1])
    return np.array([[a, b, c], [c, b, d]])


def test_fit_finds_the_anchor_that_puts_the_ink_on_the_faces(tmp_path):
    spec = small_spec()
    # The ink starts 40 px right of and 20 px below the artwork's corner, so the true anchor is (-0.5, -0.4).
    write_art(tmp_path, "side.png", (200, 100), (40, 20, 160, 80))
    faces = quad(-0.46, -0.34, -0.38, -0.32)
    result = livery_art.fit_panel(faces, spec, "side", tmp_path)
    np.testing.assert_allclose(result["anchor_m"], [-0.5, -0.4], atol=0.005)
    assert result["iou"] > 0.8


def test_centre_bbox_and_canvas_anchors():
    spec = small_spec()
    faces = quad(-0.6, -0.2, -0.5, -0.3)
    centre = livery_art.centre_panel(faces, spec, "side")["anchor_m"]
    np.testing.assert_allclose(centre, [-0.4 - 0.1, -0.4 - 0.05], atol=1e-4)
    spec["panels"]["side"]["offset_m"] = [0.01, -0.02]
    bbox = livery_art.bbox_panel(faces, spec, "side")["anchor_m"]
    np.testing.assert_allclose(bbox, [-0.5 + 0.01, -0.45 - 0.02], atol=1e-4)
    np.testing.assert_allclose(livery_art.canvas_panel(faces, spec, "side")["anchor_m"], [-0.6, -0.5])
    panel = dict(spec["panels"]["side"], anchor_m=[-0.5, -0.4])
    np.testing.assert_allclose(livery_art.canvas_of(faces, spec, panel), [-100, -100, 300, 100], atol=1)


def arc_strip(radius=0.3, height=0.2, start=0.25, end=0.75, steps=30):
    """Faces of a quarter cylinder around the z axis that faces +y, so the left view sees it."""
    angles = np.linspace(np.pi * start, np.pi * end, steps)
    heights = np.linspace(0.0, height, 6)
    grid = np.array([[[radius * np.cos(a), radius * np.sin(a), z] for z in heights] for a in angles])
    faces = []
    for i in range(steps - 1):
        for j in range(len(heights) - 1):
            a, b, c, d = grid[i, j], grid[i + 1, j], grid[i, j + 1], grid[i + 1, j + 1]
            faces += [[a, b, c], [b, d, c]]
    return np.array(faces)


def test_unwrap_lays_a_curved_panel_flat_at_true_size():
    faces = arc_strip()
    planar = livery.face_coords(faces, {"view": "left"}).reshape(-1, 2)
    flat = livery.face_coords(faces, {"view": "left", "unwrap": True}).reshape(-1, 2)
    # The quarter arc is 0.4712 m long, but its projection is only 0.4243 m wide.
    assert np.ptp(flat[:, 0]) == pytest.approx(0.3 * np.pi / 2, abs=1e-3)
    assert np.ptp(planar[:, 0]) == pytest.approx(0.3 * np.sqrt(2), abs=1e-3)
    assert np.ptp(flat[:, 1]) == pytest.approx(0.2, abs=1e-4)
    # The flat panel keeps the view's orientation and centre, so the artwork does not turn or move.
    np.testing.assert_allclose(flat.mean(axis=0), planar.mean(axis=0), atol=2e-3)
    assert np.corrcoef(flat[:, 0], planar[:, 0])[0, 1] > 0.99
    assert np.corrcoef(flat[:, 1], planar[:, 1])[0, 1] > 0.99
    edges_3d = np.linalg.norm(faces[:, 1] - faces[:, 0], axis=1)
    edges_2d = np.linalg.norm(livery.face_coords(faces, {"view": "left", "unwrap": True})[:, 1]
                              - livery.face_coords(faces, {"view": "left", "unwrap": True})[:, 0], axis=1)
    np.testing.assert_allclose(edges_2d, edges_3d, rtol=0.01)


def test_unwrap_keeps_a_flat_panel_and_a_face_that_touches_it_at_one_corner():
    faces = quad(-0.46, -0.34, -0.38, -0.32)
    # A thin face that shares one corner only. A conformal map could turn and scale it freely, so it keeps
    # the planar projection.
    corner = faces[0, 0]
    sliver = np.array([[corner, corner + [0.0, 0.0, 0.1], corner + [0.001, 0.0, 0.05]]])
    both = np.concatenate([faces, sliver])
    np.testing.assert_allclose(livery.face_coords(both, {"view": "left", "unwrap": True}),
                               livery.face_coords(both, {"view": "left"}), atol=1e-6)


def test_stretch_and_the_edges_fit_put_the_artwork_on_the_face_edges():
    spec = small_spec()
    faces = quad(-0.6, -0.2, -0.5, -0.3)
    result = livery_art.edges_panel(faces, spec, "side")
    # The faces are 400 by 200 mm, and the artwork is 200 by 100 mm.
    np.testing.assert_allclose(result["anchor_m"], [-0.6, -0.5])
    np.testing.assert_allclose(result["stretch"], [2.0, 2.0])
    panel = dict(spec["panels"]["side"], **result)
    px = livery.art_pixels(faces, spec, panel).reshape(-1, 2)
    np.testing.assert_allclose(px.min(axis=0), [0, 0], atol=1e-6)
    np.testing.assert_allclose(px.max(axis=0), [200, 100], atol=1e-6)
    assert livery_art.FITS["edges"](faces, spec, "side", None) == result


def test_an_image_edit_can_take_one_part_of_an_export(tmp_path):
    img = Image.new("RGBA", (20, 10), (255, 0, 0, 255))
    img.paste((0, 0, 255, 255), (10, 0, 20, 10))
    img.save(tmp_path / "words.png")
    canvas = Image.new("RGBA", (40, 20), (0, 0, 0, 0))
    edit = {"op": "image", "file": "words.png", "crop_px": [10, 0, 20, 10], "centre_mm": [20, 10]}
    canvas = livery_art.apply_edit(canvas, edit, 1.0, art_dir=tmp_path)
    assert canvas.getpixel((16, 10)) == (0, 0, 255, 255)
    assert canvas.getpixel((24, 10)) == (0, 0, 255, 255)
    assert canvas.getpixel((14, 10))[3] == 0 and canvas.getpixel((26, 10))[3] == 0


def test_an_under_edit_fills_only_where_the_canvas_has_no_ink():
    canvas = Image.new("RGBA", (40, 20), (0, 0, 0, 0))
    canvas.paste((255, 0, 0, 255), (0, 0, 20, 20))
    edit = {"op": "rect", "centre_mm": [20, 10], "size_mm": [40, 20], "fill": "#0000ff", "under": True}
    canvas = livery_art.apply_edit(canvas, edit, 1.0)
    assert canvas.getpixel((5, 10)) == (255, 0, 0, 255)
    assert canvas.getpixel((30, 10)) == (0, 0, 255, 255)


def test_a_knockout_edit_cuts_the_clear_pixels_of_the_image_out_of_the_canvas(tmp_path):
    # An opaque red image with a clear 4 by 4 px hole in its middle.
    img = Image.new("RGBA", (10, 10), (255, 0, 0, 255))
    img.paste((0, 0, 0, 0), (3, 3, 7, 7))
    img.save(tmp_path / "letters.png")
    canvas = Image.new("RGBA", (40, 20), (255, 255, 255, 255))
    canvas.paste((0, 0, 0, 0), (0, 0, 2, 20))
    edit = {"op": "image", "file": "letters.png", "centre_mm": [20, 10], "knockout": True}
    canvas = livery_art.apply_edit(canvas, edit, 1.0, art_dir=tmp_path)
    # The hole is clear. The opaque part of the image keeps the canvas white, so its red is not used.
    assert canvas.getpixel((20, 10))[3] == 0
    assert canvas.getpixel((16, 6)) == (255, 255, 255, 255)
    # Outside the image the canvas does not change, and a clear canvas pixel stays clear.
    assert canvas.getpixel((30, 10)) == (255, 255, 255, 255)
    assert canvas.getpixel((1, 10))[3] == 0
    # A turned knockout cuts only its own hole, not the corners that the turn adds.
    turned = Image.new("RGBA", (40, 40), (255, 255, 255, 255))
    turned = livery_art.apply_edit(turned, dict(edit, centre_mm=[20, 20], angle_deg=45), 1.0, art_dir=tmp_path)
    alpha = np.asarray(turned.getchannel("A"))
    assert alpha[20, 20] == 0 and alpha[14, 14] == 255 and alpha[13, 20] == 255


def test_texas_is_cut_out_of_white_vinyl_over_the_whole_rear_wing_face():
    """Gray's review on 2026-12-17: the white behind TEXAS covers the whole front face of the rear wing element.
    IMG_2861 and IMG_2862 show it from endplate to endplate, with TEXAS centred over 53 % of the width."""
    spec = livery.load_spec()
    panel = spec["panels"]["rw_texas"]
    art = livery_art.panel_art(spec, "orion_comp", "rw_texas", livery_art.ART_DIR)
    a = np.asarray(art)
    x0, y0, x1, y1 = livery.canvas(panel)
    assert a.shape[:2] == (y1 - y0, x1 - x0)
    # The top edge of the face shows over the wing element in front of it, from front cameras lower than about
    # 1.1 m. The car has no white there, so the canvas stays clear above 40 art px under the top of the export.
    top = 40 - y0
    assert (a[:top - 1, :, 3] == 0).all()
    a = a[top + 1:]
    clear = a[..., 3] < 128
    # Under that line, the canvas covers every face of the panel. All of it is opaque white vinyl, except the
    # letters and their smoothed edges.
    letters = np.argwhere(a[..., 3] < 255)
    (ly0, lx0), (ly1, lx1) = letters.min(0), letters.max(0)
    outside = np.ones(clear.shape, dtype=bool)
    outside[ly0:ly1 + 1, lx0:lx1 + 1] = False
    assert (a[outside] == 255).all()
    # The letters are clear, so the carbon shows through them, as on the car.
    assert 0.1 < clear[ly0:ly1 + 1, lx0:lx1 + 1].mean() < 0.6
    face_w = x1 - x0
    assert 0.50 < (lx1 - lx0) / face_w < 0.56
    # TEXAS is centred across the face, to 10 mm.
    mm = spec["art_mm_per_px"]
    assert abs((lx0 + lx1) / 2 - face_w / 2) * mm < 10
    # The wing element above hides the top of the face from a front camera. A camera 0.75 m high and 6 m ahead
    # sees the face from 90 art px under the top of the export to the bottom of the faces (481 px), so all of
    # TEXAS is in that band.
    top_px, bottom_px = ly0 + top + 1 + y0, ly1 + top + 1 + y0
    assert 90 <= top_px and bottom_px <= 481
    # The export's grey border line does not show.
    assert not ((a[..., 3] == 255) & (a[..., :3].min(-1) < 200)).any()


def test_the_side_panel_artwork_continues_the_nose_artwork():
    """The nose artwork's white line and lower purple band end where the side panel artwork takes over. So each
    nose panel draws the side panel artwork under its own, at the place that the side panel's anchor gives."""
    spec = livery.load_spec()
    panels, edits = spec["panels"], spec["skins"]["orion_comp"]["edits"]
    for side in ("right", "left"):
        edit = edits[f"nose_{side}"][0]
        assert edit["file"] == panels[f"midbody_{side}"]["art"] and edit["under"]
        w, h = (v * spec["art_mm_per_px"] for v in panels[f"midbody_{side}"]["size_px"])
        corner = (edit["centre_mm"][0] - w / 2, edit["centre_mm"][1] - h / 2)
        nose, mid = panels[f"nose_{side}"]["anchor_m"], panels[f"midbody_{side}"]["anchor_m"]
        # The panels' flat layouts differ by some millimetres from the side view near the joint.
        assert corner[0] == pytest.approx((mid[0] - nose[0]) * 1000, abs=15)
        assert corner[1] == pytest.approx((mid[1] - nose[1]) * 1000, abs=15)


def test_side_artwork_follows_the_photo_matched_view_of_img_2858():
    spec = livery.load_spec()
    panels, edits = spec["panels"], spec["skins"]["orion_comp"]["edits"]
    # The side vinyl wraps over the nose shoulder, so the top panel leaves the shoulder to the side panels. The
    # band ends behind the white strip, the first sticker on the top face, so no top artwork moves.
    rule = panels["nose_top"]["yield"]
    assert set(rule["to"]) == {"nose_left", "nose_right"}
    strip = next(e for e in edits["nose_top"] if e["op"] == "rect" and e["size_mm"][1] < 50)
    strip_rear_x = panels["nose_top"]["anchor_m"][1] + (strip["centre_mm"][1] - strip["size_mm"][1] / 2) / 1000
    assert 0.5 < rule["box"][0][1] < strip_rear_x
    # The side panel artwork sits 51 mm further rearward against the nose artwork than where the white lines
    # meet. A second copy at the meeting place fills the joint, under the first copy and the nose artwork.
    for side, rearward in (("right", -1), ("left", 1)):
        first, fill = edits[f"nose_{side}"][:2]
        assert fill["under"] and fill["file"] == first["file"]
        assert fill["centre_mm"][1] == first["centre_mm"][1]
        assert rearward * (first["centre_mm"][0] - fill["centre_mm"][0]) == pytest.approx(51.0)
    # The higher artwork leaves the lower front corners clear. An orange fill under the artwork keeps the side
    # orange meeting the underside orange there, as in IMG_2861. It is the orange of the nose artwork.
    art = np.asarray(Image.open(livery_art.ART_DIR / "NOSECONE_RIGHT.png").convert("RGBA")).reshape(-1, 4)
    colours, counts = np.unique(art[art[:, 3] == 255, :3], axis=0, return_counts=True)
    reddish = (colours[:, 0] > 150) & (colours[:, 1] < 130) & (colours[:, 2] < 80)
    orange = "#{:02x}{:02x}{:02x}".format(*colours[np.argmax(counts * reddish)])
    for side in ("right", "left"):
        fills = [e for e in edits[f"nose_{side}"] if e["op"] == "rect" and e.get("under")]
        assert len(fills) == 2 and all(e["fill"] == orange for e in fills)


def test_comp_layout_follows_gray_s_review_of_the_photos():
    spec = livery.load_spec()
    panels, edits = spec["panels"], spec["skins"]["orion_comp"]["edits"]

    def car_u(panel, edit):
        return panels[panel]["anchor_m"][0] + edit["centre_mm"][0] / 1000.0

    # The LocusLock and rapidHARNESS logos sit centred under the eControls logo on each side (IMG_2861).
    for side in ("left", "right"):
        upper = next(e for e in edits[f"fw_flap_upper_{side}"] if e["file"] == "FW_Panel_1.png")
        lower = next(e for e in edits[f"fw_flap_lower_{side}"] if e["file"] == "FW_Panel_2.png")
        assert panels[f"fw_flap_upper_{side}"]["axes"][0] == panels[f"fw_flap_lower_{side}"]["axes"][0]
        assert car_u(f"fw_flap_upper_{side}", upper) == pytest.approx(car_u(f"fw_flap_lower_{side}", lower),
                                                                       abs=0.002)
    # The white strip over the Santander logo is at most 1/8 of the old 200 mm height, and narrower than 250 mm.
    nose = edits["nose_top"]
    strip = next(e for e in nose if e["op"] == "rect" and e["size_mm"][1] < 50)
    assert strip["size_mm"][1] <= 25 and strip["size_mm"][0] < 250
    # The SAE logo is on the top face of the nose, in front of the Santander logo, which is in front of the strip.
    order = [next(e["centre_mm"][1] for e in nose if e.get("file") == f) for f in
             ("SANTANDAR_NOSECONE.png", "SAE_NOSECONE.png")]
    assert strip["centre_mm"][1] < order[0] < order[1]
    assert "nose_front" not in edits
    # "@ORION ON STRAVA" spans about 87 % of the rear wing in IMG_2866, with its words cut apart and spaced.
    words = edits["rw_strava"]
    assert len(words) == 3 and all(w["file"] == "RW_Panel_3.png" and "crop_px" in w for w in words)
    span_mm = (words[-1]["centre_mm"][0] - words[0]["centre_mm"][0]
               + sum(w["crop_px"][2] - w["crop_px"][0] for w in (words[0], words[-1])) / 2
               * spec["art_mm_per_px"] * words[0]["scale"])
    wing_mm = 2 * 451.0
    assert 0.8 < span_mm / wing_mm < 0.92
    # A photo-matched game shot from the camera of IMG_2866 showed the words 3 cm too low at 133 mm under the top of
    # the wing canvas. They are on one line, 30 mm higher.
    heights_mm = {w["centre_mm"][1] for w in words}
    assert len(heights_mm) == 1 and heights_mm.pop() == pytest.approx(103.4, abs=3.0)
    # The outer endplate artwork reaches the endplate edges.
    assert panels["rw_endplate_left"]["fit"] == panels["rw_endplate_right"]["fit"] == "edges"


def test_cli_fits_from_a_glb_and_builds_a_skin(tmp_path, monkeypatch, capsys):
    spec = small_spec(fit="silhouette")
    monkeypatch.setattr(livery, "load_spec", lambda: json.loads(json.dumps(spec)))
    monkeypatch.setattr(livery, "SPEC", tmp_path / "panels.json")
    art = tmp_path / "art"
    write_art(art, "side.png", (200, 100), (40, 20, 160, 80))
    faces = quad(-0.46, -0.34, -0.38, -0.32)
    positions = faces.reshape(-1, 3)
    make_glb(tmp_path / "body.glb", positions, [([[0, 1, 2], [3, 4, 5]], 0)],
             materials=[{"name": "carbon", "pbrMetallicRoughness": {"baseColorFactor": [0.1, 0.1, 0.1, 1.0]}}])
    assert livery_art.main(["fit", "--glb", str(tmp_path / "body.glb"), "--art", str(art),
                            "--out", str(tmp_path / "debug"), "--write"]) == 0
    assert "side: 2 faces" in capsys.readouterr().out
    written = json.loads((tmp_path / "panels.json").read_text())["panels"]["side"]
    np.testing.assert_allclose(written["anchor_m"], [-0.5, -0.4], atol=0.005)
    assert (tmp_path / "debug" / "side.jpg").is_file()
    folder = tmp_path / "mod" / "vehicles" / "lhr_test"
    folder.mkdir(parents=True)
    (folder / "main.materials.json").write_text(json.dumps({"lhr_test_mat_carbon": {"Stages": [{}, {}, {}, {}]}}))
    assert livery_art.main(["build", "--art", str(art), "--mod", str(tmp_path / "mod")]) == 0
    assert (folder / "race.pc").is_file()


def ink_mm(path, spec):
    alpha = np.asarray(Image.open(path).getchannel("A")) > 127
    rows, cols = np.nonzero(alpha.max(axis=1))[0], np.nonzero(alpha.max(axis=0))[0]
    return ((cols[-1] - cols[0] + 1) * spec["art_mm_per_px"], (rows[-1] - rows[0] + 1) * spec["art_mm_per_px"])


def test_comp_numbers_follow_the_tech_inspection_sheet():
    """150 mm tall numbers with at least 18 mm of white around them, and a school name at least 50 mm tall."""
    spec = livery.load_spec()
    edits = spec["skins"]["orion_comp"]["edits"]
    numbers = [(name, e) for name, panel in edits.items() for e in panel if e.get("file") == "text_97.png"]
    assert {name for name, _ in numbers} == {"nose_top", "rw_endplate_left", "rw_endplate_right"}
    width, height = ink_mm(livery_art.ART_DIR / "text_97.png", spec)
    assert height == pytest.approx(150, abs=1)
    for name, number in numbers:
        ellipse = next(e for e in edits[name] if e["op"] == "ellipse" and e["centre_mm"] == number["centre_mm"])
        a, b = (s / 2 for s in ellipse["size_mm"])
        assert b - height / 2 >= 18
        # The corners of the ink box are the closest points to the ellipse. 18 mm in from each corner stays inside.
        assert ((width / 2 + 18 / 2**0.5) / a) ** 2 + ((height / 2 + 18 / 2**0.5) / b) ** 2 <= 1
    assert ink_mm(livery_art.ART_DIR / "text_ut_austin.png", spec)[1] >= 50


def test_the_committed_artwork_builds_the_comp_skin_without_fonts(monkeypatch):
    monkeypatch.delenv(livery_art.ART_ENV, raising=False)
    spec = livery.load_spec()
    assert livery_art.art_folder(None, spec) == livery_art.ART_DIR
    used = {spec["panels"][n]["art"] for n in spec["skins"]["orion_comp"]["panels"] if spec["panels"][n].get("art")}
    used |= {e["file"] for edits in spec["skins"]["orion_comp"]["edits"].values() for e in edits if e["op"] == "image"}
    # The folder holds what the build uses and its licence notice, nothing else. The wheel markings are the finish
    # layer's (mesh/tire.py).
    assert {f.name for f in livery_art.ART_DIR.iterdir()} == used | {"LICENSE.md", tire.ART.name}
    for name, panel in spec["panels"].items():
        if panel.get("art"):
            assert list(Image.open(livery_art.ART_DIR / panel["art"]).size) == panel["size_px"], name
    assert not [e for edits in spec["skins"]["orion_comp"]["edits"].values() for e in edits if e["op"] == "text"]
    colour, opacity = livery_art.build_atlas(spec, "orion_comp", livery_art.ART_DIR, fonts=[])
    assert colour.size == opacity.size == (spec["atlas"]["size"],) * 2
    assert np.asarray(opacity).mean() > 10
    notice = (livery_art.ART_DIR / "LICENSE.md").read_text(encoding="utf-8")
    assert "GPL-3.0" in notice and "trademarks" in notice


def test_art_folder_needs_every_file_the_skins_use(tmp_path, monkeypatch):
    spec = small_spec()
    spec["skins"]["race"]["edits"] = {"side": [{"op": "image", "file": "logo.png", "centre_mm": [0, 0]}]}
    write_art(tmp_path / "a", "side.png", (200, 100))
    assert livery_art.art_folder(tmp_path / "a", spec) is None
    write_art(tmp_path / "a", "logo.png", (10, 10))
    assert livery_art.art_folder(tmp_path / "a", spec) == tmp_path / "a"
    monkeypatch.setenv(livery_art.ART_ENV, str(tmp_path / "a"))
    assert livery_art.art_folder(None, spec) == tmp_path / "a"


def test_mesh_build_writes_the_skin_when_the_artwork_is_there(tmp_path, monkeypatch, capsys):
    spec = small_spec()
    monkeypatch.setattr(livery, "load_spec", lambda path=None: json.loads(json.dumps(spec)))
    monkeypatch.delenv(livery_art.ART_ENV, raising=False)
    monkeypatch.setattr(livery_art, "ART_DIR", tmp_path / "no_art")
    make_glb(tmp_path / "parts" / "body.glb", quad(-0.46, -0.34, -0.38, -0.32).reshape(-1, 3),
             [([[0, 1, 2], [3, 4, 5]], 0)],
             materials=[{"name": "carbon", "pbrMetallicRoughness": {"baseColorFactor": [0.1, 0.1, 0.1, 1.0]}}])
    mesh_spec = tmp_path / "meshes.json"
    mesh_spec.write_text(json.dumps({"vehicle": "lhr_test", "source_dir": "unused",
                                     "meshes": [{"source": "body.glb", "mesh": "lhr_test_body", "groups": ["g"]}]}))
    args = ["vehicle", "--spec", str(mesh_spec), "--parts", str(tmp_path / "parts"), "--out", str(tmp_path / "mod")]
    assert mesh_main(args) == 0
    assert "livery: no artwork" in capsys.readouterr().err
    folder = tmp_path / "mod" / "vehicles" / "lhr_test"
    skin_files = ["lhr_test_skin_race.jbeam", *livery.texture_names(spec, "race"), "race.pc"]
    assert not any((folder / name).exists() for name in skin_files)
    write_art(tmp_path / "art", "side.png", (200, 100), (0, 0, 200, 50))
    assert mesh_main([*args, "--livery-art", str(tmp_path / "art")]) == 0
    assert "livery: wrote skin race" in capsys.readouterr().out
    assert all((folder / name).is_file() for name in skin_files)


def test_other_mesh_builds_write_no_skin(tmp_path):
    assert livery_art.build_with_mesh(tmp_path, "lhr_orion", "lhr_orion_cockpit") == ([], [])


def test_a_skin_that_fails_is_reported_and_the_rest_continue(tmp_path, monkeypatch):
    spec = small_spec()
    spec["skins"]["race"]["edits"] = {"side": [{"op": "text", "text": "97", "font": "NoSuchFont.ttf",
                                                "height_mm": 10, "fill": "#000000", "centre_mm": [5, 5]}]}
    monkeypatch.setattr(livery, "load_spec", lambda path=None: spec)
    write_art(tmp_path / "art", "side.png", (200, 100))
    folder = tmp_path / "mod" / "vehicles" / "lhr_test"
    folder.mkdir(parents=True)
    (folder / "main.materials.json").write_text(json.dumps({"lhr_test_mat_carbon": {"Stages": [{}, {}, {}, {}]}}))
    written, problems = livery_art.build_with_mesh(tmp_path / "mod", "lhr_test", "lhr_test", tmp_path / "art")
    assert written == [] and "NoSuchFont.ttf" in problems[0]
