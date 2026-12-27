#!/usr/bin/env python3
"""Breaks the lines that you changed, one break at a time, and lists the
breaks that no test noticed. See README.md."""

import argparse
import atexit
import collections
import contextlib
import dataclasses
import hashlib
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import time
import traceback

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import breaks

CAUGHT, MISSED, INVALID = "caught", "missed", "does not build"

_NOT_SHIPPED = re.compile(
    r"(^|/)(tests?|__tests__|testing|examples?|studies|node_modules|Core|USB_Device)/"
    r"|(^|/)(test_[^/]*|conftest|[^/]*_tests?|[^/]*\.(test|spec|smoke|config|setup)|[^/]*_pb2(_grpc)?)\.\w+$"
    r"|\.d\.ts$|^simulation/bobsim(/|$)"
)


def run(command, cwd, timeout) -> tuple[int, str]:
    """Runs a command. A timeout or a Ctrl-C ends its whole process group."""
    process = subprocess.Popen(
        command, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, errors="replace", start_new_session=os.name != "nt",
        env={**os.environ, "NO_COLOR": "1"},  # The runners below read the output.
    )  # fmt: skip
    try:
        output, _ = process.communicate(timeout=timeout)
        return process.returncode, output
    except subprocess.TimeoutExpired:
        _kill(process)
        process.communicate()
        return 124, f"no answer after {timeout} s"
    except BaseException:
        _kill(process)
        raise


def _kill(process):
    if os.name == "nt":
        process.kill()
    else:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)


class Bazel:
    """The Bazel tests that depend on the file."""

    name = "Bazel"
    _FLAGS = (
        "--build_tests_only", "--test_tag_filters=-manual,-local,-requires-network,-firmware_size",
        "--notest_keep_going", "--test_output=errors", "--noshow_progress",
    )  # fmt: skip

    def __init__(self, root):
        self.root = root

    def owns(self, path):
        return not path.startswith(("autonomy/", "simulation/", "tools/mutation/"))

    def tests(self, path):
        # A folder with no BUILD file in reach has no target, so no test.
        code, output = self._bazel(
            ["query", "--keep_going", "--noshow_progress",
             f"tests(rdeps(//..., {path})) except attr(tags, 'manual|firmware_size', //...)"]
        )  # fmt: skip
        if code not in (0, 3, 7):
            raise CannotMeasure(f"bazel query failed:\n{output[-2000:]}")
        return [line for line in output.splitlines() if line.startswith("//")]

    def check(self, path, tests):
        code, output = self._bazel(["test", *self._FLAGS, *tests])
        if code == 0:
            return MISSED, ""
        if code == 4:
            raise CannotMeasure(f"Bazel found no test to run for {path}.")
        if code == 3:
            failed = re.search(r"^(//\S+)\s.*(FAILED|TIMEOUT)", output, re.M)
            return CAUGHT, failed[1] if failed else "a test"
        if code == 124:
            return CAUGHT, output
        if code == 1:
            # A break in a generator or a macro stops the build. That is a
            # catch. A break that the compiler refuses is no break at all.
            compiled = path.endswith((".c", ".cc", ".cpp", ".h", ".hpp", ".go", ".rs"))
            return (INVALID if compiled else CAUGHT), "the build\n" + output[-2000:]
        raise CannotMeasure(f"bazel test failed with exit code {code}:\n{output[-2000:]}")

    def _bazel(self, args):
        return run(["bazel", *args], self.root, 900)


class Npm:
    """The tests of one npm project that import the file."""

    def __init__(self, root, folder, command, passed):
        self.root = root
        self.folder = folder
        self.name = folder
        self.command = command
        self.passed = passed

    def owns(self, path):
        return path.startswith(self.folder + "/") and path.endswith((".ts", ".tsx"))

    def tests(self, path):
        if not (self.root / self.folder / "node_modules").is_dir():
            raise CannotMeasure(f"Run npm ci in {self.folder} first.")
        code, output = self._run(path)
        if code != 0:
            raise CannotMeasure(f"the tests fail without a break:\n{output[-2000:]}")
        count = re.search(self.passed, output)
        return [f"{count[1]} tests"] if count and int(count[1]) else []

    def check(self, path, tests):
        code, output = self._run(path)
        if code == 0:
            return MISSED, ""
        failed = re.search(r"FAIL\s+(\S+)", output)
        return CAUGHT, failed[1] if failed else output.strip()[-200:]

    def _run(self, path):
        npx = "npx.cmd" if os.name == "nt" else "npx"
        relative = path[len(self.folder) + 1 :]
        return run([npx, *self.command, relative], self.root / self.folder, 180)


