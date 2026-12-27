"""How mutate.py picks breaks, runs them and reports, on a small git repo."""

import contextlib
import io
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import mutate

LIMIT = """def allowed(speed):
    return speed <= 5
"""
# Notices any change at 5, but nobody asks about 6.
STRONG_TEST = "import limit\nassert limit.allowed(5) and not limit.allowed(6)\n"
WEAK_TEST = "import limit\nassert limit.allowed(1)\n"


class Script:
    """Runs test_<name>.py for <name>.py, with the exit code as the result."""

    name = "script"

    def __init__(self, root):
        self.root = root

    def owns(self, path):
        return path.endswith(".py")

    def tests(self, path):
        test = self.root / f"test_{pathlib.PurePath(path).name}"
        return [test] if test.exists() else []

    def check(self, path, tests):
        code, output = mutate.run([sys.executable, "-B", *map(str, tests)], self.root, 30)
        return (mutate.MISSED, "") if code == 0 else (mutate.CAUGHT, output or "test")


class Repo(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = pathlib.Path(folder.name).resolve()
        self.git("init", "-q", "-b", "main")
        self.write("limit.py", "def allowed(speed):\n    return True\n")
        self.write("old.py", "def old(a):\n    return a < 1\n")
        self.write("test_limit.py", WEAK_TEST)
        self.commit()
        self.git("checkout", "-q", "-b", "change")

    def git(self, *args):
        config = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
        done = subprocess.run(["git", *config, *args], cwd=self.root, check=True, capture_output=True, text=True)
        return done.stdout.strip()

    def write(self, path, text):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8", newline="\n")

    def read(self, path):
        return (self.root / path).read_text(encoding="utf-8")

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "x")

    def mutate(self, *args, runners=None):
        """The exit code and what a person sees."""
        output = io.StringIO()
        before = signal.getsignal(signal.SIGTERM)
        with (
            mock.patch.object(mutate, "runners", runners or (lambda root: [Script(root)])),
            contextlib.chdir(self.root),
            contextlib.redirect_stdout(output),
            contextlib.redirect_stderr(output),
        ):
            try:
                code = mutate.main(["--base", "main", *args])
            finally:
                signal.signal(signal.SIGTERM, before)
        return code, output.getvalue()


