import wave
from pathlib import Path

import numpy as np

SR = 48000
C_AIR = 343.0


def write_wav(path, x, sr=SR, headroom_db=-1.0):
    x = np.asarray(x, float)
    if x.ndim == 1:
        x = x[:, None]
    if not np.isfinite(x).all():
        raise ValueError(f"{path}: the signal has NaN or infinite samples")
    peak = np.abs(x).max() if x.size else 0.0
    # Callers scale a peak to the headroom exactly, and the product can land 1 ulp above it.
    if peak > 10 ** (headroom_db / 20) * (1 + 1e-9):
        raise ValueError(f"{path}: peak {20 * np.log10(peak):.2f} dB FS is above {headroom_db} dB FS")
    q = np.round(x * (2 ** 23 - 1)).astype("<i4")
    raw = q.reshape(-1).view(np.uint8).reshape(-1, 4)[:, :3].tobytes()
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(x.shape[1])
        w.setsampwidth(3)
        w.setframerate(sr)
        w.writeframes(raw)
    return peak


def read_wav(path):
    with wave.open(str(path), "rb") as w:
        ch, width, n = w.getnchannels(), w.getsampwidth(), w.getnframes()
        sr = w.getframerate()
        raw = w.readframes(n)
    if width == 3:
        b = np.frombuffer(raw, np.uint8).reshape(-1, 3)
        v = (b[:, 0].astype(np.int32) | (b[:, 1].astype(np.int32) << 8) | (b[:, 2].astype(np.int32) << 16))
        v = np.where(v >= 2 ** 23, v - 2 ** 24, v) / 2 ** 23
    elif width == 2:
        v = np.frombuffer(raw, "<i2") / 32768.0
    else:
        raise ValueError(f"{path}: {8 * width}-bit WAV is not supported")
    v = v.reshape(-1, ch)
    return (v[:, 0] if ch == 1 else v), sr


def stereo(x, width=0.0, seed=0):
    x = np.asarray(x, float)
    if x.ndim == 2:
        return x
    if width <= 0:
        return np.stack([x, x], 1)
    side = decorrelate(x, seed) * width
    return np.stack([x + side, x - side], 1) / (1 + width)


def decorrelate(x, seed=0, n_taps=2048):
    from scipy import signal
    rng = np.random.default_rng(seed)
    k = n_taps // 2 + 1
    h = np.fft.irfft(np.exp(1j * rng.uniform(0, 2 * np.pi, k)), n_taps)
    h *= np.hanning(n_taps)
    h /= np.sqrt(np.sum(h ** 2))
    return signal.fftconvolve(x, h)[: len(x)]


def control(t_log, v_log, t_audio, smooth_hz=None):
    from scipy import signal
    y = np.interp(t_audio, t_log, v_log)
    if smooth_hz:
        sos_ = signal.butter(2, smooth_hz, fs=SR, output="sos")
        y = signal.sosfiltfilt(sos_, y)
    return y


def one_pole(x, tau_s, sr=SR):
    from scipy import signal
    a = np.exp(-1.0 / (tau_s * sr))
    return signal.lfilter([1 - a], [1, -a], x)


def smoothstep(x, lo, hi):
    u = np.clip((np.asarray(x, float) - lo) / (hi - lo), 0, 1)
    return u * u * (3 - 2 * u)


def db(x):
    return 10 ** (np.asarray(x, float) / 20)


def sos(kind, f, sr=SR, order=2):
    from scipy import signal
    if kind in ("lp", "hp"):
        return signal.butter(order, f, btype="low" if kind == "lp" else "high", fs=sr, output="sos")
    if kind == "bp":
        lo, hi = f
        return signal.butter(order, [lo, hi], btype="band", fs=sr, output="sos")
    raise ValueError(kind)


def filt(x, kind, f, order=2, axis=0):
    from scipy import signal
    return signal.sosfilt(sos(kind, f, order=order), x, axis=axis)


def peaking(x, f0, gain_db, q, sr=SR):
    from scipy import signal
    a_ = 10 ** (gain_db / 40)
    w0 = 2 * np.pi * f0 / sr
    alpha = np.sin(w0) / (2 * q)
    b = [1 + alpha * a_, -2 * np.cos(w0), 1 - alpha * a_]
    a = [1 + alpha / a_, -2 * np.cos(w0), 1 - alpha / a_]
    return signal.lfilter(b, a, x, axis=0)


def shaped_noise(n, curve, seed, sr=SR):
    rng = np.random.default_rng(seed)
    spec = np.fft.rfft(rng.standard_normal(n))
    f = np.fft.rfftfreq(n, 1 / sr)
    fc, gdb = np.array(curve, float).T
    lf = np.log10(np.maximum(f, 1.0))
    g = np.interp(lf, np.log10(fc), gdb, left=-200, right=-200)
    y = np.fft.irfft(spec * 10 ** (g / 20), n)
    return y / (np.sqrt(np.mean(y ** 2)) + 1e-12)


