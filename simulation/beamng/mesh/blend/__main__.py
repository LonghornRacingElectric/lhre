import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np

from beamng.mesh import cad, gltf, props
from beamng.mesh.blend import geometry
from beamng.mesh.blend import rules as R
from beamng.mesh.blend import svn, thumbnail
from beamng.paths import REPO, SIMULATION

HERE = Path(__file__).resolve().parent
RULES = HERE / "part_rules.json"
TEMPLATE = HERE.parent / "meshes.json"
COCKPIT = HERE.parent / "cockpit_meshes.json"
VEHICLE = REPO / "vehicle" / "vehicle.yml"
EXTRACT = HERE / "extract.py"
THUMBNAIL = HERE / "thumbnail_views.json"


def report(plan, rules):
    total = plan["total_tris"]
    t = plan["transform"]
    lines = [f"frame fit: rotation {t['rotation']}, translation {t['translation']} m",
             f"  wheel centre residual rms {t['rms_m'] * 1000:.1f} mm. {t['candidates']} axis-aligned fits are within "
             f"5 mm. The hints chose this one: {t['hints']}"]
    lines += [f"  {c}: {v * 1000:.1f} mm" for c, v in t["residuals_m"].items()]
    exp = np.asarray(rules.frame.get("expected_translation", t["translation"]))
    off = float(np.abs(exp - np.asarray(t["translation"])).max())
    if np.asarray(rules.frame.get("expected_rotation", t["rotation"])).tolist() != t["rotation"] or \
            off > rules.frame.get("tolerance_m", 0.01):
        lines.append("  WARNING: the fit differs from expected_rotation/expected_translation in part_rules.json")
    lines.append(f"\n{'group':18} {'objects':>8} {'before':>10} {'planned':>10}")
    table = R.group_table(plan)
    for g, row in table.items():
        lines.append(f"{g:18} {row['objects']:8} {row['before']:10} {row['planned']:10}")
    kept = sum(r["before"] for r in table.values())
    planned = sum(r["planned"] for r in table.values())
    lines.append(f"{'total kept':18} {sum(r['objects'] for r in table.values()):8} {kept:10} {planned:10}")
    lines.append(f"\nscene total {total} triangles. Dropped by rule:")
    for rid, d in plan["dropped"].items():
        lines.append(f"  {rid:16} {d['objects']:6} objects {d['tris']:10} tris {100 * d['tris'] / total:5.1f} %")
    un = plan["unmatched"]
    lines.append(f"\nunmatched (sent to body): {len(un)} objects, {sum(n for _, n in un)} tris, "
                 f"{100 * sum(n for _, n in un) / total:.2f} % of the scene")
    lines += [f"  {n:8} {name}" for name, n in un[:15]]
    kept_tris = sum(o["tris"] for o in plan["objects"].values()) or 1
    lines.append("\nmaterials: share of kept triangles by target, and why")
    for target, whys in plan["materials"].items():
        share = 100 * sum(whys.values()) / kept_tris
        lines.append(f"  {target:12} {share:5.1f} %  " + ", ".join(f"{w} {100 * n / kept_tris:.1f} %"
                                                          for w, n in whys.items()))
    return "\n".join(lines)


def choices(args):
    return {"dash": args.dash} if getattr(args, "dash", None) else {}


def cmd_svn(args):
    data = R.expand_variants(json.loads(Path(args.rules).read_text(encoding="utf-8")), choices(args))
    frame = data["frame"]
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    path = out / "svn_parts.glb"
    summary = svn.extract(args.svn, data["svn"]["imports"], np.asarray(frame["expected_rotation"], dtype=float),
                          np.asarray(frame["expected_translation"], dtype=float), path)
    for imp, nodes in summary.items():
        for n in nodes:
            print(f"  {imp:14} {n['tris']:7} tris  {n['node'][-80:]}")
    print(f"wrote {path}")
    return path


