import json
import math
from pathlib import Path

import numpy as np

from beamng.media.edit.edl import EdlError

SNAP_MODES = ("beat", "bar", "half", "none")


class Grid:
    def __init__(self, beats, period, bpb, down_idx, music_start, downbeats=None, bar_numbers=None,
                 video_len_hint=600.0):
        b = np.asarray(beats, float) - music_start
        lo = b[0] - period * math.ceil((b[0] + 1.0) / period)
        hi = b[-1] + period * math.ceil(video_len_hint / period)
        pre = np.arange(b[0] - period, lo - 1e-9, -period)[::-1]
        post = np.arange(b[-1] + period, hi, period)
        self.idx0 = len(pre)
        self.beats = np.concatenate([pre, b, post])
        self.period = period
        self.bpb = bpb
        self.bpm = 60.0 / period
        if downbeats is None:
            downbeats = (np.asarray(beats, float)[down_idx::bpb]).tolist()
        d = np.asarray(downbeats, float) - music_start
        if not len(d):
            raise EdlError("the beat grid has no downbeat")
        bars = np.asarray(bar_numbers if bar_numbers is not None else range(1, len(d) + 1), int)
        bl = period * bpb
        dpre = np.arange(d[0] - bl, lo - 1e-9, -bl)[::-1]
        dpost = np.arange(d[-1] + bl, hi, bl)
        self.downbeats = np.concatenate([dpre, d, dpost])
        self.bars = np.concatenate([bars[0] - np.arange(len(dpre), 0, -1), bars,
                                    bars[-1] + np.arange(1, len(dpost) + 1)])

    @classmethod
    def from_edl(cls, cfg, music_start, edl_dir):
        if not cfg:
            return None
        if "grid" in cfg:
            path = Path(edl_dir, cfg["grid"])
            if not path.is_file():
                raise EdlError(f"beats.grid: {path} does not exist")
            data = json.loads(path.read_text(encoding="utf-8"))
            if not data.get("beats") or not data.get("period"):
                raise EdlError(f"beats.grid: {path} has no 'beats' and 'period'")
            return cls(data["beats"], data["period"], data.get("beats_per_bar", 4),
                       data.get("downbeat_index", 0), music_start,
                       data.get("downbeats"), data.get("downbeat_bars"))
        if "bpm" in cfg:
            if float(cfg["bpm"]) <= 0:
                raise EdlError("beats.bpm must be positive")
            period = 60.0 / float(cfg["bpm"])
            off = float(cfg.get("offset", 0.0))
            n = int(600 / period)
            return cls([off + k * period for k in range(n)], period,
                       int(cfg.get("beats_per_bar", 4)), int(cfg.get("downbeat", 0)),
                       music_start)
        return None

    def points(self, mode):
        if mode == "beat":
            return self.beats
        if mode == "bar":
            return self.downbeats
        if mode == "half":
            mids = (self.beats[:-1] + self.beats[1:]) / 2
            return np.sort(np.concatenate([self.beats, mids]))
        raise EdlError(f"unknown snap mode {mode!r}: use {' | '.join(SNAP_MODES)}")

    def snap(self, t, mode, after):
        if mode in (None, "none", False):
            return t
        p = self.points(mode)
        p = p[p > after + 1e-6]
        return float(p[np.argmin(np.abs(p - t))])

    def nearest(self, t):
        i = int(np.argmin(np.abs(self.beats - t)))
        return i - self.idx0, t - float(self.beats[i])

    def bar_beat(self, t):
        bt = float(self.beats[int(np.argmin(np.abs(self.beats - t)))])
        j = int(np.searchsorted(self.downbeats, bt + 0.02 * self.period, side="right")) - 1
        if j < 0:
            return "0.0"
        k = int(np.sum((self.beats >= self.downbeats[j] - 0.02 * self.period)
                       & (self.beats < bt - 0.02 * self.period)))
        return f"{self.bars[j]}.{k + 1}"

    def bar_time(self, bar):
        i = np.where(self.bars == bar)[0]
        if not len(i):
            raise EdlError(f"bar {bar} is not in the grid. A splice may have cut it out")
        return float(self.downbeats[i[0]])

    def beat_time(self, n):
        return float(self.beats[n + self.idx0])