class Command:
    """All tests of a small project that has one test command."""

    def __init__(self, root, folder, suffixes, command):
        self.root = root
        self.name = self.folder = folder
        self.suffixes = suffixes
        self.command = command

    def owns(self, path):
        return path.startswith(self.folder + "/") and path.endswith(self.suffixes)

    def tests(self, path):
        return [" ".join(self.command)]

    def check(self, path, tests):
        code, output = run(self.command, self.root / self.folder, 300)
        failed = re.search(r"^\s*not ok \d+ - (.*)|^\s*✖ (.*?) \(|^(?:FAIL|ERROR): (\S+)", output, re.M)
        return (MISSED, "") if code == 0 else (CAUGHT, next(filter(None, failed.groups())) if failed else "a test")


def pytest_result(code, output):
    if code == 0:
        return MISSED, ""
    # Exit code 2 is a module that no longer imports. The run with no break
    # passed, so the break did that.
    if code in (1, 2, 124) or code < 0:
        failed = re.search(r"^(?:FAILED|ERROR) (\S+)", output, re.M)
        return CAUGHT, failed[1] if failed else output.strip()[-200:]
    raise CannotMeasure(f"pytest failed with exit code {code}:\n{output[-2000:]}")


class Simulation:
    """The simulation tests that name the module, in the simulation image."""

    name = "simulation"

    def __init__(self, root):
        self.root = root

    def owns(self, path):
        return path.startswith("simulation/") and path.endswith(".py")

    def tests(self, path):
        folder = self.root / "simulation"
        name = re.compile(rf"\b{re.escape(pathlib.PurePath(path).stem)}\b")
        files = [*folder.glob("tests/**/test_*.py"), *folder.glob("beamng/tests/**/test_*.py")]
        return sorted(f.relative_to(folder).as_posix() for f in files if name.search(f.read_text(encoding="utf-8")))

    def check(self, path, tests):
        return pytest_result(*run(
            ["docker", "compose", "run", "--rm", "-T", "sim", "python", "-m", "pytest", "-q", "-x",
             "-p", "no:cacheprovider", *tests],
            self.root / "simulation", 900,
        ))  # fmt: skip


class Ros:
    """The tests of the file's own ROS package, in a workspace that is built
    and sourced."""

    name = "autonomy"
    _SOURCE = "autonomy/ros2/src/"

    def __init__(self, root):
        self.root = root

    def owns(self, path):
        return path.startswith(self._SOURCE)

    def tests(self, path):
        folder = self.root / self._SOURCE / self._package(path)
        if path.endswith(".py"):
            # A lint test reads the text, not what the code does.
            return sorted(str(t) for t in folder.glob("test/**/test_*.py") if "lint" not in t.name)
        return [folder.name] if any(folder.glob("test/**/*.cpp")) else []

    def check(self, path, tests):
        workspace = self.root / "autonomy/ros2"
        package = self._package(path)
        if not (workspace / "build" / package).is_dir() or "AMENT_PREFIX_PATH" not in os.environ:
            raise CannotMeasure(f"Build {package} with colcon and source install/setup.bash first.")
        if path.endswith(".py"):
            source = workspace / "src" / package
            paths = os.pathsep.join([str(source), os.environ.get("PYTHONPATH", "")])
            command = ["env", f"PYTHONPATH={paths}", self._python(), "-m", "pytest", "-q", "-x"]
            return pytest_result(*run([*command, "-p", "no:cacheprovider", *tests], source, 900))
        # The workspace's own install/ must never hold a node with a break in it.
        select = ["--build-base", "build/mutation", "--install-base", "build/mutation/install",
                  "--packages-select", package]  # fmt: skip
        code, output = run(["colcon", "build", *select], workspace, 1800)
        if code:
            return INVALID, output[-2000:]
        code, output = run(
            ["colcon", "test", *select, "--return-code-on-test-failure",
             "--event-handlers", "console_cohesion+", "--ctest-args", "-LE", "linter|clang_tidy"],
            workspace, 900,
        )  # fmt: skip
        failed = re.search(r"^\s*\d+ - (\S+) \(", output, re.M)
        return (MISSED, "") if code == 0 else (CAUGHT, failed[1] if failed else output.strip()[-200:])

    def _python(self):
        # uv puts its own Python first on PATH, and that one has no ROS.
        folders = [f for f in os.environ["PATH"].split(os.pathsep) if not f.startswith(sys.prefix + os.sep)]
        return shutil.which("python3", path=os.pathsep.join(folders)) or sys.executable

    def _package(self, path):
        return path[len(self._SOURCE) :].split("/")[0]


class CannotMeasure(Exception):
    pass