class ReportTest(Repo):
    def test_a_break_that_no_test_notices_is_listed_with_its_line(self):
        self.write("limit.py", LIMIT)
        code, output = self.mutate()
        self.assertEqual(code, 1)
        self.assertIn("- limit.py:2: `<=` -> `<`", output)
        self.assertIn("- limit.py:2: `5` -> `6`", output)
        self.assertIn("caught 0 of 2", output)

    def test_a_strong_test_catches_every_break(self):
        self.write("limit.py", LIMIT)
        self.write("test_limit.py", STRONG_TEST)
        code, output = self.mutate()
        self.assertEqual(code, 0)
        self.assertIn("caught 2 of 2", output)
        self.assertNotIn("No test noticed", output)

    def test_a_changed_file_that_no_test_runs_is_a_finding(self):
        self.write("alone.py", LIMIT)
        code, output = self.mutate()
        self.assertEqual(code, 1)
        self.assertIn("No test runs these changed files:\n\n- alone.py", output)

    def test_no_result_is_not_a_good_result(self):
        self.write("limit.py", LIMIT)
        code, output = self.mutate(runners=lambda root: [])
        self.assertEqual(code, 2)
        self.assertIn("says nothing about the tests", output)
        self.assertIn("- limit.py", output)

    def test_one_area_that_cannot_run_does_not_hide_the_others(self):
        class Unbuilt(Script):
            def owns(self, path):
                return path == "node.py"

            def tests(self, path):
                raise mutate.CannotMeasure("Build it first.")

        self.write("limit.py", LIMIT)
        self.write("node.py", LIMIT)
        code, output = self.mutate(runners=lambda root: [Unbuilt(root), Script(root)])
        self.assertEqual(code, 1)
        self.assertIn("- limit.py:2: `<=` -> `<`", output)
        self.assertIn("- node.py: Build it first.", output)

    def test_a_file_that_was_not_measured_is_not_a_good_result(self):
        self.write("limit.py", LIMIT)
        self.write("test_limit.py", STRONG_TEST)
        self.write("node.py", LIMIT)
        owns_limit = Script(self.root)
        owns_limit.owns = lambda path: path == "limit.py"
        code, output = self.mutate(runners=lambda root: [owns_limit])
        self.assertEqual(code, 2)
        self.assertIn("caught 2 of 2", output)
        self.assertIn("- node.py", output)
        self.assertNotIn("No break was tried", output)

    def test_no_time_is_not_a_good_result(self):
        self.write("limit.py", LIMIT)
        code, output = self.mutate("--minutes", "-1")
        self.assertEqual(code, 2)
        self.assertIn("- limit.py: no time left", output)

    def test_the_first_runs_leave_half_of_the_time_for_the_breaks(self):
        now = [0.0]

        class Slow(Script):
            def check(self, path, tests):
                now[0] += 40
                return mutate.MISSED, ""

        for name in ("a", "b", "c", "d"):
            self.write(f"{name}.py", LIMIT)
            self.write(f"test_{name}.py", "")
        with mock.patch.object(mutate.time, "monotonic", lambda: now[0]):
            _, output = self.mutate("--minutes", "2", runners=lambda root: [Slow(root)])
        self.assertEqual(re.findall(r"- (\w)\.py: no time left", output), ["c", "d"])
        self.assertIn("caught 0 of 2", output)
        self.assertIn("2 more breaks were not tried", output)

    def test_tests_that_already_fail_measure_nothing(self):
        self.write("limit.py", LIMIT)
        self.write("test_limit.py", "raise SystemExit('broken')\n")
        code, output = self.mutate()
        self.assertEqual(code, 2)
        self.assertIn("fail without a break", output)

    def test_only_breaks_that_do_not_build_measure_nothing(self):
        class Refuses(Script):
            def check(self, path, tests):
                same = (self.root / path).read_text() == LIMIT
                return (mutate.MISSED, "") if same else (mutate.INVALID, "no")

        self.write("limit.py", LIMIT)
        code, output = self.mutate(runners=lambda root: [Refuses(root)])
        self.assertEqual(code, 2)
        self.assertIn("2 breaks did not build", output)

    def test_a_change_with_no_code_passes(self):
        self.write("README.md", "a < b\n")
        code, output = self.mutate()
        self.assertEqual(code, 0)
        self.assertIn("no code that this tool can break", output)

    def test_the_summary_file_keeps_what_it_had(self):
        self.write("limit.py", LIMIT)
        self.write("summary.md", "before\n")
        self.mutate("--summary", str(self.root / "summary.md"))
        summary = self.read("summary.md")
        self.assertTrue(summary.startswith("before\n"))
        self.assertIn("- limit.py:2: `<=` -> `<`", summary)


