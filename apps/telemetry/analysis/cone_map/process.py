"""Find cones in one GoPro clip and put each sighting on the ground.

    py cone_map.process GX010162.MP4 --gopro work/gopro.npz --export day93.csv --sync work/sync.json \\
        --window 117 262 --origin 30.1391189 -97.6345131 --out work/GX010162.det.npz

The command decodes every few frames of the window at half size, finds the
orange blobs, turns each blob back by IORI into the car-fixed view, moves it
by the nose's shift from a parked frame (register.py), and projects its base
onto the ground. It writes the sightings, the car's track
and its heading to one .npz file. See README.md.
`py` runs Python with -I (overlay_video/README.md, "Pipeline").
"""

import argparse
import json
import math
import subprocess
import sys

import numpy as np

from cone_map import camera as cam
from cone_map import detect, pose, register
from overlay_video import stabilize
from overlay_video.export import load_export
from overlay_video.gopro import gps5_locked
from overlay_video.sync import SyncFailed, enu, load_sync, vertical_rate

FPS = 60000 / 1001
WORK_SIZE = (1352, 760)
# The car in the car-fixed view at WORK_SIZE, with a margin: nose, wings, wheels and cockpit.
CAR_POLYGON = [(200, 760), (215, 600), (380, 560), (385, 470), (555, 462), (565, 372), (825, 372), (835, 462),
               (1005, 470), (1010, 560), (1175, 600), (1190, 760)]
PARKED_SPEED_MPS = 0.3
# Blobs shorter than this at WORK_SIZE are noise or cones too far away to place.
MIN_PX_H = 6
# Frames whose nose matches the parked frame worse than this are left out.
MIN_NOSE_SCORE = 0.5


def gps5_speed(gp, t):
    """GoPro GPS speed (m/s) at clip times t. NaN before GPS lock, where the GoPro logs zero speed."""
    lk = gps5_locked(gp)
    if not lk.any():                    # no lock in the whole clip: the speed is unknown everywhere
        return np.full(np.shape(t), np.nan)
    return np.interp(t, gp["GPS5_t"][lk], gp["GPS5"][lk, 3], left=np.nan, right=np.nan)


def parked_up(gp):
    """The up direction in GoPro body axes: the mean GRAV vector while the GoPro GPS speed is below 0.3 m/s."""
    g, tg = gp["GRAV"], gp["GRAV_t"]
    v = gps5_speed(gp, tg)
    sel = v < PARKED_SPEED_MPS
    if sel.sum() < 60:
        raise ValueError("fewer than 60 parked GRAV samples: give --up")
    up = np.median(g[sel], axis=0)
    return up / np.linalg.norm(up)


def parked_time(gp, before_s, min_s=2.0):
    """The clip time of the last parked moment before before_s (GPS5 speed under 0.3 m/s, IORI under 0.3 deg)."""
    t = gp["IORI_t"]
    ang = np.degrees(2 * np.arcsin(np.clip(np.linalg.norm(gp["IORI"][:, 1:], axis=1), 0, 1)))
    v = gps5_speed(gp, t)
    ok = (v < PARKED_SPEED_MPS) & (ang < 0.3)
    n = max(1, int(round(min_s / np.median(np.diff(t)))))
    steady = np.convolve(ok.astype(float), np.ones(n) / n, "same") > 0.999     # parked for min_s around the sample
    k = np.flatnonzero(steady & (t < before_s))
    if not len(k):
        k = np.flatnonzero(steady)
    if not len(k):
        raise ValueError("no parked frame for the nose reference: give --ref-time")
    return float(t[k[-1]])


