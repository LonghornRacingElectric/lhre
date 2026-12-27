"""The steering-curve CLI on a synthetic drive with a known curve: files in a temp dir, no real data."""

import contextlib
import csv
import io
import json
import math
import os
import tempfile
import unittest

import numpy as np

from orion_steering import curve, curve_cli, steering

TRUE = (3.0, 4.5, 24.0)          # lash, ratio, lock
K_MOTOR = 0.0063                 # m/s per rpm
SPIN_S = (100.0, 104.0)          # wheelspin: high torque, and the motor turns 30 % too fast


def drive(ahead_m, left_m, seed=0):
    """A drive: parked 10 s, straight at 7 m/s for 10 s, then slow weaving with steering from -115 to +115 deg.

    Returns the time (s), the logged steering, the antenna speed, the yaw rate, the motor rpm and torque."""
    rng = np.random.default_rng(seed)
    t = np.arange(0.0, 220.0, 0.05)
    hand = np.where(t < 20, 0.0, 115 * np.sin(2 * np.pi * (t - 20) / 50))
    v = np.where(t < 10, 0.0, np.where(t < 20, 7.0, 3.0 + np.sin(t / 7)))
    wheel = curve.model(hand, *TRUE)
    r = v * np.tan(np.radians(wheel)) / curve.ORION_WHEELBASE_M
    v_ant = np.hypot(v - left_m * r, ahead_m * r)
    theta = steering.ORION_THETA0_DEG + hand * steering.SENSOR_TURN_DEG / 360.0
    logged = steering.logged_from_theta(theta) + rng.normal(0, 0.01, len(t))
    spin = (t >= SPIN_S[0]) & (t < SPIN_S[1])
    rpm = v / K_MOTOR * np.where(spin, 1.3, 1.0)
    torque = np.where(spin, 150.0, 5.0)
    return t, logged, v_ant, r, rpm, torque


T0 = 1_800_000_000.0
ORIGIN = (30.1391189, -97.6345131)          # the default origin of gps_samples


def write_clip(d, ahead_m, left_m, sync_ok=True, drop=(), torque_every=1):
    """Write the drive as an export, a GoPro file and a sync file in d. Returns the --gyro argument.

    drop: export columns to leave out. torque_every: keep the torque in every Nth row only, the others blank."""
    t, logged, v_ant, r, rpm, torque = drive(ahead_m, left_m)
    cols = {"time_ms": (T0 + t) * 1000, "steer_col_angle": logged, "gps_speed_kn": v_ant / curve_cli.KNOT_MPS,
            "motor_speed_rpm": rpm, "motor_torque_nm": torque}
    cols = {k: v for k, v in cols.items() if k not in drop}
    ex = os.path.join(d, "day.csv")
    with open(ex, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(list(cols))
        for i, row in enumerate(zip(*cols.values(), strict=True)):
            w.writerow([f"{x:.4f}" if (name != "motor_torque_nm" or i % torque_every == 0) else ""
                        for name, x in zip(cols, row, strict=True)])
    tg = np.arange(0.0, 220.0, 0.005)
    up = np.array([0.0, math.cos(0.3), math.sin(0.3)])          # GoPro pitched 0.3 rad
    gyro = np.interp(tg, t, r)[:, None] * up[None] + 0.004 * up  # plus a gyro bias
    np.savez(os.path.join(d, "gopro.npz"), GYRO=gyro, GYRO_t=tg, ACCL=np.tile(9.81 * up, (len(tg), 1)))
    with open(os.path.join(d, "sync.json"), "w") as f:
        json.dump({"clip_t0_logger_s": T0, "yaw_sign": 1.0, "ok": sync_ok,
                   "checks": {"gps_track_rms_m": [48.6, sync_ok]}}, f)
    return f"a={ex},{d}/gopro.npz,{d}/sync.json"


def write_gps_export(path, rpm=True, fixes=True):
    """The drive as an export with GPS fixes of the point in curve.py, for --gps."""
    t, logged, _, r, rpm_v, _ = drive(curve.ANTENNA_AHEAD_M, curve.ANTENNA_LEFT_M)
    v = np.where(t < 10, 0.0, np.where(t < 20, 7.0, 3.0 + np.sin(t / 7)))
    h = np.cumsum(r) * 0.05
    x, y = np.cumsum(v * np.cos(h)) * 0.05, np.cumsum(v * np.sin(h)) * 0.05
    e = x + curve.ANTENNA_AHEAD_M * np.cos(h) - curve.ANTENNA_LEFT_M * np.sin(h)
    n = y + curve.ANTENNA_AHEAD_M * np.sin(h) + curve.ANTENNA_LEFT_M * np.cos(h)
    lat = ORIGIN[0] + np.degrees(n / 6378137.0)
    lon = ORIGIN[1] + np.degrees(e / (6378137.0 * np.cos(np.radians(ORIGIN[0]))))
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time_ms", "steer_col_angle", "gps_fix_time_s", "lat", "lon", "gps_sigma_h_m"]
                   + (["motor_speed_rpm"] if rpm else []))
        for i in range(len(t)):
            fix = [f"{T0 + t[i]:.3f}", f"{lat[i]:.10f}", f"{lon[i]:.10f}"] if fixes else ["", "", ""]
            w.writerow([f"{(T0 + t[i]) * 1000:.4f}", f"{logged[i]:.4f}", *fix, "0.02"]
                       + ([f"{rpm_v[i]:.4f}"] if rpm else []))


