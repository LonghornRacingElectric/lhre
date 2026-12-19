import math
import subprocess

import numpy as np


class SpliceError(ValueError):
    pass


def decode(path, sr):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-ac", "2", "-ar", str(sr),
                          "-f", "f32le", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.float32).reshape(-1, 2).copy()


def onset(x, sr, hop=256, n=1024):
    m = x.mean(axis=1)
    frames = np.lib.stride_tricks.sliding_window_view(m, n)[::hop] * np.hanning(n)
    mag = np.log1p(100 * np.abs(np.fft.rfft(frames, axis=1)))
    flux = np.maximum(np.diff(mag, axis=0), 0).sum(axis=1)
    t = (np.arange(1, len(flux) + 1) * hop + n / 2) / sr
    return t, flux


def splice(x, sr, grid, out_bar, in_bar, xfade_ms=40.0, grid_name="grid"):
    down = np.asarray(grid["downbeats"], float)
    beats = np.asarray(grid["beats"], float)
    if not 1 <= out_bar < in_bar <= len(down):
        raise SpliceError(f"need 1 <= out bar < in bar <= {len(down)} (the grid's bars), "
                          f"not out bar {out_bar} and in bar {in_bar}")
    bars = np.asarray(grid.get("downbeat_bars") or np.arange(1, len(down) + 1), int)
    if len(bars) != len(down):
        raise SpliceError(f"the grid has {len(down)} downbeats but {len(bars)} downbeat_bars")
    if not math.isfinite(xfade_ms) or xfade_ms < 0:
        raise SpliceError(f"the crossfade must be 0 ms or more, not {xfade_ms} ms")
    t_out, t_in = float(down[out_bar - 1]), float(down[in_bar - 1])
    s_out, s_in = int(round(t_out * sr)), int(round(t_in * sr))
    half = int(round(xfade_ms / 1000 * sr / 2))
    if s_out - half < 0 or s_in + half > len(x):
        raise SpliceError("the crossfade runs past the start or the end of the song")
    # cos and sin gains keep the summed power flat through the join, because the two sides are uncorrelated.
    th = (np.arange(2 * half) + 0.5) / (2 * half) * (np.pi / 2)
    join = (x[s_out - half:s_out + half] * np.cos(th)[:, None]
            + x[s_in - half:s_in + half] * np.sin(th)[:, None])
    y = np.concatenate([x[:s_out - half], join, x[s_in + half:]])
    shift = (s_in - s_out) / sr
    # A decoded AAC master can peak above 0 dBFS: scale it to -1 dBFS, so the WAV does not clip.
    peak = float(np.abs(y).max())
    gain = min(1.0, 10 ** (-1 / 20) / peak) if peak > 0 else 1.0
    y = y * gain

    eps = 1e-6
    keep_b = [float(b) for b in beats if b < t_out - eps] + \
             [round(float(b) - shift, 5) for b in beats if b >= t_in - eps]
    sel1, sel2 = down < t_out - eps, down >= t_in - eps
    keep_d = [float(d) for d in down[sel1]] + [round(float(d) - shift, 5) for d in down[sel2]]
    keep_bars = [int(b) for b in bars[sel1]] + [int(b) for b in bars[sel2]]
    info = {
        "duration": len(y) / sr,
        "sample_rate": sr,
        "method": f"spliced from {grid_name}: bars 1-{out_bar - 1} then {in_bar}-end",
        "bpm": grid.get("bpm"),
        "period": grid.get("period"),
        "first_beat": keep_b[0],
        "beats_per_bar": grid.get("beats_per_bar", 4),
        "downbeat_index": int(np.argmin(np.abs(np.asarray(keep_b) - keep_d[0]))),
        "beats": keep_b,
        "downbeats": keep_d,
        "downbeat_bars": keep_bars,
        "gain_db": round(20 * np.log10(gain), 2),
        "splice": {"song_out_s": t_out, "song_in_s": t_in, "at_s": s_out / sr, "shift_s": shift,
                   "out_bar": out_bar, "in_bar": in_bar, "xfade_ms": 2 * half / sr * 1000},
    }
    return y, info, peak


def plot(x, y, sr, info, beats, path, w=4.0):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    sp = info["splice"]
    fig, ax = plt.subplots(3, 1, figsize=(12, 8), sharex=True)
    panels = [(y, sp["at_s"], f"edit: join at {sp['at_s']:.3f} s", np.asarray(info["beats"])),
              (x, sp["song_out_s"], f"source at bar {sp['out_bar']} ({sp['song_out_s']:.3f} s)", beats),
              (x, sp["song_in_s"], f"source at bar {sp['in_bar']} ({sp['song_in_s']:.3f} s)", beats)]
    for axi, (sig, tc, title, bt) in zip(ax, panels, strict=True):
        lo, hi = int(max(0, (tc - w) * sr)), int(min(len(sig), (tc + w) * sr))
        t, f = onset(sig[lo:hi], sr)
        axi.plot(t + lo / sr - tc, f, lw=0.8, color="#2496CF")
        for b in bt[(bt > tc - w) & (bt < tc + w)]:
            axi.axvline(b - tc, color="#E27F00", lw=0.6, alpha=0.7)
        axi.axvline(0, color="k", lw=1.2)
        axi.set_title(title, fontsize=10, loc="left")
        axi.set_ylabel("onset")
    ax[-1].set_xlabel("seconds from the downbeat (black); orange = grid beats")
    fig.tight_layout()
    fig.savefig(path, dpi=90)
    plt.close(fig)
