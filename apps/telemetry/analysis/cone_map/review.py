"""A review page for the cone map: one video frame per cone with every cone drawn on it, and a form to fix each cone.

    python -m cone_map.review --build out/ --session d93=GX010162.MP4,work/GX010162.det.npz,work/gopro.npz ... \\
        --out out/review

The page is index.html with one JPEG per cone. It needs no server. The
reviewer confirms or changes each cone's type, side, role and pointer, then
saves the answers as review.json. python -m cone_map.build --review
review.json applies them. See README.md.
"""

import argparse
import html
import json
import math
import os
import sys

import numpy as np
from PIL import Image, ImageDraw

from cone_map import build as cbuild
from cone_map import calibrate, process
from overlay_video import stabilize

COLORS = {"standing": (244, 114, 48), "pointer": (235, 98, 99), "tipped": (230, 194, 41), "unknown": (160, 160, 160)}
ROLE_RING = {"boundary": (37, 125, 224), "slalom": (0, 184, 148), "single": (240, 240, 240)}
POINTER_REL = ("none", "left", "right", "nearer", "farther")


def pick_sightings(sight, cones, names, car_sessions, near=(3.5, 6.5)):
    """The best sighting of each cone for a picture: a car-GPS session, 3.5 m to 6.5 m away, near the image centre."""
    out = {}
    for c in cones:
        sel = np.flatnonzero(sight["cone"] == c["src"])
        if not len(sel):
            continue
        rng = sight["range_m"][sel]
        sess = sight["session"][sel]
        good = np.array([names[s] in car_sessions for s in sess])
        cost = (np.abs(rng - 5.0) + 3 * ((rng < near[0]) | (rng > near[1])) + 5 * ~good
                + np.abs(sight["u"][sel] - 676) / 200)
        out[c["id"]] = int(sel[np.argmin(cost)])
    return out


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


def to_frame(e, n, x, car_pose, session_shift):
    """A joint cone position in the GPS frame of one sighting: undo its pose correction x and its session's shift."""
    de, dn = session_shift
    ae, an = car_pose[0] + de, car_pose[1] + dn
    e1, n1 = e - x[1], n - x[2]
    return float(e1 + x[0] * (n1 - an) - de), float(n1 - x[0] * (e1 - ae) - dn)


def draw(img, cam_, params, car_pose, ax, ay, cones, current, shift=(0.0, 0.0)):
    """Draw the cones on a car-fixed frame. shift: the frame's nose shift (px), which the sightings had taken out."""
    d = ImageDraw.Draw(img)
    e = np.array([c["e"] for c in cones])
    n = np.array([c["n"] for c in cones])

    def px(e_, n_):
        u_, v_, ok_ = calibrate.pixels(cam_, params, car_pose, ax, ay, e_, n_)
        return u_ + shift[0], v_ + shift[1], ok_

    u, v, inside = px(e, n)
    for c, uu, vv, ok in zip(cones, u, v, inside, strict=True):
        if not ok:
            continue
        r = 9 if c["id"] == current else 6
        col = COLORS.get(c["shape"], COLORS["unknown"])
        ring = ROLE_RING.get(c.get("role"), (240, 240, 240))
        d.ellipse([uu - r - 3, vv - r - 3, uu + r + 3, vv + r + 3], outline=ring, width=2)
        d.ellipse([uu - r, vv - r, uu + r, vv + r], fill=col)
        d.text((uu + r + 4, vv - r - 12), str(c["id"]), fill=(255, 255, 255))
        if c.get("pointer_dir") is not None:
            a = c["pointer_dir"]
            # Draw the tipped cone's side: from the standing cone back along the pointer direction.
            pe, pn = c["e"] - 0.6 * math.cos(a), c["n"] - 0.6 * math.sin(a)
            pu, pv, ok2 = px(np.array([pe]), np.array([pn]))
            if ok2[0]:
                d.line([(pu[0], pv[0]), (uu, vv)], fill=(255, 255, 0), width=3)
    if current is not None:
        c = next(c for c in cones if c["id"] == current)
        uu, vv, ok = px(np.array([c["e"]]), np.array([c["n"]]))
        if ok[0]:
            d.ellipse([uu[0] - 20, vv[0] - 20, uu[0] + 20, vv[0] + 20], outline=(255, 255, 255), width=3)


