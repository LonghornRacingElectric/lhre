"""Cone types from the sightings and from the car's path.

- standing: an upright cone. The 12/08 course used two sizes: small cones
  about 0.32 m tall in the video (12 in cones) and large ones about 0.48 m
  tall (18 in cones).
- tipped: a cone on its side, lower than 0.24 m.
- pointer: a standing cone with a tipped cone at its base. The tipped cone's
  tip points at the standing cone's base. The two often show as one blob that
  is much wider at its base than an upright cone of its size.

The path gives the role of each standing cone: the side on which the car
passes it, a boundary cone with a partner across the lane, and a slalom cone
in a row of cones that the car passes on alternate sides.
"""

import math

import numpy as np

TIPPED_MAX_M = 0.24         # median sighting height below which a cone lies on its side
LARGE_MIN_M = 0.40          # median sighting height of a large (18 in) cone, at least
BASE_WIDTH_M = {"small": 0.23, "large": 0.37}   # median base width in the 12/08 video
POINTER_WIDTH_FACTOR = 1.7  # a base this many times wider than the size's base has a tipped cone beside it
TIPPED_PAIR_M = 1.0         # a separate tipped cone this close to a standing cone makes a pointer


def relative_to_world(rel, cone_e, cone_n, lens_e, lens_n):
    """The world angle (rad, counterclockwise from east) from the tipped cone to the standing cone.

    rel says where the tipped cone lies in the picture: left, right, nearer or
    farther than the standing cone. The tip points the other way, at the
    standing cone.
    """
    sight = math.atan2(cone_n - lens_n, cone_e - lens_e)     # direction from the lens to the cone
    lie = {"left": sight + math.pi / 2, "right": sight - math.pi / 2, "nearer": sight + math.pi,
           "farther": sight}[rel]
    a = lie + math.pi
    return (a + math.pi) % (2 * math.pi) - math.pi


POINTER_REL = ("none", "left", "right", "nearer", "farther")


def nearest_rel(c, frame):
    """The picture-relative side (left, right, nearer, farther) closest to the cone's pointer direction."""
    best, err = "none", 9.0
    for rel in POINTER_REL[1:]:
        a = relative_to_world(rel, c["e"], c["n"], frame["lens_e"], frame["lens_n"])
        d = abs((a - c["pointer_dir"] + math.pi) % (2 * math.pi) - math.pi)
        if d < err:
            best, err = rel, d
    return best


def size(height_m):
    """small or large, from the median sighting height (m)."""
    return "large" if height_m >= LARGE_MIN_M else "small"


def shape(height_m, width_m):
    """standing, pointer or tipped, from the median height and base width of a cone's sightings (m)."""
    if not np.isfinite(height_m):
        return "unknown"
    if height_m < TIPPED_MAX_M:
        return "tipped"
    return "pointer" if width_m >= POINTER_WIDTH_FACTOR * BASE_WIDTH_M[size(height_m)] else "standing"


def pair_tipped(cones):
    """Pair each tipped cone with the nearest standing cone within TIPPED_PAIR_M.

    cones: dicts with e, n and shape. Sets 'pointer_of' on a tipped cone and
    'pointer_dir' (rad, from the tipped cone to the standing one) on both.
    """
    stand = [i for i, c in enumerate(cones) if c["shape"] in ("standing", "pointer")]
    # The shape before any pairing. A second tipped cone at the same standing cone must not read the pointer
    # that the first pairing made as a wide base.
    wide_base = {i for i in stand if cones[i]["shape"] == "pointer"}
    for c in cones:
        if c["shape"] != "tipped" or not stand:
            continue
        d = [np.hypot(cones[i]["e"] - c["e"], cones[i]["n"] - c["n"]) for i in stand]
        j = stand[int(np.argmin(d))]
        if min(d) <= TIPPED_PAIR_M:
            s = cones[j]
            ang = float(np.arctan2(s["n"] - c["n"], s["e"] - c["e"]))
            c["pointer_of"] = j
            c["pointer_dir"] = ang
            s["pointer_dir"] = ang
            # Only a cone that the pairing made a pointer gets this source. A review that rejects the tipped cone
            # turns such a pointer back to standing (build.apply_review). A pointer from its wide base stays one.
            if j not in wide_base:
                s["shape"] = "pointer"
                s["pointer_source"] = "separate tipped cone"
            else:
                s["pointer_source"] = "wide base, direction from a separate tipped cone"
    return cones


