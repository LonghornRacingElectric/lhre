import numpy as np

from beamng.media.edit import wav
from beamng.media.edit.edl import OUT as EDIT_OUT

SR = 48000
OUT = EDIT_OUT.parent / "placeholder"


def _add(buf, sig, t0, sr, gain=1.0, pan=0.0):
    i0 = int(round(t0 * sr))
    if i0 >= len(buf):
        return
    sig = sig[: len(buf) - i0]
    ang = (pan + 1.0) * np.pi / 4.0
    buf[i0 : i0 + len(sig), 0] += gain * np.cos(ang) * sig
    buf[i0 : i0 + len(sig), 1] += gain * np.sin(ang) * sig


def _sos(x, sr, fc, kind, order):
    from scipy import signal

    return signal.sosfilt(signal.butter(order, fc, kind, fs=sr, output="sos"), x)


def _highpass(x, sr, fc, order=4):
    return _sos(x, sr, fc, "highpass", order)


def _lowpass(x, sr, fc, order=4):
    return _sos(x, sr, fc, "lowpass", order)


def _bandpass(x, sr, lo, hi, order=2):
    return _sos(x, sr, [lo, hi], "bandpass", order)


def kick(sr, f_hi=120.0, f_lo=45.0, decay=0.12):
    t = np.arange(int(0.45 * sr)) / sr
    f = f_lo + (f_hi - f_lo) * np.exp(-t / 0.035)
    body = np.sin(2 * np.pi * np.cumsum(f) / sr)
    env = np.exp(-t / decay) * np.minimum(1.0, t / 0.001)
    click = 0.25 * np.sin(2 * np.pi * 1800.0 * t) * np.exp(-t / 0.003)
    return body * env + click


def hat(sr, rng, decay=0.012):
    t = np.arange(int(0.08 * sr)) / sr
    return _highpass(rng.standard_normal(len(t)), sr, 6000.0) * np.exp(-t / decay)


def crash(sr, rng):
    t = np.arange(int(0.8 * sr)) / sr
    return _highpass(rng.standard_normal(len(t)), sr, 3500.0) * np.exp(-t / 0.18)


def _saw(f, t, n_harm=8):
    return sum(np.sin(2 * np.pi * h * f * t) / h for h in range(1, n_harm + 1))


def make_music(bpm=120.0, first_beat=0.370, duration=40.0, sr=SR, beats_per_bar=4,
               seed=1, missing_kick_frac=0.0, noise_db=None, jitter_db=0.0):
    rng = np.random.default_rng(seed)
    period = 60.0 / bpm
    n = int(round(duration * sr))
    buf = np.zeros((n, 2))
    k_sig = kick(sr)
    beats = first_beat + period * np.arange(int(np.floor((duration - first_beat) / period)) + 1)
    beats = beats[beats < duration]

    def jit():
        return 10 ** (rng.uniform(-jitter_db, jitter_db) / 20) if jitter_db else 1.0

    for k, tb in enumerate(beats):
        accent = k % beats_per_bar == 0
        if accent:
            _add(buf, k_sig, tb, sr, 1.0 * jit())
            _add(buf, crash(sr, rng), tb, sr, 0.30 * jit(), pan=-0.3)
        elif rng.random() >= missing_kick_frac:
            _add(buf, k_sig, tb, sr, 0.75 * jit())
        _add(buf, hat(sr, rng), tb, sr, 0.16 * jit(), pan=0.35)
        _add(buf, hat(sr, rng), tb + period / 2, sr, 0.12 * jit(), pan=0.35)

    roots = [55.00, 43.65, 65.41, 49.00]
    chords = [(220.0, 261.63, 329.63), (174.61, 220.0, 261.63),
              (261.63, 329.63, 392.0), (196.0, 246.94, 293.66)]
    bar = period * beats_per_bar
    for b, t0 in enumerate(beats[::beats_per_bar]):
        length = min(bar, duration - t0)
        t = np.arange(int(length * sr)) / sr
        env = np.minimum(1.0, t / 0.015) * np.minimum(1.0, (length - t) / 0.05)
        _add(buf, 0.10 * _saw(roots[b % 4], t) * env, t0, sr)
        pad_env = np.minimum(1.0, t / 0.3) * np.minimum(1.0, (length - t) / 0.2)
        for f in chords[b % 4]:
            _add(buf, 0.03 * np.sin(2 * np.pi * f * 0.998 * t) * pad_env, t0, sr, pan=-0.8)
            _add(buf, 0.03 * np.sin(2 * np.pi * f * 1.002 * t) * pad_env, t0, sr, pan=0.8)

    if noise_db is not None:
        buf += 10 ** (noise_db / 20) * rng.standard_normal(buf.shape)
    return buf, beats, beats[::beats_per_bar]


