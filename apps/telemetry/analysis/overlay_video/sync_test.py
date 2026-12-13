"""Sync math on synthetic signals with a known offset."""

import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

import numpy as np

from overlay_video import sync

T0 = 1796750894.5          # packet-clock time of clip t = 0
GPSU_ERROR = 1.25          # GoPro GPS time was 1.26 s off the car's clock on 12/08/2026


def synthetic_drive(seconds=200.0, seed=3):
    """A car path with changing curvature: (t, x, y, speed, yaw rate), 200 Hz."""
    rng = np.random.default_rng(seed)
    t = np.arange(0, seconds, 0.005)
    phases = rng.uniform(0, 2 * np.pi, 3)
    r = 0.5 * np.sin(0.31 * t + phases[0]) + 0.3 * np.sin(0.83 * t + phases[1])
    v = 10 + 3 * np.sin(0.07 * t + phases[2])
    heading = np.cumsum(r) * 0.005
    x = np.cumsum(v * np.cos(heading)) * 0.005
    y = np.cumsum(v * np.sin(heading)) * 0.005
    return t, x, y, v, r


def to_latlon(x, y, lat0=30.139, lon0=-97.634):
    lat = lat0 + np.degrees(y / sync.EARTH_R_M)
    lon = lon0 + np.degrees(x / (sync.EARTH_R_M * np.cos(np.radians(lat0))))
    return lat, lon


def rotation(seed=1):
    q, _ = np.linalg.qr(np.random.default_rng(seed).normal(size=(3, 3)))
    return q if np.linalg.det(q) > 0 else -q


class SyncMathTest(unittest.TestCase):
    def test_gpsu_offset(self):
        t = np.arange(10.0)
        t0, spread = sync.clip_t0_from_gpsu(t, t + 100.0 + np.r_[0.0, 0.05, -0.05, 0, 0, 0, 0, 0, 0, 0])
        self.assertAlmostEqual(t0, 100.0)
        self.assertLess(spread, 0.11)
        with self.assertRaises(ValueError):
            sync.clip_t0_from_gpsu([], [])

    def test_smoothing_does_not_shift(self):
        x = np.zeros(101)
        x[50] = 1.0
        for n in (4, 5, 8):
            y = sync.smooth(x, n)
            self.assertEqual(int(np.argmax(y)), 50, n)
            self.assertAlmostEqual(float(y.sum()), 1.0, places=9)

    def test_xcorr_finds_a_known_lag(self):
        t = np.arange(0, 60, 0.01)
        sig = np.sin(1.3 * t) + 0.5 * np.sin(3.1 * t + 1)
        lag, peak, _ = sync.xcorr_lag(t, sig, t, np.interp(t - 0.37, t, sig), np.arange(-1, 1.0001, 0.01))
        self.assertAlmostEqual(lag, 0.37, places=6)
        self.assertGreater(peak, 0.999)

    def test_vertical_rate_in_a_tilted_frame(self):
        R = rotation()
        r = np.sin(np.linspace(0, 10, 500))
        gyro = (R @ np.c_[0.1 * r, -0.2 * r, r].T).T          # roll and pitch leak in, yaw dominates
        accel = (R @ np.c_[np.zeros(500), np.zeros(500), np.full(500, 9.81)].T).T
        np.testing.assert_allclose(sync.vertical_rate(gyro, accel), r, atol=1e-9)

    def test_course_rate_on_a_circle(self):
        t = np.arange(0, 30, 0.05)
        ang = 0.5 * t                                          # 10 m/s on a 20 m circle, CCW
        lat, lon = to_latlon(20 * np.cos(ang), 20 * np.sin(ang))
        g, rate, v = sync.course_rate(t, lat, lon)
        mid = (g > 3) & (g < 27)
        np.testing.assert_allclose(rate[mid], 0.5, atol=0.01)
        np.testing.assert_allclose(v[mid], 10.0, atol=0.2)


