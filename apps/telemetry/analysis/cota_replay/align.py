"""Fit each driving clip to the car clock. Use the original GoPro files."""

from pathlib import Path
import gzip
import json
import sys
import zipfile

import numpy as np
import pandas as pd


def precise_fixes():
    with zipfile.ZipFile("orion-raw.zip") as archive:
        for name in sorted(archive.namelist()):
            if name.startswith("raw/gps_precise-") and name.endswith(".jsonl.gz"):
                with (
                    archive.open(name) as source,
                    gzip.GzipFile(fileobj=source) as stream,
                ):
                    for line in stream:
                        yield json.loads(line)


def metadata(path, gopro):
    import av

    packets = []
    payload = bytearray()
    with av.open(str(path)) as camera:
        video = camera.streams.video[0]
        duration = float(video.duration * video.time_base)
        track = next(
            (
                s
                for s in camera.streams
                if s.type == "data"
                and s.codec_context is None
                and "GoPro MET" in s.metadata.get("handler_name", "")
            ),
            None,
        )
        if track is None:
            raise ValueError(f"No GoPro metadata in {path.name}")
        for packet in camera.demux(track):
            if packet.size:
                packets.append(
                    (
                        float(packet.pts * packet.time_base),
                        float(packet.duration * packet.time_base),
                        packet.size,
                    )
                )
                payload.extend(bytes(packet))
    return dict(gopro.parse(bytes(payload), packets), duration=duration)


def align():
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from overlay_video import channels, gopro, sync

    meta = Path("meta")
    if Path("clips").is_dir():
        meta.mkdir(exist_ok=True)
        for source in Path("clips").iterdir():
            if source.suffix.lower() == ".mp4":
                np.savez(meta / (source.stem + ".npz"), **metadata(source, gopro))
    d = pd.read_csv("orion.csv.gz")
    out = {}
    for p in sorted(meta.glob("*.npz")):
        gp = dict(np.load(p))
        if not len(gp["GPSU_t"]):
            continue
        t, _ = sync.clip_t0_from_gpsu(gp["GPSU_t"], gp["GPSU_utc"])
        duration = float(gp["duration"])
        moving = gp["GPS5_t"][(gp["GPS5"][:, 3] > 2) & gopro.gps5_locked(gp)]
        if len(moving) < 50:
            continue
        b = (
            d[d.time_ms.between((t - 5) * 1000, (t + duration + 5) * 1000)]
            .block.mode()
            .iloc[0]
        )
        a = d[
            (d.block == b)
            & d.time_ms.between((t - 5) * 1000, (t + duration + 5) * 1000)
            & d.gps_fix_time_s.between(t - 6, t + duration + 6)
        ].copy()
        tel = channels.derived(
            {k: a[k].values for k in ["gps_fix_time_s", "lat", "lon", "gps_speed_kn"]}
        )
        tel["t_logger_s"] = a.time_ms.values * 0.001
        window = [
            max(0, float(moving[0]) - 1),
            min(duration, float(moving[-1]) + 1, tel["t_logger_s"][-1] - t + 1),
        ]
        window = {"GX010162": [115, 262]}.get(p.stem, window)
        r = sync.sync(gp, tel, window=window)
        standard = dict(r)
        method = "Team sync"
        # Preserve both checks so a weak match stays visible in the viewer.
        if not r["ok"]:
            pts = (gp["GPS5_t"] >= window[0]) & (gp["GPS5_t"] <= window[1])
            sub = dict(gp, GPS5=gp["GPS5"][pts], GPS5_t=gp["GPS5_t"][pts])
            r = sync.sync(sub, tel, window=window)
            method = "Driving window GPS"
            if not r["ok"] and not r["checks"]["yaw_corr"][1]:
                q = pd.DataFrame(precise_fixes())
                q = q[q.time.between(a.time_ms.min(), a.time_ms.max())]
                tel2 = dict(
                    t_logger_s=q.time.values / 1000,
                    speed_mps=q.gps_speed_kn.values * 0.514444,
                    lat=q.lat_precise.values,
                    lon=q.lon_precise.values,
                    gps_fix_time_s=q.gps_fix_time.values,
                )
                r = sync.sync(sub, tel2, window=window)
                method = "Full rate GPS"
            print("original", standard["checks"], standard["clip_t0_logger_s"])
        r.update(method=method, standard=dict(standard))
        print(b, window, r["clip_t0_logger_s"], r["checks"])
        out[p.stem] = {**r, "duration": duration, "window": window, "block": int(b)}
    if len(out) != 9:
        raise ValueError(f"Expected nine driving clips. Found {len(out)}.")
    Path("alignment.json").write_text(
        json.dumps(out, indent=2, default=lambda a: a.item())
    )


if __name__ == "__main__":
    align()
