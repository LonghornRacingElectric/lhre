"""The GoPro track, the parked checks and the sync check of process.py. No video needed."""

import contextlib
import io
import json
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