class PickTest(Repo):
    def test_only_changed_lines_break_committed_or_not(self):
        self.write("old.py", "def old(a):\n    return a < 1\n\n\ndef new(a):\n    return a > b\n")
        self.commit()
        self.write("limit.py", LIMIT)
        self.assertEqual(mutate.changed_lines(self.root, "main"), {"old.py": {3, 4, 5, 6}, "limit.py": {2}})

    def test_work_on_main_after_the_fork_is_not_this_change(self):
        self.write("limit.py", LIMIT)
        self.commit()
        self.git("checkout", "-q", "main")
        self.write("old.py", "def old(a):\n    return a < 2\n")
        self.commit()
        self.git("checkout", "-q", "change")
        self.assertEqual(mutate.changed_lines(self.root, "main"), {"limit.py": {2}})

    def test_a_deleted_file_and_a_deleted_line_have_nothing_to_break(self):
        (self.root / "old.py").unlink()
        self.write("limit.py", "def allowed(speed):\n")
        self.assertFalse(any(mutate.changed_lines(self.root, "main").values()))

    def test_a_path_with_a_space(self):
        self.write("a b.py", LIMIT)
        self.commit()
        self.assertEqual(mutate.changed_lines(self.root, "main"), {"a b.py": {1, 2}})

    def test_paths_limit_the_files(self):
        self.write("limit.py", LIMIT)
        self.write("sub/alone.py", LIMIT)
        _, output = self.mutate("sub")
        self.assertIn("sub/alone.py", output)
        self.assertNotIn("limit.py", output)

    def test_whole_files_break_lines_that_did_not_change(self):
        code, output = self.mutate("--whole-files", "limit.py")
        self.assertEqual(code, 0)
        self.assertRegex(output, r"caught +limit.py:2: `True` -> `False`")

    def test_a_wrong_path_is_an_error(self):
        with self.assertRaises(SystemExit) as stopped:
            self.mutate("no/such/path")
        self.assertEqual(stopped.exception.code, 2)

    def test_a_wrong_base_says_what_git_said(self):
        with self.assertRaisesRegex(mutate.CannotMeasure, "no-such-branch"):
            mutate.changed_lines(self.root, "no-such-branch")

    def test_a_submodule_that_git_cannot_open_does_not_stop_the_run(self):
        commit = self.git("rev-parse", "HEAD")
        self.git("update-index", "--add", "--cacheinfo", f"160000,{commit},sub")
        self.git("commit", "-q", "-m", "x")
        self.write("sub/.git", "gitdir: ../no/such/folder\n")
        self.write("limit.py", "def allowed(speed):\n    return speed < 9\n")
        self.assertEqual(mutate.changed_lines(self.root, "main"), {"limit.py": {2}})

    def test_each_line_gets_a_break_before_any_line_gets_two(self):
        found = mutate.breaks.find("a.py", b"x = a < 1 + 2 + 3\ny = b < 1 + 2 + 3\nz = c < 1\n")
        self.assertEqual({b.line for b in mutate.pick(found, 3)}, {1, 2, 3})
        self.assertEqual(mutate.pick(found, 3), mutate.pick(list(reversed(found)), 3))
        self.assertEqual(len(mutate.pick(found, 100)), len(found))

    def test_tests_and_generated_code_are_not_shipped_code(self):
        for path in (
            "boards/VCU/App/app/control_loop.cpp",
            "tools/check/latest.py",
            "apps/telemetry/analysis/contest.ts",
        ):
            self.assertTrue(mutate.is_shipped_code(path), path)
        for path in (
            "boards/VCU/App/test/bench.hpp",
            "boards/VCU/Core/Src/main.c",
            "tools/skills/sync_test.py",
            "autonomy/ros2/src/lhr_safety/test/test_monitors.cpp",
            "simulation/tests/study_tree.py",
            "apps/BEVO/dashd/frontend/src/dash.test.tsx",
            "apps/telemetry/stack/kafka/gateway/query_test.go",
            "docs/testing.md",
        ):
            self.assertFalse(mutate.is_shipped_code(path), path)


class RestoreTest(Repo):
    def setUp(self):
        super().setUp()
        self.write("limit.py", LIMIT)
        self.backup = self.root / ".git" / "mutation-backup"

    def test_the_file_is_the_same_after_a_run(self):
        os.chmod(self.root / "limit.py", 0o755)
        self.mutate()
        self.assertEqual(self.read("limit.py"), LIMIT)
        self.assertEqual((self.root / "limit.py").stat().st_mode & 0o777, 0o755)
        self.assertFalse(self.backup.exists())

    def test_the_file_is_the_same_after_an_error(self):
        class Crashes(Script):
            def check(self, path, tests):
                if (self.root / path).read_text() != LIMIT:
                    raise RuntimeError("crash")
                return mutate.MISSED, ""

        with self.assertRaisesRegex(RuntimeError, "crash"):
            self.mutate(runners=lambda root: [Crashes(root)])
        self.assertEqual(self.read("limit.py"), LIMIT)

    def test_the_next_run_restores_a_file_that_a_killed_run_left_broken(self):
        self.backup.write_bytes(b"limit.py\0" + LIMIT.encode())
        self.write("limit.py", LIMIT.replace("<=", "<"))
        self.write("test_limit.py", STRONG_TEST)
        code, output = self.mutate()
        self.assertIn("Restored limit.py", output)
        self.assertEqual(self.read(".git/mutation-replaced"), LIMIT.replace("<=", "<"))
        self.assertEqual(self.read("limit.py"), LIMIT)
        self.assertEqual(code, 0)


def _is_zombie(pid):
    return pathlib.Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z"