def priority(c):
    """0 to 4: the order in which to check a cone. Likely copies, pointers and tipped cones, slaloms, weak cones."""
    if c.get("confidence") == "low":
        return 0
    if c["shape"] in ("pointer", "tipped"):
        return 1
    if c.get("role") == "slalom":
        return 2
    if c.get("confidence") == "medium" or len(c.get("sessions", ())) <= 1 or c.get("passes", 0) <= 2:
        return 3
    return 4


PRIORITY_TEXT = ("likely a copy of a cone within 2 m: is there a cone under the dot?", "pointer or tipped", "slalom",
                 "seen in few sessions or passes", "")


def page(cones, cards, georef, map_svg):
    """The review page HTML. The cones that most need a look come first."""
    rows = []
    order = sorted(range(len(cones)), key=lambda i: (priority(cones[i]), cones[i]["id"]))
    for i in order:
        c, card = cones[i], cards[i]
        cid = c["id"]
        pr = priority(c)

        def opts(name, values, cur, cid=cid):
            return "".join(f'<label><input type="radio" name="{name}{cid}" value="{v}"'
                           f'{" checked" if v == cur else ""}> {v}</label> ' for v in values)
        rows.append(f"""
<section class="cone" id="c{cid}" data-id="{cid}" data-priority="{pr}">
  <h2>Cone {cid} <small>{html.escape(card['summary'])}</small>
    {'<span class="why">' + PRIORITY_TEXT[pr] + '</span>' if PRIORITY_TEXT[pr] else ''}</h2>
  {'<img loading="lazy" src="' + card['img'] + '">' if card.get('img') else '<p>No picture.</p>'}
  <div class="form">
    <div><b>Type</b> {opts('type', ('standing', 'pointer', 'tipped', 'not a cone'), c['shape'])}</div>
    <div><b>Side</b> (as the car passes) {opts('side', ('left', 'right', 'none'), {1: 'left', -1: 'right'}.get(c['side'], 'none'))}</div>
    <div><b>Role</b> {opts('role', ('boundary', 'slalom', 'single'), c.get('role', 'single'))}</div>
    <div><b>Pointer</b>: in this picture the tipped cone lies {opts('ptr', POINTER_REL, card.get('ptr_rel', 'none'))}
      of the standing cone</div>
    <div><label><input type="checkbox" name="ok{cid}"> checked</label>
      <input type="text" name="note{cid}" placeholder="note" size="50"></div>
  </div>
</section>""")
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>COTA Lot E cone review</title>
<style>
body {{ font: 14px/1.4 "Segoe UI", system-ui, sans-serif; background: #111418; color: #e8e8e8; margin: 0; }}
header {{ position: sticky; top: 0; background: #111418; padding: 8px 16px; border-bottom: 1px solid #2a3038; z-index: 2; }}
main {{ display: grid; grid-template-columns: 380px 1fr; gap: 16px; padding: 12px 16px; }}
#map {{ position: sticky; top: 64px; align-self: start; }}
.cone {{ border: 1px solid #2a3038; border-radius: 6px; padding: 8px 12px; margin-bottom: 14px; }}
.cone img {{ width: 100%; max-width: 960px; display: block; }}
.form div {{ margin: 4px 0; }}
small {{ color: #9aa3ad; font-weight: normal; }}
.why {{ background: #5a3a10; color: #ffd28a; font-size: 12px; font-weight: normal; padding: 1px 6px; border-radius: 3px; }}
button {{ background: #257de0; color: #fff; border: 0; border-radius: 4px; padding: 5px 12px; font: inherit; }}
svg circle {{ cursor: pointer; }}
</style></head><body>
<header><b>COTA Lot E, 12/08/2026: cone review</b>
 Fill colour: type (orange standing, red pointer, yellow tipped). Ring: role (blue boundary, green slalom, white single).
 Yellow line: the tipped cone of a pointer. White circle: this cone.
 <button id="save">Save review.json</button> <input type="file" id="load" accept=".json">
 <label><input type="checkbox" id="weak"> only the cones that need a look</label> <span id="count"></span></header>
<main><div id="map">{map_svg}</div><div>{''.join(rows)}</div></main>
<script>
const KEY = "cone_review_cota_2026_12_08";
function collect() {{
  const out = {{}};
  for (const s of document.querySelectorAll("section.cone")) {{
    const id = s.dataset.id, val = (n) => {{ const x = s.querySelector(`input[name="${{n}}${{id}}"]:checked`); return x ? x.value : null; }};
    out[id] = {{type: val("type"), side: val("side"), role: val("role"), pointer_rel: val("ptr"),
               checked: s.querySelector(`input[name="ok${{id}}"]`).checked, note: s.querySelector(`input[name="note${{id}}"]`).value}};
  }}
  return out;
}}
function apply(r) {{
  for (const [id, v] of Object.entries(r)) {{
    for (const [n, k] of [["type", "type"], ["side", "side"], ["role", "role"], ["ptr", "pointer_rel"]]) {{
      const x = document.querySelector(`input[name="${{n}}${{id}}"][value="${{v[k]}}"]`); if (x) x.checked = true;
    }}
    const ok = document.querySelector(`input[name="ok${{id}}"]`); if (ok) ok.checked = !!v.checked;
    const note = document.querySelector(`input[name="note${{id}}"]`); if (note) note.value = v.note || "";
  }}
}}
function count() {{ const r = collect(); document.getElementById("count").textContent =
  `${{Object.values(r).filter((v) => v.checked).length}} of ${{Object.keys(r).length}} checked`; }}
document.addEventListener("change", () => {{ localStorage.setItem(KEY, JSON.stringify(collect())); count(); }});
document.getElementById("save").onclick = () => {{
  const blob = new Blob([JSON.stringify({{georeference: {json.dumps(georef)}, cones: collect()}}, null, 1)], {{type: "application/json"}});
  const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = "review.json"; a.click();
}};
document.getElementById("load").onchange = async (e) => {{ const f = e.target.files[0]; if (f) {{ apply(JSON.parse(await f.text()).cones); count(); }} }};
for (const c of document.querySelectorAll("svg circle[data-id]")) c.onclick = () => document.getElementById("c" + c.dataset.id).scrollIntoView();
document.getElementById("weak").onchange = (e) => {{
  for (const s of document.querySelectorAll("section.cone")) s.hidden = e.target.checked && s.dataset.priority === "4";
}};
const saved = localStorage.getItem(KEY); if (saved) apply(JSON.parse(saved));
count();
</script></body></html>
"""


def map_svg(cones, lap_e, lap_n, size=360):
    e = np.r_[[c["e"] for c in cones], lap_e]
    n = np.r_[[c["n"] for c in cones], lap_n]
    lo_e, hi_e, lo_n, hi_n = e.min() - 3, e.max() + 3, n.min() - 3, n.max() + 3
    s = size / max(hi_e - lo_e, hi_n - lo_n)
    h = (hi_n - lo_n) * s

    def xy(a, b):
        return (a - lo_e) * s, h - (b - lo_n) * s
    path = " ".join(f"{x:.1f},{y:.1f}" for x, y in (xy(a, b) for a, b in zip(lap_e, lap_n, strict=True)))
    parts = [f'<svg width="{size}" height="{h:.0f}" style="background:#161a20">',
             f'<polyline points="{path}" fill="none" stroke="#555" stroke-width="1"/>']
    for c in cones:
        x, y = xy(c["e"], c["n"])
        col = "rgb(%d,%d,%d)" % COLORS.get(c["shape"], COLORS["unknown"])
        parts.append(f'<circle data-id="{c["id"]}" cx="{x:.1f}" cy="{y:.1f}" r="3.2" fill="{col}">'
                     f'<title>cone {c["id"]}</title></circle>')
    parts.append("</svg>")
    return "".join(parts)


def run(a):
    with open(os.path.join(a.build, "cones.json"), encoding="utf-8") as f:
        data = json.load(f)
    with open(os.path.join(a.build, "sessions.json"), encoding="utf-8") as f:
        info = json.load(f)
    cones = data["cones"]
    sg = np.load(os.path.join(a.build, "sightings.npz"))
    names = [str(x) for x in sg["names"]]
    sight = {"cone": sg["label"], "range_m": sg["range_m"], "session": sg["session"], "u": sg["u"], "t": sg["t"]}
    corr = sg["correction"] if "correction" in sg else np.zeros((len(sg["t"]), 3))
    car = [s for s in names if info[s]["gps"] == "car"]
    best = pick_sightings(sight, cones, names, car)
    os.makedirs(os.path.join(a.out, "img"), exist_ok=True)
    sources = {name: (mp4, det, gp) for name, mp4, det, gp in a.session}
    loaded = {}
    cards = []
    for c in cones:
        card = {"summary": f"{c['shape']}, {c.get('role', '-')}, side {c['side']:+d}, {c['passes']} passes, "
                           f"spread {c['spread_m']:.2f} m, height {c['height_m']:.2f} m, width {c['width_m']:.2f} m, "
                           f"seen in {', '.join(c['sessions'])}"}
        k = best.get(c["id"])
        if k is not None and (a.max_pictures is None or len(cards) < a.max_pictures):
            sname = names[int(sight["session"][k])]
            if sname in sources and sname not in loaded:
                mp4, det, gp = sources[sname]
                s_, track, camera, raw = cbuild.load_session(det, info[sname].get("gps", "car"))
                loaded[sname] = (mp4, track, camera, dict(np.load(gp)), calibrate.Params(**info[sname]["params"]),
                                 raw["nose"])
            if sname in loaded:
                mp4, track, camera, gpd, params, nose = loaded[sname]
                t = float(sight["t"][k] - 1e5 * names.index(sname))
                _, rgb = next(process.frames(mp4, t - 0.001, t + 0.2, 1, process.WORK_SIZE))
                q = gpd["IORI"][stabilize.sample_index(gpd["IORI_t"], t)]
                m = stabilize.undo_homography(q, camera.f, process.WORK_SIZE)
                img = Image.fromarray(np.ascontiguousarray(rgb)).transform(
                    process.WORK_SIZE, Image.Transform.PERSPECTIVE, stabilize.pil_coeffs(m), Image.Resampling.BILINEAR)
                one = {"t": np.array([t]), "u": np.array([0.0]), "v": np.array([0.0])}
                ax, ay = calibrate.motion(*track, one["t"])
                car_pose = tuple(float(x[0]) for x in calibrate.poses(one, track, params))
                # Every cone in this session's frame: the joint position less the session's alignment shift.
                de, dn = info[sname]["shift_m"]
                xk = corr[k]
                local = []
                for cc in cones:
                    fe, fn = to_frame(cc["e"], cc["n"], xk, car_pose, (de, dn))
                    local.append(dict(cc, e=fe, n=fn))
                j = int(np.argmin(np.abs(nose[:, 0] - t)))
                draw(img, camera, params, car_pose, float(ax[0]), float(ay[0]), local, c["id"],
                     (float(nose[j, 1]), float(nose[j, 2])))
                name = f"img/cone_{c['id']:03d}.jpg"
                img.resize((960, 540), Image.Resampling.LANCZOS).save(os.path.join(a.out, name), quality=82)
                card["img"] = name
                lens_e, lens_n = camera.lens_world(car_pose)
                c["review_frame"] = {"session": sname, "t": t, "lens_e": float(lens_e) + de, "lens_n": float(lens_n) + dn}
                if c.get("pointer_dir") is not None:
                    card["ptr_rel"] = nearest_rel(c, c["review_frame"])
        cards.append(card)
    with open(os.path.join(a.out, "index.html"), "w", encoding="utf-8", newline="\n") as f:
        f.write(page(cones, cards, data["georeference"], map_svg(cones, sg["lap_e"], sg["lap_n"])))
    with open(os.path.join(a.build, "cones.json"), "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, default=float)
    print(f"wrote {os.path.join(a.out, 'index.html')} with {sum('img' in c for c in cards)} pictures")


def nearest_rel(c, frame):
    """The picture-relative side (left, right, nearer, farther) closest to the cone's pointer direction."""
    best, err = "none", 9.0
    for rel in POINTER_REL[1:]:
        a = relative_to_world(rel, c["e"], c["n"], frame["lens_e"], frame["lens_n"])
        d = abs((a - c["pointer_dir"] + math.pi) % (2 * math.pi) - math.pi)
        if d < err:
            best, err = rel, d
    return best


def _session(s):
    name, _, rest = s.partition("=")
    parts = rest.split(",")
    if not name or len(parts) != 3:
        raise argparse.ArgumentTypeError(f"'{s}': use NAME=MP4,DET_NPZ,GOPRO_NPZ")
    return (name, *parts)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--build", required=True, help="the output folder of cone_map.build")
    p.add_argument("--session", action="append", type=_session, default=[], metavar="NAME=MP4,DET,GOPRO",
                   help="the clip, the .det.npz and gopro.npz of a session, for its pictures")
    p.add_argument("--out", required=True)
    p.add_argument("--max-pictures", type=int, help="make pictures for the first N cones only (a quick check)")
    run(p.parse_args(argv))
    return 0


if __name__ == "__main__":
    sys.exit(main())
