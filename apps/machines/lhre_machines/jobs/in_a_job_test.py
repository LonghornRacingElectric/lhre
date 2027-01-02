"""The programs that run inside a job: the real files, as real processes, with a docker that only prints."""

import json
import os
import pathlib
import resource
import signal
import subprocess
import sys
import tempfile
import unittest

if sys.platform != "linux":
    raise unittest.SkipTest("jobs run on Linux")

HERE = pathlib.Path(__file__).parent
# It prints its arguments and what Compose reads, and answers `config` and `ps` as the real one.
DOCKER = """#!/usr/bin/python3 -IS
import json, os, sys
args = sys.argv[1:]
if args[-3:] == ["config", "--format", "json"]:
    if os.environ.get("BAD") or ("-" in args and not sys.stdin.read()):
        sys.exit(15)
    print(json.dumps({"name": "stack", "services": {"sim": {}, "late": {}} if "*" in args else {"sim": {}}}))  # `late` has a profile
    sys.exit()
if "label=com.docker.compose.project=stack" in args:
    print(os.environ.get("RUNS", ""))
    sys.exit()
files = [args[i + 1] for i, word in enumerate(args) if word == "-f"] or os.environ.get("COMPOSE_FILE", "").split(":")
print(json.dumps({"args": args, "files": files, "input": sys.stdin.read()}))
print("an error text", file=sys.stderr)
sys.exit(int(os.environ.get("EXIT", "0")))
"""


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = pathlib.Path(folder.name).resolve()

    def program(self, path, text):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")
        file.chmod(0o755)
        return file


