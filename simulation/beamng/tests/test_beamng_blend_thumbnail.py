import json
import math

import numpy as np
import pytest
from PIL import Image

from beamng.mesh import cad, livery
from beamng.mesh.blend import thumbnail as T
from beamng.mesh.blend.__main__ import EXTRACT, THUMBNAIL, thumbnail_command

VIEWS = json.loads(THUMBNAIL.read_text(encoding="utf-8"))
SKIN = "orion_comp"
SKIN_PART = f"lhr_orion_skin_{SKIN}"
WINGS = "lhr_orion_side_wings"
MATERIALS = {"carbon": {"color": [0.05, 0.05, 0.05]}, "grey": {"color": [0.3, 0.3, 0.3]}}


def box(lo, hi):
    corners = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])], float)
    quads = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    triangles = np.array([t for a, b, c, d in quads for t in ((a, b, c), (a, c, d))], dtype=np.uint32)
    return cad.Body("box", corners, triangles)


def write_mod(root, jbeam_text=None):
    """A mod with the slots of the generator: the competition skin by default, side wings off by default."""
    folder = root / "vehicles" / "lhr_orion"
    folder.mkdir(parents=True)
    parts = {
        "lhr_orion": {"slotType": "main",
                      "slots": [["type", "default", "description"], ["paint_design", SKIN_PART, "Paint Design"],
                                [WINGS, "", "Side Wings"]],
                      "flexbodies": [["mesh", "[group]:", "nonFlexMaterials"], ["lhr_orion_body", ["chassis"]]]},
        WINGS: {"slotType": WINGS, "flexbodies": [["mesh", "[group]:", "nonFlexMaterials"], [WINGS, ["chassis"]],
                                                  {"deformGroup": ""}]},
    }
    (folder / "lhr_orion.jbeam").write_text(jbeam_text or json.dumps(parts), encoding="utf-8")
    (folder / f"{SKIN_PART}.jbeam").write_text(
        json.dumps({SKIN_PART: {"slotType": "paint_design", "globalSkin": SKIN}}), encoding="utf-8")
    (folder / "info.json").write_text(json.dumps({"default_pc": "base"}), encoding="utf-8")
    pcs = {"base": {}, "quick": {"parts": {}}, "plain_carbon": {"parts": {"paint_design": "", WINGS: ""}},
           "unveiling": {"parts": {"paint_design": SKIN_PART, WINGS: WINGS}}}
    for name, pc in pcs.items():
        (folder / f"{name}.pc").write_text(json.dumps(pc), encoding="utf-8")
    colour, opacity = livery.texture_names(livery.load_spec(), SKIN)
    Image.new("RGB", (8, 8), (200, 90, 40)).save(folder / colour)
    Image.new("L", (8, 8), 128).save(folder / opacity)
    return folder


def write_run(root):
    """The scratch folder of a run: a carbon body and grey side wings as part GLBs."""
    parts = root / "parts"
    parts.mkdir(parents=True)
    cad.write_glb(parts / "body.glb", {"carbon": [box((-2.0, -0.5, 0.0), (0.6, 0.5, 0.8))]}, MATERIALS)
    cad.write_glb(parts / "side_wings.glb", {"grey": [box((0.2, -0.9, 0.0), (1.0, 0.9, 0.2))]}, MATERIALS)
    meshes = {"source_dir": str(parts), "meshes": [{"source": "body.glb", "mesh": "lhr_orion_body"},
                                                   {"source": "side_wings.glb", "mesh": WINGS, "optional": True}]}
    (root / "meshes.json").write_text(json.dumps(meshes), encoding="utf-8")
    (root / "cockpit_meshes.json").write_text(json.dumps({"source_dir": str(parts), "meshes": []}), encoding="utf-8")
    return [parts / "body.glb", parts / "side_wings.glb"]


def test_views_match_the_stock_tiles():
    assert VIEWS["size"] == [800, 448] and VIEWS["margin_px"] == 50 and VIEWS["jpeg_quality"] >= 85
    eye, target = np.array(VIEWS["camera"]["eye"]), np.array(VIEWS["camera"]["target"])
    assert eye[0] > target[0] and eye[1] < target[1], "a front three-quarter view from the right, as stock"
    # The nose points to the right of the image, as in the stock tiles.
    nose = T.project([[0.5, 0.0, 0.3], [-1.5, 0.0, 0.3]], eye, target, VIEWS["camera"]["lens"], VIEWS["size"])
    assert nose[0, 0] > nose[1, 0]
    pitch = math.degrees(math.atan2(eye[2] - target[2], np.linalg.norm(eye[:2] - target[:2])))
    assert 3.0 < pitch < 15.0, "a little above the car"
    knots = VIEWS["backdrop"]
    assert len(knots["knots_px"]) == len(knots["knots_rgb"]) and knots["knots_px"] == sorted(knots["knots_px"])


