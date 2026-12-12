"""Renderer smoke test: every panel type on a blank frame, from synthetic data. No video needed."""

import csv
import os
import tempfile
import unittest

import numpy as np

from orion_steering import steering
from overlay_video import config, render

T0 = 1796750894.5


def write_inputs(d):
    t = np.arange(0, 60, 0.05)
    col = 60 * np.sin(2 * np.pi * 0.2 * t)                          # column deg, + = left
    theta = steering.ORION_THETA0_DEG + col * steering.SENSOR_TURN_DEG / 360
    raw = steering.logged_from_theta(theta)
    raw[::37] = steering.CLAMP_LOGGED
    lat = 30.139 + 1e-4 * np.sin(0.1 * t)
    lon = -97.634 + 1e-4 * np.cos(0.1 * t)
    with open(os.path.join(d, "day.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time_ms", "steer_col_angle", "gps_speed_kn", "lat", "lon", "throttle_frac",
                    "brake_front_psi", "brake_rear_psi", "motor_torque_nm"])
        for i in range(len(t)):
            w.writerow([f"{(t[i] + T0) * 1000:.0f}", f"{raw[i]:.3f}", 20, f"{lat[i]:.9f}", f"{lon[i]:.9f}",
                        0.5, 100, 113, 40])
    tg = np.arange(0, 60, 0.005)
    np.savez(os.path.join(d, "gopro.npz"), GPS5_t=t[::2], GPS5=np.c_[lat[::2], lon[::2], 0 * t[::2], 0 * t[::2] + 10, 0 * t[::2] + 10],
             GYRO_t=tg, GYRO=np.c_[0 * tg, 0 * tg, 0.3 * np.sin(tg)], ACCL_t=tg, ACCL=np.c_[0 * tg, 0 * tg, 9.81 + 0 * tg],
             IORI_t=(np.arange(3600) + 0.5) / 60, IORI=np.tile([np.cos(np.radians(5)), 0, np.sin(np.radians(5)), 0], (3600, 1)))
    return t, col


def cfg_for(d):
    return config.check({
        "video": {"path": "none.mp4", "start_s": 20, "duration_s": 10, "size": [1280, 720]},
        "inputs": {"telemetry_csv": "day.csv", "gopro_npz": "gopro.npz", "clip_t0_logger_s": T0},
        "clock": {"utc_offset_h": -6, "label": "CST"},
        "steering": {"yaw_model": {"ratio": 4.7, "understeer_deg_per_g": 2.0, "lag_s": 0.05}},
        "panels": [
            {"type": "strip", "pos": [10, 10], "size": [600, 330], "title": "steer", "rows": [
                {"height": 150, "range": [-135, 135], "ref_lines": [{"value": 131.07, "label": "wrap"}], "series": [
                    {"channel": "steer_col_angle", "style": "dots", "x_where": "steer_clamp", "label": "raw"},
                    {"channel": "steer_yaw_model_deg", "label": "model"},
                    {"channel": "steer_column_deg", "width": 3, "label": "unwrapped"}]},
                {"height": 60, "range": [0, 100], "label": "throttle %",
                 "series": [{"channel": "throttle_pct", "style": "fill", "color": "#0aac23"}]}]},
            {"type": "map", "pos": [-10, 10], "size": [400, 240], "title": "GPS",
             "tracks": [{"source": "telemetry"}, {"source": "gopro", "color": "#f47230"}]},
            {"type": "bars", "pos": [10, -200], "size": [380, 150],
             "bars": [{"channel": "throttle_pct", "range": [0, 100], "format": "{:4.0f} %"}],
             "readouts": [{"label": "Torque", "channel": "motor_torque_nm", "format": "{:+5.0f} Nm"}]},
            {"type": "text", "pos": [10, -10], "size": [380, 40],
             "lines": [{"text": "{clock:%H:%M:%S}.{clock_ds} {clock_label} {speed_kmh:.1f} {steer_logged}"}]},
            {"type": "wheel", "pos": [-10, -10], "size": [300, 380]},
        ]}, base=d)


class RenderTest(unittest.TestCase):
    def test_every_panel_draws_and_steering_is_decoded(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            t, col = write_inputs(d)
            r = render.Renderer(cfg_for(d))
            frame = np.zeros((720, 1280, 3), np.uint8)
            r.compose(frame, 25.0)
            for p in r.cfg["panels"]:
                x, y = p["xy"]
                w, h = p["size"]
                self.assertGreater(frame[y:y + h, x:x + w].max(), 100, p["type"])
            self.assertAlmostEqual(r.value("steer_column_deg", 25.0), float(np.interp(25.0, t, col)), delta=0.5)
            self.assertAlmostEqual(r.value("throttle_pct", 25.0), 50.0)
            self.assertTrue(np.isnan(r.value("steer_column_deg", 100.0)))     # outside the data
            f = r.fields(25.0)
            self.assertEqual(f["clock"].hour, 11)                              # 17:28 UTC is 11:28 CST
            self.assertIn("steer_logged", f)

    def test_undo_stabilization_moves_the_view(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            write_inputs(d)
            cfg = cfg_for(d)
            frame = np.zeros((720, 1280, 3), np.uint8)
            frame[:, 700:] = 255                         # the right part of the stabilized frame is white
            self.assertIs(render.Renderer(cfg).unstabilize(frame, 25.0), frame)
            cfg["video"].update(stabilization="undo", focal_px=1468, source_width=2560)
            out = render.Renderer(cfg).unstabilize(frame, 25.0)
            # IORI turns the image 10 deg left, so the car-fixed view moves the content left by f * tan(10 deg).
            edge = 700 - 734 * np.tan(np.radians(10))
            row = out[360, :, 0]
            self.assertLess(row[int(edge) - 3], 50)
            self.assertGreater(row[int(edge) + 3], 200)

    def test_unknown_channel_names_the_known_ones(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            write_inputs(d)
            r = render.Renderer(cfg_for(d))
            with self.assertRaises(KeyError) as e:
                r.series("brake_pressure")
            self.assertIn("brake_front_psi", str(e.exception))


if __name__ == "__main__":
    unittest.main()
