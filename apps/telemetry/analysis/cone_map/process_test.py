"""The GoPro track, the parked checks and the sync check of process.py. No video needed."""

import contextlib
import io
import json
import math
import os
import tempfile
import unittest
from unittest import mock

import numpy as np

from cone_map import process


def gopro(locked_from_s=10.0):
    """60 s at 10 Hz: parked, then driving at 5 m/s east. Before lock the GoPro holds an old position."""
    t = np.arange(0, 60, 0.1)
    v = np.where(t < 30, 0.0, 5.0)
    e = np.cumsum(v) * 0.1
    lat = np.full(len(t), 30.139)
    lon = -97.634 + np.degrees(e / (6378137.0 * np.cos(np.radians(30.139))))
    held = t < locked_from_s
    lat[held], lon[held] = 30.140, -97.630
    ft = np.arange(0.5, 60, 1.0)
    tg = np.arange(0, 60, 0.005)
    return {"GPS5_t": t, "GPS5": np.c_[lat, lon, 0 * t, v, v], "GPSF_t": ft,
            "GPSF": np.where(ft < locked_from_s, 0, 3)[:, None],
            "IORI_t": tg, "IORI": np.tile([1.0, 0, 0, 0], (len(tg), 1)),
            "GRAV_t": tg, "GRAV": np.tile([0, 0, 1.0], (len(tg), 1))}


class GoProGpsTest(unittest.TestCase):
    def test_track_leaves_out_gps_before_lock(self):
        t, e, n = process.car_track(None, 0.0, (30.139, -97.634), gopro(), gopro_lag_s=0.0)
        self.assertGreater(t.min(), 10.0)
        self.assertLess(np.abs(n).max(), 1.0)              # the held position is 111 m north

    def test_speed_before_lock_is_not_parked(self):
        gp = gopro(locked_from_s=20.0)
        v = process.gps5_speed(gp, np.array([5.0, 25.0, 40.0]))
        self.assertTrue(np.isnan(v[0]))
        np.testing.assert_allclose(v[1:], [0.0, 5.0])
        # Without lock before 15 s, the parked frame comes from after lock (20 s to 30 s).
        self.assertGreater(process.parked_time(gp, 15.0), 20.0)


class ParkedTest(unittest.TestCase):
    def test_the_reference_is_the_last_parked_moment_before_the_window(self):
        # Locked from 2 s. Parked from 2 s to 30 s, but the camera tilts 1 deg (IORI) from 12 s to 18 s: not a
        # steady view. Parked again from 45 s to 50 s, after the window start.
        gp = gopro(locked_from_s=2.0)
        t = gp["IORI_t"]
        tilt = (t > 12) & (t < 18)
        gp["IORI"][tilt] = [np.cos(np.radians(0.5)), np.sin(np.radians(0.5)), 0, 0]
        v = np.where((gp["GPS5_t"] >= 45) & (gp["GPS5_t"] < 50), 0.0, gp["GPS5"][:, 3])
        gp["GPS5"][:, 3] = gp["GPS5"][:, 4] = v
        got = process.parked_time(gp, 15.0)
        self.assertLess(got, 12.0)                          # before the window, and not in the tilted span
        self.assertGreater(got, 10.0)                       # the last such moment, not the first
        self.assertGreater(process.parked_time(gp, 40.0), 18.0)
        self.assertLess(process.parked_time(gp, 40.0), 30.0)

    def test_up_is_the_unit_median_of_gravity_while_parked(self):
        gp = gopro(locked_from_s=2.0)
        rng = np.random.default_rng(0)
        parked = gp["GRAV_t"] < 30
        g = np.tile([0.0, 0.6, 0.8], (len(gp["GRAV_t"]), 1)) * 9.81 + rng.normal(0, 0.05, (len(gp["GRAV_t"]), 3))
        g[~parked] = [3.0, 0.0, 9.3]                         # driving: another direction, which must not count
        g[np.flatnonzero(parked)[::50]] = [0.0, 0.0, 30.0]  # outliers while parked
        gp["GRAV"] = g
        np.testing.assert_allclose(process.parked_up(gp), [0.0, 0.6, 0.8], atol=0.01)


class NoLockTest(unittest.TestCase):
    def test_a_clip_without_lock_asks_for_up_and_ref_time(self):
        gp = gopro(locked_from_s=100.0)                  # no GPS lock in the whole clip
        self.assertTrue(np.isnan(process.gps5_speed(gp, np.array([1.0, 30.0]))).all())
        with self.assertRaises(ValueError) as e:
            process.parked_up(gp)
        self.assertIn("--up", str(e.exception))
        with self.assertRaises(ValueError) as e:
            process.parked_time(gp, 20.0)
        self.assertIn("--ref-time", str(e.exception))


