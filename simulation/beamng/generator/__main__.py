import argparse
import json
import sys
import zipfile
import zlib
from pathlib import Path

from beamng.generator import build as b
from beamng.generator import driver
from beamng.generator.jbeam_doc import clean, meshes_without_flexbody, retired_files, skin_in_mod
from beamng.paths import MOD_NAME, default_mod_dir

ZIP_DATE = (2020, 1, 1, 0, 0, 0)


def write(model, out):
    for rel, text in sorted(model.files.items()):
        path = out / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        # Most files are text. The cockpit's buzzer sound and glow map are bytes.
        path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
    for rel in retired_files():
        (out / rel).unlink(missing_ok=True)


def summary(model):
    d = model.derived
    return clean({
        "vehicle_sha256": model.car.sha256,
        "total_mass_kg": sum(n.mass for n in model.nodes.values()) + 4 * d["wheel_mass"],
        "nodes": len([n for n in model.nodes if n != "cam"]),
        "beams": len(model.beams),
        "suspension": d["suspension"],
        "steering": d["steering"],
        "aero": d["aero"],
        "tire": d["tire"],
        "brakes": d["brakes"],
        "powertrain": d["powertrain"],
    })


def pack(src, dest):
    files = sorted(p for p in src.rglob("*") if p.is_file())
    if not files:
        raise SystemExit(f"{src} has no files. Run the generator first.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dest, "w") as z:
        for p in files:
            data = p.read_bytes()
            info = zipfile.ZipInfo(p.relative_to(src).as_posix(), ZIP_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED if deflates_smaller(data) else zipfile.ZIP_STORED
            z.writestr(info, data)
    return len(files)


def deflates_smaller(data):
    # BeamNG 0.40.6 reads an entry as stored when its compressed size equals its size, whatever its
    # method. The cone info files (about 50 bytes) deflate to their own size, so the game could not read
    # them. Store each file that deflate does not make smaller. zipfile deflates with these settings.
    compressor = zlib.compressobj(zlib.Z_DEFAULT_COMPRESSION, zlib.DEFLATED, -15)
    return len(compressor.compress(data) + compressor.flush()) < len(data)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m beamng.generator")
    parser.add_argument("command", nargs="?", default="generate", choices=("generate", "pack"))
    parser.add_argument("--vehicle", type=Path, help="vehicle.yml (default: the repo's vehicle/vehicle.yml)")
    parser.add_argument("--out", type=Path, help="mod folder (default: the BeamNG user folder's mods/unpacked)")
    parser.add_argument("--zip", type=Path, help=f"zip for pack (default: next to the mod folder, {MOD_NAME}.zip)")
    parser.add_argument("--no-meshes", action="store_true", help="write no flexbodies (physics only)")
    parser.add_argument("--mu-scale", type=float, default=b.GRIP_SCALE,
                        help=f"scale on the PAC2002 peak friction (default: {b.GRIP_SCALE:g}, the grip of the BobSim "
                             f"comparison; {b.ROAD_GRIP_SCALE:g} is the team's unreviewed road scale)")
    parser.add_argument("--report", type=Path, help="write the derived numbers as JSON")
    parser.add_argument("--mesh-spec", type=Path, default=b.MESH_SPEC,
                        help="mesh spec whose entries become flexbodies (default: mesh/meshes.json)")
    parser.add_argument("--chassis", choices=sorted(b.CHASSIS_VARIANTS), default=b.CHASSIS,
                        help=f"what carries the sprung mass and the pickups (default: {b.CHASSIS}). "
                             "frame is for comparison: it went unstable under full braking")
    args = parser.parse_args(argv)
    out = args.out or default_mod_dir()
    if args.command == "pack":
        dest = args.zip or out.parent / f"{MOD_NAME}.zip"
        count = pack(out, dest)
        print(f"packed {count} files into {dest}")
        return 0
    # The competition skin is the default paint only when the livery build has already put it in this mod folder.
    skin = skin_in_mod(out)
    # The same for the driver model, whose meshes come from python -m beamng.mesh driver.
    model_driver = driver.in_mod(out)
    model = b.build(args.vehicle, mu_scale=args.mu_scale, with_meshes=not args.no_meshes, mesh_spec=args.mesh_spec,
                    chassis=args.chassis, skin=skin, driver_model=model_driver)
    write(model, out)
    s = summary(model)
    if args.report:
        args.report.write_text(json.dumps(s, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {len(model.files)} files to {out}: {s['nodes']} nodes, {s['beams']} beams, "
          f"{s['total_mass_kg']:.2f} kg, default paint {'competition livery' if skin else 'plain carbon'}, "
          f"default driver {'the driver model' if model_driver else 'the mannequin'}")
    if not args.no_meshes:
        for name in meshes_without_flexbody(out, args.mesh_spec):
            print(f"warning: the mesh {name} is in a DAE of the mod, but no part shows it. {args.mesh_spec} has no "
                  "GLB for it. For a Blender build, pass --mesh-spec <build folder>/meshes.json.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
