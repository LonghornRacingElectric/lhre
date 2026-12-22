"""Fit the few camera numbers that the sightings can check, and project every sighting again with them.

A cone does not move, so all its sightings should land on one point. A
camera pitch error moves far sightings more than near ones, so each cone
smears into a streak along the line of sight. The fit changes a few numbers
to make the cloud of sightings as sharp as it can:

- pitch_deg, roll_deg and yaw_deg: a constant camera pitch, roll and yaw on
  top of the parked mount (the parking spot can slope). A yaw error moves a
  cone sideways by a fixed share of its range.
- pitch_per_mps2 and roll_per_mps2: body pitch per m/s^2 of longitudinal
  acceleration and body roll per m/s^2 of lateral acceleration.
- dt_s: a time shift of the car's pose against the video.
- height_m and focal_scale: the lens height above the ground and a factor on
  the focal length. A wrong height moves each sighting by a fixed share of
  its range, so it also smears a cone along the line of sight. But a smaller
  scale also gathers the points, so the fit pushes both down. The build keeps
  them fixed (FIXED_IN_BUILD).

Sharpness is the sum of the squared density over the square of its sum. It
grows when points gather. The weights of the sightings come from the start
values and stay fixed during the fit.
"""

from dataclasses import dataclass, replace

import numpy as np

from cone_map import cluster, pose

PARAMS = ("pitch_deg", "roll_deg", "yaw_deg", "pitch_per_mps2", "roll_per_mps2", "dt_s", "height_m", "focal_scale")
BOUNDS = {"pitch_deg": (-4.0, 4.0), "roll_deg": (-4.0, 4.0), "yaw_deg": (-4.0, 4.0), "pitch_per_mps2": (-0.5, 0.5),
          "roll_per_mps2": (-0.5, 0.5), "dt_s": (-0.2, 0.2), "height_m": (0.9, 1.6), "focal_scale": (0.85, 1.15)}
# The scale terms: a smaller scale makes any cloud sharper, so the sharpness cannot fit them.
FIXED_IN_BUILD = ("height_m", "focal_scale")
STEPS = {"pitch_deg": 0.5, "roll_deg": 0.5, "yaw_deg": 0.5, "pitch_per_mps2": 0.1, "roll_per_mps2": 0.1, "dt_s": 0.04,
         "height_m": 0.08, "focal_scale": 0.04}


@dataclass(frozen=True)
class Params:
    pitch_deg: float = 0.0
    roll_deg: float = 0.0
    yaw_deg: float = 0.0
    pitch_per_mps2: float = 0.0
    roll_per_mps2: float = 0.0
    dt_s: float = 0.0
    height_m: float = float("nan")      # NaN: the camera's own lens height
    focal_scale: float = 1.0


def _mean(x, n):
    """Moving mean over n samples (odd). A short x gets a shorter window, so the output keeps the length of x.

    Near each end the mean covers only the samples that exist, so a constant x stays constant there.
    """
    x = np.asarray(x, float)
    n = min(n, len(x))
    n -= 1 - n % 2
    if n <= 1:
        return x
    k = np.ones(n)
    return np.convolve(x, k, "same") / np.convolve(np.ones_like(x), k, "same")


def motion(track_t, track_e, track_n, heading_t, heading, t):
    """Longitudinal and lateral acceleration (m/s^2) at times t, from the GPS speed and the heading rate.

    A track or heading with fewer than 2 samples has no rate, and gives 0.
    """
    t = np.asarray(t, float)
    if len(track_t) < 2 or len(heading_t) < 2:
        return np.zeros_like(t), np.zeros_like(t)
    _, speed = pose.track_course(track_t, track_e, track_n)
    k = max(1, int(round(0.3 / max(np.median(np.diff(track_t)), 1e-3))))
    sm = _mean(speed, 2 * k + 1)
    ax = np.gradient(sm, track_t)
    rate = _mean(np.gradient(np.asarray(heading, float), heading_t), 15)
    return np.interp(t, track_t, ax), np.interp(t, track_t, sm) * np.interp(t, heading_t, rate)


def _rot_y(a):
    c, s = np.cos(a), np.sin(a)
    z, o = np.zeros_like(a), np.ones_like(a)
    return np.stack([np.stack([c, z, s], -1), np.stack([z, o, z], -1), np.stack([-s, z, c], -1)], -2)


def _rot_x(a):
    c, s = np.cos(a), np.sin(a)
    z, o = np.zeros_like(a), np.ones_like(a)
    return np.stack([np.stack([o, z, z], -1), np.stack([z, c, -s], -1), np.stack([z, s, c], -1)], -2)


def _rot_z(a):
    c, s = np.cos(a), np.sin(a)
    z, o = np.zeros_like(a), np.ones_like(a)
    return np.stack([np.stack([c, -s, z], -1), np.stack([s, c, z], -1), np.stack([z, z, o], -1)], -2)


def _extra_rotation(sight, params):
    pitch = np.radians(params.pitch_deg + params.pitch_per_mps2 * np.asarray(sight["ax"], float))
    roll = np.radians(params.roll_deg + params.roll_per_mps2 * np.asarray(sight["ay"], float))
    yaw = np.full_like(pitch, np.radians(params.yaw_deg))
    return _rot_z(yaw) @ _rot_x(roll) @ _rot_y(pitch)