class RunTest(unittest.TestCase):
    def test_a_test_that_never_ends_is_stopped_with_its_children(self):
        child = "import subprocess, sys; subprocess.run([sys.executable, '-c', 'import time; time.sleep(60)'])"
        start = time.monotonic()
        code, _ = mutate.run([sys.executable, "-c", child], ".", 1)
        self.assertEqual(code, 124)
        self.assertLess(time.monotonic() - start, 30)

    @unittest.skipIf(os.name == "nt", "Windows has no process groups")
    def test_an_interrupt_stops_the_children_too(self):
        with tempfile.TemporaryDirectory() as folder:
            pid_file = pathlib.Path(folder, "pid")
            grandchild = f"import os, time; open({str(pid_file)!r}, 'w').write(str(os.getpid())); time.sleep(60)"
            child = f"import subprocess, sys; subprocess.run([sys.executable, '-c', {grandchild!r}])"

            def interrupt(process, timeout):
                while not (pid_file.exists() and pid_file.read_text()):
                    time.sleep(0.01)
                raise KeyboardInterrupt

            with mock.patch.object(subprocess.Popen, "communicate", interrupt), self.assertRaises(KeyboardInterrupt):
                mutate.run([sys.executable, "-c", child], ".", 60)
            pid = int(pid_file.read_text())
            for _ in range(500):
                if not pathlib.Path(f"/proc/{pid}/stat").exists() or _is_zombie(pid):
                    return
                time.sleep(0.01)
            self.fail("the grandchild still runs")

    def test_a_runner_prints_no_color(self):
        _, output = mutate.run([sys.executable, "-c", "import os; print(os.environ['NO_COLOR'])"], ".", 30)
        self.assertEqual(output.strip(), "1")


class ExitCodeTest(Repo):
    def script(self, *args, path=None):
        command = [sys.executable, str(pathlib.Path(mutate.__file__)), *args]
        environment = {**os.environ, "PATH": path or os.environ["PATH"]}
        return subprocess.run(command, cwd=self.root, env=environment, capture_output=True, text=True, check=False)

    def test_a_wrong_base_is_not_a_missed_break(self):
        done = self.script("--base", "no-such-branch")
        self.assertEqual(done.returncode, 2)
        self.assertIn("Could not measure. git merge-base", done.stderr)

    def test_a_crash_is_not_a_missed_break(self):
        self.write("limit.py", LIMIT)
        only_git = self.root / ".git" / "bin"
        only_git.mkdir()
        (only_git / "git").symlink_to(shutil.which("git"))
        done = self.script("--base", "main", path=str(only_git))
        self.assertEqual(done.returncode, 3)
        self.assertIn("bazel", done.stderr)


class BazelTest(unittest.TestCase):
    """What each Bazel exit code means. The codes are from bazel.build."""

    def check(self, code, output="", path="a.py"):
        bazel = mutate.Bazel(pathlib.Path("."))
        with mock.patch.object(mutate, "run", return_value=(code, output)):
            return bazel.check(path, ["//a:t"])

    def test_exit_codes(self):
        self.assertEqual(self.check(0)[0], mutate.MISSED)
        failed = "//a:t                    FAILED in 0.1s\n"
        self.assertEqual(self.check(3, failed), (mutate.CAUGHT, "//a:t"))
        self.assertEqual(self.check(124, "no answer")[0], mutate.CAUGHT)

    def test_a_build_failure_is_a_catch_only_for_code_that_runs_in_the_build(self):
        self.assertEqual(self.check(1, path="gen.py")[0], mutate.CAUGHT)
        self.assertEqual(self.check(1, path="a.cpp")[0], mutate.INVALID)

    def test_any_other_exit_code_measures_nothing(self):
        for code in (2, 4, 8, 37):
            with self.assertRaises(mutate.CannotMeasure):
                self.check(code)

    def test_a_failed_query_is_not_an_untested_file(self):
        bazel = mutate.Bazel(pathlib.Path("."))
        with (
            mock.patch.object(mutate, "run", return_value=(1, "ERROR: crash")),
            self.assertRaises(mutate.CannotMeasure),
        ):
            bazel.tests("a.py")


class CommandTest(unittest.TestCase):
    def test_it_names_the_test_that_failed(self):
        project = mutate.Command(pathlib.Path("."), "a", (".js",), ["node", "--test"])
        for output, name in {
            "FAIL: test_b (a.A.test_b)": "test_b",
            "  \u2716 stops the car (3.1ms)": "stops the car",
            "not ok 2 - stops the car": "stops the car",
            "killed": "a test",
        }.items():
            with mock.patch.object(mutate, "run", return_value=(1, output)):
                self.assertEqual(project.check("a/b.js", []), (mutate.CAUGHT, name))