def path_sides(ce, cn, path_t, path_e, path_n, max_dist=6.0, gap_s=3.0):
    """For one cone: the signed lateral offset (m, + = left of the car) at each pass of the car within max_dist."""
    d = np.hypot(np.asarray(path_e) - ce, np.asarray(path_n) - cn)
    near = np.flatnonzero(d < max_dist)
    if not len(near):
        return np.array([])
    groups = np.split(near, np.flatnonzero(np.diff(np.asarray(path_t)[near]) > gap_s) + 1)
    # The path joins the tracks of several sessions, with a time gap between them. The tangent must not reach
    # across a gap into another track.
    ends = np.flatnonzero(np.diff(np.asarray(path_t, float)) > gap_s)
    out = []
    for g in groups:
        k = g[np.argmin(d[g])]
        i = int(np.searchsorted(ends, k))
        first, last = (ends[i - 1] + 1 if i else 0), (ends[i] if i < len(ends) else len(path_e) - 1)
        a, b = max(k - 2, first), min(k + 2, last)
        de, dn = path_e[b] - path_e[a], path_n[b] - path_n[a]
        norm = np.hypot(de, dn)
        if norm < 1e-6:
            continue
        out.append(((ce - path_e[k]) * -dn + (cn - path_n[k]) * de) / norm)
    return np.array(out)


def arc_length(path_e, path_n):
    e, n = np.asarray(path_e, float), np.asarray(path_n, float)
    return np.r_[0.0, np.cumsum(np.hypot(np.diff(e), np.diff(n)))]


def roles(s, side, lateral, gate_s=4.0, gate_width=(2.0, 9.0), line_gap=6.0, slalom_lateral=1.8,
          slalom_pair=2.8, slalom_gap=(3.0, 20.0)):
    """A role for each standing cone, from its place along a reference lap.

    s: distance along the lap (m). side: +1 left, -1 right, 0 unknown.
    lateral: median lateral offset from the car (m). Returns 'slalom',
    'boundary' or 'single' for each cone.

    - slalom: three or more cones in a row near the car's path that the car
      passes on alternate sides. Two neighbours are 3 m to 20 m apart along
      the lap and at most slalom_pair (m) apart across it, so the line through
      them runs along the path and the car crosses it.
    - boundary: a cone with a partner across the lane (gate_s along, gate_width
      across), or in a line of cones on one side, line_gap (m) apart or less.
    - single: any other cone.
    """
    s, side, lateral = (np.asarray(a, float) for a in (s, side, lateral))
    n = len(s)
    role = np.array(["single"] * n, dtype=object)
    order = np.argsort(s)
    # Slaloms first: in a slalom, the neighbours on one side are far apart and the cones across are close.
    near = [i for i in order if side[i] != 0 and abs(lateral[i]) <= slalom_lateral]
    run = []
    for i in near + [None]:
        if i is not None and run:
            j = run[-1]
            if (side[i] == -side[j] and slalom_gap[0] <= s[i] - s[j] <= slalom_gap[1]
                    and abs(lateral[i]) + abs(lateral[j]) <= slalom_pair):
                run.append(i)
                continue
        if len(run) >= 3:
            role[run] = "slalom"
        run = [i] if i is not None else []
    rest = [i for i in order if role[i] != "slalom"]
    for i in rest:
        for j in rest:
            if i != j and side[i] * side[j] < 0 and abs(s[i] - s[j]) <= gate_s:
                if gate_width[0] <= abs(lateral[i] - lateral[j]) <= gate_width[1]:
                    role[i] = "boundary"
    # Lines: neighbours on the same side. Cones on the other side between them do not break a line.
    for sd in (1, -1):
        line = [i for i in rest if side[i] == sd]
        for a, b in zip(line[:-1], line[1:], strict=True):
            if s[b] - s[a] <= line_gap:
                role[a] = role[b] = "boundary"
    return list(role)


def confidence(e, n, sessions, strong_sessions=3, copy_m=2.0):
    """high, medium or low for each cone, from the sessions that saw it.

    high: strong_sessions or more saw it. low: fewer saw it and a high cone
    is within copy_m (m), so it is likely a copy of that cone from a bad pose.
    medium: any other cone, for example one that the course had in one
    session only.
    """
    e, n = np.asarray(e, float), np.asarray(n, float)
    k = np.array([len(s) for s in sessions])
    high = k >= strong_sessions
    out = np.where(high, "high", "medium").astype(object)
    if high.any():
        d = np.hypot(e[:, None] - e[high][None], n[:, None] - n[high][None]).min(1)
        out[~high & (d < copy_m)] = "low"
    return list(out)