def rays(camera, sight, params, u_key="u", v_key="v"):
    """Car-axis rays of one pixel column pair of each sighting, with the fitted pitch and roll."""
    r = camera.rays_car(sight[u_key], sight[v_key], params.focal_scale)
    return np.einsum("nij,nj->ni", _extra_rotation(sight, params), r)


def height(camera, params):
    return camera.lens_xyz[2] if not np.isfinite(params.height_m) else params.height_m


def poses(sight, track, params):
    """The car pose (antenna e, n, heading) at each sighting, shifted by dt_s."""
    tt, te, tn, ht, hh = track
    t = np.asarray(sight["t"], float) + params.dt_s
    return np.interp(t, tt, te), np.interp(t, tt, tn), np.interp(t, ht, hh)


def ground(camera, r, car_pose, lens_height=None):
    """Ground points (e, n) and horizontal range of car-axis rays r from the lens."""
    h = camera.lens_xyz[2] if lens_height is None else lens_height
    down = r[:, 2] < -1e-6
    s = np.where(down, h / np.where(down, -r[:, 2], 1.0), np.nan)
    xc, yc = s * r[:, 0], s * r[:, 1]
    pe, pn, ph = car_pose
    le, ln = camera.lens_world(car_pose)
    return le + np.cos(ph) * xc - np.sin(ph) * yc, ln + np.sin(ph) * xc + np.cos(ph) * yc, np.hypot(xc, yc)


def pixels(camera, params, car_pose, ax, ay, e, n, z=0.0):
    """Pixels of ground points in the car-fixed view with params, for drawing. Returns u, v and an inside flag."""
    pe, pn, ph = car_pose
    le, ln = camera.lens_world(car_pose)
    de, dn = np.asarray(e, float) - le, np.asarray(n, float) - ln
    p = np.stack([np.cos(ph) * de + np.sin(ph) * dn, -np.sin(ph) * de + np.cos(ph) * dn,
                  np.full_like(de, z - height(camera, params))], -1)
    rot = _extra_rotation({"ax": ax, "ay": ay}, params)
    d = p @ rot                              # undo the extra rotation (rot is orthonormal)
    b = d @ camera.rot
    ahead = b[..., 2] < -1e-6
    zz = np.where(ahead, -b[..., 2], 1.0)
    f = camera.f * params.focal_scale
    u, v = camera.cx + f * b[..., 0] / zz, camera.cy - f * b[..., 1] / zz
    return u, v, ahead & (u >= 0) & (u < camera.size[0]) & (v >= 0) & (v < camera.size[1])


def project(camera, sight, track, params):
    """Ground points (e, n) and range of each sighting's base pixel with params.

    sight: dict with u, v, t, ax, ay. track: (track_t, track_e, track_n, heading_t, heading).
    A positive pitch turns the camera further down. A positive roll lowers its right side.
    """
    return ground(camera, rays(camera, sight, params), poses(sight, track, params), height(camera, params))


def sharpness(e, n, weights, cell=0.1, sigma=0.15):
    ok = np.isfinite(e) & np.isfinite(n) & (np.asarray(weights) > 0)
    if ok.sum() < 2:
        return 0.0
    grid, *_ = cluster.density(e[ok], n[ok], weights[ok], cell=cell, sigma=sigma)
    return float((grid ** 2).sum() / max(grid.sum() ** 2, 1e-12))


def weights_for(rng, near=(2.5, 9.0)):
    """Sighting weights: 1 at 4 m and less, falling as 1 / range^2, and 0 outside near (m)."""
    rng = np.asarray(rng, float)
    return np.where((rng >= near[0]) & (rng <= near[1]), np.minimum(1.0, (4.0 / np.maximum(rng, 1e-3)) ** 2), 0.0)


def fit(camera, sight, track, params=None, fixed=(), rounds=4, log=None):
    """Coordinate search for the sharpest cloud. Returns the best params and its sharpness."""
    params = Params() if params is None else params
    # The weights come from the start values and stay fixed. Weights from each trial would reward a camera that
    # pushes the far sightings out of the range window.
    _, _, rng0 = project(camera, sight, track, params)
    w = weights_for(rng0)

    def score(p):
        e, n, _ = project(camera, sight, track, p)
        return sharpness(e, n, w)

    if not np.isfinite(params.height_m):
        params = replace(params, height_m=camera.lens_xyz[2])
    best = score(params)
    steps = dict(STEPS)
    for _ in range(rounds):
        for name in PARAMS:
            if name in fixed:
                continue
            improved = True
            while improved:
                improved = False
                for sign in (1, -1):
                    v = getattr(params, name) + sign * steps[name]
                    lo, hi = BOUNDS[name]
                    if not lo <= v <= hi:
                        continue
                    cand = replace(params, **{name: v})
                    sc = score(cand)
                    if sc > best:
                        params, best, improved = cand, sc, True
                        break
        if log:
            log(f"{params} sharpness {best:.3e}")
        steps = {k: v / 2 for k, v in steps.items()}
    return params, best
