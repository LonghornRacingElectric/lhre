"""Renderer smoke test: every panel type on a blank frame, from synthetic data. No video needed."""

import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np
from PIL import Image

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


def write_sync(d, ok=True, yaw_sign=1.0):
    path = os.path.join(d, f"sync_{ok}_{yaw_sign}.json")
    with open(path, "w") as f:
        json.dump({"clip_t0_logger_s": T0, "yaw_sign": yaw_sign, "ok": ok,
                   "checks": {"speed_corr": [0.99, True], "gps_track_rms_m": [48.6, ok]}}, f)
    return path


def cfg_for(d, sync_json=None, yaw_model=None):
    t0 = {"sync_json": sync_json} if sync_json else {"clip_t0_logger_s": T0}
    return config.check({
        "video": {"path": "none.mp4", "start_s": 20, "duration_s": 10, "size": [1280, 720]},
        "inputs": {"telemetry_csv": "day.csv", "gopro_npz": "gopro.npz", **t0},
        "clock": {"utc_offset_h": -6, "label": "CST"},
        "steering": {"yaw_model": yaw_model or {"ratio": 4.7, "understeer_deg_per_g": 2.0, "lag_s": 0.05}},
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


def stand_ins_encoder():
    """A Python stand-in for the ffmpeg encoder: it copies the frames to the master."""
    def enc_cmd(path, *a, **k):
        return [sys.executable, "-c", f"import shutil, sys; shutil.copyfileobj(sys.stdin.buffer, open({path!r}, 'wb'))"]

    return mock.patch.object(render.encode, "master_cmd", enc_cmd)


def stand_ins(r, frames=3, decoder_exit=0):
    """Python stand-ins for ffmpeg: a decoder with black frames, and an encoder that copies to the master."""
    w, h = r.cfg["video"]["size"]
    r.decode_cmd = lambda start, dur: [sys.executable, "-c", "import sys; sys.stdout.buffer.write(bytes("
                                       f"{w * h * 3 * frames})); sys.exit({decoder_exit})"]
    return stand_ins_encoder()


class RenderTest(unittest.TestCase):
    def setUp(self):
        # No host fonts: every panel uses Pillow's own font, so the test reads the same inputs on every machine.
        for name, value in (("FONT_DIRS", ()), ("FONT_FILES", {k: () for k in render.FONT_FILES})):
            patcher = mock.patch.object(render, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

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

    def test_undo_goes_through_preview_and_render_at_each_frame_time(self):
        # IORI is level until clip time 20.05 s and then turned 10 deg. Each frame must be turned back by the
        # IORI sample of its own time, and the panels must be drawn on the turned-back frame.
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            write_inputs(d)
            npz = os.path.join(d, "gopro.npz")
            gp = dict(np.load(npz))
            turned = np.array([np.cos(np.radians(5)), 0, np.sin(np.radians(5)), 0])
            gp["IORI"] = np.where((gp["IORI_t"] >= 20.05)[:, None], turned, np.array([1.0, 0, 0, 0]))
            np.savez(npz, **gp)
            cfg = cfg_for(d)
            cfg["video"].update(stabilization="undo", focal_px=1468, source_width=2560)
            cfg["outputs"] = {"full": {"path": os.path.join(d, "full.mp4")}}
            r = render.Renderer(cfg)
            w, h = cfg["video"]["size"]
            moved = int(700 - 734 * np.tan(np.radians(10)))

            def edge(fr):                                # first white column in a row with no panel
                return int(np.argmax(fr[360, :, 0] > 128))

            seen = []
            compose = r.compose
            r.compose = lambda fr, T: seen.append((T, edge(fr))) or compose(fr, T)
            frame = np.zeros((h, w, 3), np.uint8)
            frame[:, 700:] = 255
            png = os.path.join(d, "frame.png")
            with mock.patch.object(render.subprocess, "run",
                                   return_value=subprocess.CompletedProcess([], 0, frame.tobytes())):
                r.preview(25.0, png)
            self.assertAlmostEqual(seen[-1][1], moved, delta=3)
            with Image.open(png) as im:
                self.assertAlmostEqual(edge(np.asarray(im.convert("RGB"))), moved, delta=3)

            # Three frames at 20.000, 20.033 and 20.067 s: the third is after the turn.
            seen.clear()
            row = "bytes(700 * 3) + bytes([255]) * (580 * 3)"
            r.decode_cmd = lambda start, dur: [sys.executable, "-c",
                                               f"import sys; sys.stdout.buffer.write(({row}) * {h} * 3)"]
            with stand_ins_encoder():
                r.run(log=lambda *a: None)
            self.assertEqual([round(t, 3) for t, _ in seen], [20.0, 20.033, 20.067])
            self.assertEqual([e for _, e in seen][:2], [700, 700])
            self.assertAlmostEqual(seen[2][1], moved, delta=3)

    def test_undo_needs_an_iori_stream(self):
        # A gopro.npz from before IORI was kept: keep mode still renders it, undo mode says what to run.
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            write_inputs(d)
            npz = os.path.join(d, "gopro.npz")
            gp = {k: v for k, v in np.load(npz).items() if not k.startswith("IORI")}
            np.savez(npz, **gp)
            render.Renderer(cfg_for(d))
            cfg = cfg_for(d)
            cfg["video"].update(stabilization="undo", focal_px=1468, source_width=2560)
            with self.assertRaises(config.ConfigError) as e:
                render.Renderer(cfg)
            self.assertIn("no IORI", str(e.exception))

    def test_unknown_channel_names_the_known_ones(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            write_inputs(d)
            r = render.Renderer(cfg_for(d))
            with self.assertRaises(KeyError) as e:
                r.series("brake_pressure")
            self.assertIn("brake_front_psi", str(e.exception))

    def test_failed_sync_is_refused(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            write_inputs(d)
            with self.assertRaises(config.ConfigError) as e:
                render.Renderer(cfg_for(d, write_sync(d, ok=False)))
            self.assertIn("gps_track_rms_m", str(e.exception))
            self.assertIn("clip_t0_logger_s", str(e.exception))

    def test_yaw_model_takes_the_gyro_sign_from_the_sync(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            write_inputs(d)
            plus = render.Renderer(cfg_for(d, write_sync(d))).series("steer_yaw_model_deg")
            minus = render.Renderer(cfg_for(d, write_sync(d, yaw_sign=-1.0))).series("steer_yaw_model_deg")
            ok = np.isfinite(plus)
            self.assertGreater(np.abs(plus[ok]).max(), 10)
            np.testing.assert_allclose(minus[ok], -plus[ok])
            # A sign in the config wins over the sync.
            ym = {"ratio": 4.7, "understeer_deg_per_g": 2.0, "lag_s": 0.05, "sign": 1.0}
            kept = render.Renderer(cfg_for(d, write_sync(d, yaw_sign=-1.0), ym)).series("steer_yaw_model_deg")
            np.testing.assert_allclose(kept[ok], plus[ok])

    def test_map_leaves_out_gopro_gps_before_lock(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            write_inputs(d)
            gp = dict(np.load(os.path.join(d, "gopro.npz")))
            # Before lock the camera holds an old position, here about 1 km north.
            gp["GPS5"][:100, 0] += 0.01
            gp["GPSF_t"] = np.arange(0.5, 60, 1.0)
            gp["GPSF"] = np.where(gp["GPSF_t"] < 10, 0, 3)[:, None]
            np.savez(os.path.join(d, "gopro.npz"), **gp)
            cfg = cfg_for(d)
            cfg["video"]["start_s"] = 0
            r = render.Renderer(cfg)
            _, _, tracks = r._map_base(next(p for p in r.cfg["panels"] if p["type"] == "map"))
            t, x, y = tracks["gopro"]
            self.assertGreater(t.min(), 10.0)
            self.assertLess(np.hypot(x, y).max(), 50.0)      # the held position would set the map scale

    def test_a_failed_render_stops_both_processes_and_removes_the_master(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            write_inputs(d)
            cfg = cfg_for(d)
            cfg["outputs"] = {"full": {"path": os.path.join(d, "out", "full.mp4")}}
            r = render.Renderer(cfg)
            made = []
            real_popen = subprocess.Popen

            def popen(*a, **k):
                made.append(real_popen(*a, **k))
                return made[-1]

            def compose(frame, T):
                raise RuntimeError("a panel failed")

            r.compose = compose
            with stand_ins(r), mock.patch.object(render.subprocess, "Popen", popen), self.assertRaises(RuntimeError):
                r.run(log=lambda *a: None)
            self.assertEqual(len(made), 2)
            self.assertTrue(all(p.returncode is not None for p in made))      # both stopped and reaped
            self.assertFalse(os.path.exists(cfg["outputs"]["full"]["path"]))

            # A decoder that dies after 2 frames: the encoder finishes a short master, which must not stay.
            del r.compose
            with stand_ins(r, frames=2, decoder_exit=1), self.assertRaises(RuntimeError) as e:
                r.run(log=lambda *a: None)
            self.assertIn("decoder exit 1", str(e.exception))
            self.assertFalse(os.path.exists(cfg["outputs"]["full"]["path"]))

    def test_an_encoder_that_does_not_start_stops_the_decoder(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            write_inputs(d)
            cfg = cfg_for(d)
            cfg["outputs"] = {"full": {"path": os.path.join(d, "full.mp4")}}
            r = render.Renderer(cfg)
            made = []
            real_popen = subprocess.Popen

            def popen(*a, **k):
                if made:
                    raise FileNotFoundError("ffmpeg")
                made.append(real_popen(*a, **k))
                return made[-1]

            self.addCleanup(lambda: [p.kill() or p.wait() for p in made if p.returncode is None])
            with stand_ins(r, frames=1000), mock.patch.object(render.subprocess, "Popen", popen), \
                    self.assertRaises(FileNotFoundError):
                r.run(log=lambda *a: None)
            self.assertIsNotNone(made[0].returncode)                          # the decoder is stopped

    def test_ctrl_c_while_waiting_removes_the_master(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            write_inputs(d)
            cfg = cfg_for(d)
            cfg["outputs"] = {"full": {"path": os.path.join(d, "full.mp4")}}
            r = render.Renderer(cfg)
            r.compose = lambda frame, T: frame
            made = []
            real_popen = subprocess.Popen

            def popen(*a, **k):
                p = real_popen(*a, **k)
                made.append(p)
                if len(made) == 2:                     # the encoder: Ctrl-C during its first wait
                    real_wait, calls = p.wait, []

                    def wait(*aa, **kk):
                        if not calls:
                            calls.append(1)
                            raise KeyboardInterrupt
                        return real_wait(*aa, **kk)

                    p.wait = wait
                return p

            with stand_ins(r), mock.patch.object(render.subprocess, "Popen", popen), \
                    self.assertRaises(KeyboardInterrupt):
                r.run(log=lambda *a: None)
            self.assertTrue(all(p.returncode is not None for p in made))
            self.assertFalse(os.path.exists(cfg["outputs"]["full"]["path"]))

    def test_the_small_output_folder_is_made_before_the_render(self):
        # A bad small path must fail before minutes of full render, not after.
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            write_inputs(d)
            cfg = cfg_for(d)
            cfg["outputs"] = {"full": {"path": os.path.join(d, "out", "full.mp4")},
                              "small": {"path": os.path.join(d, "share", "small.mp4")}}
            r = render.Renderer(cfg)
            with stand_ins(r, frames=0, decoder_exit=1), self.assertRaises(RuntimeError):
                r.run(log=lambda *a: None)
            self.assertTrue(os.path.isdir(os.path.join(d, "share")))

    def test_a_map_with_no_position_still_draws(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            write_inputs(d)
            r = render.Renderer(cfg_for(d))
            p = next(p for p in r.cfg["panels"] if p["type"] == "map")
            r.tel["lat"][:] = np.nan
            r.tel["lon"][:] = np.nan
            # The export has no position: the GoPro track sets the origin.
            _, _, tracks = r._map_base(p)
            self.assertEqual(len(tracks["telemetry"][0]), 0)
            self.assertGreater(len(tracks["gopro"][0]), 100)
            self.assertTrue(np.isfinite(tracks["gopro"][1]).all())
            # No position from either source: a panel with a note, not an error.
            r.gp = None
            im = r._map_base(p)[0]
            self.assertEqual(im.size, tuple(p["size"]))
            r._maps.clear()
            self.assertEqual(r.map(p, 25.0).size, tuple(p["size"]))

    def test_preview_composes_one_frame(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            write_inputs(d)
            r = render.Renderer(cfg_for(d))
            w, h = r.cfg["video"]["size"]
            png = os.path.join(d, "frame.png")
            done = subprocess.CompletedProcess([], 0, stdout=bytes(w * h * 3))
            with mock.patch.object(render.subprocess, "run", return_value=done) as run:
                r.preview(25.0, png)
            self.assertEqual(run.call_args[0][0][run.call_args[0][0].index("-ss") + 1], "25.000")
            with Image.open(png) as im:
                frame = np.asarray(im.convert("RGB"))
            self.assertEqual(frame.shape, (h, w, 3))
            x, y = r.cfg["panels"][0]["xy"]
            self.assertGreater(frame[y:y + 100, x:x + 300].max(), 100)        # a panel on the black frame

            # A clip time after the end of the clip gives no bytes. Say so, and write no file.
            os.remove(png)
            with mock.patch.object(render.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, b"")), \
                    self.assertRaises(RuntimeError) as e:
                r.preview(9999.0, png)
            self.assertIn("none.mp4", str(e.exception))
            failed = subprocess.CalledProcessError(1, ["ffmpeg"])
            with mock.patch.object(render.subprocess, "run", side_effect=failed), \
                    self.assertRaises(subprocess.CalledProcessError):
                r.preview(25.0, png)
            self.assertFalse(os.path.exists(png))

if __name__ == "__main__":
    unittest.main()
