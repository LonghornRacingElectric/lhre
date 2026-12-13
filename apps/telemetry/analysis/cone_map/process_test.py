"""The GoPro track, the parked checks and the sync check of process.py. No video needed."""

import contextlib
import io
import json
import os
import tempfile
import unittest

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


if __name__ == "__main__":
    unittest.main()
