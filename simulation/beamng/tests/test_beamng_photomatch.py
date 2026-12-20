import io
import json
import math

import numpy as np
import pytest
from PIL import Image

from beamng.photomatch import camera, images, pose
from beamng.photomatch.cli import main

SIZE = [5184, 3456]
TRUE_POS = np.array([-0.40, -4.10, 0.75])
TARGET = np.array([-0.45, 0.0, 0.45])


def car_points(n=12, seed=7):
    """Points spread over a box the size of Orion: x -1.9 to 1.0 m, y +-0.7 m, z 0 to 1.1 m."""
    rng = np.random.default_rng(seed)
    return np.c_[rng.uniform(-1.9, 1.0, n), rng.uniform(-0.7, 0.7, n), rng.uniform(0.0, 1.1, n)]


def synthetic_cfg(xyz, focal_mm=27.0, true_focal_mm=27.0, noise_px=1.0, seed=3):
    rvec, tvec = pose.look_at(TRUE_POS, TARGET)
    f_true = true_focal_mm / 22.3 * SIZE[0]
    uv, _ = pose.project(xyz, rvec, tvec, f_true, SIZE)
    uv = uv + np.random.default_rng(seed).normal(0.0, noise_px, uv.shape)
    return {"focal_mm": focal_mm, "sensor_w_mm": 22.3, "size": SIZE,
            "points": [[*map(float, q), *map(float, p), f"p{i}"] for i, (q, p) in enumerate(zip(uv, xyz, strict=True))]}


def angle_deg(a, b):
    return math.degrees(math.acos(np.clip(np.dot(a, b) / np.linalg.norm(a) / np.linalg.norm(b), -1, 1)))


def test_solve_recovers_a_known_pose_within_a_centimetre():
    result = pose.solve(synthetic_cfg(car_points()))
    assert np.linalg.norm(np.array(result["pos"]) - TRUE_POS) < 0.01
    assert angle_deg(result["fwd"], TARGET - TRUE_POS) < 0.1
    # look_at puts no roll in the camera, so its up vector is in the vertical plane through the view direction.
    assert abs(np.dot(result["up"], np.cross(result["fwd"], [0, 0, 1]))) < 2e-3
    assert result["rms_px"] < 2.5
    assert result["vfov_deg"] == pytest.approx(math.degrees(2 * math.atan(3456 / 2 / (27 / 22.3 * 5184))))
    assert set(result["residuals_px"]) == {f"p{i}" for i in range(12)}


def test_solve_with_a_free_focal_length_finds_a_wrong_exif_focal_length():
    cfg = synthetic_cfg(car_points(), focal_mm=27.0, true_focal_mm=30.0)
    fixed, free = pose.solve(cfg), pose.solve(cfg, free=True)
    assert fixed["rms_px"] > 10 * free["rms_px"]
    assert free["f_px"] == pytest.approx(30.0 / 22.3 * SIZE[0], rel=0.01)
    assert np.linalg.norm(np.array(free["pos"]) - TRUE_POS) < 0.02


def test_solve_needs_four_points_and_a_complete_point_file(tmp_path):
    cfg = synthetic_cfg(car_points(3))
    with pytest.raises(ValueError, match="at least 4 points"):
        pose.solve(cfg)
    del cfg["focal_mm"]
    path = tmp_path / "points.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    with pytest.raises(ValueError, match="no 'focal_mm'"):
        pose.load(path)


def test_a_game_shot_from_the_pose_puts_the_points_where_the_photo_has_them():
    xyz = car_points()
    cfg = synthetic_cfg(xyz, noise_px=0.0)
    result = pose.solve(cfg)
    # A 1280 x 720 game shot with the photo's vertical field of view, cropped to the photo's 3:2 aspect.
    game = pose.project_game(xyz, result, 1280, 720) - [(1280 - 1080) / 2, 0]
    photo = np.array([p[:2] for p in cfg["points"]]) * 720 / SIZE[1]
    assert np.abs(game - photo).max() < 0.05


@pytest.mark.parametrize("name", ["IMG_2858", "IMG_2866", "IMG_2884", "IMG_2895"])
def test_the_photo_point_files_solve_to_a_camera_beside_the_car(name):
    cfg = pose.load(pose.POINTS / f"{name}.json")
    assert cfg["photo"] == f"{name}.JPG"
    result = pose.solve(cfg)
    assert result["rms_px"] < 50
    distance_m = np.linalg.norm(np.array(result["pos"]) - [-0.5, 0.0, 0.4])
    assert 1.5 < distance_m < 6.0 and 0.3 < result["pos"][2] < 1.5