def runners(root):
    vitest = ["vitest", "related", "--run", "--passWithNoTests", "--bail=1"]
    jest = ["jest", "--passWithNoTests", "--bail", "--findRelatedTests"]
    in_vitest, in_jest = r"Tests\s+(\d+) passed", r"Tests:\s+(\d+) passed"
    telemetry = "apps/telemetry/analysis/database/viewer_tool"
    kafka = "apps/telemetry/stack/ingest/grafana-kafka-datasource"
    return [
        Npm(root, "apps/BEVO/dashd/frontend", vitest, in_vitest),
        Npm(root, telemetry, vitest, in_vitest),
        Npm(root, kafka, jest, in_jest),
        Command(root, "apps/job_runner", (".js", ".mjs"), ["node", "--test"]),
        Command(root, "apps/telemetry/stack/logsync", (".py",), [
            "uv", "run", "--no-project", "--python", "3.11", "--with-requirements", "requirements.txt",
            "python", "-m", "unittest", "logsync_test",
        ]),
        Simulation(root),
        Ros(root),
        Bazel(root),
    ]


def git(*args, cwd=None):
    done = subprocess.run(["git", *args], cwd=cwd, check=False, capture_output=True, text=True, errors="replace")
    if done.returncode:
        raise CannotMeasure(f"git {args[0]}: {done.stderr.strip()}")
    return done.stdout


def changed_lines(root, base) -> dict[str, set[int]]:
    """The lines that are new or different since `base`, edits on disk included."""
    fork = git("merge-base", base, "HEAD", cwd=root).strip()
    diff = git("-c", "core.quotepath=off", "diff", "--unified=0", "--no-renames", "--no-ext-diff",
               "--ignore-submodules", "--no-color", "--src-prefix=a/", "--dst-prefix=b/", fork, cwd=root)  # fmt: skip
    lines: dict[str, set[int]] = collections.defaultdict(set)
    path = None
    for line in diff.splitlines():
        if line.startswith("+++ "):
            path = line[6:].rstrip("\t") if line.startswith("+++ b/") else None
        elif path and (hunk := re.match(r"@@ -\S+ \+(\d+)(?:,(\d+))? @@", line)):
            first, count = int(hunk[1]), int(hunk[2] or 1)
            lines[path].update(range(first, first + count))
    for path in git("ls-files", "--others", "--exclude-standard", "-z", cwd=root).split("\0"):
        if path and pathlib.PurePath(path).suffix in breaks.LANGUAGES:
            count = len((root / path).read_bytes().splitlines())
            lines[path].update(range(1, count + 1))
    return dict(lines)


def is_shipped_code(path):
    return pathlib.PurePath(path).suffix in breaks.LANGUAGES and not _NOT_SHIPPED.search(path)


def pick(found, limit):
    """One break of each line before a second break of any line. The order is
    a hash, so the same change gets the same breaks on each machine."""

    def order(b):
        return hashlib.sha256(f"{b.path}|{b.start}|{b.old}|{b.new}".encode()).hexdigest()

    seen = collections.Counter()
    ranked = []
    for b in sorted(found, key=order):
        ranked.append((seen[b.path, b.line], order(b), b))
        seen[b.path, b.line] += 1
    return [b for _, _, b in sorted(ranked, key=lambda r: r[:2])[:limit]]


@contextlib.contextmanager
def broken(root, b, backup):
    """The file holds the break inside this block, and only there. The backup
    lets the next run restore the file if this process is killed."""
    file = root / b.path
    source = file.read_bytes()
    backup.write_bytes(b.path.encode() + b"\0" + source)
    try:
        file.write_bytes(b.apply(source))
        yield
    finally:
        file.write_bytes(source)
        backup.unlink()


def restore(root, backup):
    if backup.exists():
        path, _, source = backup.read_bytes().partition(b"\0")
        file = root / path.decode()
        print(f"The last run stopped in a break. Restored {path.decode()}.", file=sys.stderr)
        if file.is_file():
            replaced = backup.with_name("mutation-replaced")
            replaced.write_bytes(file.read_bytes())
            print(f"If you edited it since, your edit is in {replaced}.", file=sys.stderr)
        file.write_bytes(source)
        backup.unlink()


@dataclasses.dataclass
class Report:
    missed: list = dataclasses.field(default_factory=list)
    caught: list = dataclasses.field(default_factory=list)
    invalid: list = dataclasses.field(default_factory=list)
    untested: list = dataclasses.field(default_factory=list)
    not_measured: dict = dataclasses.field(default_factory=dict)
    not_tried: int = 0

    def exit_code(self):
        if self.missed or self.untested:
            return 1
        return 0 if self.caught and not self.not_measured else 2

    def text(self):
        tried = len(self.missed) + len(self.caught)
        out = [f"Tests caught {len(self.caught)} of {tried} breaks in the changed lines."]
        if self.missed:
            out += ["", "No test noticed these breaks. Add a test, or skip a break that changes nothing:", ""]
            out += [f"- {b}" for b in sorted(self.missed, key=lambda b: (b.path, b.line))]
        if self.untested:
            out += ["", "No test runs these changed files:", ""]
            out += [f"- {path}" for path in self.untested]
        if self.not_measured:
            out += ["", "Not measured:", ""]
            out += [f"- {path}: {reason}" for path, reason in self.not_measured.items()]
        if self.not_tried:
            out += ["", f"{self.not_tried} more breaks were not tried (see --max and --minutes)."]
        if self.invalid:
            out += ["", f"{len(self.invalid)} breaks did not build and do not count."]
        return "\n".join(out)