class PytestTest(unittest.TestCase):
    def test_exit_codes(self):
        self.assertEqual(mutate.pytest_result(0, "1 passed")[0], mutate.MISSED)
        failed = "FAILED tests/test_a.py::test_b - assert 1 == 2\n"
        self.assertEqual(mutate.pytest_result(1, failed), (mutate.CAUGHT, "tests/test_a.py::test_b"))
        self.assertEqual(mutate.pytest_result(2, "ERROR tests/test_a.py")[0], mutate.CAUGHT)
        for code in (3, 4, 5):  # An internal error, a wrong command and no test.
            with self.assertRaises(mutate.CannotMeasure):
                mutate.pytest_result(code, "")


class RunnerTest(Repo):
    def test_each_area_has_the_runner_that_can_run_its_tests(self):
        for path, name in {
            "boards/VCU/App/app/control_loop.cpp": "Bazel",
            "apps/BEVO/dashd/main.rs": "Bazel",
            "apps/BEVO/dashd/frontend/src/App.tsx": "apps/BEVO/dashd/frontend",
            "apps/job_runner/server.mjs": "apps/job_runner",
            "apps/job_runner/runner.py": "Bazel",
            "apps/telemetry/stack/logsync/app/main.py": "apps/telemetry/stack/logsync",
            "simulation/tools/check_vehicle.py": "simulation",
            "autonomy/ros2/src/lhr_control/src/control.cpp": "autonomy",
            "autonomy/website/build.py": None,
            "tools/mutation/mutate.py": None,
        }.items():
            owner = next((r.name for r in mutate.runners(self.root) if r.owns(path)), None)
            self.assertEqual(owner, name, path)

    def test_a_simulation_tool_runs_the_tests_that_name_it(self):
        self.write("simulation/tests/test_a.py", "from tools import lap\n")
        self.write("simulation/tests/deep/test_b.py", "from tools import lap_time\n")
        simulation = mutate.Simulation(self.root)
        self.assertEqual(simulation.tests("simulation/tools/lap.py"), ["tests/test_a.py"])
        self.assertEqual(simulation.tests("simulation/tools/other.py"), [])

    def ros(self, environment):
        self.write("autonomy/ros2/src/lhr_a/test/test_node.py", "")
        self.write("autonomy/ros2/src/lhr_a/test/test_lint_scope.py", "")
        patch = mock.patch.dict(os.environ, environment, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        return mutate.Ros(self.root)

    def test_a_ros_package_that_is_not_built_measures_nothing(self):
        node = "autonomy/ros2/src/lhr_a/lhr_a/node.py"
        ros = self.ros({"PATH": os.environ["PATH"], "AMENT_PREFIX_PATH": "/x"})
        with self.assertRaisesRegex(mutate.CannotMeasure, "Build lhr_a"):
            ros.check(node, ros.tests(node))

    def test_a_ros_python_node_runs_its_package_tests_from_source(self):
        node = "autonomy/ros2/src/lhr_a/lhr_a/node.py"
        ros = self.ros({"PATH": os.environ["PATH"], "AMENT_PREFIX_PATH": "/x"})
        (self.root / "autonomy/ros2/build/lhr_a").mkdir(parents=True)
        self.assertEqual([pathlib.Path(t).name for t in ros.tests(node)], ["test_node.py"])
        with mock.patch.object(mutate, "run", return_value=(1, "FAILED test_node.py::test_x")) as run:
            self.assertEqual(ros.check(node, ros.tests(node)), (mutate.CAUGHT, "test_node.py::test_x"))
        self.assertTrue(run.call_args[0][0][1].startswith(f"PYTHONPATH={self.root / 'autonomy/ros2/src/lhr_a'}"))

    def test_a_ros_cpp_file_that_does_not_build_is_no_break(self):
        node = "autonomy/ros2/src/lhr_a/src/node.cpp"
        self.write("autonomy/ros2/src/lhr_a/test/test_node.cpp", "")
        ros = self.ros({"PATH": os.environ["PATH"], "AMENT_PREFIX_PATH": "/x"})
        (self.root / "autonomy/ros2/build/lhr_a").mkdir(parents=True)
        for results, expected in {
            ((1, "error"),): mutate.INVALID,
            ((0, ""), (0, "")): mutate.MISSED,
            ((0, ""), (1, "  3 - test_node (Failed)")): mutate.CAUGHT,
        }.items():
            with mock.patch.object(mutate, "run", side_effect=results) as run:
                self.assertEqual(ros.check(node, ros.tests(node))[0], expected)
            for call in run.call_args_list:
                command = " ".join(call[0][0])
                self.assertIn("--build-base build/mutation --install-base build/mutation/install", command)


if __name__ == "__main__":
    unittest.main()
