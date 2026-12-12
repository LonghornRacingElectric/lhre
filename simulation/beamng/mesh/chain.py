"""UVs that follow the drive chain, so that a streaked texture reads as a moving chain."""
import numpy as np


def belt(spec):
    # The chain runs round two sprockets in the x-z plane of the vehicle frame: a straight run, an arc round the
    # front sprocket, the other straight run and an arc round the rear sprocket.
    c1, r1 = np.asarray(spec["rear"]["centre_xz"], dtype=float), float(spec["rear"]["radius_m"])
    c2, r2 = np.asarray(spec["front"]["centre_xz"], dtype=float), float(spec["front"]["radius_m"])
    span = c2 - c1
    length = float(np.linalg.norm(span))
    e = span / length
    p = np.array([-e[1], e[0]])
    k = (r1 - r2) / length
    normals = [k * e + side * np.sqrt(1 - k * k) * p for side in (1.0, -1.0)]
    parts, s = [], 0.0
    for i, n in enumerate(normals):
        a, b = c1 + r1 * n, c2 + r2 * n
        if i == 1:
            a, b = b, a
        parts.append(("line", s, a, b, n))
        s += float(np.linalg.norm(b - a))
        centre, radius = (c2, r2) if i == 0 else (c1, r1)
        start = np.arctan2(*n[::-1])
        end = np.arctan2(*normals[1 - i][::-1])
        # Each arc goes round the far side of its sprocket, away from the other one.
        away = e if i == 0 else -e
        sweep = (end - start) % (2 * np.pi)
        mid = start + sweep / 2
        if np.dot([np.cos(mid), np.sin(mid)], away) < 0:
            sweep -= 2 * np.pi
        parts.append(("arc", s, centre, radius, start, sweep))
        s += radius * abs(sweep)
    return parts, s


def coords(points_xz, spec):
    """Distance along the chain and offset outward from its centre line, both in metres, for each point."""
    parts, _ = belt(spec)
    pts = np.asarray(points_xz, dtype=float)
    best = np.full(len(pts), np.inf)
    s_out, d_out = np.zeros(len(pts)), np.zeros(len(pts))
    for part in parts:
        if part[0] == "line":
            _, s0, a, b, n = part
            ab = b - a
            t = np.clip((pts - a) @ ab / (ab @ ab), 0.0, 1.0)
            q = a + t[:, None] * ab
            dist = np.linalg.norm(pts - q, axis=1)
            s, d = s0 + t * np.linalg.norm(ab), (pts - q) @ n
        else:
            _, s0, c, r, start, sweep = part
            rel = pts - c
            ang = np.arctan2(rel[:, 1], rel[:, 0])
            along = ((ang - start) * np.sign(sweep)) % (2 * np.pi)
            inside = along <= abs(sweep)
            rad = np.linalg.norm(rel, axis=1)
            dist = np.where(inside, np.abs(rad - r), np.inf)
            s, d = s0 + r * along, rad - r
        take = dist < best
        best[take], s_out[take], d_out[take] = dist[take], s[take], d[take]
    return s_out, d_out


def uvs(positions, spec):
    # u repeats the streak texture a whole number of times round the chain, so that it has no seam. v spans the
    # height of a link plate.
    _, total = belt(spec)
    repeats = max(1, round(total / spec["texture_repeat_m"]))
    s, d = coords(np.asarray(positions, dtype=float)[:, [0, 2]], spec)
    return np.stack([s / total * repeats, 0.5 + d / (2 * spec["half_height_m"])], axis=1)
