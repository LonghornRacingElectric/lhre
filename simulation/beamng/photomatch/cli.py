import argparse
import json
import sys
from pathlib import Path

from PIL import Image

from beamng.photomatch import camera, images, pose


def parse_args(argv):
    p = argparse.ArgumentParser(prog="python -m beamng.photomatch",
                                description="Compare game screenshots with photos of the car from the same camera pose.")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("solve", help="solve the photo's camera pose from a point file")
    s.add_argument("points", type=Path)
    s.add_argument("--free", action="store_true", help="fit the focal length and one distortion term too")
    s.add_argument("--out", type=Path, help="write the pose JSON here")
    c = sub.add_parser("camera", help="put the game's free camera at a pose and take a screenshot")
    c.add_argument("pose", type=Path)
    c.add_argument("--jbeam", type=Path, help="the mod's lhr_orion.jbeam, for the ref node (default: the user folder's mod)")
    c.add_argument("--print", action="store_true", help="print the Lua and do not connect to the game")
    o = sub.add_parser("overlay", help="mark the points of a point file in a game shot from its pose")
    o.add_argument("points", type=Path)
    o.add_argument("pose", type=Path)
    o.add_argument("game", type=Path)
    o.add_argument("out", type=Path)
    b = sub.add_parser("blend", help="game shot, blend and edge overlay with the photo, side by side")
    b.add_argument("game", type=Path)
    b.add_argument("photo", type=Path)
    b.add_argument("out", type=Path)
    m = sub.add_parser("shift", help="how far a patch of the game shot is from the same patch in the photo")
    m.add_argument("game", type=Path)
    m.add_argument("photo", type=Path)
    m.add_argument("box", type=int, nargs=4, metavar=("X0", "Y0", "X1", "Y1"),
                   help="the patch in the game shot after cropping to the photo's aspect, in px")
    m.add_argument("--search-px", type=int, default=70)
    return p.parse_args(argv)


def _solve(args, out):
    result = pose.solve(pose.load(args.points), free=args.free)
    for name, (du, dv) in result["residuals_px"].items():
        out.write(f"  {name:30s} residual ({du:7.1f}, {dv:7.1f}) px\n")
    x, y, z = result["pos"]
    out.write(f"rms {result['rms_px']:.1f} px, focal {result['f_px']:.0f} px (EXIF {result['f_exif_px']:.0f} px), "
              f"vertical field of view {result['vfov_deg']:.2f} deg\n"
              f"camera at x {x:.3f} m, y {y:.3f} m, z {z:.3f} m\n")
    if args.out:
        args.out.write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
        out.write(f"wrote {args.out}\n")


def _camera(args, out):
    jbeam = args.jbeam or camera.default_jbeam()
    lua = camera.camera_lua(json.loads(args.pose.read_text(encoding="utf-8")),
                            camera.ref_node(jbeam.read_text(encoding="utf-8")))
    if args.print:
        out.write(lua)
        return
    from beamng.drive.mcp import HttpTransport, McpClient

    client = McpClient(HttpTransport(timeout_s=180))
    client.initialize()
    client.call("run_lua", code=lua)
    # The game writes the screenshot file a few seconds after it answers.
    out.write(client.call("screenshot") + "\n")


def main(argv=None, stdout=None):
    out = stdout or sys.stdout
    args = parse_args(argv)
    if args.cmd == "solve":
        _solve(args, out)
    elif args.cmd == "camera":
        _camera(args, out)
    elif args.cmd == "overlay":
        xyz = [p[2:5] for p in pose.load(args.points)["points"]]
        images.overlay(Image.open(args.game), json.loads(args.pose.read_text(encoding="utf-8")), xyz).save(args.out)
    elif args.cmd == "blend":
        images.blend_sheet(Image.open(args.game), Image.open(args.photo)).save(args.out)
    else:
        dx, dy, score = images.match_offset(Image.open(args.game), Image.open(args.photo), args.box, args.search_px)
        out.write(f"dx {dx:+d} px, dy {dy:+d} px (photo minus game), score {score:.2f}\n")
    return 0