def measure(root, found, all_runners, limit, minutes, backup, say=lambda line: print(line, flush=True)):
    report = Report()
    by_path = collections.defaultdict(list)
    for b in found:
        by_path[b.path].append(b)
    owner, tests = {}, {}
    start = time.monotonic()
    for path in sorted(by_path):
        runner = next((r for r in all_runners if r.owns(path)), None)
        if runner is None:
            report.not_measured[path] = "this tool cannot run its tests."
            continue
        # The first run of each file's tests gets half of the time at most, so
        # a change with many files still gets breaks.
        if time.monotonic() - start > minutes * 30:
            report.not_measured[path] = "no time left. Run the tool with this path."
            continue
        try:
            tests[path] = runner.tests(path)
            if not tests[path]:
                report.untested.append(path)
                continue
            # A test that already fails would "catch" each break.
            result, detail = runner.check(path, tests[path])
            if result != MISSED:
                raise CannotMeasure(f"the tests fail without a break: {detail}")
            owner[path] = runner
        except CannotMeasure as error:
            report.not_measured[path] = str(error)
    testable = [b for b in found if b.path in owner]
    picked = pick(testable, limit)
    tried = 0
    for b in picked:
        if time.monotonic() - start > minutes * 60:
            break
        with broken(root, b, backup):
            result, detail = owner[b.path].check(b.path, tests[b.path])
        tried += 1
        say(f"{result:14} {b}" + (f"  ({detail.splitlines()[0]})" if result == CAUGHT else ""))
        {MISSED: report.missed, CAUGHT: report.caught, INVALID: report.invalid}[result].append(b)
    report.not_tried = len(testable) - tried
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="*", help="only these files or folders, from the repo root")
    parser.add_argument("--base", default="origin/main", help="compare with this commit (origin/main)")
    parser.add_argument("--whole-files", action="store_true", help="break any line of PATHS, not only changed lines")
    parser.add_argument("--max", type=int, default=30, help="try at most this many breaks (30)")
    parser.add_argument("--minutes", type=float, default=10, help="start no break after this time (10)")
    parser.add_argument("--summary", type=pathlib.Path, help="also append the report to this file")
    args = parser.parse_args(argv)
    if args.whole_files and not args.paths:
        parser.error("--whole-files needs PATHS")

    root = pathlib.Path(git("rev-parse", "--show-toplevel").strip())
    backup = pathlib.Path(git("rev-parse", "--absolute-git-dir").strip()) / "mutation-backup"
    # Ctrl-C and a cancelled CI job must also leave the file as it was.
    for name in ("SIGTERM", "SIGHUP"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda number, _: sys.exit(128 + number))
    restore(root, backup)
    atexit.register(restore, root, backup)

    wanted = [p.rstrip("/") for p in args.paths]
    for path in wanted:
        if not (root / path).exists():
            parser.error(f"no such path in the repo: {path}")
    if args.whole_files:
        lines = dict.fromkeys(git("ls-files", "--", *wanted, cwd=root).splitlines())
    else:
        lines = changed_lines(root, args.base)
    found = []
    for path, numbers in sorted(lines.items()):
        inside = not wanted or any(path == w or path.startswith(w + "/") for w in wanted)
        if inside and is_shipped_code(path) and (root / path).is_file():
            for b in breaks.find(path, (root / path).read_bytes()):
                if numbers is None or b.line in numbers:
                    found.append(b)
    if not found:
        text, code = "The change has no code that this tool can break.", 0
    else:
        try:
            report = measure(root, found, runners(root), args.max, args.minutes, backup)
            text, code = report.text(), report.exit_code()
            if not report.caught and code == 2:
                text = "No break was tried, so this says nothing about the tests.\n\n" + text
        except CannotMeasure as error:
            text, code = f"Could not measure. {error}", 2
    print("\n" + text)
    if args.summary:
        with args.summary.open("a", encoding="utf-8") as summary:
            summary.write(f"### Do the tests notice a break?\n\n{text}\n")
    return code


if __name__ == "__main__":
    try:
        sys.exit(main())
    except CannotMeasure as problem:
        print(f"Could not measure. {problem}", file=sys.stderr)
        sys.exit(2)
    except Exception:  # noqa: BLE001 Python exits 1 for a crash, and 1 means a missed break.
        traceback.print_exc()
        sys.exit(3)
