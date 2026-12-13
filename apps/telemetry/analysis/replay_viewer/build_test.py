"""The builder on a small synthetic drive: the car drives east at 10 m/s, the model runs in its own game frame."""

import csv
import json
import math
import os
import re
import tempfile
import unittest

import numpy as np

from overlay_video.sync import SyncFailed
from replay_viewer import build

T0 = 1796750894.5            # clip time 0 on the packet clock
LAT0, LON0 = 30.139, -97.6345
M_PER_DEG_LON = math.radians(1) * 6371000.0 * math.cos(math.radians(LAT0))


def write_csv(path, cols):
    keys = list(cols)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(keys)
        for row in zip(*(cols[k] for k in keys), strict=True):
            w.writerow(row)


def make_drive(d, drift_mps=0.0):
    """The windows folder, export, sync and one run folder. The model slides left at drift_mps."""
    t = np.arange(0, 30, 0.01)
    write_csv(os.path.join(d, "reference.csv"), {"t_s": t, "speed_mps": 10 + 0 * t, "yaw_rate_radps": 0 * t,
                                                 "sideslip_deg": 0 * t, "rear_slip": 0.1 + 0 * t})
    write_csv(os.path.join(d, "table.csv"), {"t_s": t, "handwheel_deg": 5 + 0 * t, "motor_torque_nm": 80 + 0 * t,
                                             "brake_pressure_psi": 0 * t})
    meta = {"table": os.path.join(d, "table.csv"), "decel_per_psi": 0.013,
            "constants": {"final_drive": 3.31, "wheel_radius_m": 0.2045, "full_pedal_decel": 28.1},
            "windows": [{"name": "w0010.00", "start": 10.0, "end": 14.0, "events": [12.0]}]}
    with open(os.path.join(d, "windows.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f)
    tg = np.arange(0, 30, 0.05)
    write_csv(os.path.join(d, "day.csv"), {
        "time_ms": np.round((tg + T0) * 1000).astype(int), "lat": [f"{LAT0:.9f}"] * len(tg),
        "lon": [f"{LON0 + 10 * x / M_PER_DEG_LON:.9f}" for x in tg], "gps_fix_time_s": tg + T0,
        "throttle_frac": 0.4 + 0 * tg, "gps_speed_kn": 19.4 + 0 * tg})
    with open(os.path.join(d, "sync.json"), "w", encoding="utf-8") as f:
        json.dump({"clip_t0_logger_s": T0, "ok": True, "checks": {}}, f)
    run = os.path.join(d, "run")
    os.makedirs(run)
    tm = np.arange(-1, 4.0, 0.01)
    # The game frame: the car drives along -y with heading -90 deg. Left of -y is +x.
    write_csv(os.path.join(run, "playback-w0010.00.csv"), {
        "t_s": tm, "x_m": 3 + drift_mps * np.maximum(tm, 0), "y_m": -10 * tm, "heading_rad": -math.pi / 2 + 0 * tm,
        "speed_mps": 10 + 0 * tm, "vy_mps": drift_mps + 0 * tm, "yaw_rate_radps": 0 * tm, "handwheel_deg": 4 + 0 * tm,
        "motor_torque_nm": 70 + 0 * tm, "motor_rpm": 1650 + 0 * tm, "throttle": 0.3 + 0 * tm, "brake": 0 * tm})
    return run


class BuildTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR"))
        self.d = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def run_build(self, runs, **kw):
        out = os.path.join(self.d, "viewer")
        summary = build.build(self.d, os.path.join(self.d, "day.csv"), build.clip_t0(os.path.join(self.d, "sync.json")),
                              runs, out, **kw)
        with open(os.path.join(out, "data", "w0010.00.json"), encoding="utf-8") as f:
            return out, summary, json.load(f)

    def test_model_path_starts_at_the_car_and_follows_it(self):
        run = make_drive(self.d)
        out, summary, w = self.run_build([("m", run)])
        self.assertEqual(w["schema"], build.SCHEMA)
        self.assertEqual(w["events_s"], [2.0])
        m = w["models"][0]
        self.assertEqual(m["path_source"], "game position")
        self.assertAlmostEqual(w["start_pose"]["heading"], 0.0, places=2)      # east
        self.assertAlmostEqual(m["heading_deg"][0], 0.0, places=0)
        for s in ("1", "2", "3"):
            self.assertLess(summary["w0010.00"]["m"][s], 0.15)
        self.assertAlmostEqual(m["x"][50], 20.0, delta=0.2)                    # 2 s at 10 m/s, east
        self.assertAlmostEqual(m["brake_psi"][0], 0)
        self.assertAlmostEqual(m["throttle_pct"][0], 30)
        self.assertAlmostEqual(m["rear_slip"][0], 1650 * 2 * math.pi / 60 / 3.31 * 0.2045 / 10 - 1, places=3)
        real = w["real"]
        self.assertAlmostEqual(real["t"][0], -1.0)
        self.assertAlmostEqual(real["steer_deg"][30], 5)
        self.assertAlmostEqual(real["throttle_pct"][30], 40)
        self.assertFalse(w["videos"]["real"]["exists"])
        self.assertEqual(w["videos"]["real"]["t0_s"], -1.0)
        with open(os.path.join(out, "data", "replay_data.js"), encoding="utf-8") as f:
            js = f.read()
        self.assertTrue(js.startswith("window.REPLAY_DATA = {"))
        self.assertEqual(json.loads(js[len("window.REPLAY_DATA = "):].rstrip().rstrip(";"))["w0010.00"]["name"], "w0010.00")

    def test_a_sliding_model_leaves_the_path(self):
        run = make_drive(self.d, drift_mps=0.5)        # slides left at 0.5 m/s
        _, summary, w = self.run_build([("m", run)])
        np.testing.assert_allclose([summary["w0010.00"]["m"][s] for s in ("1", "2", "3")], [0.5, 1.0, 1.5], atol=0.15)
        self.assertAlmostEqual(w["models"][0]["leaves_1m_s"], 2.0, delta=0.15)
        self.assertAlmostEqual(w["models"][0]["y"][50], 1.0, delta=0.15)     # left of east is north
        self.assertLess(w["models"][0]["sideslip_deg"][10], -2)

    def test_the_model_antenna_starts_on_the_gps_and_the_heading_uses_the_gps_sideslip(self):
        run = make_drive(self.d)
        with open(os.path.join(self.d, "windows.json"), encoding="utf-8") as f:
            meta = json.load(f)
        meta["sensors_from_ref_node_m"] = {"gps": [-0.1, 0.11], "speed": [-0.092, 0.035]}
        with open(os.path.join(self.d, "windows.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f)
        # The ref node's sideslip is 5 deg, but the GPS point's course is the heading: its sideslip is 0.
        t = np.arange(0, 30, 0.01)
        write_csv(os.path.join(self.d, "reference.csv"), {
            "t_s": t, "speed_mps": 10 + 0 * t, "yaw_rate_radps": 0 * t, "sideslip_deg": 5 + 0 * t,
            "rear_slip": 0.1 + 0 * t, "sideslip_gps_deg": 0 * t})
        _, summary, w = self.run_build([("m", run)])
        m = w["models"][0]
        self.assertAlmostEqual(w["start_pose"]["heading"], 0.0, places=2)
        self.assertAlmostEqual(m["x"][0], w["start_pose"]["x"], places=2)
        self.assertAlmostEqual(m["y"][0], w["start_pose"]["y"], places=2)
        self.assertIn("GPS point -0.1 m forward and 0.11 m left", m["path_source"])
        self.assertLess(summary["w0010.00"]["m"]["3"], 0.15)
        self.assertAlmostEqual(w["real"]["sideslip_deg"][30], 5.0)
        # A GPS point from the command line wins over windows.json.
        _, _, w = self.run_build([("m", run)], antenna=(0.88, 0.17))
        self.assertIn("GPS point 0.88 m forward and 0.17 m left", w["models"][0]["path_source"])

    def test_a_failed_sync_is_refused(self):
        make_drive(self.d)
        path = os.path.join(self.d, "sync.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"clip_t0_logger_s": T0, "ok": False, "checks": {"yaw_corr": [0.5, False]}}, f)
        with self.assertRaises(SyncFailed):
            build.clip_t0(path)
        self.assertEqual(build.clip_t0(path, T0 + 1), T0 + 1)          # --clip-t0 still works

    def test_an_unknown_start_sideslip_is_null_in_strict_json(self):
        # Under 6 m/s the measured sideslip is NaN. A bare NaN is not JSON, and the viewer's JSON.parse fails on it.
        run = make_drive(self.d)
        t = np.arange(0, 30, 0.01)
        write_csv(os.path.join(self.d, "reference.csv"), {
            "t_s": t, "speed_mps": 10 + 0 * t, "yaw_rate_radps": 0 * t, "sideslip_deg": np.nan + 0 * t,
            "rear_slip": 0.1 + 0 * t})
        out, _, _ = self.run_build([("m", run)])

        def no_nan(token):
            raise ValueError(f"{token} is not JSON")

        with open(os.path.join(out, "data", "w0010.00.json"), encoding="utf-8") as f:
            w = json.load(f, parse_constant=no_nan)
        self.assertIsNone(w["start_pose"]["sideslip_deg"])

    def test_a_stop_inside_the_window_keeps_its_sideslip_unknown(self):
        # The sideslip is unknown from 9 s to 12 s (a stop). It must not be filled in across the stop.
        run = make_drive(self.d)
        t = np.arange(0, 30, 0.01)
        write_csv(os.path.join(self.d, "reference.csv"), {
            "t_s": t, "speed_mps": 10 + 0 * t, "yaw_rate_radps": 0 * t,
            "sideslip_deg": np.where((t > 9) & (t < 12), np.nan, 5.0), "rear_slip": 0.1 + 0 * t})
        _, _, w = self.run_build([("m", run)])
        self.assertIsNone(w["start_pose"]["sideslip_deg"])            # the window starts at 10 s
        real = w["real"]
        unknown = [s for tt, s in zip(real["t"], real["sideslip_deg"], strict=True) if 0.5 < tt < 1.5]
        known = [s for tt, s in zip(real["t"], real["sideslip_deg"], strict=True) if 2.5 < tt < 3.5]
        self.assertTrue(unknown and all(s is None for s in unknown))
        self.assertTrue(known and all(s == 5.0 for s in known))

    def test_dead_reckoning_without_game_position(self):
        run = make_drive(self.d)
        p = os.path.join(run, "playback-w0010.00.csv")
        with open(p, encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        write_csv(p, {k: [r[k] for r in rows] for k in rows[0] if k not in ("x_m", "y_m", "heading_rad")})
        _, summary, w = self.run_build([("m", run)])
        self.assertEqual(w["models"][0]["path_source"], "dead reckoning")
        self.assertLess(summary["w0010.00"]["m"]["3"], 0.15)

    def test_missing_runs_videos_and_cones(self):
        run = make_drive(self.d)
        course = os.path.join(self.d, "course.yaml")
        lat_start, lon_start = LAT0, LON0 + 100 / M_PER_DEG_LON
        with open(course, "w", encoding="utf-8") as f:
            f.write(f"lhr_georeference:\n  origin_lat_deg: {lat_start}\n  origin_lon_deg: {lon_start}\n"
                    "  x_axis_bearing_deg: 90\ncones_left:\n- [10, 0]\ncones_right:\n- [0, -2]\n")
        os.makedirs(os.path.join(self.d, "viewer", "video"))
        open(os.path.join(self.d, "viewer", "video", "w0010.00.real.mp4"), "wb").close()
        _, summary, w = self.run_build([("m", run), ("none", os.path.join(self.d, "nowhere"))], course_yaml=course)
        self.assertEqual([m["name"] for m in w["models"]], ["m"])
        self.assertTrue(w["videos"]["real"]["exists"])
        self.assertFalse(w["videos"]["game"]["exists"])
        np.testing.assert_allclose(w["cones"]["left"], [[10, 0]], atol=0.05)
        np.testing.assert_allclose(w["cones"]["right"], [[0, -2]], atol=0.05)

    def test_a_game_capture_run_goes_through_its_map_not_onto_the_start_pose(self):
        # The capture put the real path down 1 m to the right of where the model drove: the model drives 1 m north
        # of the car. Its JSON keeps that map, so the viewer shows the 1 m. A move onto the start pose would hide it.
        run = make_drive(self.d)
        lat_w, lon_w = LAT0, LON0 + 100 / M_PER_DEG_LON          # the car's GPS position at the window start
        geo = {"origin_lat_deg": LAT0 + 0.0003, "origin_lon_deg": LON0 + 0.0002, "x_axis_bearing_deg": 90.0}
        place = {"x": 5.0, "y": -3.0, "yaw": math.pi / 2}
        tm = np.arange(-1, 4.0, 0.01)
        lat, lon = build.paths.latlon(10 * tm, 1.0 + 0 * tm, lat_w, lon_w)
        cx, cy = build.paths.enu(lat, lon, geo["origin_lat_deg"], geo["origin_lon_deg"])   # bearing 90: x east
        c, s = math.cos(place["yaw"]), math.sin(place["yaw"])
        rows = {"t_s": tm, "x_m": place["x"] + c * cx - s * cy, "y_m": place["y"] + s * cx + c * cy,
                "heading_rad": place["yaw"] + 0 * tm, "speed_mps": 10 + 0 * tm, "vy_mps": 0 * tm,
                "yaw_rate_radps": 0 * tm, "handwheel_deg": 4 + 0 * tm, "motor_torque_nm": 70 + 0 * tm,
                "motor_rpm": 1650 + 0 * tm, "throttle": 0.3 + 0 * tm, "brake": 0 * tm}
        write_csv(os.path.join(run, "playback-w0010.00.csv"), rows)
        with open(os.path.join(run, "playback-w0010.00.json"), "w", encoding="utf-8") as f:
            json.dump({"lhr_level_map": {"georeference": geo, "placement": place}}, f)
        _, summary, w = self.run_build([("m", run)])
        m = w["models"][0]
        self.assertIn("capture", m["path_source"])
        np.testing.assert_allclose(m["y"][:300], 1.0, atol=0.02)
        np.testing.assert_allclose(m["x"][50], 20.0, atol=0.05)
        np.testing.assert_allclose(m["heading_deg"][:300], 0.0, atol=0.1)
        np.testing.assert_allclose([summary["w0010.00"]["m"][s] for s in ("1", "2", "3")], [1.0] * 3, atol=0.05)
        os.remove(os.path.join(run, "playback-w0010.00.json"))
        _, summary, _ = self.run_build([("m", run)])
        self.assertLess(summary["w0010.00"]["m"]["3"], 0.05)

    def test_game_tag_names_the_game_video_and_one_run_titles_its_pane(self):
        run = make_drive(self.d)
        os.makedirs(os.path.join(self.d, "viewer", "video"))
        open(os.path.join(self.d, "viewer", "video", "w0010.00.game.r14_cold.mp4"), "wb").close()
        _, _, w = self.run_build([("m", run)], labels={"m": "Drive day, cold start"}, game_tag="r14_cold")
        self.assertEqual(w["videos"]["game"]["path"], "video/w0010.00.game.r14_cold.mp4")
        self.assertTrue(w["videos"]["game"]["exists"])
        self.assertEqual(w["videos"]["game"]["variant"], "Drive day, cold start")
        _, _, w = self.run_build([("m", run), ("n", run)])
        self.assertEqual(w["videos"]["game"]["path"], "video/w0010.00.game.mp4")
        self.assertNotIn("variant", w["videos"]["game"])

    def test_every_window_has_the_fields_that_the_page_checks(self):
        # The page refuses a dropped window without these fields (validWindow in viewer.html). The builder's own
        # windows must pass that check, or a dropped data/<window>.json would be refused.
        _, _, w = self.run_build([("m", make_drive(self.d))])
        self.assertIsInstance(w["name"], str)
        for k in ("start_clip_s", "end_clip_s", "lead_s"):
            self.assertTrue(math.isfinite(w[k]), k)
        self.assertTrue(all(math.isfinite(e) for e in w["events_s"]))
        self.assertIsInstance(w["start_pose"], dict)
        for part, keys in (("real", ("t", "x", "y")), ("context", ("x", "y"))):
            for k in keys:
                self.assertIsInstance(w[part][k], list, f"{part}.{k}")
        for m in w["models"]:
            self.assertIsInstance(m["name"], str)
            for k in ("t", "x", "y"):
                self.assertIsInstance(m[k], list, k)
        with open(build.VIEWER, encoding="utf-8") as f:
            page = f.read()
        self.assertIn("if (!validWindow(w))", page)

    def test_viewer_page_is_self_contained(self):
        with open(build.VIEWER, encoding="utf-8") as f:
            page = f.read()
        self.assertIsNone(re.search(r"(src|href)\s*=\s*[\"']?https?:", page))
        self.assertNotIn("import(", page)
        self.assertIn('src="data/replay_data.js"', page)


if __name__ == "__main__":
    unittest.main()
