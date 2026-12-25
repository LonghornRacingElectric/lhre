"""Load and check an overlay video config (YAML). See examples/ and README.md."""

import math
import os

import yaml

PANEL_TYPES = ("strip", "map", "bars", "text", "wheel")
SERIES_STYLES = ("line", "dots", "fill")
# keep: the frames as the camera wrote them. undo: turn each frame back by the GoPro IORI stream (stabilize.py).
STABILIZATION = ("keep", "undo")


class ConfigError(ValueError):
    """A config that the renderer cannot use."""


def color(value, where):
    """'#rrggbb', '#rrggbbaa' or [r, g, b(, a)] to an RGBA tuple."""
    if isinstance(value, str) and value.startswith("#") and len(value) in (7, 9):
        try:
            rgb = [int(value[i:i + 2], 16) for i in range(1, len(value), 2)]
        except ValueError:
            raise ConfigError(f"{where}: bad color '{value}'") from None
        return tuple(rgb + [255] * (4 - len(rgb)))
    if isinstance(value, (list, tuple)) and len(value) in (3, 4) and all(isinstance(v, int) for v in value):
        return tuple(list(value) + [255] * (4 - len(value)))
    raise ConfigError(f"{where}: bad color {value!r}. Use '#rrggbb' or [r, g, b].")


def place(pos, size, frame):
    """Top-left pixel of a panel. A negative coordinate counts from the right or bottom edge."""
    (x, y), (w, h), (fw, fh) = pos, size, frame
    px = fw + x - w if x < 0 else x
    py = fh + y - h if y < 0 else y
    if px < 0 or py < 0 or px + w > fw or py + h > fh:
        raise ConfigError(f"panel at {pos} with size {size} does not fit a {fw}x{fh} frame")
    return int(px), int(py)


def _need(d, key, where):
    if key not in d:
        raise ConfigError(f"{where}: missing '{key}'")
    return d[key]


def _path(base, p):
    return p if p is None or os.path.isabs(p) else os.path.normpath(os.path.join(base, p))


def _same_file(a, b):
    """True when two paths name one file: the same normalized path, or the same existing file (a link)."""
    if os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b)):
        return True
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False                    # one of them does not exist yet


def check(cfg, base="."):  # noqa: C901 pre-existing when the slop gate went on
    """Fill defaults, resolve paths against `base`, and raise ConfigError on mistakes."""
    if not isinstance(cfg, dict):
        raise ConfigError("the config must be a mapping")
    v = _need(cfg, "video", "config")
    v["path"] = _path(base, _need(v, "path", "video"))
    for k in ("start_s", "duration_s"):
        if not isinstance(_need(v, k, "video"), (int, float)) or v[k] < 0:
            raise ConfigError(f"video.{k} must be a number >= 0")
    if v["duration_s"] <= 0:
        raise ConfigError("video.duration_s must be > 0")
    v.setdefault("fps", "30000/1001")
    v.setdefault("size", [1920, 1080])
    num, _, den = str(v["fps"]).partition("/")
    v["fps_value"] = float(num) / float(den or 1)
    if v.setdefault("stabilization", "keep") not in STABILIZATION:
        raise ConfigError(f"video.stabilization must be one of {', '.join(STABILIZATION)}")
    if v["stabilization"] == "undo":
        for k in ("focal_px", "source_width"):
            # YAML reads .inf and .nan as numbers. An infinite width gives a zero focal length.
            if not isinstance(v.get(k), (int, float)) or not math.isfinite(v[k]) or v[k] <= 0:
                raise ConfigError(f"video.{k} must be a finite number > 0 when video.stabilization is undo")
    ins = _need(cfg, "inputs", "config")
    ins["telemetry_csv"] = _path(base, _need(ins, "telemetry_csv", "inputs"))
    ins["gopro_npz"] = _path(base, ins.get("gopro_npz"))
    ins["sync_json"] = _path(base, ins.get("sync_json"))
    if v["stabilization"] == "undo" and not ins.get("gopro_npz"):
        raise ConfigError("inputs.gopro_npz is required when video.stabilization is undo")
    if ins.get("sync_json") is None and "clip_t0_logger_s" not in ins:
        raise ConfigError("inputs: give sync_json or clip_t0_logger_s")
    cfg.setdefault("clock", {"utc_offset_h": 0, "label": "UTC"})
    cfg.setdefault("steering", {})
    cfg.setdefault("fonts", {})
    outs = cfg.setdefault("outputs", {})
    for name, o in outs.items():
        o["path"] = _path(base, _need(o, "path", f"outputs.{name}"))
        if o.setdefault("preset", name) not in ("full", "small"):
            raise ConfigError(f"outputs.{name}: preset must be full or small")
    if "small" in outs and "full" not in outs:
        raise ConfigError("outputs: small is made from full, so give both")
    for name, o in outs.items():
        # A failed render deletes its master, so an output must never be the source clip.
        if _same_file(o["path"], v["path"]):
            raise ConfigError(f"outputs.{name}: the path is the source video {v['path']}")
    if "small" in outs and _same_file(outs["small"]["path"], outs["full"]["path"]):
        raise ConfigError("outputs: small and full have the same path")
    panels = _need(cfg, "panels", "config")
    if not isinstance(panels, list) or not panels:
        raise ConfigError("panels must be a non-empty list")
    for i, p in enumerate(panels):
        where = f"panels[{i}]"
        if p.get("type") not in PANEL_TYPES:
            raise ConfigError(f"{where}: type must be one of {', '.join(PANEL_TYPES)}")
        p["xy"] = place(_need(p, "pos", where), _need(p, "size", where), v["size"])
        p["background"] = color(p.get("background", [12, 14, 18, 190]), where + ".background")
        if p["type"] == "strip":
            p.setdefault("window_s", 6.0)
            for j, row in enumerate(_need(p, "rows", where)):
                _need(row, "height", f"{where}.rows[{j}]")
                _need(row, "range", f"{where}.rows[{j}]")
                for k, s in enumerate(_need(row, "series", f"{where}.rows[{j}]")):
                    w2 = f"{where}.rows[{j}].series[{k}]"
                    _need(s, "channel", w2)
                    if s.setdefault("style", "line") not in SERIES_STYLES:
                        raise ConfigError(f"{w2}: style must be one of {', '.join(SERIES_STYLES)}")
                    s["rgba"] = color(s.get("color", "#ffffff"), w2)
        elif p["type"] == "map":
            for k, t in enumerate(_need(p, "tracks", where)):
                if t.get("source") not in ("telemetry", "gopro"):
                    raise ConfigError(f"{where}.tracks[{k}]: source must be telemetry or gopro")
                t["rgba"] = color(t.get("color", "#ffffff"), f"{where}.tracks[{k}]")
        elif p["type"] == "bars":
            for k, b in enumerate(p.setdefault("bars", [])):
                _need(b, "channel", f"{where}.bars[{k}]")
                _need(b, "range", f"{where}.bars[{k}]")
                b["rgba"] = color(b.get("color", "#ffffff"), f"{where}.bars[{k}]")
        elif p["type"] == "text":
            _need(p, "lines", where)
        elif p["type"] == "wheel":
            p.setdefault("channel", "steer_column_deg")
    return cfg


def load(path):
    with open(path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    return check(cfg, os.path.dirname(os.path.abspath(path)))