class FramesTest(unittest.TestCase):
    def test_the_seek_keeps_the_first_frame(self):
        # Frame n is at n / FPS. The seek must land after frame n0 - 1 and before
        # frame n0, so that ffmpeg starts at n0 for every start time.
        for start in np.arange(100.0, 101.0, 0.0037):
            n0, cmd = process.frames_cmd("clip.mp4", start, start + 1, 3, (64, 36))
            ss = float(cmd[cmd.index("-ss") + 1])
            self.assertGreaterEqual(n0 / process.FPS, start - 1e-6)
            self.assertLess(ss, n0 / process.FPS, start)
            self.assertGreater(ss, (n0 - 1) / process.FPS, start)


class FakePopen:
    """A stand-in for the ffmpeg decoder: `frames` frames of 2 x 2 px, then exit `code`."""

    def __init__(self, frames, code):
        self.stdout = io.BytesIO(bytes(range(12)) * frames)
        self.code, self.killed, self.waited = code, False, False

    def kill(self):
        self.killed = True

    def wait(self):
        self.waited = True
        return self.code


class DecoderTest(unittest.TestCase):
    def run_frames(self, frames, code, take=None):
        fake = FakePopen(frames, code)
        with mock.patch.object(process.subprocess, "Popen", return_value=fake):
            gen = process.frames("clip.mp4", 1.0, 2.0, 3, (2, 2))
            got = []
            for item in gen:
                got.append(item)
                if take is not None and len(got) == take:
                    gen.close()
                    break
        return got, fake

    def test_all_frames_then_a_clean_exit(self):
        got, fake = self.run_frames(3, 0)
        self.assertEqual(len(got), 3)
        self.assertAlmostEqual(got[1][0] - got[0][0], 3 / process.FPS)
        self.assertEqual(got[0][1].shape, (2, 2, 3))
        self.assertTrue(fake.waited and fake.stdout.closed)
        self.assertFalse(fake.killed)

    def test_a_decoder_error_is_raised(self):
        with self.assertRaises(RuntimeError):
            self.run_frames(2, 1)

    def test_a_caller_that_stops_early_kills_the_decoder(self):
        got, fake = self.run_frames(5, 0, take=1)
        self.assertEqual(len(got), 1)
        self.assertTrue(fake.killed and fake.waited and fake.stdout.closed)


class SightingsTest(unittest.TestCase):
    def test_a_cone_goes_to_the_car_fixed_view_and_the_ground(self):
        # The frame is stabilized: IORI turned it 3 deg, and the nose sits 12 px right and 5 px up of its parked
        # place. sightings must undo both, and drop a cone on the car and one above the horizon.
        camera = process.camera_for((0.0, math.cos(math.radians(21.5)), math.sin(math.radians(21.5))), "car", 0.0,
                                    process.cam.FOCAL_PX)
        iori = np.array([math.cos(math.radians(1.5)), 0.0, math.sin(math.radians(1.5)), 0.0])
        m = process.stabilize.undo_homography(iori, camera.f, process.WORK_SIZE)
        shift = (12.0, -5.0)
        w, h = process.WORK_SIZE
        img = np.zeros((h, w, 3), np.uint8)
        img[:] = (120, 120, 118)

        def draw_at(u_fixed, v_fixed):
            p = m @ np.array([u_fixed + shift[0], v_fixed + shift[1], 1.0])
            x, y_base = int(round(p[0] / p[2])), int(round(p[1] / p[2])) - 1     # the base pixel row is y1 + 1
            for y in range(y_base - 24, y_base + 1):
                half = round(8 * (y - y_base + 24) / 24)
                img[y, x - half:x + half + 1] = (240, 110, 30)

        draw_at(900.0, 420.0)            # on the ground, clear of the car
        draw_at(700.0, 650.0)            # on the car's nose
        draw_at(300.0, 60.0)             # above the horizon: the ray never reaches the ground
        pose = (10.0, 20.0, 0.3)
        out = process.sightings(img, iori, camera, pose, shift)
        self.assertEqual(len(out["u"]), 1)
        self.assertAlmostEqual(float(out["u"][0]), 900.0, delta=1.5)
        self.assertAlmostEqual(float(out["v"][0]), 420.0, delta=1.5)
        e, n, _ = camera.to_ground(900.0, 420.0, pose)
        self.assertAlmostEqual(float(out["e"][0]), float(e), delta=0.1)
        self.assertAlmostEqual(float(out["n"][0]), float(n), delta=0.1)


