"""Render an overlay video from a config file.

    py overlay_video.render my.yaml
    py overlay_video.render my.yaml --preview 160.9 frame.png

`py` runs Python with -I. See README.md, "Pipeline".

The config chooses the clip window, the inputs, the panels and their
channels, and the outputs. See README.md for the panel types.
"""

import argparse
import contextlib
import datetime as dt
import os
import subprocess
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from orion_steering import steering
from overlay_video import config as cfgmod
from overlay_video import encode
from overlay_video import stabilize
from overlay_video.export import load_export
from overlay_video.gopro import gps5_locked
from overlay_video.sync import SyncFailed, enu, load_sync, vertical_rate

S = 2                         # supersampling for anti-aliased drawing
WHITE, GRAY = (240, 240, 240, 255), (160, 160, 160, 255)
FONT_DIRS = ("C:/Windows/Fonts", "/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/TTF",
             "/Library/Fonts", "/System/Library/Fonts/Supplemental")
FONT_FILES = {
    "sans": ("segoeui.ttf", "DejaVuSans.ttf", "Arial.ttf"),
    "semibold": ("seguisb.ttf", "DejaVuSans-Bold.ttf", "Arial Bold.ttf"),
    "mono": ("consola.ttf", "DejaVuSansMono.ttf", "Courier New.ttf"),
    "mono_bold": ("consolab.ttf", "DejaVuSansMono-Bold.ttf", "Courier New Bold.ttf"),
}


class Fonts:
    def __init__(self, overrides=None):
        self.files = {k: ((overrides or {}).get(k),) + v for k, v in FONT_FILES.items()}
        self.cache = {}

    def __call__(self, kind, size):
        key = (kind, size)
        if key not in self.cache:
            font = None
            for name in self.files.get(kind, self.files["sans"]):
                for d in ("",) + FONT_DIRS:
                    path = os.path.join(d, name) if name and d else name
                    if path and os.path.isfile(path):
                        font = ImageFont.truetype(path, size)
                        break
                if font:
                    break
            self.cache[key] = font or ImageFont.load_default(size)
        return self.cache[key]


def build_channels(cfg, tel, gp, t0, yaw_sign=1.0):
    """All channels on the packet clock, including the decoded steering and the yaw model.

    `yaw_sign` is the gyro sign that the sync found. `steering.yaw_model.sign`
    overrides it.
    """
    ch = dict(tel)
    t = tel["t_logger_s"]
    st_cfg = cfg["steering"]
    if "steer_col_angle" in tel:
        u = steering.unwrap(t, tel["steer_col_angle"])
        theta0 = st_cfg.get("theta0_deg", steering.ORION_THETA0_DEG)
        col = steering.column_angle(u.theta, theta0)
        ch["steer_column_deg"] = np.where(u.status == "ok", col, np.nan)
        ch["steer_clamp"] = (u.status == "clamp").astype(float)
        ch["steer_theta0"] = theta0
    ym = st_cfg.get("yaw_model")
    if ym and gp is not None and "speed_mps" in tel:
        r = ym.get("sign", yaw_sign) * vertical_rate(gp["GYRO"], gp["ACCL"])
        r_t = np.interp(t + ym.get("lag_s", 0.0) - t0, gp["GYRO_t"], r, left=np.nan, right=np.nan)
        v = tel["speed_mps"]
        wb = ym.get("wheelbase_m", steering.ORION_WHEELBASE_M)
        rw = np.degrees(np.arctan(wb * r_t / np.maximum(v, 0.5))) + ym.get("understeer_deg_per_g", 0.0) / 9.81 * v * r_t
        lock = ym.get("lock_deg", 122.0)
        model = np.clip(ym["ratio"] * rw, -lock, lock)
        ch["steer_yaw_model_deg"] = np.where(v > ym.get("min_speed_mps", 6.0), model, np.nan)
    return ch