def synthetic_clip():
    """Telemetry at 20 Hz on the packet clock, and a GoPro record of the same drive.

    GPS5 is at 10 Hz with 0.25 s of latency. The IMU is at 200 Hz in a tilted frame.
    """
    t, x, y, v, r = synthetic_drive()
    k = slice(None, None, 10)
    lat, lon = to_latlon(x[k], y[k])
    tel = {"t_logger_s": t[k] + T0, "lat": lat, "lon": lon, "speed_mps": v[k]}
    R = rotation(2)
    g5 = slice(None, None, 20)
    lag = 0.25
    lat5, lon5 = to_latlon(np.interp(t - lag, t, x), np.interp(t - lag, t, y))
    v5 = np.interp(t - lag, t, v)
    zero = np.zeros(len(t))
    gp = {
        "GPS5_t": t[g5], "GPS5": np.c_[lat5[g5], lon5[g5], zero[g5], v5[g5], v5[g5]],
        "GYRO_t": t, "GYRO": (R @ np.c_[zero, zero, r].T).T,
        "ACCL_t": t, "ACCL": (R @ np.c_[zero, v * r, np.full(len(t), 9.81)].T).T,
        "GPSU_t": np.arange(0, 200.0), "GPSU_utc": np.arange(0, 200.0) + T0 + GPSU_ERROR,
    }
    return tel, gp


class FullSyncTest(unittest.TestCase):
    def test_recovers_the_offset(self):
        tel, gp = synthetic_clip()
        res = sync.sync(gp, tel, window=(10, 190))
        self.assertAlmostEqual(res["clip_t0_logger_s"], T0, delta=0.02)
        self.assertAlmostEqual(res["gpsu_minus_logger_s"], GPSU_ERROR, delta=0.02)
        self.assertTrue(res["ok"], res["checks"])
        self.assertEqual(res["yaw_sign"], 1.0)

    def test_gps_before_lock_is_left_out(self):
        # Before lock a HERO holds an old position with zero speed. On 12/08/2026
        # that lasted up to 17.5 s. Here the held position is 126 m away.
        tel, gp = synthetic_clip()
        held = gp["GPS5_t"] < 15
        gp["GPS5"][held, :2] = np.ravel(to_latlon(120.0, 40.0))
        gp["GPS5"][held, 3:] = 0
        gp["GPSF_t"] = np.arange(0.5, 200, 1.0)
        gp["GPSF"] = np.where(gp["GPSF_t"] < 15, 0, 3)[:, None]
        res = sync.sync(gp, tel, window=(10, 190))
        self.assertTrue(res["ok"], res["checks"])
        self.assertAlmostEqual(res["clip_t0_logger_s"], T0, delta=0.02)

    def test_a_window_outside_the_data_fails_the_checks(self):
        tel, gp = synthetic_clip()
        res = sync.sync(gp, tel, window=(500, 600))
        self.assertFalse(res["ok"])
        self.assertFalse(res["checks"]["speed_corr"][1])

    def test_flipped_gyro_is_detected(self):
        t, x, y, v, r = synthetic_drive(seed=5)
        k = slice(None, None, 10)
        lat, lon = to_latlon(x[k], y[k])
        tel = {"t_logger_s": t[k] + T0, "lat": lat, "lon": lon, "speed_mps": v[k]}
        zero = np.zeros(len(t))
        lat5, lon5 = to_latlon(x, y)
        g5 = slice(None, None, 20)
        gp = {"GPS5_t": t[g5], "GPS5": np.c_[lat5[g5], lon5[g5], zero[g5], v[g5], v[g5]],
              "GYRO_t": t, "GYRO": np.c_[zero, zero, -r],          # left-handed or upside down
              "ACCL_t": t, "ACCL": np.c_[zero, zero, np.full(len(t), 9.81)],
              "GPSU_t": np.arange(0, 200.0), "GPSU_utc": np.arange(0, 200.0) + T0 + 0.5}
        res = sync.sync(gp, tel, window=(10, 190))
        self.assertEqual(res["yaw_sign"], -1.0)
        self.assertAlmostEqual(res["clip_t0_logger_s"], T0, delta=0.02)

    def test_flipped_gyro_in_steady_weaving_is_detected(self):
        # Weaving at 0.6 Hz: with the wrong sign the correlation is about +0.3 at the
        # edge of the +/-0.5 s search, so a check for a peak below 0 does not see the flip.
        t = np.arange(0, 200, 0.005)
        r = 0.4 * np.sin(2 * np.pi * 0.6 * t)
        v = 10 + 3 * np.sin(0.07 * t)
        heading = np.cumsum(r) * 0.005
        x, y = np.cumsum(v * np.cos(heading)) * 0.005, np.cumsum(v * np.sin(heading)) * 0.005
        k = slice(None, None, 10)
        lat, lon = to_latlon(x[k], y[k])
        tel = {"t_logger_s": t[k] + T0, "lat": lat, "lon": lon, "speed_mps": v[k]}
        zero = np.zeros(len(t))
        lat5, lon5 = to_latlon(x, y)
        g5 = slice(None, None, 20)
        gp = {"GPS5_t": t[g5], "GPS5": np.c_[lat5[g5], lon5[g5], zero[g5], v[g5], v[g5]],
              "GYRO_t": t, "GYRO": np.c_[zero, zero, -r],
              "ACCL_t": t, "ACCL": np.c_[zero, zero, np.full(len(t), 9.81)],
              "GPSU_t": np.arange(0, 200.0), "GPSU_utc": np.arange(0, 200.0) + T0 + 0.5}
        res = sync.sync(gp, tel, window=(10, 190))
        self.assertEqual(res["yaw_sign"], -1.0)
        self.assertTrue(res["checks"]["yaw_corr"][1], res["checks"])
        self.assertAlmostEqual(res["clip_t0_logger_s"], T0, delta=0.02)


