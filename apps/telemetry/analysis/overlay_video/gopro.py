"""Extract and parse GoPro GPMF metadata (GPS5, GPSU, GYRO, ACCL, CORI, IORI).

    py overlay_video.gopro GX010162.MP4 --out work/

`py` runs Python with -I, because the clip is a download. See README.md, "Pipeline".

The command writes `gpmf.bin` (the raw metadata track), `gpmf_packets.csv`
(its packet times) and `gopro.npz` (parsed streams on the clip clock).
GPMF is a big-endian key-length-value format. See
https://github.com/gopro/gpmf-parser for the specification.
"""

import argparse
import calendar
import csv
import os
import struct
import subprocess
import sys

import numpy as np

# Type char -> (struct format, byte size). Big-endian throughout.
TYPES = {"b": ("b", 1), "B": ("B", 1), "s": ("h", 2), "S": ("H", 2), "l": ("i", 4), "L": ("I", 4),
         "f": ("f", 4), "d": ("d", 8), "j": ("q", 8), "J": ("Q", 8)}
# SCAL divides only the sensor data keys. GPSF and GPSP share a stream with
# GPS5 and its 5-value SCAL, but they are not scaled.
SCALED = {"GPS5", "GPS9", "GYRO", "ACCL", "GRAV", "CORI", "IORI", "MAGN"}
NESTED = {"DEVC", "STRM"}
# Streams that gopro.npz keeps, with one row per sample.
KEEP = ("GPS5", "GYRO", "ACCL", "GRAV", "GPSF", "GPSP", "CORI", "IORI")


def klv(buf, start=0, end=None):
    """Yield (key, type, size, repeat, data_start, data_end) for each entry in buf[start:end]."""
    end = len(buf) if end is None else end
    i = start
    while i + 8 <= end:
        key = bytes(buf[i:i + 4]).decode("latin-1")
        typ = chr(buf[i + 4])
        size = buf[i + 5]
        repeat = struct.unpack(">H", bytes(buf[i + 6:i + 8]))[0]
        n = size * repeat
        yield key, typ, size, repeat, i + 8, i + 8 + n
        i += 8 + ((n + 3) & ~3)


def decode(typ, size, repeat, data):
    """Decode one entry into a 2D numpy array (rows = samples), a string, or None."""
    if typ == "c":
        return bytes(data).decode("latin-1").rstrip("\0 ")
    if typ == "U":
        return bytes(data[:16]).decode("latin-1")
    if typ not in TYPES:
        return None
    fmt, nbytes = TYPES[typ]
    cols = size // nbytes
    if cols == 0:
        return None
    vals = struct.unpack(f">{cols * repeat}{fmt}", bytes(data[:cols * repeat * nbytes]))
    return np.array(vals, float).reshape(repeat, cols)


def gpsu_to_unix(s):
    """GPSU 'yymmddhhmmss.sss' (UTC) to Unix seconds."""
    whole, _, frac = s.partition(".")
    if len(whole) != 12 or not whole.isdigit():
        raise ValueError(f"bad GPSU '{s}'")
    y, mo, d, h, mi, se = (int(whole[k:k + 2]) for k in range(0, 12, 2))
    return calendar.timegm((2000 + y, mo, d, h, mi, se)) + float("0." + (frac or "0"))


def parse_payload(buf):
    """Parse one GPMF payload into {key: [values, ...]} in file order."""
    out = {}

    def walk(start, end):
        scal = None                       # SCAL applies within one stream
        for key, typ, size, repeat, a, b in klv(buf, start, end):
            if typ == "\0" and key in NESTED:
                walk(a, b)
                continue
            val = decode(typ, size, repeat, buf[a:b])
            if key == "SCAL" and isinstance(val, np.ndarray):
                scal = val.ravel()
                continue
            if key in SCALED and isinstance(val, np.ndarray) and scal is not None:
                val = val / (scal if len(scal) == val.shape[1] else scal[0])
            if val is not None:
                out.setdefault(key, []).append(val)

    walk(0, len(buf))
    return out


