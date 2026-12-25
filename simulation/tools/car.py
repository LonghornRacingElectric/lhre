"""make car: run one BobSim target on our car and keep what it made.

BobSim takes the car and the output folder from outside (BOBSIM_VEHICLE,
BOBSIM_OUT) and stages the car's Modelica records in a copy of BobLib. A
target that writes into bobsim/ fails the run. This tool checks the inputs, runs the
target, copies the outputs that matter out of the BobSim output folder, and
writes identity.json. Runs inside the sim container: make car starts it.
"""

import os
import re
import shutil
import signal
import subprocess
import sys
from pathlib import Path

import yaml

from tools import car_identity

BOBSIM = Path("bobsim")
COMMITTED_VEHICLE = "../vehicle/vehicle.yml"
# A name, never "." or "..": the run folder is out/car/<target>, and the
# run clears that folder.
TARGET = re.compile(r"(?![.-])(?!.*--)[A-Za-z0-9_.-]+")
CANDIDATE = re.compile(r"out/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
# BOBSIM_OUT under the run folder. Its builds outlive a run, so an unchanged
# car does not recompile; its results are cleared before each run.
CACHE = ".bobsim"
KEEP_IN_CACHE = "BuildBobLib"
# BobSim's compiled simulator cache. Without BOBSIM_MODEL_CACHE, BobSim writes
# it into bobsim/.cache/.
MODEL_CACHE = "model-cache"
# The id of the sim image that made the build. A new image can have another
# OpenModelica, so its builds are not reused.
IMAGE_STAMP = "image_id"
# Exists while a target runs. BobSim writes the staged records before its
# build stamp, so a run that stops between them leaves a build that looks
# current. A marker left by such a run makes the next run rebuild.
UNFINISHED = "unfinished"
FOUR_POST_CONFIG = BOBSIM / "simulations/response/mbd/four_post/four_post_eval_config.yml"
RUN_FILES = ("manifest.json", "overrides.txt", "run.log")
RESULT_CSV_LIMIT = 1024 * 1024
# Since BobSim #191, the lap, envelope and optimization targets write their
# results to these folders under BOBSIM_OUT, by their path in the checkout.
# Build/GGV holds the GGV CSVs that envelope-ggv and lap-eval make.
RESULT_DIRS = (
    "simulations/envelope/Build/GGV", "simulations/envelope/results", "simulations/lap/results", "optimization/results",
)
# Results that BobSim keeps only beside its build trees, copied by name so that
# the variant trees and the YMD cache stay behind.
RESULT_FILES = (
    "optimization/Build/StandardSens/solve/last_result.json", "simulations/envelope/Build/YMD/ymd_*.csv",
)
# Seconds that an interrupted target gets to stop before SIGKILL. GitHub Actions
# sends SIGTERM 7.5 s after a cancel's SIGINT, and docker stop sends SIGKILL
# after 10 s, so the identity.json write must come before both.
STOP_GRACE_S = 5
# The container runs git as root on files that the host or CI runner owns.
SAFE_DIRECTORY = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "safe.directory", "GIT_CONFIG_VALUE_0": "*"}


class Stop(Exception):
    """A problem found before the run folder exists. Nothing was written."""

    def __init__(self, message, status=1):
        super().__init__(message)
        self.status = status


def _git(*args, strip=True, raw=False):
    """Run git and return its output, or None if it fails.

    raw returns the bytes. Text mode changes a carriage return in a file name
    to a newline, and stops on a name that is not UTF-8.
    """
    result = subprocess.run(
        ["git", "--no-optional-locks", *args], capture_output=True, text=not raw, env={**os.environ, **SAFE_DIRECTORY},
        check=False,
    )
    if result.returncode != 0:
        return None
    if raw:
        return result.stdout
    return result.stdout.strip() if strip else result.stdout


