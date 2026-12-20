import subprocess
from pathlib import Path

import numpy as np

SR = 22050
N_FFT = 1024
HOP = 256
FPS = SR / HOP
FINE_WIN = 512
FINE_HOP = 32
PRIOR_BPM = 120.0


class BeatsError(ValueError):
    pass


def load_audio(path):
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-i", str(path),
           "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    if proc.returncode != 0:
        raise BeatsError(f"ffmpeg could not decode {path}: {proc.stderr.decode(errors='replace').strip()}")
    return normalize(np.frombuffer(proc.stdout, dtype=np.float32), path)


def normalize(y, name="the audio"):
    if y.size < SR:
        raise BeatsError(f"{name}: less than 1 s of audio")
    peak = np.max(np.abs(y))
    # The log compression of the envelope must not depend on the level.
    return y / peak if peak > 0 else y


def onset_envelope(y):
    yp = np.pad(y, (N_FFT // 2, N_FFT // 2))
    frames = np.lib.stride_tricks.sliding_window_view(yp, N_FFT)[::HOP]
    win = np.hanning(N_FFT).astype(np.float32)
    logmag = np.empty((len(frames), N_FFT // 2 + 1), np.float32)
    for s in range(0, len(frames), 4096):
        logmag[s:s + 4096] = np.log1p(100.0 * np.abs(np.fft.rfft(frames[s:s + 4096] * win, axis=1)))
    d = np.maximum(np.diff(logmag, axis=0, prepend=logmag[:1]), 0.0)
    n_low = int(200.0 / (SR / N_FFT)) + 1
    return d.sum(axis=1).astype(np.float64), d[:, 1:n_low].sum(axis=1).astype(np.float64)


def detrend(x):
    from scipy import ndimage

    e = np.maximum(x - ndimage.uniform_filter1d(x, int(FPS)), 0.0)
    return e / (e.std() + 1e-12)


def attack_function(y):
    y = y.astype(np.float64)
    y = np.append(y[0], y[1:] - 0.97 * y[:-1])
    c = np.concatenate([[0.0], np.cumsum(y ** 2)])
    ends = np.arange(FINE_WIN, len(y) + 1, FINE_HOP)
    e_db = 10.0 * np.log10((c[ends] - c[ends - FINE_WIN]) / FINE_WIN + 1e-7)
    rise = np.maximum(np.diff(e_db, prepend=e_db[0]), 0.0)
    # A rise between two window ends comes from the samples between them.
    return (ends - FINE_HOP / 2) / SR, rise


def parabolic(x, i):
    if i <= 0 or i >= len(x) - 1:
        return float(i)
    a, b, c = x[i - 1], x[i], x[i + 1]
    den = a - 2 * b + c
    return float(i) if den == 0 else i + 0.5 * (a - c) / den


def peaks(times, x):
    i = np.flatnonzero((x[1:-1] > x[:-2]) & (x[1:-1] >= x[2:]) & (x[1:-1] > 0)) + 1
    a, b, c = x[i - 1], x[i], x[i + 1]
    den = a - 2 * b + c
    off = np.where(den != 0, 0.5 * (a - c) / np.where(den != 0, den, 1), 0.0)
    dt = times[1] - times[0]
    return times[i] + off * dt, b


def estimate_period(env, min_bpm, max_bpm):
    n = len(env)
    x = env - env.mean()
    nfft = 1 << int(np.ceil(np.log2(2 * n)))
    spec = np.fft.rfft(x, nfft)
    acf = np.fft.irfft(spec * np.conj(spec), nfft)[:n]
    acf /= n - np.arange(n)
    acf /= acf[0]

    lo = max(1, int(np.floor(60 * FPS / max_bpm)))
    hi = min(int(np.ceil(60 * FPS / min_bpm)), n // 2)
    if hi <= lo:
        raise BeatsError("the audio is too short for the tempo range")
    lags = np.arange(lo, hi + 1)
    prior = np.exp(-0.5 * np.log2(60 * FPS / lags / PRIOR_BPM) ** 2)
    lag = parabolic(acf, int(lags[np.argmax(np.clip(acf[lags], 0, None) * prior)]))
    lag = float(np.clip(lag, 60 * FPS / max_bpm, 60 * FPS / min_bpm))

    # The peak at m beats is m times more precise: double m while the peak stays clear.
    m = 2
    while m * lag < n / 2:
        c = int(round(m * lag))
        j = c - 3 + int(np.argmax(acf[c - 3:c + 4]))
        if j in (c - 3, c + 3):
            break
        lag = parabolic(acf, j) / m
        m *= 2
    return lag


def comb_scores(env_s, lag, phases):
    k = np.arange(int(len(env_s) / lag) + 1)
    pos = phases[:, None] + k[None, :] * lag
    vals = np.interp(pos, np.arange(len(env_s)), env_s, right=np.nan)
    return np.nanmean(vals, axis=1)


def fit_grid(pt, ph, a, period, t_end, wins, fix_period=False):
    hit_rate, rms = 0.0, np.inf
    for win in wins:
        ks = np.arange(np.ceil(-a / period), np.floor((t_end - a) / period) + 1)
        pred = a + ks * period
        lo = np.searchsorted(pt, pred - win)
        hi = np.searchsorted(pt, pred + win)
        sel = [(k, i0 + int(np.argmax(ph[i0:i1]))) for k, i0, i1 in zip(ks, lo, hi, strict=True) if i1 > i0]
        if len(sel) < 4:
            break
        k = np.array([s[0] for s in sel])
        j = np.array([s[1] for s in sel])
        t, w = pt[j], ph[j]
        keep = np.ones(len(k), bool)
        for _ in range(2):
            if fix_period:
                a = np.average(t[keep] - k[keep] * period, weights=w[keep])
            else:
                period, a = np.polyfit(k[keep], t[keep], 1, w=np.sqrt(w[keep]))
            r = t - (a + k * period)
            mad = 1.4826 * np.median(np.abs(r[keep] - np.median(r[keep])))
            keep = np.abs(r) <= max(3 * mad, 0.003)
        hit_rate = keep.sum() / len(ks)
        rms = float(np.sqrt(np.mean(r[keep] ** 2)))
    return float(a), float(period), float(hit_rate), rms


def grid_residuals(pt, ph, beats, win=0.02):
    lo = np.searchsorted(pt, beats - win)
    hi = np.searchsorted(pt, beats + win)
    r = np.array([pt[i0 + int(np.argmax(ph[i0:i1]))] - b
                  for b, i0, i1 in zip(beats, lo, hi, strict=True) if i1 > i0])
    if len(r) < 4:
        return 0.0, float("inf")
    mad = 1.4826 * np.median(np.abs(r - np.median(r)))
    keep = np.abs(r - np.median(r)) <= max(3 * mad, 0.003)
    return float(keep.sum() / len(beats)), float(np.sqrt(np.mean(r[keep] ** 2)))


def dp_track(env, lag, tightness=100.0):
    n = len(env)
    offs = np.arange(-int(round(2 * lag)), -int(round(lag / 2)) + 1)
    penalty = -tightness * np.log(-offs / lag) ** 2
    cum = env.copy()
    back = np.full(n, -1)
    for t in range(n):
        z = t + offs
        ok = z >= 0
        if not ok.any():
            continue
        cand = cum[z[ok]] + penalty[ok]
        j = int(np.argmax(cand))
        if cand[j] > 0:
            cum[t] = env[t] + cand[j]
            back[t] = z[ok][j]
    tail = max(0, n - int(lag))
    t = tail + int(np.argmax(cum[tail:]))
    out = [t]
    while back[t] >= 0:
        t = back[t]
        out.append(t)
    return np.array(out[::-1])


def analyze(y, bpm=None, offset=None, beats_per_bar=4, downbeat=None, min_bpm=70.0, max_bpm=180.0):
    from scipy import ndimage

    if offset is not None and bpm is None:
        raise BeatsError("offset needs bpm")
    if bpm is not None and bpm <= 0:
        raise BeatsError("bpm must be positive")
    if min_bpm >= max_bpm:
        raise BeatsError("min bpm must be below max bpm")
    y = normalize(np.asarray(y, np.float32))
    duration = len(y) / SR
    flux, low_flux = onset_envelope(y)
    env = detrend(flux)
    env_s = ndimage.gaussian_filter1d(env, 1.0)
    t_env = np.arange(len(env)) / SR * HOP
    pt_c, ph_c = peaks(t_env, env_s)
    t_fine, rise = attack_function(y)
    pt_f, ph_f = peaks(t_fine, rise)

    if bpm is not None and offset is not None:
        period, a = 60.0 / bpm, offset
        method = "manual"
    elif not env.any():
        raise BeatsError("the audio has no onsets to estimate the beat grid from: give bpm and offset")
    else:
        lag = 60 * FPS / bpm if bpm else estimate_period(env, min_bpm, max_bpm)
        phases = np.arange(0, lag, 0.25)
        phase = phases[int(np.argmax(comb_scores(env_s, lag, phases)))]
        a, period = phase / FPS, lag / FPS
        fix = bpm is not None
        a, period, _, _ = fit_grid(pt_c, ph_c, a, period, duration,
                                   [0.15 * period, 0.1 * period, 0.06], fix)
        a_c, p_c = a, period
        a_f, p_f, _, _ = fit_grid(pt_f, ph_f, a, period, duration, [0.04, 0.025, 0.02], fix)
        ends = np.array([0.0, duration])
        # The attack fit wins only if it is a small correction of the flux fit.
        if np.max(np.abs((a_f + ends / p_c * p_f) - (a_c + ends))) < 0.04:
            a, period = a_f, p_f
        method = "manual-tempo" if bpm else "estimated"

    first = a - period * np.floor(a / period)
    beats = first + period * np.arange(int(np.floor((duration - first) / period)) + 1)
    beats = beats[beats < duration]
    if not len(beats):
        raise BeatsError(f"the grid has no beat inside the {duration:.2f} s of audio")

    hit_rate, rms = grid_residuals(pt_f, ph_f, beats)
    lag_f = period * FPS
    phases = (first * FPS + np.arange(0, lag_f, 0.25)) % lag_f
    sc = comb_scores(env_s, lag_f, phases)
    contrast = float(max(0.0, (sc[0] - np.median(sc)) / (sc[0] + 1e-12)))
    confidence = contrast * hit_rate * np.exp(-0.5 * (rms * 1000 / 15.0) ** 2) if np.isfinite(rms) else 0.0

    # Snares on 2 and 4 are broadband, so the low band (kick and bass) leads the downbeat guess.
    bpb = beats_per_bar
    fr = np.round(beats * FPS).astype(int)

    def accent(x):
        v = np.array([x[max(0, f - 2):f + 3].max() for f in np.clip(fr, 0, len(x) - 1)])
        return v / (v.mean() + 1e-12)
    acc = accent(low_flux) + 0.25 * accent(flux)
    db_scores = [float(acc[j::bpb].mean()) if len(acc[j::bpb]) else 0.0 for j in range(bpb)]
    db_index = downbeat % bpb if downbeat is not None else int(np.argmax(db_scores))
    if db_index >= len(beats):
        raise BeatsError(f"downbeat index {db_index} is past the last beat: the grid has {len(beats)} beats")

    tracked = dp_track(env_s, period * FPS) / FPS
    shift = float(np.median([b - tracked[np.argmin(np.abs(tracked - b))] for b in beats])) if len(tracked) else 0.0
    if abs(shift) > 0.04:
        shift = 0.0
    tracked = tracked + shift
    tracked = tracked[(tracked >= 0) & (tracked < duration)]

    out = {
        "duration": round(duration, 4),
        "sample_rate": SR,
        "method": method,
        "bpm": round(60.0 / period, 4),
        "period": round(period, 6),
        "first_beat": round(float(first), 4),
        "beats_per_bar": bpb,
        "downbeat_index": db_index,
        "beats": [round(float(b), 4) for b in beats],
        "downbeats": [round(float(b), 4) for b in beats[db_index::bpb]],
        "confidence": round(float(confidence), 3),
        "comb_contrast": round(contrast, 3),
        "attack_hit_rate": round(hit_rate, 3),
        "attack_rms_ms": round(rms * 1000, 2) if np.isfinite(rms) else None,
        "downbeat_scores": [round(s, 3) for s in db_scores],
        # The mean interval, because the median is quantized to whole 11.6 ms frames.
        "tracked_bpm": round(60.0 * (len(tracked) - 1) / (tracked[-1] - tracked[0]), 3) if len(tracked) > 2 else None,
        "tracked_beats": [round(float(b), 4) for b in tracked],
    }
    return out, (t_env, env_s, t_fine, rise)


def analyze_file(path, **kw):
    out, plot_data = analyze(load_audio(path), **kw)
    return {"audio": str(Path(path).resolve()).replace("\\", "/"), **out}, plot_data


def plot(out, plot_data, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    t_env, env_s, t_fine, rise = plot_data
    beats, downs = np.array(out["beats"]), np.array(out["downbeats"])
    dur = out["duration"]
    spans = [(0, dur, "whole file"), (0, min(8.0, dur), "first 8 s"),
             (max(0.0, dur - 8.0), dur, "last 8 s")]
    fig, axes = plt.subplots(3, 1, figsize=(18, 10))
    for ax, (t0, t1, name) in zip(axes, spans, strict=True):
        m = (t_env >= t0) & (t_env <= t1)
        ax.plot(t_env[m], env_s[m], color="#1f4e79", lw=0.8, label="onset envelope")
        if name != "whole file":
            mf = (t_fine >= t0) & (t_fine <= t1)
            scale = env_s[m].max() / (rise[mf].max() + 1e-12)
            ax.plot(t_fine[mf], rise[mf] * scale, color="#ff9404", lw=0.6, alpha=0.8,
                    label="attack rise (scaled)")
        for b in beats[(beats >= t0) & (beats <= t1)]:
            ax.axvline(b, color="0.55", lw=0.6, ls="--")
        for b in downs[(downs >= t0) & (downs <= t1)]:
            ax.axvline(b, color="#c00000", lw=1.2)
        ax.set_xlim(t0, t1)
        ax.set_ylabel(name)
        if name != "whole file":
            ax.legend(loc="upper right", fontsize=8)
    axes[-1].set_xlabel("time (s)")
    fig.suptitle(f"{Path(out.get('audio', 'audio')).name}: {out['bpm']:.3f} bpm, first beat "
                 f"{out['first_beat']:.3f} s, downbeat index {out['downbeat_index']}, "
                 f"{out['method']}, confidence {out['confidence']:.2f}   "
                 f"(grey = beats, red = downbeats)")
    fig.tight_layout()
    fig.savefig(path, dpi=90)
    plt.close(fig)
