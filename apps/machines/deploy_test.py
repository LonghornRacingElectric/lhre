"""deploy.py and install.sh for real, on a computer that is a folder. ssh, sudo and systemctl are small scripts.

install.sh deletes folders of the system. So this runs only in a container or on a runner that GitHub throws
away, and never as root: a fault in the test must not reach a real machine.
"""

import contextlib
import io
import json
import os
import pathlib
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import tomllib
import unittest

if sys.platform != "linux" or os.geteuid() == 0 or not (
        os.path.exists("/.dockerenv") or os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"):
    raise unittest.SkipTest("needs Linux, a container and a user that is not root")

from lhre_machines.cli.fake_agentd import FakeAgentd
from lhre_machines.contract import new_job
from lhre_machines.server import store

APP = pathlib.Path(__file__).parent
PLACE = r"(?<![\w~.}*$])/(?=(?:etc|opt|var|run|usr/local|sys/fs)/)"
FAKES = {
    "ssh": 'echo "ssh $*" >> ROOT/log\n[ ! -e "ROOT/down-$1" ] || exit 255\n'
           'sh -c "$2" > ROOT/answer; code=$?; tee -a ROOT/wire < ROOT/answer; exit $code',
    "sudo": 'echo "sudo $*" >> ROOT/log; env >> ROOT/log\n'
            'while :; do case $1 in -u) shift 2 ;; *=*) export "$1"; shift ;; *) break ;; esac; done\nexec "$@"',
    "systemctl": 'echo "systemctl $*" >> ROOT/log; env >> ROOT/log\n'
                 '[ "$1" != restart ] || [ -e ROOT/silent ] || echo "{}" > ROOT/var/lib/lhre/inbox/status.json',
    "journalctl": '[ ! -e ROOT/danger ] || echo "ERROR DANGER: a runner"',
    "install": 'for one in "$@"; do shift; case $one in -o | -g) skip=1 ;; *) [ -n "$skip" ] || set -- "$@" "$one"; skip= ;; esac; done\n'
               'exec /usr/bin/install "$@"',
    "useradd": 'for name in "$@"; do :; done; touch "ROOT/users/$name"', "userdel": 'rm "ROOT/users/$1"',
    "id": '[ -e "ROOT/users/$1" ]', "chown": ":", "sleep": ":",
}


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = pathlib.Path(folder.name).resolve()
        for name in ("bin", "users", "etc/lhre", "etc/systemd/system", "usr/local/bin", "var/lib", "run/lhre/jobs", "home/lhre-jobs/7", "data"):
            (self.root / name).mkdir(parents=True)
        for name, text in FAKES.items():
            self.write(f"bin/{name}", f"#!/bin/sh\n{text}\n".replace("ROOT", str(self.root))).chmod(0o755)
        self.env = {"PATH": f"{self.root}/bin:{os.environ['PATH']}", "HOME": str(self.root / "home"), "LHRE_SOCKET": str(self.root / "agentd.sock"),
                    "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "x", "GIT_AUTHOR_EMAIL": "x@example.org",
                    "GIT_COMMITTER_NAME": "x", "GIT_COMMITTER_EMAIL": "x@example.org"}
        self.app = self.root / "checkout"
        for name in ("lhre_machines", "deploy"):
            shutil.copytree(APP / name, self.app / name, ignore=shutil.ignore_patterns("__pycache__", "*_test.py", "fonts"))
        for name in ("deploy/install.sh", "deploy/deploy.py", "lhre_machines/server/__main__.py"):
            # Each folder of the system becomes one of this folder.
            file = self.app / name
            text = file.read_text(encoding="utf-8").replace("PYTHONPATH=/opt/lhre/current PYTHONDONT", f"PYTHONPATH={self.app} PYTHONDONT")  # the server has its own
            file.write_text(re.sub(PLACE, f"{self.root}/", text), encoding="utf-8")
            self.assertEqual(re.findall(f"{PLACE}.*", file.read_text(encoding="utf-8").replace(str(self.root), "ROOT")), [])
        self.write("checkout/.gitignore", "__pycache__/\n")
        self.commit("x", ["init", "-q"])
        self.database = self.root / "data/machines.sqlite"
        self.write("etc/lhre/server.toml", f'ingest = "192.0.2.10:8092"\ndatabase = "{self.database}"\n[tokens]\nhil = "token-of-hil"\n')
        store.Store(self.database).close()

    def commit(self, text, *before):
        for words in (*before, ["add", "-A"], ["commit", "-qm", text]):
            subprocess.run(["git", "-C", str(self.app), *words], check=True, env=self.env)

    def write(self, name, text=""):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def read(self, name):
        return (self.root / name).read_text(encoding="utf-8")

    def deploy(self, *words, code=0):
        done = subprocess.run([sys.executable, str(self.app / "deploy/deploy.py"), *words], env=self.env, check=False, text=True,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(done.returncode, code, done.stdout)
        return done.stdout

    def join(self, *words, code=0):
        return self.deploy("blue-hill", "--join", *words, code=code)

    def log(self):
        return self.read("log") if (self.root / "log").exists() else ""

    def tokens(self):
        with contextlib.closing(sqlite3.connect(self.database)) as db:
            return db.execute("SELECT sha256, name, ended_at FROM token").fetchall()


class Join(Folder):
    def test_one_command_adds_a_machine(self):
        role = 'Runs "big" jobs: 5 % of $HOME, \u00e9'
        said = self.join("--role", role, "--threads", "12", "--memory", "16G", "--services", "kafka", "login:PM2*",
                         "--people", "ada@example.org=Ada Park", "SHA256:ab/c+d=Ben Ortiz")
        self.assertIn("The server takes the records of this machine.", said)
        self.assertEqual(tomllib.loads(self.read("etc/lhre/machine.toml")), {
            "name": "blue-hill", "role": role, "takes_jobs": True, "interval": 10, "server": "http://192.0.2.10:8092",
            "services": ["kafka", "login:PM2*"], "caps": {"max_threads": 12, "max_memory": 16 << 30},
            "people": {"ada@example.org": "Ada Park", "SHA256:ab/c+d": "Ben Ortiz"}})
        token = self.read("etc/lhre/token").strip()
        self.assertGreaterEqual(len(token), 43)
        self.assertEqual(self.tokens(), [(store.hash_of(token), "blue-hill", None)])
        # Only its SHA-256 left the machine, and the token is in no output, no command line and no environment.
        for text in (said, self.log(), self.read("wire"), self.read("etc/lhre/machine.toml")):
            self.assertNotIn(token, text)
        self.assertIn(store.hash_of(token), self.log())
        self.assertNotIn("Ada Park", self.log())
        self.assertEqual((self.root / "etc/lhre/token").stat().st_mode & 0o777, 0o640)
        installed = self.root / "opt/lhre/current"
        self.assertTrue((installed / "VERSION").exists() and not (installed / "join").exists())
        self.assertTrue((self.root / "users/lhre-push").exists())

    def test_without_options_it_takes_jobs_and_has_no_caps(self):
        self.join("--role", "Simulation")
        self.assertEqual(tomllib.loads(self.read("etc/lhre/machine.toml")), {
            "name": "blue-hill", "role": "Simulation", "takes_jobs": True, "interval": 10, "server": "http://192.0.2.10:8092"})
        self.assertEqual(json.loads(self.read("var/lib/lhre/last-number")), 0)

    def test_the_second_time_changes_only_the_version(self):
        self.join("--role", "Simulation")
        self.write("var/lib/lhre/last-number", "41")
        files = ("etc/lhre/machine.toml", "etc/lhre/token", "var/lib/lhre/last-number")
        before, tokens = [self.read(name) for name in files], self.tokens()
        self.write("checkout/lhre_machines/new.py", "# new\n")
        self.commit("y")
        self.assertIn("has a config already, and it stays as it is", self.join("--role", "Other", "--threads", "3"))
        self.assertEqual(([self.read(name) for name in files], self.tokens()), (before, tokens))
        self.assertTrue((self.root / "opt/lhre/current/lhre_machines/new.py").exists())
        self.assertNotIn("stays as it is", self.join())

    def test_a_machine_from_before_keeps_its_token_in_the_config_of_the_server(self):
        token = "token-of-hil-with-some-more-letters"
        self.write("etc/lhre/machine.toml", 'name = "hil"\nserver = "http://192.0.2.10:8092"\n')
        self.write("etc/lhre/token", f"{token}\n")
        self.write("etc/lhre/server.toml", self.read("etc/lhre/server.toml").replace("token-of-hil", token))
        self.deploy("hil", "--join")
        self.assertEqual((self.tokens(), self.read("etc/lhre/token")), ([], f"{token}\n"))

    def test_what_is_missing_or_wrong_stops_it_before_the_server_hears_of_it(self):
        self.assertIn("--role", self.join(code=1))
        self.assertEqual((self.tokens(), (self.root / "etc/lhre/machine.toml").exists()), ([], False))
        token = self.read("etc/lhre/token")
        self.write("etc/lhre/machine.toml", 'name = "hil"\n')
        self.assertIn("This computer is hil already.", self.join("--role", "x", code=1))
        self.assertEqual(self.tokens(), [])
        (self.root / "etc/lhre/machine.toml").unlink()
        self.write("log")
        for name, text in (("hil-4", "looks like a job"), ("any", "something else"), ("a;b", "not a name")):
            self.assertIn(text, self.deploy(name, "--join", "--role", "x", code=1))
        for words in (["--role", "a\nb"], ["--people", "ada"], ["--threads", "0"], ["--memory", "much"], ["--remove"], ["--server"]):
            self.join("--role", "x", *words, code=2)
        self.assertEqual(self.log(), "")
        self.join("--role", "Simulation")
        self.assertEqual(self.read("etc/lhre/token"), token)  # from the first time

    def test_a_computer_with_its_old_records_never_counts_back(self):
        self.write("var/lib/lhre/last-number", "41")
        self.join("--role", "Simulation")
        self.assertEqual(self.read("var/lib/lhre/last-number"), "41")

    def test_an_empty_token_is_made_again_and_a_short_one_is_refused(self):
        self.write("etc/lhre/token")
        self.join("--role", "x")
        self.assertGreaterEqual(len(self.read("etc/lhre/token")), 43)
        self.write("etc/lhre/token", "short\n")
        self.assertIn("has no token", self.join(code=1))

    def test_a_server_that_says_no(self):
        for reason in ("down", "no"):
            with self.subTest(reason):
                if reason == "down":
                    self.write("down-telem-server")
                else:
                    (self.root / "down-telem-server").unlink()
                    with contextlib.closing(store.Store(self.database)) as server:
                        server.join("blue-hill", store.hash_of("another"), 5)
                said = self.join("--role", "x", code=1)
                self.assertIn("telem-server did not do its part, so nothing joined", said)
                self.assertFalse((self.root / "etc/lhre/machine.toml").exists() or (self.root / "opt").exists())
        self.assertIn("end blue-hill", said)

    def test_it_says_when_the_server_does_not_answer_or_ci_is_open(self):
        self.write("silent")
        self.write("danger")
        said = self.join("--role", "x", code=1)
        self.assertIn("the server does not answer", said)
        self.assertIn("DANGER: a runner", said)


class Leave(Folder):
    def setUp(self):
        super().setUp()
        self.join("--role", "Simulation")
        self.agentd = FakeAgentd(self.root / "agentd.sock", self.root / "home/lhre-jobs").start()
        self.addCleanup(self.agentd.end)
        self.write("home/lhre-jobs/7/log.txt", "an output")
        units = "etc/systemd/system"
        for name in ("var/lib/lhre/jobs.sqlite", "var/lib/lhre/again/7.json", "run/lhre/jobs/7.json", f"{units}/car.service.d/lhre-machines.conf",
                     f"{units}/box.service.d/lhre-machines.conf", f"{units}/box.service.d/ours.conf"):
            self.write(name)

    def leave(self, code=0):
        script = self.root / "opt/lhre/current/deploy/install.sh"
        done = subprocess.run(["sh", str(script), "leave"], env=self.env, check=False, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(done.returncode, code, done.stdout)
        return done.stdout

    def left(self):
        """Each file that is still there, without what the test itself needs."""
        ours = ("bin", "checkout", "data", "agentd.sock", "log", "wire", "answer")
        files = (path.relative_to(self.root) for path in self.root.rglob("*") if path.is_symlink() or not path.is_dir())
        return sorted(str(file) for file in files if file.parts[0] not in ours)

    def test_nothing_of_the_tool_stays_and_all_of_others_does(self):
        said = self.leave()
        self.assertIn("The server knows that this machine has left.", said)
        self.assertNotIn("does not know", said)
        self.assertEqual(self.left(), ["etc/lhre/server.toml", "etc/systemd/system/box.service.d/ours.conf", "home/lhre-jobs/7/log.txt"])
        for name in ("etc/systemd/system/car.service.d", "opt/lhre", "var/lib/lhre"):
            self.assertFalse((self.root / name).exists(), name)
        self.assertIn("systemctl disable --now lhre-agentd.service", self.log())

    def test_the_site_on_the_same_computer_goes_on(self):
        self.write("etc/systemd/system/lhre-machines-server.service")
        self.leave()
        self.assertTrue((self.root / "opt/lhre/current/lhre_machines/server").is_dir())
        self.assertTrue((self.root / "etc/systemd/system/lhre-machines-server.service").exists())

    def test_it_never_deletes_the_database(self):
        self.write("etc/lhre/server.toml", f'database = "{self.root}/var/lib/lhre/site/machines.sqlite"\n')
        before = self.left()
        self.assertIn("The database of the site is in", self.leave(code=1))
        self.assertEqual(self.left(), before)

    def test_while_a_job_runs_it_removes_nothing(self):
        before = self.left()
        self.agentd.jobs["hil-7"] = new_job(id="hil-7", state="running")
        self.assertIn("These still run: hil-7", self.leave(code=2))
        self.agentd.stop()  # Without agentd, the control groups say it.
        events = self.write("sys/fs/cgroup/lhre.slice/cgroup.events", "populated 1\nfrozen 0\n")
        self.assertIn("Jobs still run here.", self.leave(code=1))
        self.assertEqual([name for name in self.left() if not name.startswith("sys")], before)
        events.write_text("populated 0\nfrozen 0\n", encoding="utf-8")
        self.leave()

    def test_without_the_server_it_leaves_and_says_what_to_type_there(self):
        self.agentd.stop()
        self.assertIn("python3 -P -m lhre_machines.server end blue-hill\n", self.leave())
        self.assertEqual(len(self.left()), 3)

    def test_it_joins_again_with_a_new_token_and_counts_on(self):
        token = self.read("etc/lhre/token").strip()
        self.leave()
        with contextlib.redirect_stderr(io.StringIO()), contextlib.closing(store.Store(self.database)) as server:
            server.end("blue-hill", 5)
            server.writer.execute("INSERT INTO job (id, machine) VALUES ('blue-hill-430', 'blue-hill'), ('blue-hill-9', 'blue-hill')")
        self.join("--role", "Simulation")
        again = self.read("etc/lhre/token").strip()
        self.assertNotEqual(again, token)
        self.assertEqual(set(self.tokens()), {(store.hash_of(token), "blue-hill", 5.0), (store.hash_of(again), "blue-hill", None)})
        self.assertEqual(json.loads(self.read("var/lib/lhre/last-number")), 430)

    def test_remove_still_keeps_the_config_and_the_records(self):
        self.deploy("blue-hill", "--remove")
        self.assertEqual([name for name in self.left() if name.startswith("etc/")],
                         ["etc/lhre/machine.toml", "etc/lhre/server.toml", "etc/lhre/token", "etc/systemd/system/box.service.d/ours.conf"])
        self.assertTrue((self.root / "var/lib/lhre/jobs.sqlite").exists())
        self.assertFalse((self.root / "opt/lhre").exists() or (self.root / "usr/local/bin/lhre").exists())


if __name__ == "__main__":
    unittest.main()