# Python writes __pycache__ next to the BobSim modules it imports. npm writes
# node_modules for BobSim's app, and it can hold 10^5 files, which would make
# the check slow. Neither is an output of a target.
NOT_OUTPUTS = {"__pycache__", "node_modules"}


def bobsim_state():
    """Return the local changes in bobsim/, and the size and mtime of each file in it that git ignores.

    git ignores BobSim's output folders, so a plain status reads clean after a
    target writes into the checkout. The ignored files show such a write.
    """
    # -z gives each path as it is, with no quotes or escapes.
    status = _git(
        "-C", str(BOBSIM), "status", "--porcelain", "-z", "--ignored=matching", "--untracked-files=all",
        "--ignore-submodules=none", raw=True,
    )
    if status is None:
        return None
    changes, ignored = [], {}
    # os.fsdecode keeps each name as the file system has it.
    entries = iter(os.fsdecode(entry) for entry in status.split(b"\0"))
    for entry in entries:
        if not entry:
            continue
        code, path = entry[:2], entry[3:]
        if code != "!!":
            changes.append(entry)
            if "R" in code or "C" in code:
                next(entries, None)  # The old path of a rename or copy.
        elif not NOT_OUTPUTS & set(Path(path).parts):
            ignored.update(_stamps(path.rstrip("/")))
    return "\n".join(changes), ignored


def _stamps(path):
    """Return the size and mtime of the file at path, or of each file under it.

    git lists an ignored folder such as results/ once, not its files, so a
    write into a file in it shows only on the files.
    """
    top = BOBSIM / path
    if not top.is_dir() or top.is_symlink():
        return {path: _stamp(top)}
    stamps = {}
    for folder, dirs, files in os.walk(top, onerror=_unreadable):
        here = Path(folder)
        # A folder has no stamp of its own that a run leaves alone (bytecode
        # writes change its mtime). Record that it exists, so a new empty
        # folder shows as a write.
        stamps[here.relative_to(BOBSIM).as_posix()] = "folder"
        kept = []
        for name in dirs:
            if name in NOT_OUTPUTS:
                continue
            if (here / name).is_symlink():
                # os.walk does not follow it, so stamp the link itself.
                files.append(name)
            else:
                kept.append(name)
        dirs[:] = kept
        for name in files:
            file = here / name
            stamps[file.relative_to(BOBSIM).as_posix()] = _stamp(file)
    return stamps


def _unreadable(error):
    # A folder that is gone holds nothing. Its files show as deleted.
    if isinstance(error, FileNotFoundError):
        return
    # A folder the check cannot read could hide a write.
    raise Stop(
        f"make car: cannot read {error.filename} in bobsim/ ({error.strerror}). "
        "Fix its permissions or delete it, then run again."
    )


def _stamp(path):
    try:
        info = path.lstat()
    except OSError:
        return None
    return info.st_size, info.st_mtime_ns


def written_into(before, after):
    """Return the ignored files of bobsim/ that a run made, changed or deleted."""
    return sorted(path for path in before.keys() | after.keys() if before.get(path) != after.get(path))


def check_target(target):
    if not TARGET.fullmatch(target):
        raise Stop(f"make car: T='{target}' is not a BobSim target name.", 2)


def check_vehicle(vehicle):
    """Return True for a candidate copy, False for the committed vehicle."""
    if vehicle == COMMITTED_VEHICLE:
        candidate = False
    elif ".." not in vehicle and CANDIDATE.fullmatch(vehicle):
        candidate = True
    else:
        raise Stop(
            f"make car: VEHICLE='{vehicle}' is not a file under out/<name>/.\n"
            "The repo has one vehicle file. Put a candidate copy and its bundle.yml in out/<name>/.",
            2,
        )
    if not Path(vehicle).is_file():
        raise Stop(f"make car: {vehicle} does not exist.", 2)
    return candidate