def buzzer(sr=SR, dur=1.2, f=440.0):
    t = np.arange(int(dur * sr)) / sr
    # Odd harmonics below 0.45 sr only, so the square wave does not alias.
    sq = sum(np.sin(2 * np.pi * h * f * t) / h for h in range(1, int(0.45 * sr / f), 2))
    second = _saw(2 * f * 1.006, t, n_harm=10)
    x = sq + 0.25 * second
    x *= 1.0 + 0.25 * np.sin(2 * np.pi * 50.0 * t)
    x = np.tanh(1.5 * x / np.max(np.abs(x)))
    env = np.minimum(1.0, t / 0.008) * np.minimum(1.0, (dur - t) / 0.06)
    return np.stack([x * env, x * env], axis=1)


def garage_door(sr=SR, dur=4.0, seed=3):
    rng = np.random.default_rng(seed)
    n = int(dur * sr)
    t = np.arange(n) / sr
    stop = 3.55

    brown = np.cumsum(rng.standard_normal(n))
    brown = _lowpass(_highpass(brown, sr, 25.0, order=2), sr, 250.0)
    brown /= np.std(brown)
    f_motor = 55.0 + 1.5 * np.sin(2 * np.pi * 0.7 * t)
    ph = 2 * np.pi * np.cumsum(f_motor) / sr
    hum = np.sin(ph) + 0.5 * np.sin(2 * ph) + 0.25 * np.sin(3 * ph) + 0.1 * np.sin(5.4 * ph)
    run = np.minimum(1.0, t / 0.25) * np.clip((stop + 0.15 - t) / 0.15, 0.0, 1.0)

    mono = (0.6 * brown + 0.25 * hum / 1.5) * run
    buf = np.stack([mono, mono], axis=1)

    tc = 0.3
    while tc < stop - 0.1:
        tt = np.arange(int(0.08 * sr)) / sr
        thump = np.sin(2 * np.pi * 90.0 * tt) * np.exp(-tt / 0.03)
        _add(buf, thump, tc, sr, 0.45 * rng.uniform(0.7, 1.0), pan=rng.uniform(-0.3, 0.3))
        tc += 0.32 + rng.uniform(-0.03, 0.03)
    for tr in np.sort(rng.uniform(0.2, stop, int(stop * 10))):
        ln = rng.uniform(0.015, 0.04)
        tt = np.arange(int(ln * sr)) / sr
        r = _bandpass(rng.standard_normal(len(tt)), sr, 800.0, 3500.0) * np.exp(-tt / (ln / 3))
        _add(buf, r, tr, sr, rng.uniform(0.1, 0.5), pan=rng.uniform(-0.7, 0.7))
    tt = np.arange(int(0.45 * sr)) / sr
    _add(buf, np.sin(2 * np.pi * 70.0 * tt) * np.exp(-tt / 0.08), stop, sr, 1.0)
    burst = _bandpass(rng.standard_normal(len(tt)), sr, 600.0, 3000.0) * np.exp(-tt / 0.06)
    _add(buf, burst, stop + 0.005, sr, 0.5, pan=0.2)
    fade = np.minimum(1.0, (dur - t) / 0.1)[:, None]
    return buf * fade


def normalize(x, peak_db):
    return x * (10 ** (peak_db / 20) / np.max(np.abs(x)))


def write_all(out, stdout):
    music, _, _ = make_music()
    files = {"music_120bpm.wav": normalize(music, -1.0), "buzzer.wav": normalize(buzzer(), -3.0),
             "garage_door.wav": normalize(garage_door(), -3.0)}
    for name, x in files.items():
        path = wav.write(out / name, x, SR, bits=16)
        stdout.write(f"wrote {path}  {len(x) / SR:.2f} s  peak {20 * np.log10(np.max(np.abs(x))):.1f} dBFS\n")
    return [out / name for name in files]