def cmd_plan(args):
    template = json.loads(Path(args.template).read_text(encoding="utf-8"))
    cockpit = json.loads(Path(args.cockpit).read_text(encoding="utf-8"))
    rules = R.load_rules(args.rules, R.merged_template(template, cockpit), choices(args))
    inventory = json.loads(Path(args.inventory).read_text(encoding="utf-8"))
    plan = R.plan(inventory, rules, R.vehicle_wheel_centres(args.vehicle), args.budget)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    # A cad variant's groups come from `python -m beamng.mesh.cad` after the Blender build, and the props GLBs from props.py.
    groups = {o["group"] for o in plan["objects"].values()} | set(props.stems())
    groups = sorted(groups | {g for c in plan["cad"].values() for g in c["groups"]})
    spec = R.write_spec(template, groups, (out / "parts").resolve(), REPO / template["source_dir"])
    cockpit_spec = R.write_spec(cockpit, groups, (out / "parts").resolve())
    plan["meshes"] = {Path(m["source"]).stem: m["mesh"] for m in spec["meshes"] + cockpit_spec["meshes"]}
    (out / "plan.json").write_text(json.dumps(plan, indent=1), encoding="utf-8")
    (out / "meshes.json").write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")
    (out / "cockpit_meshes.json").write_text(json.dumps(cockpit_spec, indent=2) + "\n", encoding="utf-8")
    print(report(plan, rules))
    missing = sorted(R.template_groups(R.merged_template(template, cockpit)) - set(groups))
    if missing:
        print(f"\ntemplate groups with no parts in the scene: {missing}")
    print(f"\nwrote {out / 'plan.json'}, {out / 'meshes.json'} and {out / 'cockpit_meshes.json'}")
    return plan