def check_candidate(vehicle):
    bundle = Path(vehicle).parent / "bundle.yml"
    command = [sys.executable, "tools/bundle.py", "check", "--bundle", str(bundle), "--vehicle", vehicle]
    if subprocess.call(command) != 0:
        raise Stop(f"make car: {vehicle} fails the candidate check. Fix the problems above, then run make car again.")


def clear_run_folder(out):
    """Delete the last run's outputs and results, and keep the build cache."""
    out.mkdir(parents=True, exist_ok=True)
    for path in out.iterdir():
        if path.name != CACHE:
            _remove(path)
    cache = out / CACHE
    if cache.is_dir():
        for path in cache.iterdir():
            if path.name not in (KEEP_IN_CACHE, MODEL_CACHE, IMAGE_STAMP, UNFINISHED):
                _remove(path)
        for results in (cache / KEEP_IN_CACHE).glob("*/results"):
            _remove(results)


def drop_stale_build(out, image_id):
    """Delete the build cache unless the same sim image made it in a finished run.

    If docker cannot name the image, the build is deleted, because nothing
    shows that the image is the same.
    """
    cache = out / CACHE
    stamp = cache / IMAGE_STAMP
    finished = not (cache / UNFINISHED).exists()
    if finished and image_id and stamp.is_file() and stamp.read_text(encoding="utf-8") == image_id:
        return
    for name in (KEEP_IN_CACHE, MODEL_CACHE):
        if (cache / name).exists():
            _remove(cache / name)
    if image_id:
        cache.mkdir(parents=True, exist_ok=True)
        stamp.write_text(image_id, encoding="utf-8")
    elif stamp.exists():
        stamp.unlink()


def _remove(path):
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink()


# These targets read roll stiffness and motion ratios from the FourPost
# metrics in BOBSIM_OUT, but BobSim's makefile does not build the metrics for
# them. Without the metrics, BobSim uses constants of its own car and the run
# still passes. make car empties BOBSIM_OUT, so it runs FourPost first.
FOUR_POST_GOAL = "standard-eval-four-post"
NEEDS_FOUR_POST = ("lap-eval", "envelope-ggv", "envelope-ymd", "envelope-all", "opt-envelope", "reduced-suspension-correlation")


def make_goals(target):
    """Return the make goals that run target on our car, FourPost first when the target reads its metrics."""
    if target == FOUR_POST_GOAL or not (target in NEEDS_FOUR_POST or target.startswith("lap-eval-")):
        return [target]
    return [FOUR_POST_GOAL, target]


def run_target(target, vehicle, out):
    """Run make -C bobsim <target> with our car and output folder. Return its exit status."""
    command = [
        "make", "-C", str(BOBSIM), *make_goals(target), "RUN=",
        f"BOBSIM_VEHICLE={vehicle.resolve()}", f"BOBSIM_OUT={(out / CACHE).resolve()}",
    ]
    env = {
        **os.environ,
        "BOBSIM_MODEL_CACHE": str((out / CACHE / MODEL_CACHE).resolve()),
        # Read the committed study configs. Without it, BobSim reads a copy
        # that its app edited in bobsim/app/user_data/config/active/.
        "BOBSIM_SEED_CONFIGS": "1",
    }
    with (out / "target.log").open("w", encoding="utf-8") as log:
        process = None
        try:
            # make runs in its own process group, so a signal sent to car.py
            # alone (a CI cancel, docker stop) can still stop the whole target.
            # A signal during Popen waits until process is set.
            _signals.hold = True
            try:
                process = subprocess.Popen(
                    command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True, env=env,
                )
            finally:
                _signals.hold = False
            _signals.raise_once()
            assert process.stdout is not None
            for line in process.stdout:
                sys.stdout.write(line)
                log.write(line)
            return process.wait()
        except BaseException:
            # Stop the target before main copies outputs and writes identity.json.
            if process is not None:
                stop_group(process)
            raise