def pink(n, seed, lo=20.0, hi=20000.0, sr=SR):
    return shaped_noise(n, [(lo, 0), (hi, -10 * np.log10(hi / lo))], seed, sr)


def modal_hit(modes, dur, sr=SR, seed=0, noise_ms=0.0, noise_band=(1500, 9000), noise_db=-12):
    n = int(dur * sr)
    t = np.arange(n) / sr
    rng = np.random.default_rng(seed)
    y = np.zeros(n)
    for f, g, tau in modes:
        if f < sr / 2.2:
            y += db(g) * np.exp(-t / tau) * np.sin(2 * np.pi * f * t + rng.uniform(0, 2 * np.pi))
    # A 0.3 ms attack removes the click of a hard sine onset.
    y *= 1 - np.exp(-t / 0.0003)
    if noise_ms > 0:
        nb = filt(rng.standard_normal(n), "bp", noise_band, order=2) * np.exp(-t / (noise_ms / 1000))
        nb /= np.abs(nb).max() + 1e-12
        y = y / (np.abs(y).max() + 1e-12) + db(noise_db) * nb
    return y / (np.abs(y).max() + 1e-12)


def place(bed, clip, t, gain=1.0, sr=SR):
    i = int(round(t * sr))
    if i >= len(bed):
        return bed
    j0 = max(0, -i)
    i = max(0, i)
    m = min(len(clip) - j0, len(bed) - i)
    if m > 0:
        bed[i:i + m] += gain * clip[j0:j0 + m]
    return bed


def fade(x, t_in=0.0, t_out=0.0, sr=SR):
    x = np.array(x, float)
    n = len(x)
    if t_in > 0:
        k = min(n, int(t_in * sr))
        w = np.sin(0.5 * np.pi * np.arange(k) / k) ** 2
        x[:k] *= w[:, None] if x.ndim == 2 else w
    if t_out > 0:
        k = min(n, int(t_out * sr))
        w = np.cos(0.5 * np.pi * np.arange(k) / k) ** 2
        x[n - k:] *= w[:, None] if x.ndim == 2 else w
    return x


OCTAVES = (63, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)


def room_ir(size, src, ears, rt60, beta=0.86, max_order=8, er_ms=90.0, length_s=None, seed=7, sr=SR):
    from scipy import signal
    lx, ly, lz = size
    if length_s is None:
        length_s = 1.2 * max(rt60.values())
    n = int(length_s * sr)
    t = np.arange(n) / sr
    out = []
    for e, ear in enumerate(ears):
        er = np.zeros(n)
        d0 = np.linalg.norm(np.subtract(src, ear))
        rng_r = range(-max_order, max_order + 1)
        for u in (0, 1):
            for v in (0, 1):
                for w_ in (0, 1):
                    for lx_i in rng_r:
                        for ly_i in rng_r:
                            for lz_i in rng_r:
                                refl = (abs(lx_i - u) + abs(lx_i) + abs(ly_i - v) + abs(ly_i)
                                        + abs(lz_i - w_) + abs(lz_i))
                                if refl == 0 or refl > max_order:
                                    continue
                                img = ((1 - 2 * u) * src[0] + 2 * lx_i * lx, (1 - 2 * v) * src[1] + 2 * ly_i * ly,
                                       (1 - 2 * w_) * src[2] + 2 * lz_i * lz)
                                d = np.linalg.norm(np.subtract(img, ear))
                                tau = (d - d0) / C_AIR + d0 / C_AIR
                                if tau * 1000 > er_ms + 20:
                                    continue
                                k = tau * sr
                                i = int(k)
                                fr = k - i
                                a = beta ** refl * d0 / d
                                if i + 1 < n:
                                    er[i] += a * (1 - fr)
                                    er[i + 1] += a * fr
        # Real walls are not perfect mirrors: a 2 ms noise smear and a gentle top cut.
        rng = np.random.default_rng(seed + 31 * e)
        sm = rng.standard_normal(int(0.002 * sr)) * np.hanning(int(0.002 * sr))
        er = signal.fftconvolve(er, sm / np.sqrt(np.sum(sm ** 2)))[:n]
        er = filt(er, "lp", 7000)
        noise = rng.standard_normal(n)
        spec = np.fft.rfft(noise)
        f = np.fft.rfftfreq(n, 1 / sr)
        bands_hz = np.array(sorted(rt60))
        tail = np.zeros(n)
        lf = np.log2(np.maximum(f, 1))
        for b in bands_hz:
            # Triangular octave weights that sum to 1.
            g = np.clip(1 - np.abs(lf - np.log2(b)), 0, 1)
            if b == bands_hz[0]:
                g[f < b] = 1
            if b == bands_hz[-1]:
                g[f > b] = 1
            tail += np.fft.irfft(spec * g, n) * np.exp(-6.91 * t / rt60[b])
        onset = smoothstep(t * 1000, er_ms * 0.35, er_ms * 1.1)
        tail *= onset
        win = (t * 1000 > er_ms * 0.8) & (t * 1000 < er_ms * 1.2)
        e_er = np.sqrt(np.mean(er[win] ** 2)) + 1e-12
        e_tl = np.sqrt(np.mean(tail[win] ** 2)) + 1e-12
        tail *= e_er / e_tl
        er *= 1 - smoothstep(t * 1000, er_ms * 0.9, er_ms * 1.25)
        out.append(er + tail)
    ir = np.stack(out, 1)
    return ir / np.sqrt(np.sum(ir ** 2) / ir.shape[1])