def run(ahead_m, left_m, *args, sync_ok=True, **clip):
    """Write the clip, run the CLI and return its curve.json."""
    with tempfile.TemporaryDirectory() as d:
        gyro = write_clip(d, ahead_m, left_m, sync_ok, **clip)
        out = os.path.join(d, "out")
        with contextlib.redirect_stdout(io.StringIO()):
            curve_cli.main(["--gyro", gyro, "--out", out, *[a.replace("{d}", d) for a in args]])
        with open(os.path.join(out, "curve.json")) as f:
            return json.load(f)


class CurveCliTest(unittest.TestCase):
    def assert_true_curve(self, res, lock_delta=0.3):
        m = res["gyro"]["model"]["both"]
        self.assertAlmostEqual(m["ratio"], TRUE[1], delta=0.05)
        self.assertAlmostEqual(m["lock_deg"], TRUE[2], delta=lock_delta)
        self.assertAlmostEqual(m["lash_deg"], TRUE[0], delta=0.5)
        for side in ("left", "right"):
            self.assertAlmostEqual(res["gyro"]["model"][side]["lock_deg"], TRUE[2], delta=lock_delta, msg=side)
        self.assertEqual(res["lags_s"]["a"], 0.0)

    def test_motor_speed_needs_no_antenna_position(self):
        # The antenna is far forward, not where curve.py puts it. The motor speed does not see it, and the
        # wheelspin window is dropped.
        res = run(1.5, 0.17)
        self.assertEqual(res["speed"], "motor")
        self.assert_true_curve(res)
        self.assertAlmostEqual(res["motor_m_per_s_per_rpm"]["a"], K_MOTOR, delta=1e-5)
        self.assertAlmostEqual(res["antenna_fit"]["ahead_m"], 1.5, delta=0.1)
        self.assertAlmostEqual(res["antenna_fit"]["left_m"], 0.17, delta=0.02)

    def test_antenna_fit_finds_an_antenna_near_the_axle(self):
        res = run(0.3, 0.05)
        self.assert_true_curve(res)
        self.assertAlmostEqual(res["antenna_fit"]["ahead_m"], 0.3, delta=0.1)
        self.assertAlmostEqual(res["antenna_fit"]["left_m"], 0.05, delta=0.02)

    def test_gps_speed_with_the_antenna_where_curve_py_puts_it(self):
        res = run(curve.ANTENNA_AHEAD_M, curve.ANTENNA_LEFT_M, "--speed", "gps")
        self.assertEqual(res["speed"], "gps")
        self.assertNotIn("antenna_fit", res)
        self.assert_true_curve(res)

    def test_gps_speed_with_the_antenna_elsewhere_misses_the_lock(self):
        res = run(1.5, 0.17, "--speed", "gps")
        self.assertGreater(abs(res["gyro"]["model"]["both"]["lock_deg"] - TRUE[2]), 0.5)

    def test_a_failed_sync_needs_the_flag(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()) as err:
            run(0.3, 0.05, sync_ok=False)
        self.assertIn("gps_track_rms_m", err.getvalue())
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assert_true_curve(run(0.3, 0.05, "--allow-failed-sync", sync_ok=False))
        self.assertIn("warning", err.getvalue())

    def test_a_side_without_bins_gets_no_fit(self):
        # Left turns only: the right side has no bins, so it must get no fit, not the corner of the grid.
        rng = np.random.default_rng(4)
        hand = rng.uniform(5, 118, 4000)
        cols = np.c_[hand, curve.model(hand, *TRUE) + rng.normal(0, 0.3, 4000), rng.normal(0, 0.05, 4000),
                     np.full(4000, 3.0), np.arange(4000) * 0.05]
        res = curve_cli.summarize([("a", cols)], n_boot=10)
        self.assertIsNone(res["model"]["right"])
        self.assertIsNone(res["model_95ci"]["right"])
        # One side alone cannot pin the session zero well, so the left lock is only checked to 1.5 deg.
        self.assertAlmostEqual(res["model"]["left"]["lock_deg"], TRUE[2], delta=1.5)
        self.assertIsNotNone(res["model_95ci"]["left"])

    def test_too_few_bins_give_no_fit_and_no_crash(self):
        rng = np.random.default_rng(5)
        hand = rng.uniform(16, 34, 300)                     # two 10 deg bins only
        cols = np.c_[hand, curve.model(hand, *TRUE), rng.normal(0, 0.05, 300), np.full(300, 3.0),
                     np.arange(300) * 0.05]
        res = curve_cli.summarize([("a", cols)], n_boot=5)
        self.assertEqual(res["model"], {"both": None, "left": None, "right": None})
        self.assertEqual(res["model_95ci"], {"both": None, "left": None, "right": None})

    def test_blank_torque_cells_do_not_dilute_the_torque_cap(self):
        # 3 of 4 torque cells blank. As 0 they would make the 150 N m of the wheelspin window read 37.5 N m,
        # under the 40 N m cap.
        with tempfile.TemporaryDirectory() as d:
            gyro = write_clip(d, 0.3, 0.05, torque_every=4)
            sig = curve_cli.clip_signals(*gyro.partition("=")[2].split(","))
            spin = (sig["t"] - T0 > SPIN_S[0] + 0.2) & (sig["t"] - T0 < SPIN_S[1] - 0.2)
            np.testing.assert_allclose(sig["torque"][spin], 150.0)
            _, m, _ = curve_cli.rear_axle_speed(sig, "motor")
            self.assertFalse(m[spin].any())
        self.assert_true_curve(run(0.3, 0.05, torque_every=4))

    def test_the_motor_route_needs_torque_and_both_routes_need_rpm(self):
        with self.assertRaises(SystemExit) as e:
            run(0.3, 0.05, drop=("motor_torque_nm",))
        self.assertIn("motor_torque_nm", str(e.exception))
        self.assert_true_curve(run(curve.ANTENNA_AHEAD_M, curve.ANTENNA_LEFT_M, "--speed", "gps",
                                   drop=("motor_torque_nm",)))
        # Without rpm the GPS speed route cannot tell forward from reverse.
        with self.assertRaises(SystemExit) as e:
            run(curve.ANTENNA_AHEAD_M, curve.ANTENNA_LEFT_M, "--speed", "gps", drop=("motor_speed_rpm",))
        self.assertIn("motor_speed_rpm", str(e.exception))

    def test_unknown_rpm_is_not_forward_driving(self):
        with tempfile.TemporaryDirectory() as d:
            gyro = write_clip(d, curve.ANTENNA_AHEAD_M, curve.ANTENNA_LEFT_M)
            ex = gyro.partition("=")[2].split(",")[0]
            with open(ex, newline="") as f:
                rows = list(csv.reader(f))
            k = rows[0].index("motor_speed_rpm")
            for row in rows[1:][1200:1600]:                       # 20 s of driving with blank rpm
                row[k] = ""
            with open(ex, "w", newline="") as f:
                csv.writer(f).writerows(rows)
            by_lag, _ = curve_cli.gyro_samples(curve_cli.clip_signals(*gyro.partition("=")[2].split(",")), speed="gps")
            t = by_lag[0.0][:, 4] - T0
            self.assertFalse(((t > 61) & (t < 79)).any())
            self.assertTrue(((t > 81) & (t < 99)).any())

    def test_gps_cross_check(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "gps.csv")
            write_gps_export(path)
            x = curve_cli.gps_samples(path)
            self.assertGreater(len(x), 1000)
            # The GPS point is where curve.py puts it. The path curvature then gives the true wheel angle, less
            # about 0.5 deg while the steering moves: the point is ahead of the axle and the yaw rate changes.
            self.assertLess(np.median(np.abs(x[:, 1] - curve.model(x[:, 0], *TRUE))), 1.0)
            res = run(0.3, 0.05, "--gps", f"g={path}")
            self.assertAlmostEqual(res["gps_cross_check"]["model"]["both"]["lock_deg"], TRUE[2], delta=1.0)

    def test_gps_without_fixes_or_rpm_gives_no_samples(self):
        with tempfile.TemporaryDirectory() as d:
            no_fix, no_rpm = os.path.join(d, "no_fix.csv"), os.path.join(d, "no_rpm.csv")
            write_gps_export(no_fix, fixes=False)
            write_gps_export(no_rpm, rpm=False)
            self.assertEqual(curve_cli.gps_samples(no_fix).shape, (0, 5))
            self.assertEqual(curve_cli.gps_samples(no_rpm).shape, (0, 5))
            # The gyro result is still written, without a cross-check.
            res = run(0.3, 0.05, "--gps", f"f={no_fix}", "--gps", f"r={no_rpm}")
            self.assertNotIn("gps_cross_check", res)
            self.assert_true_curve(res)

    def test_antenna_intervals_are_ordered_and_repeat(self):
        with tempfile.TemporaryDirectory() as d:
            gyro = write_clip(d, 0.3, 0.05)
            s = curve_cli.antenna_samples(curve_cli.clip_signals(*gyro.partition("=")[2].split(",")))
        x = np.c_[s, np.zeros(len(s))]
        x[:, 1] += np.random.default_rng(6).normal(0, 0.01, len(x))   # GPS speed noise, so the intervals have a width
        a, b = curve_cli.boot_antenna(x, 20), curve_cli.boot_antenna(x, 20)
        self.assertEqual(a, b)
        for key, true in (("ahead_m", 0.3), ("left_m", 0.05)):
            lo, hi = a[key + "_95ci"]
            self.assertLessEqual(lo, a[key])
            self.assertLessEqual(a[key], hi)
            self.assertLess(hi - lo, 0.3, key)
            self.assertAlmostEqual(a[key], true, delta=0.1)
        self.assertNotEqual(curve_cli.boot_antenna(x, 20, seed=3), a)
        self.assertNotIn("ahead_m_95ci", curve_cli.boot_antenna(x, 0))

    def test_no_bins_with_a_bootstrap_gives_no_fit_and_no_crash(self):
        # 56 samples: 7 in each of 8 bins, one short of the 8 that a bin needs.
        hand = np.repeat([-75.0, -55, -35, -15, 15, 35, 55, 75], 7)
        cols = np.c_[hand, curve.model(hand, *TRUE), np.zeros(56), np.full(56, 3.0), np.arange(56) * 0.05]
        res = curve_cli.summarize([("a", cols)], n_boot=5)
        self.assertEqual(res["bins"], [])
        self.assertEqual(res["model"], {"both": None, "left": None, "right": None})
        self.assertEqual(res["model_95ci"], {"both": None, "left": None, "right": None})

    def test_a_side_with_no_fit_has_no_interval(self):
        # 4 one-second blocks at -15, -5, 5 and 15 deg with 7, 20, 20 and 7 samples: 2 bins, so no fit. A
        # resample that draws the 15 deg block twice has 3 bins and could fit, but the result must stay null.
        hand = np.repeat([-15.0, -5, 5, 15], [7, 20, 20, 7])
        t = np.repeat([0.5, 1.5, 2.5, 3.5], [7, 20, 20, 7])
        cols = np.c_[hand, curve.model(hand, *TRUE), np.zeros(54), np.full(54, 3.0), t]
        res = curve_cli.summarize([("a", cols)], n_boot=200)
        self.assertEqual(len(res["bins"]), 2)
        self.assertEqual(res["model"], {"both": None, "left": None, "right": None})
        self.assertEqual(res["model_95ci"], {"both": None, "left": None, "right": None})

    def test_needs_a_gyro_clip(self):
        with self.assertRaises(SystemExit):
            curve_cli.main(["--out", "unused"])


if __name__ == "__main__":
    unittest.main()