def stop_group(process, grace=STOP_GRACE_S):
    """Stop the process group of process: SIGTERM, then SIGKILL for what is left."""
    try:
        os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=grace)
    except (ProcessLookupError, subprocess.TimeoutExpired):
        pass
    # make can exit before its children do, and a child can ignore SIGTERM.
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait()


def copy_outputs(out):
    """Copy the reports, metrics and run records out of the BobSim output folder."""
    cache = out / CACHE
    if FOUR_POST_CONFIG.is_file():
        shutil.copy(FOUR_POST_CONFIG, out / FOUR_POST_CONFIG.name)
    results = cache / "generated_results"
    if results.is_dir():
        files = [p for p in results.iterdir() if p.is_file() and p.name != ".gitkeep" and p.suffix != ".tir"]
        if files:
            (out / "generated_results").mkdir(exist_ok=True)
        for path in files:
            shutil.copy(path, out / "generated_results" / path.name)
    found = [path for folder in RESULT_DIRS for path in sorted((cache / folder).rglob("*"))]
    found += [path for pattern in RESULT_FILES for path in sorted(cache.glob(pattern))]
    for path in found:
        if not path.is_file() or path.name == ".gitkeep" or path.suffix == ".tir":
            continue
        if path.suffix == ".csv" and path.stat().st_size >= RESULT_CSV_LIMIT:
            continue
        destination = out / path.relative_to(cache)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(path, destination)
    for run in sorted((cache / KEEP_IN_CACHE).glob("*/results/run_*")):
        if not run.is_dir():
            continue
        destination = out / "runs" / run.parent.parent.name / run.name
        destination.mkdir(parents=True, exist_ok=True)
        for name in RUN_FILES:
            if (run / name).is_file():
                shutil.copy(run / name, destination / name)
        for csv in run.glob("*_res.csv"):
            if csv.stat().st_size < RESULT_CSV_LIMIT:
                shutil.copy(csv, destination / csv.name)


def open_run_folder(out):
    """Let the host delete the run folder. The container writes it as root."""
    # The container also makes out/ and out/car/ when they are missing. Open
    # them too, or the host cannot delete the run folder from out/car/.
    # Only the parents under the working folder, never an absolute path's.
    parents = [] if out.is_absolute() else [p for p in out.parents if p != Path(".")]
    for path in [*parents, out, *out.rglob("*")]:
        if not path.is_symlink():
            path.chmod(path.stat().st_mode | (0o777 if path.is_dir() else 0o666))


def _vehicle_name(vehicle):
    try:
        data = yaml.safe_load(Path(vehicle).read_text(encoding="utf-8"))
        return str(data["vehicle"]["name"])
    except (OSError, KeyError, TypeError, yaml.YAMLError):
        return None


STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
INTERRUPTED = "make car was interrupted."


class Signals:
    """Record each stop signal. Only the first one raises KeyboardInterrupt.

    A second Ctrl+C or a CI cancel must not stop the target cleanup or the
    identity.json write. While hold is set, a signal is only recorded.
    Setting hold is one bytecode with no call, so Python runs no signal
    handler between the start of a block and that line.
    """

    def __init__(self):
        self.reset()

    def reset(self):
        self.seen = []
        self.raised = False
        self.hold = False

    def handle(self, signum, frame):
        self.seen.append(signum)
        if not self.hold:
            self.raise_once()

    def raise_once(self):
        if self.seen and not self.raised:
            self.raised = True
            raise KeyboardInterrupt


_signals = Signals()