def test_each_config_gets_its_skin_and_the_meshes_of_its_parts(tmp_path):
    write_mod(tmp_path)
    looks = T.looks(tmp_path)
    assert looks["base"] == {"skin": SKIN, "hidden": [WINGS], "tiles": ["base", "default"]}
    assert looks["quick"]["skin"] == SKIN and looks["quick"]["hidden"] == [WINGS]
    assert looks["plain_carbon"] == {"skin": None, "hidden": [WINGS], "tiles": ["plain_carbon"]}
    assert looks["unveiling"] == {"skin": SKIN, "hidden": [], "tiles": ["unveiling"]}
    assert list(T.looks(tmp_path, ["unveiling"])) == ["unveiling"]


def test_chosen_parts_follow_slot_defaults_nested_slots_and_empty_picks():
    parts = {"car": {"slotType": "main", "slots": [["type", "default", "description"], ["a", "a1", ""],
                                                     ["b", "", ""]]},
             "a1": {"slotType": "a", "slots": [["type", "default", "description"], ["c", "c1", ""]]},
             "a2": {"slotType": "a"}, "b1": {"slotType": "b"}, "c1": {"slotType": "c"}}
    assert T.chosen_parts(parts, {}) == {"car", "a1", "c1"}
    assert T.chosen_parts(parts, {"a": "a2", "b": "b1"}) == {"car", "a2", "b1"}
    assert T.chosen_parts(parts, {"a": ""}) == {"car"}
    with pytest.raises(SystemExit, match="one main part"):
        T.chosen_parts({"x": {"slotType": "x"}}, {})


def test_a_jbeam_that_is_not_plain_json_fails_clearly(tmp_path):
    write_mod(tmp_path, jbeam_text='{"lhr_orion": {"slotType": "main",}}')
    with pytest.raises(SystemExit, match="is not plain JSON"):
        T.looks(tmp_path)


def test_configs_that_look_the_same_share_one_render(tmp_path):
    folder = write_mod(tmp_path / "mod")
    files = write_run(tmp_path / "run")
    cameras, renders, uv1 = T.prepare(tmp_path / "run", tmp_path / "mod", files, VIEWS)
    assert renders == {"base": ["base", "default", "quick"], "plain_carbon": ["plain_carbon"],
                       "unveiling": ["unveiling"]}
    views = cameras["views"]
    assert views["base"]["hide_sources"] == ["side_wings"] and views["unveiling"]["hide_sources"] == []
    assert views["plain_carbon"]["skin"] is None
    atlas = Image.open(views["base"]["skin"])
    assert atlas.mode == "RGBA" and atlas.getpixel((0, 0)) == (200, 90, 40, 128)
    assert cameras["transparent"] and cameras["size"] == [800, 448] and "why" not in cameras
    # The livery UV1 is the mesh build's, for the GLBs with a livery material only.
    data = np.load(uv1)
    assert sorted(k for k in data.files if k.startswith("corners__")) == ["corners__body"]
    corners, names = livery.glb_faces(files[0])
    expected, _ = livery.livery_uvs(corners, livery.load_spec(), "carbon")
    assert data["uv__body"] == pytest.approx(expected.astype(np.float32))
    assert list(data["materials"]) == livery.load_spec()["materials"]
    # Each render is framed on its own car: the side wings are wider than the body.
    shown = np.vstack([livery.glb_faces(f)[0].reshape(-1, 3) for f in files])
    px = T.project(shown, views["unveiling"]["eye"], views["unveiling"]["target"], VIEWS["camera"]["lens"],
                   VIEWS["size"])
    assert px[:, 0].min() == pytest.approx(50, abs=0.5) and px[:, 0].max() == pytest.approx(750, abs=0.5)
    assert views["base"]["eye"] != views["unveiling"]["eye"]
    assert (folder / "base.pc").exists()


def test_two_part_glbs_with_one_name_fail(tmp_path):
    write_mod(tmp_path / "mod")
    files = write_run(tmp_path / "run")
    other = tmp_path / "elsewhere"
    other.mkdir()
    (other / "body.glb").write_bytes(files[0].read_bytes())
    with pytest.raises(SystemExit, match="same name"):
        T.prepare(tmp_path / "run", tmp_path / "mod", [*files, other / "body.glb"], VIEWS)


def test_a_skin_without_its_textures_fails_clearly(tmp_path):
    with pytest.raises(SystemExit, match="Build the mod with the livery art first"):
        T.skin_atlas(tmp_path, SKIN, tmp_path / "atlas.png")


def test_mesh_sources_name_the_glbs_of_meshes(tmp_path):
    write_run(tmp_path)
    assert T.mesh_sources(tmp_path, {WINGS}) == ["side_wings"]
    assert T.mesh_sources(tmp_path, set()) == []


def test_fit_view_keeps_the_direction_and_frames_the_points():
    rng = np.random.default_rng(3)
    points = rng.uniform([-2.2, -0.7, 0.0], [0.7, 0.7, 1.2], size=(500, 3))
    view = {"eye": [6.0, -8.0, 3.0], "target": [-0.5, 0.0, 0.4], "lens": 40, "fill_w": 0.0}
    fit = T.fit_view(points, view, (800, 448), 50)
    px = T.project(points, fit["eye"], fit["target"], 40, (800, 448))
    assert px[:, 0].min() == pytest.approx(50, abs=0.5) and px[:, 0].max() == pytest.approx(750, abs=0.5)
    assert (px[:, 1].min() + px[:, 1].max()) / 2 == pytest.approx(224, abs=0.5)
    before = np.subtract(view["eye"], view["target"])
    after = np.subtract(fit["eye"], fit["target"])
    # The fit rounds the eye and the target to 0.1 mm, so the direction keeps to 1e-4.
    assert after / np.linalg.norm(after) == pytest.approx(before / np.linalg.norm(before), abs=1e-4)
    assert fit["fill_w"] == 0.0
    with pytest.raises(SystemExit, match="did not converge"):
        T.fit_view(points, view, (800, 448), 50, steps=1)