def car_track(export, t0, origin, gp=None, gopro_lag_s=0.0):
    """Track of the GPS point on the clip clock: (t, e, n). With gp, the GoPro GPS5 track instead of the car's.

    GPS5 samples from before GPS lock hold an old position, so they are left out.
    """
    if gp is not None:
        lk = gps5_locked(gp)
        t = gp["GPS5_t"][lk] - gopro_lag_s
        e, n = enu(gp["GPS5"][lk, 0], gp["GPS5"][lk, 1], *origin)
        return t, e, n
    fix = export["gps_fix_time_s"]
    ok = np.isfinite(fix) & np.isfinite(export["lat"]) & np.isfinite(export["lon"])
    t, lat, lon = fix[ok] - t0, export["lat"][ok], export["lon"][ok]
    order = np.argsort(t, kind="stable")
    t, lat, lon = t[order], lat[order], lon[order]
    keep = np.r_[True, np.diff(t) > 0]
    e, n = enu(lat[keep], lon[keep], *origin)
    return t[keep], e, n


def frames_cmd(mp4, start_s, end_s, step, size):
    """(n0, ffmpeg command) that decodes every step-th frame from frame n0, the first at or after start_s."""
    w, h = size
    n0 = math.ceil(start_s * FPS - 1e-6)
    # Seek half a frame early. A seek rounded up past frame n0 would drop it, and
    # every frame would then be one frame (16.7 ms) later than its time.
    ss = max(n0 - 0.5, 0.0) / FPS
    return n0, ["ffmpeg", "-v", "error", "-threads", "4", "-ss", f"{ss:.4f}", "-t", f"{end_s - ss:.4f}",
                "-i", mp4, "-an", "-vf", f"select='not(mod(n\\,{step}))',scale={w}:{h}", "-fps_mode", "passthrough",
                "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]


def frames(mp4, start_s, end_s, step, size):
    """Yield (clip time, RGB frame) for every step-th frame from start_s to end_s, at size."""
    w, h = size
    n0, cmd = frames_cmd(mp4, start_s, end_s, step, size)
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    k, done = 0, False
    try:
        while True:
            buf = proc.stdout.read(w * h * 3)
            if len(buf) < w * h * 3:
                done = True
                break
            yield (n0 + k * step) / FPS, np.frombuffer(buf, np.uint8).reshape(h, w, 3)
            k += 1
    finally:
        if not done:
            proc.kill()                # the caller stopped early
        proc.stdout.close()
        code = proc.wait()
    if done and code:
        raise RuntimeError("ffmpeg failed")


def nose_template(rgb, iori, camera):
    """The nose patch of a parked frame in the car-fixed view: the reference for register.ncc_shift."""
    m = stabilize.undo_homography(iori, camera.f, (rgb.shape[1], rgb.shape[0]))
    return register.warp_gray(rgb, m, *register.NOSE_BOX)


def nose_shift(rgb, iori, camera, template, margin=register.MAX_SHIFT_PX):
    """(du, dv, score): how far the nose sits from its parked place in this frame's car-fixed view, in px."""
    m = stabilize.undo_homography(iori, camera.f, (rgb.shape[1], rgb.shape[0]))
    x, y, w, h = register.NOSE_BOX
    patch = register.warp_gray(rgb, m, x - margin, y - margin, w + 2 * margin, h + 2 * margin)
    return register.ncc_shift(patch, template)


def sightings(rgb, iori, camera, car_pose, shift=(0.0, 0.0), polygon=CAR_POLYGON):
    """The cone sightings of one stabilized frame, as a dict of arrays. shift: the nose shift (du, dv) in px."""
    h, w = rgb.shape[:2]
    scale = w / WORK_SIZE[0]
    hsv = detect.hsv(rgb)
    mask = detect.orange_mask(rgb, hsv_=hsv)
    found = detect.blobs(mask, min_area=max(4, int(12 * scale * scale)))
    if not found:
        return None
    hue_val = np.array([detect.colour(hsv[0], hsv[2], mask, b) for b in found])
    # The detector works on the stabilized frame. Its points go to the car-fixed view through the inverse map,
    # then back by the nose shift.
    m_inv = np.linalg.inv(stabilize.undo_homography(iori, camera.f, (w, h)))

    def to_fixed(u, v):
        p = np.stack([u, v, np.ones_like(u)]) if np.ndim(u) else np.array([u, v, 1.0])
        q = m_inv @ p
        return q[0] / q[2] - shift[0], q[1] / q[2] - shift[1]

    bu = np.array([b.base_u for b in found])
    bv = np.array([b.y1 + 1.0 for b in found])
    tu = np.array([b.top_u for b in found])
    tv = np.array([float(b.y0) for b in found])
    x0 = np.array([float(b.x0) for b in found])
    x1 = np.array([b.x1 + 1.0 for b in found])
    fu, fv = to_fixed(bu, bv)
    gu, gv = to_fixed(tu, tv)
    lu, lv = to_fixed(x0, bv)
    ru, rv = to_fixed(x1, bv)
    wu, wv = to_fixed(np.array([b.low_u for b in found]), bv)
    off_car = ~detect.inside_polygon(fu / scale, fv / scale, polygon)
    e, n, rng = camera.to_ground(fu, fv, car_pose)
    keep = off_car & np.isfinite(e) & (bv - tv >= MIN_PX_H * scale)
    if not keep.any():
        return None
    out = {"u": fu, "v": fv, "top_u": gu, "top_v": gv, "left_u": lu, "left_v": lv, "right_u": ru, "right_v": rv,
           "low_u": wu, "low_v": wv, "e": e, "n": n, "range_m": rng, "px_w": x1 - x0, "px_h": bv - tv,
           "area": np.array([b.area for b in found], float), "hue": hue_val[:, 0], "val": hue_val[:, 1]}
    return {k: np.asarray(v, float)[keep] for k, v in out.items()}


def read_sync(path, allow_failed=False):
    """(clip_t0_logger_s, yaw_sign) from a sync JSON. A sync whose checks failed needs allow_failed."""
    try:
        return load_sync(path)
    except SyncFailed as e:
        if not allow_failed:
            raise SystemExit(f"{e} (or --allow-failed-sync)") from None
        print(f"warning: {e}. Used anyway (--allow-failed-sync).", file=sys.stderr)
    with open(path, encoding="utf-8") as f:
        sync = json.load(f)
    if "clip_t0_logger_s" not in sync:
        raise SystemExit(f"{path}: the sync found no clip time, so --allow-failed-sync cannot use it")
    return float(sync["clip_t0_logger_s"]), float(sync.get("yaw_sign", 1.0))


def stack_sightings(cols, nframes):
    """The sightings of all frames, one array for each column. Stops when no frame gave a sighting.

    Without this, the .det.npz has no sightings and build fails later on it with a KeyError.
    """
    if not cols:
        raise SystemExit(f"no cone sightings in {nframes} frames. Check --window, the sync and the nose reference "
                         "(--ref-time)")
    return {k: np.concatenate(v) for k, v in cols.items()}


def camera_for(up, gps, yaw_deg, focal_px):
    """The camera of a run. Its GPS point is the one that the track uses: the car's GPS point, or the lens."""
    return cam.Camera(up_cam=up, size=WORK_SIZE, yaw_deg=yaw_deg, focal_px=focal_px, antenna_xy=cam.antenna_xy(gps))


def run(a):
    gp = dict(np.load(a.gopro))
    export = load_export(a.export)
    t0, yaw_sign = read_sync(a.sync, a.allow_failed_sync)
    origin = tuple(a.origin)
    up = np.asarray(a.up, float) if a.up else parked_up(gp)
    camera = camera_for(up, a.gps, a.yaw_deg, a.focal_px)
    tt, te, tn = car_track(export, t0, origin, gp if a.gps == "gopro" else None, a.gopro_lag_s)
    rate = yaw_sign * vertical_rate(gp["GYRO"], gp["ACCL"])
    heading, heading_w = pose.fused_heading(gp["GYRO_t"], rate, tt, te, tn)
    t_ref = a.ref_time if a.ref_time is not None else parked_time(gp, a.window[0])
    t_r, rgb_r = next(frames(a.mp4, t_ref, t_ref + 0.2, 1, WORK_SIZE))
    template = nose_template(rgb_r, gp["IORI"][stabilize.sample_index(gp["IORI_t"], t_r)], camera)
    print(f"nose reference at clip {t_r:.2f} s", flush=True)
    cols, reg = {}, []
    nframes = 0
    for t, rgb in frames(a.mp4, a.window[0], a.window[1], a.step, WORK_SIZE):
        nframes += 1
        pe, pn = np.interp(t, tt, te, left=np.nan, right=np.nan), np.interp(t, tt, tn, left=np.nan, right=np.nan)
        if not np.isfinite(pe):
            continue
        car_pose = (pe, pn, float(np.interp(t, gp["GYRO_t"], heading)))
        q = gp["IORI"][stabilize.sample_index(gp["IORI_t"], t)]
        du, dv, score = nose_shift(rgb, q, camera, template)
        reg.append((t, du, dv, score))
        if score < MIN_NOSE_SCORE:
            continue
        s = sightings(rgb, q, camera, car_pose, (du, dv))
        if s is None:
            continue
        s["t"] = np.full(len(s["e"]), t)
        s["nose_du"], s["nose_dv"] = np.full(len(s["e"]), du), np.full(len(s["e"]), dv)
        for k, val in zip(("pose_e", "pose_n", "pose_h"), car_pose, strict=True):
            s[k] = np.full(len(s["e"]), val)
        for k, v in s.items():
            cols.setdefault(k, []).append(v)
        if nframes % 600 == 0:
            print(f"t {t:.1f} s, {sum(len(x) for x in cols.get('t', []))} sightings", flush=True)
    out = stack_sightings(cols, nframes)
    np.savez(a.out, **out, track_t=tt, track_e=te, track_n=tn, heading_t=gp["GYRO_t"], heading=heading,
             heading_weight=heading_w, up_cam=up, origin=np.array(origin), window=np.array(a.window),
             focal_px=a.focal_px, yaw_deg=a.yaw_deg, clip_t0_logger_s=t0, nose=np.array(reg).reshape(-1, 4),
             nose_ref_t=t_r, gps=np.array(a.gps))
    print(f"wrote {a.out}: {nframes} frames, {len(out.get('t', []))} sightings")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("mp4")
    p.add_argument("--gopro", required=True, help="gopro.npz of overlay_video.gopro, with IORI and GRAV")
    p.add_argument("--export", required=True, help="the overlay_video export CSV of the drive day")
    p.add_argument("--sync", required=True, help="overlay_video sync.json of the clip")
    p.add_argument("--allow-failed-sync", action="store_true",
                   help="use a sync whose checks failed, with a warning (see README.md)")
    p.add_argument("--window", nargs=2, type=float, required=True, metavar=("START", "END"), help="clip times, s")
    p.add_argument("--origin", nargs=2, type=float, required=True, metavar=("LAT", "LON"),
                   help="the ground origin. Use the course origin, so that all clips share one frame")
    p.add_argument("--out", required=True)
    p.add_argument("--step", type=int, default=4, help="use every step-th frame (the 12/08/2026 result used 4)")
    p.add_argument("--gps", choices=("car", "gopro"), default="car",
                   help="car: the telemetry GPS. gopro: GPS5, for a day when the car's GPS was poor")
    p.add_argument("--gopro-lag-s", type=float, default=0.15, help="GPS5 position lag, for --gps gopro")
    p.add_argument("--up", nargs=3, type=float, help="the up direction in GoPro body axes, instead of parked GRAV")
    p.add_argument("--yaw-deg", type=float, default=0.1, help="camera yaw to the left of the car's x axis")
    p.add_argument("--focal-px", type=float, default=cam.FOCAL_PX, help="at 2704 px width")
    p.add_argument("--ref-time", type=float, help="clip time of a parked frame for the nose reference")
    run(p.parse_args(argv))
    return 0


if __name__ == "__main__":
    sys.exit(main())