def parse(buf, packets):
    """Parse every payload. `packets` is [(clip_t, duration, size), ...] in file order.

    Sample k of N in a payload gets clip time t + (k + 0.5) * duration / N.
    GPSU gets the payload start time. Returns {KEY: array, KEY_t: array, ...}.
    """
    acc = {k: ([], []) for k in KEEP}
    gpsu_t, gpsu_utc = [], []
    pos = 0
    for t, dur, size in packets:
        p = parse_payload(memoryview(buf)[pos:pos + int(size)])
        pos += int(size)
        for k in KEEP:
            for arr in p.get(k, []):
                n = len(arr)
                acc[k][0].append(t + (np.arange(n) + 0.5) * dur / n)
                acc[k][1].append(arr)
        # Before GPS lock, GPSF is 0 and GPSU holds a placeholder date (2015 on a HERO).
        fixes = p.get("GPSF", [])
        locked = not fixes or any(float(np.max(f)) > 0 for f in fixes)
        for s in p.get("GPSU", []) if locked else []:
            try:
                gpsu_utc.append(gpsu_to_unix(s))
                gpsu_t.append(t)
            except ValueError:
                pass
    out = {}
    for k, (ts, vs) in acc.items():
        if ts:
            out[k + "_t"] = np.concatenate(ts)
            out[k] = np.concatenate(vs)
    out["GPSU_t"] = np.array(gpsu_t)
    out["GPSU_utc"] = np.array(gpsu_utc)
    return out


def gps5_locked(gp):
    """True for each GPS5 sample that has a 2D or 3D fix (GPSF 2 or 3).

    Before lock, GPSF is 0 and a HERO repeats its last known position with zero
    speed. On 12/08/2026 that position was 1 m to 29 m from the car. Some
    models may log 0, 0 instead, so those samples are dropped too. GPSF comes
    once per payload, so each sample takes the GPSF nearest in time.
    """
    g, gt = np.asarray(gp["GPS5"], float), np.asarray(gp["GPS5_t"], float)
    ok = (np.abs(g[:, 0]) > 1e-6) | (np.abs(g[:, 1]) > 1e-6)
    fx = np.asarray(gp.get("GPSF", []), float).ravel()
    if len(fx):
        ft = np.asarray(gp["GPSF_t"], float)
        k = np.searchsorted(ft, gt)
        lo, hi = np.clip(k - 1, 0, len(ft) - 1), np.clip(k, 0, len(ft) - 1)
        near = np.where(gt - ft[lo] <= ft[hi] - gt, lo, hi)
        ok &= fx[near] >= 2
    return ok


def _run(cmd):
    return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout


def extract(mp4, out_dir):
    """Copy the GPMF track out of an MP4 with ffmpeg, then parse it to gopro.npz."""
    os.makedirs(out_dir, exist_ok=True)
    streams = _run(["ffprobe", "-v", "error", "-show_entries", "stream=index,codec_tag_string",
                    "-of", "csv=p=0", mp4]).split()
    idx = [s.split(",")[0] for s in streams if s.endswith(",gpmd")]
    if not idx:
        raise SystemExit(f"{mp4}: no GPMF (gpmd) stream")
    rows = _run(["ffprobe", "-v", "error", "-select_streams", idx[0], "-show_entries",
                 "packet=pts_time,duration_time,size", "-of", "csv=p=0", mp4]).split()
    packets = [tuple(float(x) for x in r.split(",")[:3]) for r in rows if r.count(",") >= 2]
    binpath = os.path.join(out_dir, "gpmf.bin")
    _run(["ffmpeg", "-v", "error", "-y", "-i", mp4, "-map", f"0:{idx[0]}", "-c", "copy", "-f", "data", binpath])
    with open(os.path.join(out_dir, "gpmf_packets.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["clip_t", "duration", "size"])
        w.writerows(packets)
    with open(binpath, "rb") as f:
        buf = f.read()
    if sum(p[2] for p in packets) != len(buf):
        raise SystemExit(f"{binpath}: {len(buf)} bytes, but the packets add to {sum(p[2] for p in packets):.0f}")
    parsed = parse(buf, packets)
    np.savez(os.path.join(out_dir, "gopro.npz"), **parsed)
    return parsed


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("mp4", help="GoPro MP4 with a GPMF track")
    p.add_argument("--out", required=True, help="folder for gpmf.bin, gpmf_packets.csv and gopro.npz")
    a = p.parse_args(argv)
    d = extract(a.mp4, a.out)
    for k in KEEP:
        if k in d:
            print(f"{k}: {len(d[k])} samples, clip {d[k + '_t'][0]:.2f}-{d[k + '_t'][-1]:.2f} s")
    print(f"GPSU: {len(d['GPSU_utc'])} payloads with GPS time")
    return 0


if __name__ == "__main__":
    sys.exit(main())