class Docker(Folder):
    def setUp(self):
        super().setUp()
        self.program("run/docker", (HERE / "docker_wrapper.py").read_text(encoding="utf-8"))
        self.program("real/docker", DOCKER)
        (self.root / "job").mkdir()
        self.env = {"PATH": f"{self.root}/run:{self.root}/real:/usr/bin:/bin", "LHRE_SLICE": "lhre-j430.slice",
                    "LHRE_JOB_ID": "hil-430", "LHRE_RUN": f"{self.root}/job"}

    def docker(self, *args, folder=None, text="", code=0, **env):
        done = subprocess.run(["docker", *args], env={**self.env, "EXIT": str(code), **env}, cwd=folder or self.root,
                              input=text, capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, code, done.stderr)
        self.errors = done.stderr
        return json.loads(done.stdout)

    def added(self, files):
        """What our Compose file says."""
        self.assertEqual(pathlib.Path(files[-1]).parent, self.root / "job")
        return json.loads(pathlib.Path(files[-1]).read_text(encoding="utf-8"))["services"]

    IN = ["--cgroup-parent", "lhre-j430.slice", "--label", "lhre.job=hil-430"]
    SERVICE = {"cgroup_parent": "lhre-j430.slice", "labels": ["lhre.job=hil-430"]}

    def test_new_containers_go_into_the_job(self):
        for before, after in [(["run"], ["--rm", "-it", "sim", "run", "--", "x y"]), (["create"], ["sim"]), (["container", "run"], ["sim"]),
                              (["-l", "error", "run"], ["sim"]), (["--log-level=error", "run"], ["sim"]), (["-Dlerror", "run"], ["sim"]),
                              (["-Dl", "error", "--tls", "container", "create"], ["sim"])]:
            with self.subTest(before):
                (self.root / "job/docker").unlink(missing_ok=True)
                self.assertEqual(self.docker(*before, *after)["args"], [*before, *self.IN, *after])
                self.assertTrue((self.root / "job/docker").exists())  # agentd reads its time

    def test_all_else_stays_as_it_is(self):
        for args in [["ps", "-a"], ["exec", "x", "docker", "run", "y"], ["container", "ls"], ["--context", "run", "ps"], ["start", "x"],
                     ["compose", "-p", "up", "ps"], ["compose", "down"], ["compose"], ["--version"], ["-l"], []]:
            with self.subTest(args):
                self.assertEqual(self.docker(*args)["args"], args)
        self.assertEqual(list((self.root / "job").iterdir()), [])
        answer = self.docker("run", "sim", text="one\ntwo", code=125)
        self.assertEqual((answer["input"], self.errors), ("one\ntwo", "an error text\n"))
        del self.env["LHRE_SLICE"]  # outside a job
        self.assertEqual(self.docker("run", "sim")["args"], ["run", "sim"])

    def test_a_signal_reaches_the_real_docker(self):
        self.program("real/docker", "#!/bin/sh\ntrap 'echo got it; exit 9' TERM\necho ready\nwhile true; do sleep 0.05; done\n")
        with subprocess.Popen(["docker", "run", "x"], env=self.env, stdout=subprocess.PIPE, text=True) as docker:
            self.assertEqual(docker.stdout.readline(), "ready\n")
            docker.send_signal(signal.SIGTERM)
            self.assertEqual((docker.stdout.read(), docker.wait()), ("got it\n", 9))

    def test_compose_with_files(self):
        answer = self.docker("compose", "-p", "x", "-f", "a.yml", "--file=b.yml", "--profile", "up", "run", "--rm", "-T", "sim", "up")
        extra = answer["files"][-1]
        self.assertTrue((self.root / "job/docker").exists())
        self.assertEqual(answer["args"], ["compose", "-p", "x", "-f", "a.yml", "--file=b.yml", "--profile", "up", "-f", extra,
                                          "run", "--rm", "-T", "sim", "up"])
        self.assertEqual(self.added(answer["files"]), {"sim": self.SERVICE, "late": self.SERVICE})
        self.assertEqual(self.docker("compose", "-f", "a.yml", "up")["files"][-1], extra)  # the same name, or Compose starts again

    def test_compose_that_finds_its_files_itself(self):
        for name in ("docker-compose.yml", "docker-compose.override.yml", "sub/deep/x", "other/compose.yaml", "other/compose.yml"):
            self.program(name, "")
        answer = self.docker("compose", "up", "-d", folder=self.root / "sub/deep")
        self.assertEqual(answer["args"], ["compose", "up", "-d"])
        self.assertEqual(answer["files"][:-1], [f"{self.root}/docker-compose.yml", f"{self.root}/docker-compose.override.yml"])
        self.assertIn("sim", self.added(answer["files"]))
        answer = self.docker("compose", "--project-directory", "other", "create")
        self.assertEqual(answer["files"][:-1], [f"{self.root}/other/compose.yaml"])

    def test_compose_with_files_from_a_variable(self):
        self.assertEqual(self.docker("compose", "up", COMPOSE_FILE="x.yml:y.yml")["files"][:-1], ["x.yml", "y.yml"])
        self.program(".env", "A=1\nexport COMPOSE_FILE='z.yml'  # ours\n")
        self.assertEqual(self.docker("compose", "up")["files"][:-1], ["z.yml"])

    def test_compose_with_its_file_on_the_input(self):
        answer = self.docker("compose", "-f", "-", "up", text="services: {}\n" * 9000)
        self.assertEqual((answer["files"][0], answer["input"]), ("-", "services: {}\n" * 9000))

    def test_a_service_that_runs_already_does_not_move_into_the_job(self):
        """Compose would make it again in the group of the job, and the end of the job would end it."""
        ours, theirs = "stack-sim-1 hil-430", "stack-web-1 "
        for words in (["up", "-d"], ["create"], ["run", "sim"]):
            with self.subTest(words):
                done = subprocess.run(["docker", "compose", "-f", "a.yml", *words], env={**self.env, "RUNS": f"{ours}\n{theirs}"},
                                      cwd=self.root, capture_output=True, text=True, check=False)
                self.assertEqual((done.returncode, done.stdout), (1, ""))
                self.assertIn("stack-web-1 of the project stack runs already, outside this job", done.stderr)
                self.assertEqual(self.docker("compose", "-f", "a.yml", *words, RUNS=ours)["args"][-len(words):], words)
        self.docker("compose", "-f", "a.yml", "run", "--no-deps", "sim", RUNS=theirs)

    def test_a_compose_file_with_an_error_gives_the_error_of_compose(self):
        self.assertEqual(self.docker("compose", "-f", "a.yml", "up", BAD="1", code=1)["args"], ["compose", "-f", "a.yml", "up"])

    def test_a_build_says_that_it_is_outside_the_job(self):
        for args in (["build", "."], ["buildx", "build", "."], ["compose", "-p", "x", "build", "sim"]):
            with self.subTest(args):
                self.assertEqual(self.docker(*args)["args"], args)
                self.assertIn("outside the job", self.errors)
        self.docker("ps", "build")
        self.assertNotIn("outside", self.errors)


