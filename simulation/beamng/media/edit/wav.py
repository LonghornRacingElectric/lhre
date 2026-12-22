import wave
from pathlib import Path

import numpy as np


def write(path, x, sr, bits=16):
    if bits not in (16, 24):
        raise ValueError(f"bits must be 16 or 24, not {bits}")
    x = np.asarray(x, np.float64)
    if x.ndim == 1:
        x = x[:, None]
    full = 2 ** (bits - 1) - 1
    q = np.clip(np.round(x * full), -full - 1, full).astype("<i4")
    if bits == 16:
        data = q.astype("<i2").tobytes()
    else:
        data = q.view(np.uint8).reshape(-1, 4)[:, :3].tobytes()
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(x.shape[1])
        w.setsampwidth(bits // 8)
        w.setframerate(int(sr))
        w.writeframes(data)
    return path


def read(path):
    with wave.open(str(path), "rb") as w:
        ch, width, sr, n = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
        raw = w.readframes(n)
    if width == 2:
        q = np.frombuffer(raw, "<i2").astype(np.int32)
    elif width == 3:
        b = np.frombuffer(raw, np.uint8).reshape(-1, 3).astype(np.int32)
        q = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
        q = np.where(q >= 1 << 23, q - (1 << 24), q)
    else:
        raise ValueError(f"{path}: {8 * width}-bit samples are not supported")
    return q.reshape(-1, ch) / float(2 ** (8 * width - 1) - 1), sr
