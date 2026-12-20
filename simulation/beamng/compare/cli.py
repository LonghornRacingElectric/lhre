import argparse
import sys
from pathlib import Path

from beamng import paths
from beamng.compare import report
from beamng.compare.build import compare_all
from beamng.compare.data import load_beamng_runs


def parse_args(argv):
    out = paths.SIMULATION / "out"
    p = argparse.ArgumentParser(
        prog="python -m beamng.compare",
        description="Compare BeamNG maneuver CSVs with BobSim standard evaluation outputs.",
    )
    p.add_argument("--beamng", type=Path, default=out / "beamng" / "drive", help="folder with the CSV and JSON of each BeamNG run")
    p.add_argument("--bobsim", type=Path, default=out / "car", help="folder with the make car outputs, one folder per target")
    p.add_argument("--out", type=Path, default=out / "beamng" / "compare")
    p.add_argument("--smooth-s", type=float, default=0.05,
                   help="moving-average window in s for the BeamNG accelerometer before step and ramp metrics")
    p.add_argument("--include-unsettled", action="store_true",
                   help="use the last second of a steady-state hold that did not settle")
    p.add_argument("--no-plots", action="store_true")
    return p.parse_args(argv)


def main(argv=None, stdout=None):
    stdout = stdout or sys.stdout
    args = parse_args(argv)
    runs = load_beamng_runs(args.beamng) if args.beamng.is_dir() else []
    if not runs:
        sys.stderr.write(f"python -m beamng.compare: {args.beamng} has no BeamNG runs. Run python -m beamng.drive first.\n")
        return 1
    rows, plots, targets = compare_all(runs, args.bobsim, args.smooth_s, args.include_unsettled)
    args.out.mkdir(parents=True, exist_ok=True)
    written = [args.out / "summary.csv", args.out / "summary.md"]
    report.write_csv(rows, written[0])
    report.write_markdown(rows, written[1], targets, runs)
    if not args.no_plots:
        written += report.write_plots(plots, args.out)
    for path in written:
        stdout.write(f"wrote {path}\n")
    return 0
