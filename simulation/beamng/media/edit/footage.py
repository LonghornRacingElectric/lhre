import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

from beamng.media.edit.edl import EdlError

_seq_cache = {}


def ffprobe_fps(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=avg_frame_rate", "-of", "csv=p=0", path],
                         capture_output=True, text=True, check=True).stdout.strip()
    n, d = out.split("/")
    return float(n) / float(d)


def _frame_regex(base, group=True):
    m = re.search(r"%0?(\d*)d", base)
    if not m:
        return None
    digits = r"(\d+)" if group else r"\d+"
    return re.compile(re.escape(base[:m.start()]) + digits + re.escape(base[m.end():]) + "$")


def sequence_range(pattern):
    if pattern in _seq_cache:
        return _seq_cache[pattern]
    d, base = os.path.split(pattern)
    rx = _frame_regex(base)
    if rx is None:
        raise EdlError(f"pattern needs a %0Nd field: {pattern}")
    if not os.path.isdir(d or "."):
        raise EdlError(f"no frames match {pattern}: the folder does not exist")
    nums = [int(mm.group(1)) for f in os.listdir(d or ".") if (mm := rx.match(f))]
    if not nums:
        raise EdlError(f"no frames match {pattern}")
    _seq_cache[pattern] = (min(nums), max(nums))
    return _seq_cache[pattern]


def input_signature(inputs):
    parts, newest = [], 0.0
    for k, a in enumerate(inputs):
        if a != "-i" or k + 1 >= len(inputs):
            continue
        p = inputs[k + 1]
        d, base = os.path.split(p)
        rx = _frame_regex(base, group=False)
        if rx and os.path.isdir(d or "."):
            files = sorted(f for f in os.listdir(d or ".") if rx.match(f))
            paths = [os.path.join(d, f) for f in files]
        elif os.path.isfile(p):
            paths = [p]
        else:
            continue
        for q in paths:
            st = os.stat(q)
            parts.append(f"{os.path.basename(q)}:{st.st_size}:{st.st_mtime_ns}")
            newest = max(newest, st.st_mtime)
    return hashlib.sha1("|".join(parts).encode(), usedforsecurity=False).hexdigest(), newest


def read_film_json(folder):
    j = Path(folder) / "film.json"
    if not j.is_file():
        raise EdlError(f"{folder} has no film.json")
    fj = json.loads(j.read_text(encoding="utf-8"))
    if "fps" not in fj:
        raise EdlError(f"{j} has no fps")
    return fj


def film_source(d, fj):
    d = Path(d)
    ext = "png" if "png" in str(fj.get("format", "jpg")).lower() else "jpg"
    m = re.match(r"(\w+?)_<n>", str(fj.get("naming", "")))
    prefix = m.group(1) if m else ("f" if any(d.glob(f"f_*.{ext}")) else d.name)
    t0 = float(fj.get("take_t0", fj.get("log_t0", 0.0)))
    return {"pattern": str(d / f"{prefix}_%05d.{ext}"), "fps": float(fj["fps"]), "start_number": 0}, t0


def find_film(sid, need_in, need_out, roots, notes):
    for root in roots:
        d = Path(root) / sid
        j = d / "film.json"
        if "film_bad" in str(d.resolve()) or not j.is_file():
            continue
        fj = json.loads(j.read_text(encoding="utf-8"))
        src, t0 = film_source(d, fj)
        ext = src["pattern"].rsplit(".", 1)[1]
        n = len(list(d.glob(f"*.{ext}")))
        fps = float(fj["fps"])
        t1 = float(fj.get("take_t1", fj.get("log_t1", t0)))
        want = int(fj.get("frames") or int((t1 - t0) * fps + 1e-6))
        if n < want:
            notes.append(f"{sid}: {d} has {n} of {want} frames: not complete")
            continue
        if need_in < t0 - 1e-3 or need_out > t1 + 1e-3:
            notes.append(f"{sid}: {d} films {t0:.2f}-{t1:.2f}, the cut needs {need_in:.2f}-{need_out:.2f}")
            continue
        return d, fj, src, t0
    return None, None, None, None
