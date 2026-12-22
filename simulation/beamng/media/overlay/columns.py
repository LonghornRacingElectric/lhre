import csv
import math
from pathlib import Path

import numpy as np

REQUIRED = ("t_s", "x_m", "y_m", "heading_rad", "speed_mps")
OPTIONAL = ("phase", "lap", "throttle", "brake", "handwheel_deg", "beta_deg")
FIELDS = REQUIRED + OPTIONAL


class LogError(ValueError):
    pass


def default_map():
    return {f: {"column": f, "scale": 1.0, "offset": 0.0, "given": False} for f in FIELDS}


def load_map(path=None):
    spec = default_map()
    if path is None:
        return spec
    import yaml
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise LogError(f"{path}: a column map is a mapping from a field to a column")
    for field, value in raw.items():
        if field not in spec:
            raise LogError(f"{path}: {field} is not a field. The fields are {', '.join(FIELDS)}")
        if value is None:
            if field in REQUIRED:
                raise LogError(f"{path}: {field} is required. Give it a column")
            spec[field] = None
        elif isinstance(value, str):
            spec[field] = {"column": value, "scale": 1.0, "offset": 0.0, "given": True}
        elif isinstance(value, dict) and isinstance(value.get("column"), str):
            spec[field] = {"column": value["column"], "scale": float(value.get("scale", 1.0)),
                           "offset": float(value.get("offset", 0.0)), "given": True}
        else:
            raise LogError(f"{path}: {field} must be a column name, null, or a mapping with column, scale and offset")
    return spec


def _number(text):
    try:
        return float(text)
    except ValueError:
        return math.nan


def _fill(values, t, angle=False):
    ok = np.isfinite(values)
    if ok.all() or not ok.any():
        return values
    known = np.unwrap(values[ok]) if angle else values[ok]
    return np.interp(t, t[ok], known)


def read_log(path, spec):
    with Path(path).open(newline="", encoding="utf-8-sig") as f:
        rows = [r for r in csv.reader(f) if r]
    if len(rows) < 3:
        raise LogError(f"{path}: the log needs a header row and at least two data rows")
    header = [h.strip() for h in rows[0]]
    raw = {}
    for field, s in spec.items():
        if s is None:
            continue
        if s["column"] not in header:
            if field in REQUIRED or s["given"]:
                raise LogError(f"{path}: no column {s['column']} for {field}. Map it with --columns")
            continue
        j = header.index(s["column"])
        raw[field] = np.array([_number(r[j]) if j < len(r) else math.nan for r in rows[1:]]) * s["scale"] + s["offset"]
    keep = np.isfinite(raw["t_s"])
    t = raw["t_s"][keep]
    if len(t) < 2 or np.any(np.diff(t) <= 0):
        raise LogError(f"{path}: t_s must increase from row to row")
    data = {"t_s": t}
    for field, values in raw.items():
        if field == "t_s":
            continue
        values = values[keep]
        if not np.isfinite(values).any():
            if field in REQUIRED:
                raise LogError(f"{path}: {field} has no numbers")
            continue
        data[field] = _fill(values, t, angle=field == "heading_rad")
    return data
