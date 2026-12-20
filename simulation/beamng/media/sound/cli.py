import argparse
import sys
from pathlib import Path

from beamng import paths

OUT = paths.SIMULATION / "out" / "beamng" / "media" / "sound"
PROG = "python -m beamng.media.sound"


def floats_arg(n):
    def parse(text):
        try:
            values = [float(x) for x in text.replace(":", ",").split(",")]
        except ValueError as err:
            raise argparse.ArgumentTypeError(f"{text} is not a list of numbers") from err
        if len(values) != n:
            raise argparse.ArgumentTypeError(f"{text} must have {n} numbers")
        return values
    return parse


def parse_args(argv):
    from beamng.media.sound.cut import VIEWS
    p = argparse.ArgumentParser(prog=PROG, description="Make the effects track of a video from a take log: synth "
                                                       "stems, game recordings, the garage set, and cuts per shot.")
    sub = p.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("drive", help="synth stems from a take log: whine, hiss, pumps, tyres, air")
    d.add_argument("log", type=Path, help="the BeamNG driver log CSV")
    d.add_argument("--name", help="the output folder name. Default: the log file name")
    d.add_argument("--out", type=Path, default=OUT)
    d.add_argument("--plot", type=floats_arg(2), metavar="T0,T1", help="write a spectrogram sheet of this take time")

    g = sub.add_parser("game", help="stems from the game's recordings of a take, with synth tyres and wind on top")
    g.add_argument("--log", type=Path, required=True, help="the BeamNG driver log CSV of the take")
    g.add_argument("--onboard", type=Path, required=True, help="the game's onboard recording, 48 kHz WAV")
    g.add_argument("--ext", type=Path, required=True, help="the game's exterior recording at 5 m, 48 kHz WAV")
    g.add_argument("--align", type=Path,
                   help="alignment JSON: files.<wav name>.offset_s and ratio, wav_s = offset_s + ratio x take_s. "
                        "Default: offset 0 s, ratio 1")
    g.add_argument("--slide", type=floats_arg(2), metavar="T0:T1",
                   help="the take time window that sets the tyre balance. Default: 0.5 s each side of the peak "
                        "sideslip after the launch")
    g.add_argument("--views", action="store_true", help="also write the whole take in each view")
    g.add_argument("--name", help="the output folder name. Default: the log file name")
    g.add_argument("--out", type=Path, default=OUT)

    r = sub.add_parser("garage", help="the garage wake-up set: stems, one-shots, impulse responses, the demo")
    r.add_argument("--log", type=Path, required=True, help="the garage take's garage_log.json")
    r.add_argument("--out", type=Path, default=OUT)

    e = sub.add_parser("edl", help="one WAV for each cut of an EDL, in its view and at its speed")
    e.add_argument("edl", type=Path)
    e.add_argument("--stems", type=Path, required=True, help="a folder of stems on take time")
    e.add_argument("--shots", type=Path, help="the shot plan JSON: take_t0, mode and camera of each shot")
    e.add_argument("--plan", type=Path, help="the edit's render plan JSON: snapped timing, and one bed on video time")
    e.add_argument("--poses", type=Path, help="a folder of <id>.frames.jsonl camera and car poses")
    e.add_argument("--log", type=Path, help="the take log, for a camera from the shot plan. Default: from the stems")
    e.add_argument("--tail", type=float, default=0.3, help="audio past the cut in s, for crossfades")
    e.add_argument("--out", type=Path, default=OUT / "cuts")

    s = sub.add_parser("shots", help="one WAV for each shot of a shot plan, at 1x")
    s.add_argument("shots", type=Path)
    s.add_argument("--stems", type=Path, required=True)
    s.add_argument("--poses", type=Path, help="a folder of <id>.frames.jsonl camera and car poses")
    s.add_argument("--log", type=Path)
    s.add_argument("--ids", nargs="*")
    s.add_argument("--out", type=Path, default=OUT / "shots")

    w = sub.add_parser("window", help="a window of the take in one view")
    w.add_argument("--stems", type=Path, required=True)
    w.add_argument("--view", default="chase", choices=sorted(VIEWS))
    w.add_argument("--t0", type=float, required=True)
    w.add_argument("--t1", type=float, required=True)
    w.add_argument("--speed", type=float, default=1.0)
    cam = w.add_mutually_exclusive_group()
    cam.add_argument("--cam", type=floats_arg(3), metavar="X,Y,H",
                     help="a fixed camera at world x and y, H m over the ground, in m")
    cam.add_argument("--poses", type=Path, help="a <id>.frames.jsonl of camera and car poses")
    w.add_argument("--log", type=Path)
    w.add_argument("-o", type=Path, required=True)

    v = sub.add_parser("level", help="scale a 48 kHz recording to a loudness, as a stem")
    v.add_argument("wav", type=Path)
    v.add_argument("--lufs", type=float, default=-22.0)
    v.add_argument("-o", type=Path, required=True)

    args = p.parse_args(argv)
    for name in ("log", "onboard", "ext", "align", "edl", "shots", "plan", "wav"):
        f = getattr(args, name, None)
        if f is not None and not f.is_file():
            p.error(f"{f} does not exist")
    for name in ("stems", "poses"):
        f = getattr(args, name, None)
        if f is not None and not f.exists():
            p.error(f"{f} does not exist")
    if args.cmd == "window" and args.t1 <= args.t0:
        p.error("--t1 must be after --t0")
    return args


def main(argv=None, stdout=None):
    stdout = stdout or sys.stdout
    args = parse_args(argv)
    from beamng.media.sound import cut, drive, game, garage
    commands = {"drive": drive.cmd_drive, "game": game.cmd_game, "garage": garage.cmd_garage, "edl": cut.cmd_edl,
                "shots": cut.cmd_shots, "window": cut.cmd_window, "level": cut.cmd_level}
    try:
        return commands[args.cmd](args, stdout)
    except ValueError as err:
        sys.stderr.write(f"{PROG}: {err}\n")
        return 2
