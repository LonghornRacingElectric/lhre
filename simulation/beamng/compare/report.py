import csv
import math

import numpy as np

FIELDS = ["maneuver", "metric", "unit", "speed_mps", "beamng", "bobsim", "delta", "delta_pct", "bobsim_source", "run_id"]


def _num(value):
    return "" if not math.isfinite(value) else f"{value:.6g}"


def _cell(value):
    return "n/a" if not math.isfinite(value) else f"{value:.4g}"


def write_csv(rows, path):
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(FIELDS)
        for r in rows:
            writer.writerow([r.maneuver, r.metric, r.unit, _num(r.speed_mps), _num(r.beamng), _num(r.bobsim),
                             _num(r.delta), _num(r.delta_pct), r.bobsim_source, r.run_id])


def provenance(targets):
    lines = []
    for name, target in sorted(targets.items()):
        if target is None:
            lines.append(f"- {name}: no BobSim output.")
            continue
        ident = target.identity
        sha = (ident.get("bobsim") or {}).get("commit") or "unknown"
        bundle = (ident.get("bundle") or {}).get("bundle_id") or "unknown"
        status = ident.get("status") or "unknown"
        lines.append(f"- {name}: `{target.folder.name}`, BobSim `{sha}`, bundle `{bundle}`, status `{status}`, "
                     f"{len(target.runs)} run CSV files.")
    return lines


def write_markdown(rows, path, targets, beamng_runs):
    out = ["# BeamNG versus BobSim", "", "## Sources", ""]
    out += provenance(targets)
    for run in beamng_runs:
        sha = run.source.get("bobsim_sha") or "none"
        out.append(f"- BeamNG `{run.id}`: {run.maneuver}, state `{run.status.get('state', 'unknown')}`, "
                   f"parameters from BobSim `{sha}`.")
    for maneuver in dict.fromkeys(r.maneuver for r in rows):
        out += ["", f"## {maneuver}", "", "| Speed (m/s) | Metric | Unit | BeamNG | BobSim | Difference (%) | BobSim source |",
                "| ---: | --- | --- | ---: | ---: | ---: | --- |"]
        for r in (r for r in rows if r.maneuver == maneuver):
            out.append(f"| {_cell(r.speed_mps)} | {r.metric} | {r.unit} | {_cell(r.beamng)} | {_cell(r.bobsim)} | "
                       f"{_cell(r.delta_pct)} | {r.bobsim_source} |")
    path.write_text("\n".join(out) + "\n", encoding="utf-8", newline="\n")


def write_plots(plots, folder):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return []
    written = []
    if plots.get("steady-state"):
        fig, ax = plt.subplots(figsize=(7, 4.5))
        for speed, ours, theirs in plots["steady-state"]:
            ax.plot(ours.ay, np.degrees(ours.handwheel), "o-", label=f"BeamNG {speed:g} m/s")
            if theirs is not None and theirs.ay.size:
                ax.plot(theirs.ay, np.degrees(theirs.handwheel), "s--", label=f"BobSim {speed:g} m/s")
        ax.set_xlabel("Lateral acceleration (m/s^2)")
        ax.set_ylabel("Handwheel angle (deg)")
        ax.grid(True, alpha=0.4)
        ax.legend()
        written.append(_save(fig, folder / "steady_state.png", plt))
    if plots.get("step-steer"):
        fig, axes = plt.subplots(2, 1, figsize=(7, 6), sharex=True)
        for speed, ours, theirs in plots["step-steer"]:
            axes[0].plot(ours[0], ours[1], label=f"BeamNG {speed:g} m/s")
            axes[1].plot(ours[0], ours[2], label=f"BeamNG {speed:g} m/s")
            if theirs is not None:
                axes[0].plot(theirs[0], theirs[1], "--", label=f"BobSim {speed:g} m/s")
                axes[1].plot(theirs[0], theirs[2], "--", label=f"BobSim {speed:g} m/s")
        axes[0].set_ylabel("Lateral acceleration (m/s^2)")
        axes[1].set_ylabel("Yaw rate (rad/s)")
        axes[1].set_xlabel("Time from the step (s)")
        for ax in axes:
            ax.grid(True, alpha=0.4)
            ax.legend()
        written.append(_save(fig, folder / "step_steer.png", plt))
    return written


def _save(fig, path, plt):
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)
    return path