def test_project_and_horizon_follow_the_blender_camera():
    size, lens = (800, 448), 40
    f = lens / 36 * 800
    # A level camera: the target is at the centre, and the horizon is the middle row.
    assert T.project([[0.0, 0.0, 1.0]], [5.0, 0.0, 1.0], [0.0, 0.0, 1.0], lens, size)[0] == pytest.approx([400, 224])
    assert T.horizon_row({"eye": [5.0, 0.0, 1.0], "target": [0.0, 0.0, 1.0], "lens": lens}, size) == pytest.approx(224)
    # +y is to the right of a camera on +x that looks at the origin, and +z is up.
    right_up = T.project([[0.0, 0.5, 0.5]], [5.0, 0.0, 0.0], [0.0, 0.0, 0.0], lens, size)[0]
    assert right_up[0] > 400 and right_up[1] < 224
    pitch = math.radians(10)
    view = {"eye": [5.0, 0.0, 5.0 * math.tan(pitch)], "target": [0.0, 0.0, 0.0], "lens": lens}
    assert T.horizon_row(view, size) == pytest.approx(224 - f * math.tan(pitch))


def test_backdrop_has_the_stock_colours():
    spec = VIEWS["backdrop"]
    image = T.backdrop((800, 448), 120.0, spec)
    assert image.shape == (448, 800, 3)
    centre = round(spec["vignette_centre"] * 800)
    assert image[120, centre] == pytest.approx(spec["knots_rgb"][2], abs=0.1)
    assert image[0, centre] == pytest.approx(spec["top_rgb"], abs=0.1)
    bottom = np.interp(447 - 120, spec["knots_px"], np.array(spec["knots_rgb"])[:, 0])
    assert image[447, centre, 0] == pytest.approx(bottom, abs=0.1)
    assert image[300, 799, 0] < image[300, centre, 0], "darker at the sides"
    assert image.min() >= 0 and image.max() <= 255


def test_composite_puts_the_car_and_its_shadow_on_the_backdrop(tmp_path):
    rgba = np.zeros((2, 2, 4), dtype=np.uint8)
    rgba[0, 0] = (200, 100, 50, 255)  # the car
    rgba[0, 1] = (0, 0, 0, 128)  # shadow on the floor
    Image.fromarray(rgba, "RGBA").save(tmp_path / "r.png")
    background = np.full((2, 2, 3), 80.0)
    out = np.asarray(T.composite(tmp_path / "r.png", background))
    assert out[0, 0].tolist() == [200, 100, 50]
    assert out[0, 1].tolist() == [40, 40, 40]
    assert out[1, 1].tolist() == [80, 80, 80]
    with pytest.raises(SystemExit, match="not the tile size"):
        T.composite(tmp_path / "r.png", np.zeros((3, 3, 3)))


def test_finish_writes_jpeg_tiles_and_removes_png_tiles_of_the_same_name(tmp_path):
    folder = write_mod(tmp_path / "mod")
    (folder / "default.png").write_bytes(b"\x89PNG")
    (folder / "logo.png").write_bytes(b"\x89PNG")
    renders = tmp_path / "renders"
    renders.mkdir()
    Image.new("RGBA", (800, 448), (0, 0, 0, 0)).save(renders / "base.png")
    view = {"eye": [4.0, -3.0, 1.0], "target": [-0.5, 0.0, 0.4], "lens": 40}
    names = T.finish({"views": {"base": view}}, {"base": ["base", "default"]}, renders, VIEWS, tmp_path / "mod")
    assert names == ["base.jpg", "default.jpg"]
    tile = Image.open(folder / "default.jpg")
    assert tile.format == "JPEG" and tile.size == (800, 448)
    assert not (folder / "default.png").exists(), "the game would show the PNG in place of the JPEG"
    assert (folder / "logo.png").exists() and (renders / "base.jpg").exists()


def test_thumbnail_command_renders_in_cycles_with_the_livery(tmp_path):
    cmd = thumbnail_command("blender.exe", tmp_path, tmp_path / "c.json", tmp_path / "r", [tmp_path / "a.glb"],
                            tmp_path / "uv1.npz")
    assert cmd[cmd.index("--python") + 1] == str(EXTRACT) and cmd[cmd.index("--engine") + 1] == "cycles"
    assert cmd[cmd.index("--livery") + 1] == str(tmp_path / "uv1.npz") and cmd[-1] == str(tmp_path / "a.glb")
    assert "--livery" not in thumbnail_command("b", tmp_path, tmp_path, tmp_path, [], None)