def free_ram_gb():
    if os.name != "nt":
        return float("inf")
    import ctypes

    class MemoryStatus(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + \
                   [(n, ctypes.c_ulonglong) for n in ("total", "avail", "page_total", "page_avail",
                                                      "virtual_total", "virtual_avail", "extended")]

    status = MemoryStatus()
    status.length = ctypes.sizeof(status)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
    return status.avail / 2 ** 30


def find_blender(given):
    exe = given or os.environ.get("BLENDER") or shutil.which("blender")
    if not exe or not Path(exe).exists():
        raise SystemExit("Blender not found. Pass --blender <path to blender.exe> or set BLENDER.")
    return exe


IMPORTED = (".glb", ".gltf")


def blender_command(exe, source, script_args):
    source = Path(source)
    args = [*map(str, script_args)]
    if source.suffix.lower() in IMPORTED:
        return [exe, "-b", "--factory-startup", "--disable-autoexec", "--python", str(EXTRACT), "--", *args,
                "--import", str(source)]
    return [exe, "-b", "--disable-autoexec", str(source), "--python", str(EXTRACT), "--", *args]


def blender(exe, source, min_free_gb, *script_args):
    free = free_ram_gb()
    if free < min_free_gb:
        raise SystemExit(f"Only {free:.1f} GB of RAM is free. A Blender run of the scene needs "
                         f"{min_free_gb} GB. Close BeamNG or other Blender sessions, or wait.")
    cmd = blender_command(exe, source, script_args)
    print("running:", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True)


def cad_parts(plan, cad_dir, parts):
    for name, c in plan["cad"].items():
        counts = cad.convert(cad_dir, c["source"], parts)
        print(f"{name}: {c['source']} from {cad_dir}: {counts}")


# A culled face shows the inside of its part through an open edge next to it. A winding conflict shows as a dark
# or missing face. The build fails above these fractions of the edges of the culled materials of a part file. The
# 2026-12-10 build had none of either in all 43 part files.
MAX_OPEN = 0.002
MAX_CONFLICTS = 0.002


def part_topology(path):
    doc = gltf.read_glb(path)
    out = {"edges": 0, "open": 0, "conflicts": 0}
    for prim in doc.primitives:
        if not doc.materials[prim.material].double_sided:
            counts = geometry.topology(doc.blocks[prim.block].positions, prim.triangles)
            out = {k: out[k] + counts[k] for k in out}
    return out


def check_parts(parts):
    bad = []
    print(f"\n{'part file':24} {'culled edges':>12} {'open':>8} {'conflicts':>10}")
    for path in sorted(Path(parts).glob("*.glb")):
        t = part_topology(path)
        print(f"{path.name:24} {t['edges']:12} {t['open']:8} {t['conflicts']:10}")
        if t["open"] > MAX_OPEN * t["edges"] or t["conflicts"] > MAX_CONFLICTS * t["edges"]:
            bad.append(path.name)
    if bad:
        raise SystemExit(f"see-through risk: {bad} have more than {MAX_OPEN:.1%} open or {MAX_CONFLICTS:.1%} "
                         "conflicting edges on culled materials")


# The tongue of a half with "halves" reaches 4 mm past y = 0 (extract.py). Past 5 mm, a group holds the other side.
CENTRE_TOL_M = 0.005


def check_halves(plan, parts):
    bad = []
    print(f"\n{'half group':24} {'side':>5} {'mm past the centre line':>24}")
    for group, side in R.sides(plan).items():
        path = Path(parts) / f"{group}.glb"
        if not path.exists():
            continue
        y = np.concatenate([b.positions[:, 1] for b in gltf.read_glb(path).blocks])
        past = float(-y.min() if side == "left" else y.max())
        print(f"{group:24} {side:>5} {past * 1000:24.1f}")
        if past > CENTRE_TOL_M:
            bad.append(f"{group} reaches {past * 1000:.1f} mm past the centre line")
    if bad:
        raise SystemExit("a piece of one side is in the group of the other side, so it would break off with the wrong "
                         f"half. Give its rule \"halves\": true in part_rules.json: {bad}")


def check_floating(report, allowed):
    # The build lists the groups of kept parts that stand apart from the car (extract.py floating_groups). Each must
    # match an entry of "floating" in part_rules.json, which gives the reason.
    rules = [(a["id"], re.compile(a["match"])) for a in allowed]
    bad = []
    print(f"\n{'parts apart from the car':44} {'objects':>7} {'gap mm':>7}  allowed by")
    for f in report.get("floating", []):
        ok = next((fid for fid, rx in rules if any(rx.search(x) for x in f["ancestors"])), None)
        gap = "-" if f["gap_m"] is None else f"{f['gap_m'] * 1000:.1f}"
        print(f"{f['names'][0][:44]:44} {f['objects']:7} {gap:>7}  {ok or 'NOT ALLOWED'}")
        if ok is None:
            bad.append(f"{f['names'][0]} ({f['objects']} objects, groups {f['groups']}, box {f['box_m']})")
    if bad:
        raise SystemExit("parts stand apart from the car with a gap over 3 mm. Keep the part that held them, or add "
                         f"an entry with the reason to 'floating' in part_rules.json: {bad}")


def cmd_run(args):
    exe = find_blender(args.blender)
    out = Path(args.out).resolve()
    extra = []
    if args.svn:
        extra = ["--svn", cmd_svn(args)]
    if args.fresh or not (out / "inventory.json").exists():
        blender(exe, args.source, args.min_free_gb, "inventory", "--out", out, *extra)
    args.inventory = out / "inventory.json"
    plan = cmd_plan(args)
    if plan["cad"] and not args.cad_dir:
        raise SystemExit(f"the variants {sorted(plan['cad'])} come from SOLIDWORKS exports. Pass --cad-dir.")
    blender(exe, args.source, args.min_free_gb, "build", "--out", out, "--plan", out / "plan.json", *extra)
    cad_parts(plan, args.cad_dir, out / "parts")
    print(f"{props.OUT}: {props.write(out / 'parts')} triangles from mesh/props.json")
    check_parts(out / "parts")
    check_halves(plan, out / "parts")
    check_floating(json.loads((out / "build_report.json").read_text(encoding="utf-8")), plan["floating"])
    if args.mod:
        converter = SIMULATION / "beamng" / "mesh" / "__main__.py"
        if not converter.exists():
            print(f"converter {converter} is not there yet: stopping after the GLBs")
            return
        for spec in ("meshes.json", "cockpit_meshes.json"):
            if json.loads((out / spec).read_text(encoding="utf-8"))["meshes"]:
                subprocess.run([sys.executable, "-m", "beamng.mesh", "vehicle", "--spec", str(out / spec),
                                "--parts", str(out / "parts"), "--out", str(args.mod), "--input-up", "z"],
                               cwd=SIMULATION, check=True)


def part_files(out):
    # The GLBs that the two DAEs of a run were made from: the meshes of the car in the game.
    files = []
    for name in ("meshes.json", "cockpit_meshes.json"):
        spec = json.loads((out / name).read_text(encoding="utf-8"))
        parts = Path(spec["source_dir"])
        # An optional part, such as the side wings, may be missing from a run. build_vehicle skips it too.
        files += [parts / m["source"] for m in spec["meshes"]
                  if "screen" not in m and not (m.get("optional") and not (parts / m["source"]).exists())]
    missing = [str(f) for f in files if not f.exists()]
    if missing:
        raise SystemExit(f"part GLBs missing: {missing}. Run `python -m beamng.mesh.blend run` first.")
    return files


def thumbnail_command(blender_exe, out, cameras, renders, files, uv1=None):
    # Cycles, for the shadow catcher floor. extract.py livery_layers puts each config's skin on the livery faces.
    return [blender_exe, "-b", "--factory-startup", "--disable-autoexec", "--python", str(EXTRACT), "--",
            "closeup", "--out", str(out), "--cameras", str(cameras), "--renders", str(renders), "--zup",
            "--engine", "cycles", *(["--livery", str(uv1)] if uv1 else []), "--import", *map(str, files)]


def cmd_thumbnail(args):
    out = Path(args.out).resolve()
    views = json.loads(Path(args.views).read_text(encoding="utf-8"))
    files = part_files(out)
    spec, renders, uv1 = thumbnail.prepare(out, args.mod, files, views, args.config)
    cameras = out / "thumbnail_cameras.json"
    cameras.write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")
    folder = out / "thumbnails"
    free = free_ram_gb()
    if free < args.min_free_gb:
        raise SystemExit(f"Only {free:.1f} GB of RAM is free. The render needs {args.min_free_gb} GB.")
    subprocess.run(thumbnail_command(find_blender(args.blender), out, cameras, folder, files, uv1), check=True)
    names = thumbnail.finish(spec, renders, folder, views, args.mod)
    print(f"wrote {', '.join(names)} in {Path(args.mod) / 'vehicles' / 'lhr_orion'} and {folder}")


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m beamng.mesh.blend")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("plan", "run", "svn"):
        s = sub.add_parser(name)
        s.add_argument("--out", required=True, help="scratch folder outside the repo")
        s.add_argument("--rules", default=RULES)
        s.add_argument("--template", default=TEMPLATE, help="meshes.json that names the groups")
        s.add_argument("--cockpit", default=COCKPIT, help="cockpit_meshes.json: the cockpit groups, in their own DAE")
        s.add_argument("--dash", help="dash part number, from the dash candidates in the rules (default: their 'use')")
        s.add_argument("--vehicle", default=VEHICLE)
        s.add_argument("--budget", type=int, default=1_500_000, help="triangles kept in total")
    sub.choices["plan"].add_argument("--inventory", required=True)
    sub.choices["svn"].add_argument("--svn", required=True, help="computa's GLB export of the SVN car")
    run = sub.choices["run"]
    run.add_argument("--svn", help="computa's GLB export of the SVN car. The rules name the parts to take from it")
    run.add_argument("--source", "--blend", dest="source", required=True,
                     help="the source scene: a .blend, or a .glb or .gltf that Blender imports into an empty scene")
    run.add_argument("--blender", help="blender.exe (default: $BLENDER or blender on PATH)")
    run.add_argument("--fresh", action="store_true", help="write the inventory again")
    run.add_argument("--min-free-gb", type=float, default=10.0,
                     help="free RAM that each Blender run needs before it loads the scene (default: 10)")
    run.add_argument("--mod", help="mod root for the converter. Without it, the run stops after the GLBs")
    run.add_argument("--cad-dir", help="folder of the SOLIDWORKS exports, for a variant with a 'cad' candidate")
    thumb = sub.add_parser("thumbnail", help="render the vehicle selector tiles into a generated mod")
    thumb.add_argument("--out", required=True, help="the scratch folder of a run, with its part GLBs")
    thumb.add_argument("--mod", required=True, help="the generated mod root")
    thumb.add_argument("--views", default=THUMBNAIL, help="camera, backdrop and tile format of the tiles")
    thumb.add_argument("--config", nargs="+", help="render only these configs (default: every .pc of the mod)")
    thumb.add_argument("--blender", help="blender.exe (default: $BLENDER or blender on PATH)")
    thumb.add_argument("--min-free-gb", type=float, default=10.0)
    args = p.parse_args(argv)
    {"plan": cmd_plan, "run": cmd_run, "svn": cmd_svn, "thumbnail": cmd_thumbnail}[args.cmd](args)


if __name__ == "__main__":
    main()