class Start(Folder):
    text, first = (HERE / "job_start.py").read_text(encoding="utf-8"), None

    def start(self, *command, env=None, **more):
        """Start a job as systemd does. Returns its exit code, its log and the folder in memory."""
        memory = self.root / "start/430"
        memory.mkdir(parents=True, exist_ok=True)
        start = {"command": list(command), "cwd": str(self.root), "umask": 0o027, "try": 1, "bin": f"{self.root}/run/bin",
                 "env": {"PATH": "/usr/bin:/bin", **(env or {})},
                 "set": {"HOME": f"{self.root}/home", "LHRE_OUT": f"{self.root}/home/lhre-jobs/430", "LHRE_JOB_ID": "hil-430"}, **more}
        (memory / "start.json").write_text(json.dumps(start), encoding="utf-8")
        done = subprocess.run([str(self.program("job-start", self.text)), str(memory)], start_new_session=True, preexec_fn=self.first,
                              env={"INVOCATION_ID": "x", "JOURNAL_STREAM": "1:2"}, stdin=subprocess.DEVNULL, check=False, capture_output=True)
        self.said = done.stderr.decode()
        logs = [file for file in (self.root / "home/lhre-jobs/430/log.txt", memory / "log.txt") if file.exists()]
        return done.returncode, logs[0].read_text(encoding="utf-8") if logs else None, memory

    def test_the_command_gets_the_variables_of_the_person_and_nobody_can_read_them_later(self):
        (self.root / "home/.local/bin").mkdir(parents=True)
        code, log, memory = self.start("env", env={"KEY": "two words", "SSH_AUTH_SOCK": "/run/x", "XDG_RUNTIME_DIR": "/run/user/1000"})
        self.assertEqual(code, 0)
        found = dict(line.split("=", 1) for line in log.splitlines())
        self.assertEqual(found, {"KEY": "two words", "HOME": f"{self.root}/home", "LHRE_OUT": f"{self.root}/home/lhre-jobs/430", "LHRE_JOB_ID": "hil-430",
                                 "PATH": f"{self.root}/run/bin:{self.root}/home/.local/bin:/usr/bin:/bin"})
        self.assertFalse([file for file in memory.iterdir() if "two words" in file.read_text(encoding="utf-8")])

    def test_a_job_never_starts_two_times(self):
        self.start("echo", "once")
        again = subprocess.run([str(self.root / "job-start"), str(self.root / "start/430")], check=False, capture_output=True)
        self.assertNotEqual(again.returncode, 0)
        self.assertEqual((self.root / "home/lhre-jobs/430/log.txt").read_text(encoding="utf-8"), "once\n")

    def test_it_behaves_as_in_a_shell(self):
        self.program("plain.sh", "echo no first line; umask; exit 3")
        self.assertEqual(self.start("./plain.sh")[:2], (3, "no first line\n0027\n"))
        # The log is a file, and no program of ours stands between.
        self.assertEqual(self.start("stat", "-L", "-c", "%F", "/proc/self/fd/1")[1].splitlines()[-1], "regular file")
        self.assertEqual(self.start("bash", "-c", "set -o pipefail; yes | head -1 > /dev/null; echo $?")[1].splitlines()[-1], "141")

    def test_a_command_that_cannot_start_says_why_in_the_log(self):
        for command, more, code, text in [(["nothing-here"], {}, 127, "nothing-here"), (["true"], {"cwd": "/no/folder"}, 127, "/no/folder"),
                                          ([str(self.root)], {}, 126, "ermission denied")]:
            with self.subTest(command):
                found = self.start(*command, **more)
                self.assertEqual(found[0], code)
                self.assertIn(text, found[1].splitlines()[-1])

    def test_without_a_folder_for_the_log_the_job_still_runs(self):
        self.program("home", "this file stands where the folder should be")
        code, log, memory = self.start("sh", "-c", "echo it runs; exit 5")
        self.assertEqual((code, log, (memory / "log.txt").exists()), (5, "it runs\n", True))

    def test_a_log_in_memory_never_gets_long(self):
        self.program("home", "this file stands where the folder should be")
        self.text = self.text.replace("20 * 10**6", "200_000")
        # A stop sends TERM to all processes of the job.
        code, log, _ = self.start("bash", "-c", "trap 'sleep 0.3; echo the end; exit 6' TERM; seq 200000; kill -TERM 0; sleep 9")
        self.assertEqual((code, log.splitlines()[-2:]), (6, ["200000", "the end"]))
        self.assertLess(len(log), 200_000)
        self.assertRegex(log, r"\Alhre: The disk is full.*begins again here\.\n")
        self.assertRegex(self.said, r"\Alhre: no log in .*\n\Z")
        # The command has no child that it does not know.
        self.assertEqual(self.start("python3", "-c", "import os\ntry: print(os.wait())\nexcept ChildProcessError: print('none')")[1].splitlines()[-1], "none")

    def test_a_job_goes_on_when_the_memory_for_its_log_is_full_too(self):
        self.program("home", "this file stands where the folder should be")
        self.first = lambda: resource.setrlimit(resource.RLIMIT_FSIZE, (100_000, 100_000))
        code, log, _ = self.start("bash", "-c", "seq 200000 && exit 6")
        self.assertEqual((code, len(log)), (6, 100_000))

    def test_the_log_says_that_a_second_try_begins(self):
        self.assertEqual(self.start("echo", "hello", **{"try": 2})[1], "\nlhre: try 2. It starts from the beginning.\nhello\n")

    def test_the_commit_of_the_folder(self):
        git = {**os.environ, "GIT_AUTHOR_NAME": "a", "GIT_AUTHOR_EMAIL": "a@example.org", "GIT_COMMITTER_NAME": "a", "GIT_COMMITTER_EMAIL": "a@example.org"}
        for args in (["init", "-q"], ["commit", "-q", "--allow-empty", "--no-gpg-sign", "-m", "x"]):
            subprocess.run(["git", *args], cwd=self.root, env=git, check=True)
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.root, check=True, capture_output=True, text=True).stdout
        self.assertEqual((self.start("true")[2] / "commit").read_text(encoding="utf-8"), head[:8])


if __name__ == "__main__":
    unittest.main()