class RunTest(unittest.TestCase):
    def test_only_frames_whose_nose_matches_give_sightings(self):
        # Stand-ins for the decoder, the nose match and the detector. Two frames: the nose matches the parked frame
        # in the first (score 0.9) and not in the second (0.1).
        t0 = 1_800_000_000.0
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            gp = gopro(locked_from_s=2.0)
            tg = gp["IORI_t"]
            gp.update(GYRO_t=tg, GYRO=np.zeros((len(tg), 3)), ACCL_t=tg, ACCL=np.tile([0.0, 0.0, 9.81], (len(tg), 1)))
            paths = {k: os.path.join(d, k) for k in ("gopro.npz", "day.csv", "sync.json", "out.det.npz")}
            np.savez(paths["gopro.npz"], **gp)
            with open(paths["day.csv"], "w") as f:
                f.write("time_ms,gps_fix_time_s,lat,lon,gps_speed_kn\n")
                for t in np.arange(0, 60, 0.1):
                    lon = -97.634 + np.degrees(5 * t / (6378137.0 * np.cos(np.radians(30.139))))
                    f.write(f"{(t0 + t) * 1000:.0f},{t0 + t:.3f},30.139,{lon:.9f},9.72\n")
            with open(paths["sync.json"], "w") as f:
                json.dump({"clip_t0_logger_s": t0, "yaw_sign": 1.0, "ok": True, "checks": {}}, f)
            black = np.zeros((4, 4, 3), np.uint8)

            def frames(mp4, start, end, step, size):
                yield from ([(start, black)] if step == 1 else [(10.0, black), (10.1, black)])

            two = {"u": np.array([1.0, 2.0]), "e": np.array([3.0, 4.0])}
            with mock.patch.object(process, "frames", frames), \
                    mock.patch.object(process, "nose_template", return_value=None), \
                    mock.patch.object(process, "nose_shift", side_effect=[(1.0, 2.0, 0.9), (0.0, 0.0, 0.1)]), \
                    mock.patch.object(process, "sightings", return_value=two), \
                    contextlib.redirect_stdout(io.StringIO()):
                process.main(["clip.MP4", "--gopro", paths["gopro.npz"], "--export", paths["day.csv"], "--sync",
                              paths["sync.json"], "--window", "5", "15", "--origin", "30.139", "-97.634",
                              "--up", "0", "0", "1", "--ref-time", "1.0", "--out", paths["out.det.npz"]])
            with np.load(paths["out.det.npz"]) as out:
                np.testing.assert_array_equal(out["t"], [10.0, 10.0])          # the second frame gave none
                np.testing.assert_array_equal(out["nose_du"], [1.0, 1.0])
                np.testing.assert_allclose(out["pose_e"], [50.0, 50.0], atol=0.6)
                self.assertEqual(out["nose"].shape, (2, 4))                      # both frames have a nose row
                np.testing.assert_allclose(out["nose"][:, 3], [0.9, 0.1])
                self.assertEqual(str(out["gps"]), "car")
                self.assertEqual(float(out["clip_t0_logger_s"]), t0)
                np.testing.assert_array_equal(out["window"], [5.0, 15.0])


class CameraTest(unittest.TestCase):
    def test_the_camera_uses_the_gps_point_of_its_track(self):
        up = (0.0, 0.93, 0.37)
        self.assertEqual(process.camera_for(up, "car", 0.0, 1000.0).antenna_xy, process.cam.antenna_xy("car"))
        self.assertEqual(process.camera_for(up, "gopro", 0.0, 1000.0).antenna_xy, process.cam.antenna_xy("gopro"))
        self.assertNotEqual(process.cam.antenna_xy("car"), process.cam.antenna_xy("gopro"))


class SyncTest(unittest.TestCase):
    def test_a_failed_sync_needs_the_flag(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            path = os.path.join(d, "sync.json")
            with open(path, "w") as f:
                json.dump({"clip_t0_logger_s": 100.0, "yaw_sign": -1.0, "ok": False,
                           "checks": {"yaw_corr": [0.827, False]}}, f)
            with self.assertRaises(SystemExit) as e:
                process.read_sync(path)
            self.assertIn("yaw_corr", str(e.exception))
            with contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(process.read_sync(path, allow_failed=True), (100.0, -1.0))
            self.assertIn("warning", err.getvalue())

    def test_a_failed_sync_with_no_clip_time_stops_with_a_message(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            path = os.path.join(d, "sync.json")
            with open(path, "w") as f:
                json.dump({"ok": False, "error": "the sync did not finish", "checks": {}}, f)
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as e:
                process.read_sync(path, allow_failed=True)
            self.assertIn("no clip time", str(e.exception))


class StackTest(unittest.TestCase):
    def test_no_sightings_stop_with_a_message(self):
        with self.assertRaises(SystemExit) as e:
            process.stack_sightings({}, 120)
        self.assertIn("no cone sightings in 120 frames", str(e.exception))
        out = process.stack_sightings({"t": [np.array([1.0]), np.array([2.0, 2.0])]}, 2)
        np.testing.assert_array_equal(out["t"], [1.0, 2.0, 2.0])


class ArgsTest(unittest.TestCase):
    def test_every_fourth_frame_by_default(self):
        # PEAK_MIN counts sightings, so the default must be the step of the 12/08/2026 result.
        with mock.patch.object(process, "run") as run:
            process.main(["clip.MP4", "--gopro", "g.npz", "--export", "day.csv", "--sync", "sync.json",
                          "--window", "0", "10", "--origin", "30.1", "-97.6", "--out", "x.det.npz"])
        self.assertEqual(run.call_args[0][0].step, 4)


if __name__ == "__main__":
    unittest.main()
