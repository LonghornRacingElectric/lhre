import argparse
import json
import sys
from pathlib import Path

import numpy as np

from beamng.humandriver.metrics import REVERSAL_DEG_S

FS = 20.0
MIN_STRETCH_S = 4.0
MOVING_MPS = 3.0
CLIPS = ("93", "99", "100")


def stretches(ok, n_min):
    out, i = [], 0
    while i < len(ok):
        if ok[i]:
            j = i
            while j < len(ok) and ok[j]:
                j += 1
            if j - i >= n_min:
                out.append((i, j))
            i = j
        else:
            i += 1
    return out


def stats(segs):
    # The detrend fit and the reversal count need 3 samples or more.
    segs = [x for x in segs if len(x) > 2]
    if not segs:
        return {"error": "no handwheel segment to score: no moving stretch, or a log with no drive-phase rows"}
    rates, flips, dur, p_hi, p_lo = [], 0, 0.0, 0.0, 0.0
    for x in segs:
        r = np.diff(x) * FS
        rates.append(np.abs(r))
        k = np.where(np.abs(r) > REVERSAL_DEG_S)[0]
        s = np.sign(r[k])
        flips += int(np.sum(s[1:] != s[:-1]))
        dur += len(x) / FS
        n = len(x)
        xx = (x - np.polyval(np.polyfit(np.arange(n), x, 1), np.arange(n))) * np.hanning(n)
        P = np.abs(np.fft.rfft(xx)) ** 2
        f = np.fft.rfftfreq(n, 1 / FS)
        p_hi += P[f > 3].sum()
        p_lo += P[f > 0.3].sum()
    r = np.concatenate(rates)
    return {"seconds": round(dur, 1), "rate_p50": round(float(np.percentile(r, 50)), 1),
            "rate_p95": round(float(np.percentile(r, 95)), 1), "rev_per_s": round(flips / dur, 2),
            "hf_frac": round(p_hi / max(p_lo, 1e-12), 3)}


def real_segments(folder, clips=CLIPS):
    segs = []
    for clip in clips:
        d = np.load(Path(folder) / f"final_{clip}.npz")
        ok = d["ok"] & np.isfinite(d["theta"]) & (np.nan_to_num(d["v"]) > MOVING_MPS)
        for i, j in stretches(ok, int(MIN_STRETCH_S * FS)):
            segs.append(d["theta"][i:j].astype(float))
    return segs


def sim_log(path):
    """The drive-phase handwheel and speed of a driver log, from 100 Hz to 20 Hz by 5-sample means."""
    d = np.atleast_1d(np.genfromtxt(path, delimiter=",", names=True))
    if "speed_mps" not in d.dtype.names:
        raise ValueError(f"{path}: no speed_mps column, so the moving stretches are unknown")
    if "phase" in d.dtype.names:
        d = d[d["phase"] == 1]
    # A 20 Hz camera blurs the wheel, so take the mean of each 5 log samples.
    n = len(d) // 5 * 5
    return d["hw_cmd_deg"][:n].reshape(-1, 5).mean(axis=1), d["speed_mps"][:n].reshape(-1, 5).mean(axis=1)


def sim_segments(path):
    # The same moving stretches as real_segments, so that the sim and the real driver are scored alike.
    hw, v = sim_log(path)
    return [hw[i:j] for i, j in stretches(v > MOVING_MPS, int(MIN_STRETCH_S * FS))]


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m beamng.humandriver.benchmark",
                                description="Handwheel statistics of the real driver and of driver logs, at 20 Hz.")
    p.add_argument("logs", nargs="*", type=Path, help="driver CSVs")
    p.add_argument("--real-dir", type=Path,
                   help="the folder with the handwheel traces from the GoPro videos (final_<clip>.npz)")
    p.add_argument("--clips", default=",".join(CLIPS), help="the clips to read from --real-dir")
    args = p.parse_args(sys.argv[1:] if argv is None else argv)
    out = {}
    if args.real_dir:
        out["real_driver"] = stats(real_segments(args.real_dir, [c for c in args.clips.split(",") if c]))
    for path in args.logs:
        try:
            out[path.stem] = stats(sim_segments(path))
        except ValueError as err:
            out[path.stem] = {"error": str(err)}
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