def test_the_side_photo_camera_is_where_the_round_4_triptychs_put_it():
    result = pose.solve(pose.load(pose.POINTS / "IMG_2858.json"))
    assert result["pos"] == pytest.approx([-0.405, -4.145, 0.742], abs=0.01)
    assert result["rms_px"] == pytest.approx(32.0, abs=1.0)


def test_match_offset_finds_a_known_shift():
    rng = np.random.default_rng(11)
    base = rng.uniform(0, 255, (360, 540))
    base = np.kron(base, np.ones((2, 2)))  # 4 px blobs, so the edges have structure at the match scale
    game = Image.fromarray(np.uint8(base)).convert("RGB")
    photo = Image.fromarray(np.uint8(np.roll(base, (-4, 7), axis=(0, 1)))).convert("RGB")
    dx, dy, score = images.match_offset(game, photo, (400, 300, 560, 400), search_px=30)
    assert (dx, dy) == (7, -4)
    assert score > 0.95


def test_frame_pair_crops_the_game_shot_to_the_photo_aspect():
    game, photo = images.frame_pair(Image.new("RGB", (1280, 720)), Image.new("RGB", (5184, 3456)))
    assert game.size == photo.size == (1080, 720)
    assert images.crop_to_aspect(Image.new("RGB", (600, 800)), 1.5).size == (600, 400)
    assert images.blend_sheet(Image.new("RGB", (1280, 720)), Image.new("RGB", (300, 200))).size == (3240, 720)


def test_overlay_marks_the_projected_points():
    xyz = car_points(4)
    result = pose.solve(synthetic_cfg(xyz))
    img = images.overlay(Image.new("RGB", (1280, 720)), result, xyz)
    u, v = pose.project_game(xyz[:1], result, 1280, 720)[0]
    marked = np.asarray(img)[int(v) - 8:int(v) + 9, int(u) - 8:int(u) + 9]
    assert (marked[..., 0] == 255).any()


JBEAM = '{"lhr_orion": {"nodes": [["id", "posX", "posY", "posZ"],\n    ["ref", 0.0, 0.92, 0.15, {"nodeWeight": 0.5}]]}}'


def test_camera_lua_starts_from_the_ref_node_and_keeps_the_photo_roll():
    ref = camera.ref_node(JBEAM)
    assert ref == (0.0, 0.92, 0.15)
    lua = camera.camera_lua({"pos": [1, 2, 3], "fwd": [0, 1, 0], "up": [0.1, 0, 1], "vfov_deg": 30.5}, ref)
    assert "fwd * (0.92) - vec3(0, 0, 0.15)" in lua
    assert "car(0.1, 0, 1)" in lua and "'setFOV', 30.5" in lua
    with pytest.raises(ValueError, match="no ref node"):
        camera.ref_node("{}")


def test_cli_solves_prints_lua_and_blends(tmp_path):
    out = io.StringIO()
    cfg_path = tmp_path / "points.json"
    cfg_path.write_text(json.dumps(synthetic_cfg(car_points())), encoding="utf-8")
    assert main(["solve", str(cfg_path), "--out", str(tmp_path / "pose.json")], stdout=out) == 0
    assert "rms" in out.getvalue() and json.loads((tmp_path / "pose.json").read_text())["rms_px"] < 2.5
    jbeam = tmp_path / "lhr_orion.jbeam"
    jbeam.write_text(JBEAM, encoding="utf-8")
    out = io.StringIO()
    main(["camera", str(tmp_path / "pose.json"), "--jbeam", str(jbeam), "--print"], stdout=out)
    assert "core_camera.setByName(0, 'free')" in out.getvalue()
    Image.new("RGB", (1280, 720), (90, 90, 90)).save(tmp_path / "game.png")
    Image.new("RGB", (600, 400), (200, 10, 10)).save(tmp_path / "photo.jpg")
    main(["blend", str(tmp_path / "game.png"), str(tmp_path / "photo.jpg"), str(tmp_path / "sheet.png")])
    assert Image.open(tmp_path / "sheet.png").size == (3240, 720)
    main(["overlay", str(cfg_path), str(tmp_path / "pose.json"), str(tmp_path / "game.png"), str(tmp_path / "ov.png")])
    assert (tmp_path / "ov.png").exists()
    out = io.StringIO()
    main(["shift", str(tmp_path / "game.png"), str(tmp_path / "photo.jpg"), "100", "100", "200", "200"], stdout=out)
    assert out.getvalue().startswith("dx ")
