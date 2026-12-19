import json
import math
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from beamng.cams.geometry import Z, rolled_up, unit
from beamng.cams.render import FREEZE_CODE, ViewCapture, sun_code
from beamng.cams.rig import Log, setup_take
from beamng.humandriver import showcase

# Take times of the start, the three slides and the finish line in the take log.
POINTS = {"start": 2.5, "S1": 9.91, "keyhole": 26.96, "N1": 37.24, "finish": 126.8}
SKY_TILT_DEG = 4.0
CLEAR = "local c = scenetree.findObject('clouds') c.coverage = 0 c:postApply() return 'ok'"
CLOUDY = "local c = scenetree.findObject('clouds') c.coverage = 1 c:postApply() return 'ok'"


def parse_seeds(text):
    lo, hi = (int(x) for x in text.split("-"))
    return range(lo, hi + 1)


def sun_dir(az_deg, el_deg):
    az, el = math.radians(az_deg), math.radians(el_deg)
    return unit(np.array([math.sin(az) * math.cos(el), math.cos(az) * math.cos(el), math.sin(el)]))


def sun_pct(vals, clear):
    return {k: round(100 * vals[k] / clear[k]) for k in vals}


def ground_code(xy):
    return (f"return tostring(be:getSurfaceHeightBelow(vec3({xy[0]:.3f}, {xy[1]:.3f}, "
            f"{showcase.AREA_Z + 6.0})))")


def mean_gray(f):
    from PIL import Image
    return float(np.asarray(Image.open(f).convert("L"), np.float32).mean())


def probe_seeds(backend, args, say=print):
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    pool = ThreadPoolExecutor(2)
    log = Log(args.take_log)
    res = {}
    try:
        setup_take(backend, "sunprobe", args.gains_file, args.settle_s)
        say("sun", backend._ge(sun_code(args.sun_az, args.sun_el)))
        say("freeze", backend._ge(FREEZE_CODE))
        backend.advance(0.5)
        pts = {k: np.r_[log.xy(t), float(backend._ge(ground_code(log.xy(t))))] for k, t in POINTS.items()}
        down = unit(np.array([0.0, 0.05, -1.0]))
        d_sun = sun_dir(args.sun_az, args.sun_el + SKY_TILT_DEG)
        caps = {k: ViewCapture(backend, args.userfolder, f"pr{k.lower()}", 320, 180, 60.0, 0.1) for k in pts}
        sky = ViewCapture(backend, args.userfolder, "sky", 960, 540, 90.0, 0.1)

        def probe(tag):
            jobs = {}
            # The second render sees the updated cloud shadow.
            for _ in range(2):
                for k, c in caps.items():
                    f = out / f"g_{tag}_{k}.jpg"
                    jobs[k] = (f, c.shoot(pts[k] + Z * 3.0, down, rolled_up(down, 0.0), f, pool, 92))
                    jobs[k][1].result()
            sky.shoot(pts["start"] + Z * 1.5, d_sun, rolled_up(d_sun, 0.0), out / f"sky_{tag}.jpg", pool, 92).result()
            return {k: mean_gray(f) for k, (f, _) in jobs.items()}

        backend._ge(CLEAR)
        backend.advance(0.3)
        clear = probe("clear")
        res["clear"] = {k: round(v, 1) for k, v in clear.items()}
        backend._ge(CLOUDY)
        for seed in parse_seeds(args.seeds):
            backend._ge(f"core_environment.regenerateWeatherMap({seed}) "
                        "core_environment.setCloudWeatherOffsetKm(0, 0, 0) return 'ok'")
            backend.advance(0.3)
            res[seed] = sun_pct(probe(str(seed)), clear)
            say(seed, res[seed])
    finally:
        pool.shutdown(wait=True)
        backend.close()
    (out / "probe.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    return res