def main(argv):
    target, vehicle, out = argv[1], argv[2], Path(argv[3])
    try:
        check_target(target)
        candidate = check_vehicle(vehicle)
        state = bobsim_state()
        if state is None:
            raise Stop("make car: git cannot read bobsim/.")
        changes, ignored_before = state
        if changes:
            raise Stop(f"make car: bobsim/ has local changes. Run make car on the pin as committed.\n{changes}")
        if candidate:
            print(f"\n== make car: Check the candidate {vehicle}")
            check_candidate(vehicle)
    except Stop as stop:
        print(stop, file=sys.stderr)
        return stop.status

    lhre_changes = _git("-C", "..", "status", "--porcelain", "--", "vehicle", "simulation")
    facts = {
        "target": target,
        "target_status": None,
        "vehicle_name": _vehicle_name(vehicle),
        "lhre_commit": _git("-C", "..", "rev-parse", "HEAD"),
        "lhre_dirty": None if lhre_changes is None else bool(lhre_changes),
        "bobsim_commit": _git("-C", str(BOBSIM), "rev-parse", "HEAD"),
        "boblib_commit": _git("-C", str(BOBSIM / "engines/boblib"), "rev-parse", "HEAD"),
        "image_name": os.environ.get("LHRE_IMAGE"),
        "image_id": os.environ.get("LHRE_IMAGE_ID"),
    }
    failures = []
    _signals.reset()
    try:
        # Install the handlers inside the try, so a signal at any point from
        # here on still writes identity.json.
        for sig in STOP_SIGNALS:
            signal.signal(sig, _signals.handle)
        clear_run_folder(out)
        drop_stale_build(out, facts["image_id"])
        (out / CACHE).mkdir(exist_ok=True)
        (out / CACHE / UNFINISHED).touch()
        shutil.copy(vehicle, out / "vehicle.yml")
        print(f"\n== make car: Run make -C bobsim {' '.join(make_goals(target))} on {vehicle}")
        facts["target_status"] = run_target(target, out / "vehicle.yml", out)
        if facts["target_status"] != 0:
            failures.append(f"make -C bobsim {target} failed with exit status {facts['target_status']}.")
        else:
            (out / CACHE / UNFINISHED).unlink()
    except KeyboardInterrupt:
        pass
    finally:
        # The target has stopped. A signal from here on only marks the run as
        # interrupted, so the identity.json write and open_run_folder still run.
        _signals.hold = True
        out.mkdir(parents=True, exist_ok=True)
        try:
            copy_outputs(out)
        except OSError as error:
            failures.append(f"Cannot copy the outputs: {error}")
        try:
            state = bobsim_state()
        except Stop as stop:
            # The target has run, so record why the check failed and still
            # write identity.json and open the run folder.
            failures.append(str(stop))
            print(stop, file=sys.stderr)
            state = None
        if state is None:
            facts["bobsim_clean_after"] = None
        else:
            changes, ignored_after = state
            written = written_into(ignored_before, ignored_after)
            facts["bobsim_clean_after"] = not changes and not written
            if changes:
                failures.append("bobsim/ has local changes after the run.")
                print(f"make car: bobsim/ has local changes after the run:\n{changes}", file=sys.stderr)
            if written:
                failures.append("The target wrote into bobsim/, not BOBSIM_OUT.")
                print("make car: the target wrote these files into bobsim/, not BOBSIM_OUT:\n" + "\n".join(written), file=sys.stderr)
        # Write again if a signal came while identity.json was written or the
        # run folder was opened.
        while True:
            try:
                if _signals.seen and INTERRUPTED not in failures:
                    failures.append(INTERRUPTED)
                identity = car_identity.build_identity(out, Path(vehicle), facts, failures)
                (out / "identity.json").write_text(car_identity.json_text(identity), encoding="utf-8")
            finally:
                open_run_folder(out)
            if not _signals.seen or INTERRUPTED in identity["failures"]:
                break
    print(f"\n{out / 'identity.json'}: status {identity['status']}")
    for failure in identity["failures"]:
        print(f"  {failure}")
    if identity["vehicle"]["candidate"]:
        print(f"  Candidate: {identity['vehicle']['path']} is not the vehicle member of vehicle/bundle.yml.")
    bundle = identity["bundle"]
    if bundle and bundle["describes_vehicle"] is not True:
        print(f"  Warning: bundle {bundle['bundle_id']} does not describe {identity['vehicle']['path']}.")
    return 0 if identity["status"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