class MainTest(unittest.TestCase):
    def test_a_sync_that_cannot_run_still_writes_a_failed_result(self):
        # Without GPS lock the clip has no GPSU time. An older, passing sync.json
        # at --out must not survive the failed run.
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            tel, gp = synthetic_clip()
            gp["GPSU_t"], gp["GPSU_utc"] = np.array([]), np.array([])
            npz, csv_path, out = (os.path.join(d, n) for n in ("gopro.npz", "day.csv", "sync.json"))
            np.savez(npz, **gp)
            with open(csv_path, "w") as f:
                f.write("time_ms,lat,lon,gps_speed_kn\n")
                for t, la, lo in zip(tel["t_logger_s"], tel["lat"], tel["lon"], strict=True):
                    f.write(f"{t * 1000:.0f},{la:.9f},{lo:.9f},19.4\n")
            with open(out, "w") as f:
                json.dump({"clip_t0_logger_s": T0, "ok": True}, f)
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(sync.main([npz, csv_path, "--out", out]), 1)
            with self.assertRaises(sync.SyncFailed) as e:
                sync.load_sync(out)
            self.assertIn("GPSU", str(e.exception))


    def test_any_error_leaves_a_failed_result(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            tel, gp = synthetic_clip()
            npz, csv_path, out = (os.path.join(d, n) for n in ("gopro.npz", "day.csv", "sync.json"))
            np.savez(npz, **gp)
            with open(csv_path, "w") as f:             # no gps_speed_kn, so no speed_mps
                f.write("time_ms,lat,lon\n")
                for t, la, lo in zip(tel["t_logger_s"], tel["lat"], tel["lon"], strict=True):
                    f.write(f"{t * 1000:.0f},{la:.9f},{lo:.9f}\n")
            for crash in (None, RuntimeError("an error nobody planned for")):
                with open(out, "w") as f:
                    json.dump({"clip_t0_logger_s": T0, "ok": True}, f)
                with contextlib.ExitStack() as stack:
                    stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
                    stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
                    if crash is None:
                        self.assertEqual(sync.main([npz, csv_path, "--out", out]), 1)
                    else:
                        stack.enter_context(mock.patch.object(sync, "sync", side_effect=crash))
                        with self.assertRaises(RuntimeError):
                            sync.main([npz, csv_path, "--out", out])
                with self.assertRaises(sync.SyncFailed):
                    sync.load_sync(out)


class LoadSyncTest(unittest.TestCase):
    def test_a_failed_sync_is_refused(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMPDIR")) as d:
            path = os.path.join(d, "sync.json")
            res = {"clip_t0_logger_s": T0, "yaw_sign": -1.0, "ok": True,
                   "checks": {"speed_corr": [0.99, True], "gps_track_rms_m": [48.6, True]}}
            with open(path, "w") as f:
                json.dump(res, f)
            self.assertEqual(sync.load_sync(path), (T0, -1.0))
            res["ok"], res["checks"]["gps_track_rms_m"][1] = False, False
            with open(path, "w") as f:
                json.dump(res, f)
            with self.assertRaises(sync.SyncFailed) as e:
                sync.load_sync(path)
            self.assertIn("gps_track_rms_m", str(e.exception))
            del res["ok"]
            with open(path, "w") as f:
                json.dump(res, f)
            with self.assertRaises(sync.SyncFailed):
                sync.load_sync(path)


if __name__ == "__main__":
    unittest.main()
