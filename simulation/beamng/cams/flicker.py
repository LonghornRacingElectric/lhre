import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from beamng.cams.render import FREEZE_CODE, ViewCapture, cloud_code, gfx_code, sun_code
from beamng.cams.rig import setup_take

SKY_FRACTION = 0.15
CLOUD_FIELDS = ("local c = scenetree.findObject('clouds') local t = {} "
                "for k, v in pairs(c:getFields()) do table.insert(t, k .. '=' .. tostring(c:getField(k, 0))) end "
                "table.sort(t) return table.concat(t, ' | ')")


def sky_mean(f):
    from PIL import Image
    im = Image.open(f)
    w, h = im.size
    a = np.asarray(im.crop((0, 0, w, int(SKY_FRACTION * h))).convert("L"), np.float32)
    return float(a.mean())


def flicker_metric(series):
    s = np.asarray(series, float)
    if len(s) < 3:
        return None
    d = np.abs(np.diff(s))
    # A smooth pan keeps this near 0. A sky that alternates from frame to frame does not.
    alt = np.abs(s[1:-1] - (s[:-2] + s[2:]) / 2)
    return {"frames": len(s), "sky_mean": round(float(s.mean()), 1), "d_p95": round(float(np.percentile(d, 95)), 2),
            "alt_mean": round(float(alt.mean()), 2), "alt_p95": round(float(np.percentile(alt, 95)), 2),
            "series": [round(float(x), 2) for x in s]}


def frame_files(folder):
    folder = Path(folder)
    return sorted(folder.glob("f_*.png")) or sorted(folder.glob("f_*.jpg"))


def measure(folder, workers=12):
    files = frame_files(folder)
    with ThreadPoolExecutor(workers) as ex:
        s = list(ex.map(sky_mean, files))
    return flicker_metric(s)


def shot_folders(root):
    return sorted(d.name for d in Path(root).iterdir() if d.is_dir() and frame_files(d))


def read_frames(film, shot):
    lines = (Path(film) / f"{shot}.frames.jsonl").read_text(encoding="utf-8").splitlines()
    return {r["i"]: r for r in (json.loads(x) for x in lines)}


def flicker_test(backend, args, say=print, setup=setup_take):
    recs = read_frames(args.film, args.shot)
    rec = recs[args.frame]
    W, H = (int(x) for x in args.res.split("x"))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    pool = ThreadPoolExecutor(2)
    res = {}
    try:
        setup(backend, "flicker", args.gains_file, args.settle_s)
        say("sun", backend._ge(sun_code(args.sun_az, args.sun_el)))
        say("clouds", backend._ge(cloud_code(args.cloud_seed)))
        say("freeze", backend._ge(FREEZE_CODE))
        if args.gfx:
            say("gfx", backend._ge(gfx_code(args.gfx)))
        if args.fields:
            say(backend._ge(CLOUD_FIELDS))
        backend.advance(1.0)
        cap = ViewCapture(backend, args.userfolder, "flk", W, H, rec["fov_x"], 0.1)

        def shoot(name, i):
            p = out / name
            r = recs[args.frame + i] if args.seq else rec
            cap.shoot(*(np.array(v) for v in r["cam"]), p, pool, 95, r["fov_x"]).result()
            return round(sky_mean(p), 1)

        lua = dict(x.split("=", 1) for x in args.lua)
        for v in args.variants.split(",") + list(lua):
            if v in lua:
                say(v, backend._ge(lua[v]))
            vals = []
            for i in range(args.n):
                if v.startswith("step") or v.startswith("twice") or v in lua:
                    backend.advance(0.01)
                if v.startswith("twice"):
                    shoot(f"{v}_{i}_warm.jpg", i)
                vals.append(shoot(f"{v}_{i}.jpg", i))
            m = flicker_metric(vals)
            res[v] = {"sky": vals, "alt_mean": m["alt_mean"] if m else None}
            say(v, vals, "alt", res[v]["alt_mean"])
    finally:
        pool.shutdown(wait=True)
        backend.close()
    (out / "flicker.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    return res
