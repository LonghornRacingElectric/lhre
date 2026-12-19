import csv
import math
from pathlib import Path

import numpy as np

from beamng.media.overlay.columns import LogError

G = 9.80665
GRID_HZ = 100.0
# Display smoothing cutoffs in Hz.
CUTOFF_HZ = {"kmh": 1.5, "pedal": 6.0, "hw": 3.0, "beta": 3.0, "accel": 2.5}


def lowpass(x, fc, fs=GRID_HZ):
    from scipy.signal import butter, filtfilt
    b, a = butter(2, fc / (fs / 2))
    return filtfilt(b, a, x)


def hyst_quant(x, step, h=0.8):
    out = np.empty_like(x)
    shown = round(x[0] / step) * step
    for i, v in enumerate(x):
        if abs(v - shown) > h * step:
            shown = round(v / step) * step
        out[i] = shown
    return out


def to_map(x, y, frame):
    ang, u0, v0 = frame
    ca, sa = math.cos(ang), math.sin(ang)
    # world = R(ang) ([u, v] + [u0, v0]), so [u, v] = R(-ang) world - [u0, v0]
    return ca * x + sa * y - u0, -sa * x + ca * y - v0


def lap_bounds(d):
    t = d["t_s"]
    lap = d["lap"].astype(int) if "lap" in d else np.zeros(len(t), int)
    launched = "phase" in d and np.any(d["phase"] >= 1)
    i0 = int(np.argmax(d["phase"] >= 1)) if launched else 0
    if "phase" not in d:
        t_go = float(t[0])
    else:
        # A log that never reaches phase 1 never starts the clock.
        t_go = float(t[i0]) if launched else float(t[-1])
    h0 = float(d["heading_rad"][i0])
    s = (d["x_m"] - d["x_m"][i0]) * math.cos(h0) + (d["y_m"] - d["y_m"][i0]) * math.sin(h0)
    ends = []
    for k in [k for k in range(1, len(t)) if lap[k] != lap[k - 1] and t[k] > t_go]:
        prev = ends[-1] if ends else t_go
        tc = None
        for j in range(max(1, k - 50), min(len(t), k + 50)):
            if s[j - 1] < 0 <= s[j]:
                tj = float(t[j - 1] + (t[j] - t[j - 1]) * -s[j - 1] / (s[j] - s[j - 1]))
                if tj > prev and (tc is None or abs(tj - t[k]) < abs(tc - t[k])):
                    tc = tj
        ends.append(float(t[k]) if tc is None else tc)
    t_last = float(t[-1])
    v = float(d["speed_mps"][-1])
    if s[-1] < 0 and v > 1.0 and -s[-1] / v < 0.25:
        t_last += -s[-1] / v
    return np.array([t_go] + ends), np.array(ends + [t_last])


class Telemetry:
    def __init__(self, d, frame=(0.0, 0.0, 0.0), lap_times=None):
        from scipy.signal import savgol_filter
        t = d["t_s"]
        # The grid starts at the log's first row, so a log in Unix seconds needs no offset.
        self.tg = tg = t[0] + np.arange(0.0, t[-1] - t[0], 1.0 / GRID_HZ)
        if len(tg) < 30:
            raise LogError("the log must run for 0.3 s or more")

        def g(c):
            return np.interp(tg, t, d[c]) if c in d else np.zeros(len(tg))

        x, y = g("x_m"), g("y_m")
        psi = np.interp(tg, t, np.unwrap(d["heading_rad"]))
        # The log has no longitudinal acceleration, so both axes come from the path.
        axw = savgol_filter(x, 25, 3, deriv=2, delta=1.0 / GRID_HZ)
        ayw = savgol_filter(y, 25, 3, deriv=2, delta=1.0 / GRID_HZ)
        c, s = np.cos(psi), np.sin(psi)
        along, alat = axw * c + ayw * s, -axw * s + ayw * c
        self.ch = {
            "kmh": np.maximum(lowpass(g("speed_mps"), CUTOFF_HZ["kmh"]) * 3.6, 0.0),
            "thr": np.clip(lowpass(g("throttle"), CUTOFF_HZ["pedal"]), 0, 1),
            "brk": np.clip(lowpass(g("brake"), CUTOFF_HZ["pedal"]), 0, 1),
            "hw": lowpass(g("handwheel_deg"), CUTOFF_HZ["hw"]),
            "beta": lowpass(g("beta_deg"), CUTOFF_HZ["beta"]),
            "gx": lowpass(along, CUTOFF_HZ["accel"]) / G,
            "gy": lowpass(alat, CUTOFF_HZ["accel"]) / G,
        }
        ch = self.ch
        self.txt = {"kmh": hyst_quant(ch["kmh"], 1.0), "beta": hyst_quant(np.abs(ch["beta"]), 1.0),
                    "hw": hyst_quant(ch["hw"], 1.0),
                    "g": hyst_quant(np.hypot(ch["gx"], ch["gy"]), 0.1)}
        self.ch["u"], self.ch["v"] = to_map(x, y, frame)
        self.lap_start, self.lap_end = lap_bounds(d)
        self.n_laps = len(self.lap_start)
        self.lap_time = self.lap_end - self.lap_start
        if lap_times:
            if len(lap_times) != self.n_laps:
                raise LogError(f"--lap-times gives {len(lap_times)} laps, the log has {self.n_laps}")
            self.lap_time = np.asarray(lap_times, float)
        self.t_end = float(t[-1])

    def at(self, t):
        t = float(np.clip(t, self.tg[0], self.tg[-1]))
        st = {k: float(np.interp(t, self.tg, v)) for k, v in self.ch.items()}
        j = min(int(round((t - self.tg[0]) * GRID_HZ)), len(self.tg) - 1)
        st.update({"txt_" + k: float(v[j]) for k, v in self.txt.items()})
        i = max(0, int(np.searchsorted(self.lap_start, t, side="right") - 1))
        st.update(t=t, lap=i + 1, lap_t=max(0.0, t - self.lap_start[i]),
                  last=self.lap_time[i - 1] if i > 0 else None)
        return st

    def span(self, keys, t0, t1, dt):
        ts = np.arange(max(t0, self.tg[0]), max(t1, self.tg[0]) + 1e-9, dt)
        return ts, [np.interp(ts, self.tg, self.ch[k]) for k in keys]


def load_cones(path):
    import yaml
    doc = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    if "lhr_cones" in doc:
        pts = [[c["x"], c["y"]] for c in doc["lhr_cones"]]
    else:
        pts = [p[:2] for k in ("cones_left", "cones_right", "cones_orange", "cones_orange_big") for p in doc.get(k) or []]
    if not pts:
        raise LogError(f"{path}: no lhr_cones and no cones_left, cones_right, cones_orange or cones_orange_big")
    return np.array(pts, float)


def load_line(path):
    path = Path(path)
    if path.suffix == ".npy":
        return np.load(path)[:, 1:3]
    with path.open(newline="", encoding="utf-8-sig") as f:
        rows = [r for r in csv.reader(f) if r]
    header = [h.strip() for h in rows[0]]
    for xk, yk in (("x_m", "y_m"), ("x", "y")):
        if xk in header and yk in header:
            i, j = header.index(xk), header.index(yk)
            return np.array([[float(r[i]), float(r[j])] for r in rows[1:]])
    raise LogError(f"{path}: a line CSV needs the columns x_m and y_m, or x and y")


def fmt_clock(s):
    m = int(s // 60)
    sec = s - 60 * m
    if f"{sec:.2f}" == "60.00":
        m, sec = m + 1, 0.0
    return f"{m}:{sec:05.2f}"