def reverb(x, ir):
    from scipy import signal
    x = np.asarray(x, float)
    if x.ndim == 1:
        return np.stack([signal.oaconvolve(x, ir[:, c])[: len(x)] for c in range(2)], 1)
    return np.stack([signal.oaconvolve(x[:, c], ir[:, c])[: len(x)] for c in range(2)], 1)


# The BS.1770 K-weighting filters for 48 kHz.
_K1 = ([1.53512485958697, -2.69169618940638, 1.19839281085285], [1.0, -1.69065929318241, 0.73248077421585])
_K2 = ([1.0, -2.0, 1.0], [1.0, -1.99004745483398, 0.99007225036621])


def kweight(x):
    from scipy import signal
    x = np.asarray(x, float)
    if x.ndim == 1:
        x = x[:, None]
    y = signal.lfilter(*_K1, x, axis=0)
    return signal.lfilter(*_K2, y, axis=0)


def loudness(x, sr=SR):
    y = kweight(x) ** 2
    ms = y.sum(1)

    def blocks(win_s, hop_s):
        w, h = int(win_s * sr), int(hop_s * sr)
        if len(ms) < w:
            return np.array([ms.mean()])
        c = np.concatenate([[0], np.cumsum(ms)])
        st = np.arange(0, len(ms) - w + 1, h)
        return (c[st + w] - c[st]) / w

    z = blocks(0.4, 0.1)
    lk = -0.691 + 10 * np.log10(z + 1e-20)
    z1 = z[lk > -70]
    if len(z1) == 0:
        return -np.inf, -np.inf
    rel = -0.691 + 10 * np.log10(z1.mean()) - 10
    z2 = z1[(-0.691 + 10 * np.log10(z1)) > rel]
    integrated = -0.691 + 10 * np.log10(z2.mean())
    st = -0.691 + 10 * np.log10(blocks(3.0, 0.1) + 1e-20)
    return integrated, st.max()


def true_peak_db(x):
    from scipy import signal
    x = np.asarray(x, float)
    if x.ndim == 1:
        x = x[:, None]
    up = signal.resample_poly(x, 4, 1, axis=0)
    return 20 * np.log10(np.abs(up).max() + 1e-12)


def _measured(v):
    return round(float(v), 1) if np.isfinite(v) else None


def report(name, x):
    lufs, st = loudness(x)
    pk = 20 * np.log10(np.abs(x).max() + 1e-12)
    return {"stem": name, "lufs_i": _measured(lufs), "lufs_st_max": _measured(st),
            "peak_dbfs": round(float(pk), 1), "true_peak_dbtp": round(float(true_peak_db(x)), 1),
            "seconds": round(len(x) / SR, 3)}


def spectrogram_png(path, tracks, title="", fmax=12000, events=None):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from scipy import signal
    fig, axes = plt.subplots(len(tracks), 1, figsize=(11, 2.6 * len(tracks)), sharex=True, squeeze=False)
    for ax, (label, x, t0) in zip(axes[:, 0], tracks, strict=True):
        x = np.asarray(x, float)
        if x.ndim == 2:
            x = x.mean(1)
        nperseg = min(2048, len(x))
        f, tt, s = signal.spectrogram(x, SR, nperseg=nperseg, noverlap=min(1536, nperseg - 1), scaling="spectrum")
        sdb = 10 * np.log10(s + 1e-14)
        m = f <= fmax
        ax.pcolormesh(tt + t0, f[m], sdb[m], shading="auto", cmap="magma", vmin=-120, vmax=-30)
        ax.set_ylabel("Hz")
        ax.set_title(label, fontsize=9)
        for te, lab in (events or []):
            ax.axvline(te, color="c", lw=0.6)
            ax.text(te, fmax * 0.92, lab, color="c", fontsize=7)
    axes[-1, 0].set_xlabel("s")
    fig.suptitle(title, fontsize=10)
    fig.tight_layout()
    fig.savefig(path, dpi=90)
    plt.close(fig)