class Renderer:
    def __init__(self, cfg):
        self.cfg = cfg
        self.fonts = Fonts(cfg.get("fonts"))
        ins = cfg["inputs"]
        yaw_sign = 1.0
        if ins.get("sync_json"):
            try:
                self.t0, yaw_sign = load_sync(ins["sync_json"])
            except SyncFailed as e:
                raise cfgmod.ConfigError(f"{e} (inputs.clip_t0_logger_s instead of sync_json)") from None
        else:
            self.t0 = float(ins["clip_t0_logger_s"])
        self.tel = load_export(ins["telemetry_csv"])
        self.gp = dict(np.load(ins["gopro_npz"])) if ins.get("gopro_npz") else None
        self.ch = build_channels(cfg, self.tel, self.gp, self.t0, yaw_sign)
        self.tc = self.tel["t_logger_s"] - self.t0          # telemetry sample clip times
        self._maps = {}
        v = cfg["video"]
        if v.get("stabilization") == "undo" and "IORI" not in (self.gp or {}):
            raise cfgmod.ConfigError(f"{ins['gopro_npz']} has no IORI stream. Run overlay_video.gopro again.")

    def unstabilize(self, frame, T):
        """The frame turned back by the IORI sample of clip time T, or the frame itself with stabilization: keep."""
        v = self.cfg["video"]
        if v.get("stabilization") != "undo":
            return frame
        h, w = frame.shape[:2]
        q = self.gp["IORI"][stabilize.sample_index(self.gp["IORI_t"], T)]
        m = stabilize.undo_homography(q, v["focal_px"] * w / v["source_width"], (w, h))
        im = Image.fromarray(frame).transform((w, h), Image.Transform.PERSPECTIVE, stabilize.pil_coeffs(m),
                                         Image.Resampling.BILINEAR)
        return np.asarray(im).copy()

    # ---- channel access
    def series(self, name):
        if name not in self.ch:
            raise KeyError(f"no channel '{name}'. Have: {', '.join(sorted(k for k in self.ch if not k.startswith('_')))}")
        return self.ch[name]

    def value(self, name, T, max_gap_s=0.4):
        x = self.series(name)
        ok = np.isfinite(x)
        tt, xx = self.tc[ok], x[ok]
        k = np.searchsorted(tt, T)
        if k == 0 or k >= len(tt) or tt[k] - tt[k - 1] > max_gap_s:
            return np.nan
        w = (T - tt[k - 1]) / (tt[k] - tt[k - 1])
        return float(xx[k - 1] * (1 - w) + xx[k] * w)

    # ---- panels
    def _canvas(self, p):
        w, h = p["size"]
        im = Image.new("RGBA", (w * S, h * S), p["background"])
        return im, ImageDraw.Draw(im)

    def strip(self, p, T):
        im, d = self._canvas(p)
        w, h = p["size"]
        x0, x1 = 64 * S, (w - 14) * S
        win = p["window_s"]
        def X(t): return x0 + (t - (T - win)) / win * (x1 - x0)
        f13 = self.fonts("sans", 13 * S)
        if p.get("title"):
            d.text((12 * S, 8 * S), p["title"], font=self.fonts("semibold", 17 * S), fill=WHITE)
        y = p.get("top", 44)
        m = (self.tc >= T - win) & (self.tc <= T)
        legend = []
        for row in p["rows"]:
            ya, yb = y * S, (y + row["height"]) * S
            lo, hi = row["range"]
            def Y(v, ya=ya, yb=yb, lo=lo, hi=hi): return yb - (np.clip(v, lo, hi) - lo) / (hi - lo) * (yb - ya)
            for tick in row.get("ticks", [lo, hi]):
                d.line([(x0, Y(tick)), (x1, Y(tick))], fill=(255, 255, 255, 110 if tick == 0 else 40), width=S)
                d.text((x0 - 8 * S, Y(tick)), f"{tick:+g}" if tick and lo < 0 else f"{tick:g}", font=f13, fill=GRAY, anchor="rm")
            for ref in row.get("ref_lines", []):
                yy = Y(ref["value"])
                for xx in np.arange(x0, x1, 14 * S):
                    d.line([(xx, yy), (min(xx + 7 * S, x1), yy)], fill=(255, 255, 255, 90), width=S)
                if ref.get("label"):
                    d.text((x1, yy - 2 * S), ref["label"], font=self.fonts("sans", 12 * S), fill=GRAY, anchor="rb")
            for s in row["series"]:
                vals = self.series(s["channel"])[m]
                ts = self.tc[m]
                col = s["rgba"]
                if s.get("label"):
                    legend.append((s["label"], s["style"], col))
                if s["style"] == "dots":
                    xmask = self.series(s["x_where"])[m] > 0 if s.get("x_where") else np.zeros(len(ts), bool)
                    raw = self.series(s.get("x_value_channel", s["channel"]))[m]
                    r = 3 * S
                    for tt, vv, isx in zip(ts, raw, xmask, strict=True):
                        if not np.isfinite(vv):
                            continue
                        cx, cy = X(tt), Y(vv)
                        if isx:
                            d.line([(cx - r, cy - r), (cx + r, cy + r)], fill=col, width=S)
                            d.line([(cx - r, cy + r), (cx + r, cy - r)], fill=col, width=S)
                        else:
                            d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=col)
                    continue
                gap = s.get("max_gap_s", 0.4)       # break the line over longer gaps
                seg, last_t = [], None
                for tt, vv in zip(ts, vals, strict=True):
                    if not np.isfinite(vv):
                        continue
                    if seg and tt - last_t > gap:
                        self._draw_seg(d, seg, s, yb)
                        seg = []
                    seg.append((X(tt), Y(vv)))
                    last_t = tt
                self._draw_seg(d, seg, s, yb)
            if row.get("label"):
                lab_col = row["series"][0]["rgba"]
                d.text((x0 + 6 * S, ya + 2 * S), row["label"], font=self.fonts("semibold", 13 * S), fill=lab_col)
            y += row["height"] + row.get("gap", 16)
        yb = (y - p["rows"][-1].get("gap", 16)) * S
        for k in range(int(np.ceil(T - win)), int(T) + 1):
            d.line([(X(k), yb), (X(k), yb + 5 * S)], fill=GRAY, width=S)
        d.text((x0, yb + 7 * S), f"last {win:g} s", font=f13, fill=GRAY)
        d.text((x1, yb + 7 * S), "now", font=f13, fill=GRAY, anchor="ra")
        lx = (w - 14) * S
        for label, style, col in reversed(legend):
            tw = d.textlength(label, font=f13)
            d.text((lx, 19 * S), label, font=f13, fill=WHITE, anchor="rm")
            if style == "dots":
                d.ellipse([lx - tw - 13 * S, 16 * S, lx - tw - 7 * S, 22 * S], fill=col)
            else:
                d.line([(lx - tw - 24 * S, 19 * S), (lx - tw - 6 * S, 19 * S)], fill=col, width=3 * S)
            lx -= tw + 40 * S
        return im

    @staticmethod
    def _draw_seg(d, seg, s, ybase):
        if len(seg) < 2:
            return
        col = s["rgba"]
        if s["style"] == "fill":
            d.polygon(seg + [(seg[-1][0], ybase), (seg[0][0], ybase)], fill=col[:3] + (70,))
        d.line(seg, fill=col, width=int(s.get("width", 2)) * S, joint="curve")

    def map(self, p, T):
        key = id(p)
        if key not in self._maps:
            self._maps[key] = self._map_base(p)
        base, m2p, tracks = self._maps[key]
        im = base.copy()
        d = ImageDraw.Draw(im)
        trail = p.get("trail_s", 8.0)
        for src, (tt, xx, yy) in tracks.items():
            if src == "telemetry":
                k = (tt > T - trail) & (tt <= T)
                if k.sum() > 1:
                    d.line([m2p(a, b) for a, b in zip(xx[k], yy[k], strict=True)], fill=(255, 255, 255, 230), width=3)
        for t in p["tracks"]:
            tt, xx, yy = tracks[t["source"]]
            if not len(tt) or T < tt[0] or T > tt[-1]:
                continue
            px, py = m2p(np.interp(T, tt, xx), np.interp(T, tt, yy))
            if t["source"] == "gopro":
                d.ellipse([px - 9, py - 9, px + 9, py + 9], outline=t["rgba"], width=3)
            else:
                d.ellipse([px - 6, py - 6, px + 6, py + 6], fill=t["rgba"], outline=WHITE, width=2)
        return im

    def _map_base(self, p):
        w, h = p["size"]
        tel = self.tel
        fixes = {"telemetry": (self.tc, tel["lat"], tel["lon"])}
        if self.gp is not None:
            lk = gps5_locked(self.gp)
            fixes["gopro"] = (self.gp["GPS5_t"][lk], self.gp["GPS5"][lk, 0], self.gp["GPS5"][lk, 1])
        else:
            fixes["gopro"] = (np.array([]), np.array([]), np.array([]))
        # The origin is the car's median position, or the GoPro's when the export has no position.
        lat0 = lon0 = 0.0
        for _, la, lo in fixes.values():
            f = np.isfinite(la) & np.isfinite(lo)
            if f.any():
                lat0, lon0 = float(np.median(la[f])), float(np.median(lo[f]))
                break
        tracks = {}
        for src, (tt, la, lo) in fixes.items():
            x, y = enu(la, lo, lat0, lon0)
            f = np.isfinite(tt) & np.isfinite(x) & np.isfinite(y)
            tracks[src] = (tt[f], x[f], y[f])
        v = self.cfg["video"]
        lo, hi = p.get("extent_clip_s", [v["start_s"] - 30, v["start_s"] + v["duration_s"] + 30])
        sel = {k: (tt >= lo) & (tt <= hi) for k, (tt, _, _) in tracks.items()}
        bx = np.concatenate([tracks[k][1][sel[k]] for k in tracks])
        by = np.concatenate([tracks[k][2][sel[k]] for k in tracks])
        pad, top = 18, 34
        empty = not len(bx)
        if empty:
            # No position in the window: blank lat/lon cells and no GoPro lock. Draw the panel without a track.
            bx = by = np.zeros(1)
        sc = min((w - 2 * pad) / max(np.ptp(bx), 1), (h - 2 * pad - top) / max(np.ptp(by), 1))
        cx, cy = (bx.max() + bx.min()) / 2, (by.max() + by.min()) / 2
        def m2p(x, y): return (w / 2 + (x - cx) * sc, (h + top) / 2 - (y - cy) * sc)
        im = Image.new("RGBA", (w * S, h * S), p["background"])
        d = ImageDraw.Draw(im)
        for t in p["tracks"]:
            tt, xx, yy = tracks[t["source"]]
            k = sel[t["source"]]
            if k.sum() > 1:
                d.line([(S * a, S * b) for a, b in (m2p(x, y) for x, y in zip(xx[k], yy[k], strict=True))],
                       fill=t["rgba"], width=int(t.get("width", 2)) * S, joint="curve")
        if p.get("title"):
            d.text((14 * S, 8 * S), p["title"], font=self.fonts("semibold", 17 * S), fill=WHITE)
        lx = (w - 14) * S
        for t in reversed(p["tracks"]):
            label = t.get("label", t["source"])
            tw = d.textlength(label, font=self.fonts("sans", 15 * S))
            d.text((lx, 20 * S), label, font=self.fonts("sans", 15 * S), fill=WHITE, anchor="rm")
            d.line([(lx - tw - 32 * S, 20 * S), (lx - tw - 6 * S, 20 * S)], fill=t["rgba"], width=3 * S)
            lx -= tw + 50 * S
        if empty:
            d.text((w / 2 * S, (h + top) / 2 * S), "no GPS position", font=self.fonts("sans", 15 * S), fill=GRAY,
                   anchor="mm")
            return im.resize((w, h), Image.LANCZOS), m2p, tracks
        bar_m = p.get("scale_m", 50)
        y = (h - 14) * S
        xa = (w - 20) * S
        d.line([(xa - bar_m * sc * S, y), (xa, y)], fill=WHITE, width=2 * S)
        d.text((xa - bar_m * sc * S - 8 * S, y), f"{bar_m:g} m", font=self.fonts("sans", 14 * S), fill=WHITE, anchor="rm")
        return im.resize((w, h), Image.LANCZOS), m2p, tracks

    def bars(self, p, T):
        im, d = self._canvas(p)
        w, _ = p["size"]
        bx0, bx1 = p.get("bar_x", [104, 296])
        y = 20
        for b in p["bars"]:
            v = self.value(b["channel"], T, b.get("max_gap_s", 0.4))
            lo, hi = b["range"]
            d.text((14 * S, (y + 15) * S), b.get("label", b["channel"]), font=self.fonts("semibold", 15 * S), fill=WHITE, anchor="lm")
            d.rectangle([bx0 * S, y * S, bx1 * S, (y + 30) * S], fill=(255, 255, 255, 30), outline=(255, 255, 255, 90), width=S)
            if np.isfinite(v):
                fr = float(np.clip((v - lo) / (hi - lo), 0, 1))
                if fr > 0.002:
                    d.rectangle([bx0 * S, y * S, (bx0 + fr * (bx1 - bx0)) * S, (y + 30) * S], fill=b["rgba"])
            txt = b.get("format", "{:.0f}").format(v) if np.isfinite(v) else "-"
            d.text(((w - 12) * S, (y + 15) * S), txt, font=self.fonts("mono_bold", 17 * S), fill=WHITE, anchor="rm")
            y += 42
        for r in p.get("readouts", []):
            v = self.value(r["channel"], T, r.get("max_gap_s", 0.4))
            d.text((14 * S, y * S), r.get("label", r["channel"]), font=self.fonts("semibold", 15 * S), fill=WHITE)
            txt = r.get("format", "{:.1f}").format(v) if np.isfinite(v) else "-"
            d.text(((w - 12) * S, y * S), txt, font=self.fonts("mono_bold", 17 * S), fill=WHITE, anchor="ra")
            y += 30
        if p.get("caption"):
            d.text((14 * S, y * S), p["caption"], font=self.fonts("sans", 12 * S), fill=GRAY)
        return im

    def fields(self, T):
        """Template fields for text panels."""
        c = self.cfg["clock"]
        when = dt.datetime(1970, 1, 1) + dt.timedelta(seconds=self.t0 + T + c.get("utc_offset_h", 0) * 3600)
        out = {"clock": when, "clock_ds": when.microsecond // 100000, "clock_label": c.get("label", ""),
               "clip_t": T}
        k = np.searchsorted(self.tc, T, side="right") - 1
        if "steer_col_angle" in self.ch and k >= 0:
            raw = self.ch["steer_col_angle"][k]
            out["steer_logged"] = "clamped" if self.ch["steer_clamp"][k] else f"{raw:+7.1f}°"
            out["steer_zero_logged"] = float(steering.logged_from_theta(self.ch["steer_theta0"]))
        return out

    def text(self, p, T):
        im, d = self._canvas(p)
        f = self.fields(T)
        y = 8
        for line in p["lines"]:
            s = line["text"]
            try:
                s = s.format_map(_Values(self, T, f))
            except (KeyError, ValueError) as e:
                raise cfgmod.ConfigError(f"text '{line['text']}': {e}") from None
            size = line.get("size", 16)
            d.text(((line.get("x", 14)) * S, (line.get("y", y)) * S), s, font=self.fonts(line.get("font", "sans"), size * S),
                   fill=cfgmod.color(line.get("color", "#f0f0f0"), "text"))
            y = line.get("y", y) + line.get("advance", size + 10)
        return im

    def wheel(self, p, T):
        im, d = self._canvas(p)
        w, h = p["size"]
        v = self.value(p["channel"], T, p.get("max_gap_s", 0.4))
        d.text((w * S / 2, 10 * S), p.get("title", ""), font=self.fonts("semibold", 16 * S), fill=WHITE, anchor="ma")
        dia = p.get("diameter", 250)
        whl = _wheel(dia, ok=np.isfinite(v))
        if np.isfinite(v):
            whl = whl.rotate(v, resample=Image.BICUBIC)      # + = counterclockwise = left
        im.alpha_composite(whl, ((w * S - whl.width) // 2, 40 * S))
        y = 40 + dia + 10
        if np.isfinite(v):
            d.text((w * S / 2, y * S), f"{v:+6.1f}°", font=self.fonts("mono_bold", 44 * S), fill=WHITE, anchor="ma")
            side = "LEFT" if v > 0.5 else ("RIGHT" if v < -0.5 else "")
            d.text((w * S / 2, (y + 52) * S), side, font=self.fonts("semibold", 16 * S), fill=GRAY, anchor="ma")
        else:
            d.text((w * S / 2, y * S), "no data", font=self.fonts("semibold", 36 * S), fill=GRAY, anchor="ma")
        if p.get("note"):
            d.text((w * S / 2, (h - 24) * S), p["note"], font=self.fonts("sans", 14 * S), fill=GRAY, anchor="ma")
        return im

    # ---- frames
    def compose(self, frame, T):
        for p in self.cfg["panels"]:
            im = getattr(self, p["type"])(p, T)
            if im.size != tuple(p["size"]):
                im = im.resize(tuple(p["size"]), Image.LANCZOS)
            a = np.asarray(im, dtype=np.float32)
            al = a[..., 3:4] / 255.0
            x, y = p["xy"]
            roi = frame[y:y + im.height, x:x + im.width].astype(np.float32)
            frame[y:y + im.height, x:x + im.width] = (roi * (1 - al) + a[..., :3] * al).astype(np.uint8)
        return frame

    def decode_cmd(self, start, dur):
        v = self.cfg["video"]
        w, h = v["size"]
        return ["ffmpeg", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", v["path"], "-an",
                "-vf", f"fps={v['fps']},scale={w}:{h}:flags=bicubic", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]

    def preview(self, T, out):
        v = self.cfg["video"]
        w, h = v["size"]
        raw = subprocess.run(self.decode_cmd(T, 0.1), capture_output=True, check=True).stdout
        if len(raw) < w * h * 3:
            raise RuntimeError(f"ffmpeg gave no frame at clip time {T} s of {v['path']}")
        fr = np.frombuffer(raw[:w * h * 3], np.uint8).reshape(h, w, 3).copy()
        Image.fromarray(self.compose(self.unstabilize(fr, T), T)).save(out)

    def run(self, log=print):
        v = self.cfg["video"]
        outs = self.cfg["outputs"]
        if "full" not in outs:
            raise cfgmod.ConfigError("outputs.full is required to render")
        w, h = v["size"]
        full = outs["full"]
        # Make the output folders first, so that a bad path fails before a render of some minutes.
        for o in outs.values():
            os.makedirs(os.path.dirname(o["path"]) or ".", exist_ok=True)
        pr = {**encode.PRESETS["full"], **{k: full[k] for k in ("crf", "x264_preset", "audio_kbps") if k in full}}
        procs = []
        k = 0
        try:
            dec = subprocess.Popen(self.decode_cmd(v["start_s"], v["duration_s"]), stdout=subprocess.PIPE)
            procs.append(dec)
            enc = subprocess.Popen(encode.master_cmd(full["path"], (w, h), v["fps"], v["path"], v["start_s"],
                                                     v["duration_s"], **pr), stdin=subprocess.PIPE)
            procs.append(enc)
            while True:
                buf = dec.stdout.read(w * h * 3)
                if len(buf) < w * h * 3:
                    break
                fr = np.frombuffer(buf, np.uint8).reshape(h, w, 3).copy()
                T = v["start_s"] + k / v["fps_value"]
                enc.stdin.write(self.compose(self.unstabilize(fr, T), T).tobytes())
                k += 1
                if k % 300 == 0:
                    log(f"frame {k}")
            enc.stdin.close()
            rc_enc, rc_dec = enc.wait(), dec.wait()
        except BaseException:
            # A process that did not start, a panel error, a dead encoder or Ctrl-C. Stop
            # the processes that started, and do not leave a partial master that looks
            # like a finished render.
            for proc in procs:
                proc.kill()
                proc.wait()
            _remove(full["path"])
            raise
        finally:
            for proc in procs:
                for pipe in (proc.stdin, proc.stdout):
                    if pipe:
                        with contextlib.suppress(OSError):       # a killed encoder: its pipe is broken
                            pipe.close()
        if rc_enc or rc_dec:
            # A decoder that died early (a cut or broken clip) still lets the encoder finish a short file.
            _remove(full["path"])
            raise RuntimeError(f"ffmpeg failed: encoder exit {rc_enc}, decoder exit {rc_dec}")
        log(f"wrote {full['path']} ({k} frames, {os.path.getsize(full['path']) / 1e6:.1f} MB)")
        if "small" in outs:
            sm = outs["small"]
            pr = {**encode.PRESETS["small"], **{kk: sm[kk] for kk in ("max_mb", "margin", "x264_preset", "audio_kbps") if kk in sm}}
            mb = encode.make_small(full["path"], sm["path"], v["duration_s"], **pr)
            log(f"wrote {sm['path']} ({mb:.1f} MB)")


def _remove(path):
    if os.path.exists(path):
        os.remove(path)


class _Values(dict):
    """format_map source: template fields, then channel values at T."""

    def __init__(self, r, T, fields):
        super().__init__(fields)
        self.r, self.T = r, T

    def __missing__(self, key):
        return self.r.value(key, self.T)


_WHEELS = {}


def _wheel(dia, ok=True):
    """A steering wheel image (rim, three spokes, hub, top mark), drawn once per size."""
    key = (dia, ok)
    if key not in _WHEELS:
        s = dia * S
        rim = (225, 225, 225, 255) if ok else (90, 90, 90, 255)
        im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        c, R = s / 2, s / 2 - 6 * S
        d.ellipse([c - R, c - R, c + R, c + R], outline=(20, 20, 20, 255), width=26 * S)
        d.ellipse([c - R + 2 * S, c - R + 2 * S, c + R - 2 * S, c + R - 2 * S], outline=rim, width=22 * S)
        for ang in (0, 180, 270):
            a = np.radians(ang)
            d.line([(c, c), (c + (R - 12 * S) * np.cos(a), c + (R - 12 * S) * np.sin(a))], fill=rim, width=14 * S)
        d.ellipse([c - 34 * S, c - 34 * S, c + 34 * S, c + 34 * S], fill=(45, 45, 45, 255), outline=rim, width=5 * S)
        d.rectangle([c - 7 * S, c - R - 11 * S, c + 7 * S, c - R + 13 * S], fill=(244, 114, 48, 255))
        _WHEELS[key] = im
    return _WHEELS[key]


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("config", help="overlay config (YAML)")
    p.add_argument("--preview", nargs=2, metavar=("CLIP_T", "PNG"), help="render one frame and stop")
    a = p.parse_args(argv)
    r = Renderer(cfgmod.load(a.config))
    if a.preview:
        r.preview(float(a.preview[0]), a.preview[1])
        print(f"wrote {a.preview[1]}")
    else:
        r.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
