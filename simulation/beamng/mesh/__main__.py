import argparse
import os
import sys
from pathlib import Path

from beamng.mesh import cones, gopro, livery, vehicle
from beamng.paths import default_mod_dir


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="python -m beamng.mesh",
        description="Convert the Orion part GLBs and the FSAE cones into BeamNG meshes and materials.")
    parser.add_argument("target", nargs="?", choices=("all", "vehicle", "cones", "driver"), default="all",
                        help="what to build (default: all)")
    parser.add_argument("--out", type=Path, help="mod root (default: the mod folder in the BeamNG user folder)")
    parser.add_argument("--spec", type=Path, default=vehicle.DEFAULT_SPEC, help="mesh spec JSON file")
    parser.add_argument("--parts", type=Path, help="GLB folder (default: source_dir in the spec)")
    parser.add_argument("--input-up", choices=sorted(vehicle.FRAMES), default="z",
                        help="z: vertices are Z-up although glTF says Y-up (the lhr_vehicle parts). "
                             "y: true glTF Y-up (default: z)")
    parser.add_argument("--crease-deg", type=float, default=vehicle.DEFAULT_CREASE_DEG,
                        help="angle in degrees above which computed normals keep an edge sharp")
    parser.add_argument("--livery-art", type=Path, help="livery artwork folder for the skins (default: "
                        "$LHR_LIVERY_ART, else simulation/beamng/livery/orion_comp)")
    parser.add_argument("--driver-glb", type=Path, default=os.environ.get("LHR_DRIVER_GLB") or None,
                        help="the driver model GLB, outside the repo (default: $LHR_DRIVER_GLB). all builds the "
                             "driver only when it is given")
    args = parser.parse_args(argv)
    if args.target == "driver" and args.driver_glb is None:
        parser.error("the driver target needs --driver-glb or LHR_DRIVER_GLB")
    out = args.out or default_mod_dir()
    results = []
    try:
        if args.target in ("all", "vehicle"):
            results.append(vehicle.build_vehicle(args.spec, out, args.parts, args.input_up, args.crease_deg))
            skins = livery.skins_after_mesh(args.spec, out, args.livery_art, results[-1].warnings)
            if gopro.goes_with(args.spec):
                results.append(gopro.build(out))
        if args.target in ("all", "cones"):
            results.append(cones.build_cones(out))
        if args.target == "driver" or (args.target == "all" and args.driver_glb is not None):
            results.append(vehicle.build_vehicle(vehicle.DRIVER_SPEC, out, glb=args.driver_glb,
                                                 crease_deg=args.crease_deg))
    except (ValueError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    for result in results:
        for warning in result.warnings:
            print(f"warning: {warning}", file=sys.stderr)
        print(result.summary())
    if args.target in ("all", "vehicle"):
        for skin in skins:
            print(f"livery: wrote skin {skin}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
