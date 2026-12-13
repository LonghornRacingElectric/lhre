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


def run(ahead_m, left_m, *args, sync_ok=True):
    """Write the drive as an export, a GoPro file and a sync file, run the CLI and return its curve.json."""
    t, logged, v_ant, r, rpm, torque = drive(ahead_m, left_m)
    t0 = 1_800_000_000.0
    with tempfile.TemporaryDirectory() as d:
        ex = os.path.join(d, "day.csv")
        with open(ex, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["time_ms", "steer_col_angle", "gps_speed_kn", "motor_speed_rpm", "motor_torque_nm"])
            for row in zip((t0 + t) * 1000, logged, v_ant / curve_cli.KNOT_MPS, rpm, torque, strict=True):
                w.writerow([f"{x:.4f}" for x in row])
        tg = np.arange(0.0, 220.0, 0.005)
        up = np.array([0.0, math.cos(0.3), math.sin(0.3)])          # GoPro pitched 0.3 rad
        gyro = np.interp(tg, t, r)[:, None] * up[None] + 0.004 * up  # plus a gyro bias
        np.savez(os.path.join(d, "gopro.npz"), GYRO=gyro, GYRO_t=tg, ACCL=np.tile(9.81 * up, (len(tg), 1)))
        with open(os.path.join(d, "sync.json"), "w") as f:
            json.dump({"clip_t0_logger_s": t0, "yaw_sign": 1.0, "ok": sync_ok,
                       "checks": {"gps_track_rms_m": [48.6, sync_ok]}}, f)
        out = os.path.join(d, "out")
        curve_cli.main(["--gyro", f"a={ex},{d}/gopro.npz,{d}/sync.json", "--out", out, *args])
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

    def test_needs_a_gyro_clip(self):
        with self.assertRaises(SystemExit):
            curve_cli.main(["--out", "unused"])


if __name__ == "__main__":
    unittest.main()
