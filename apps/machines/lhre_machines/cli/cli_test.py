"""Runs the real program: on a "machine" with a fake agentd, and on a "laptop" with a fake ssh."""

import json
import os
import pathlib
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest

from lhre_machines.cli import when
from lhre_machines.cli.fake_agentd import FakeAgentd

PACKAGE = pathlib.Path(__file__).parents[2]
ODD = ["two words", "'single' \"double\"", "$HOME `id` $(id)", "back\\slash \\n", "100% %PATH%", "h\u00e9llo \u2713", "", "a;b|c&d", "*"]
# Each can change what the terminal of another person shows: color, title, link, screen, a line of its own, hidden text.
TRICKS = ["\x1b[31m", "\x1b]0;title\x07", "\x1b]8;;http://x.example\x1b\\", "\x9b2J", "\x1bc", "\x08\x08", "\r", "\x7f",
          "\u202e", "\u2066", "\u200f", "\u2028", "\U000e0041"]
PRINT_ARGS = "import json, sys; print(json.dumps(sys.argv[1:]))"

# As the real one: it joins the words with spaces, and a shell on the machine splits them again.
SSH = """#!/bin/sh
while [ "${1#-}" != "$1" ]; do [ "$1" = -o ] && shift; shift; done
machine=$1; shift
echo "$$ $machine $*" >> ROOT/ssh.log
if [ -e ROOT/down ] || [ "$machine" = nowhere ]; then
  echo "ssh: connect to host $machine port 22: Connection timed out" >&2; exit 255
fi
[ "$machine" = bare ] && { echo "sh: 1: lhre: not found" >&2; exit 127; }
echo "Welcome to $machine"
cd ROOT/machine && exec env -i HOME=ROOT/machine PATH=ROOT/bin:/usr/bin:/bin LHRE_SOCKET=ROOT/agentd.sock sh -c "exec $*"
"""


@unittest.skipUnless(hasattr(socket, "AF_UNIX"), "the socket of agentd is a Unix socket")
class Program(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = pathlib.Path(folder.name).resolve()
        for name in ("machine", "laptop", "bin"):
            (self.root / name).mkdir()
        self.script("bin/lhre", f'#!/bin/sh\nPYTHONPATH={PACKAGE} exec {sys.executable} -m lhre_machines.cli "$@"\n')
        self.script("bin/ssh", SSH.replace("ROOT", str(self.root)))
        self.agentd = FakeAgentd(self.root / "agentd.sock", self.root / "machine" / "lhre-jobs").start()
        self.addCleanup(self.agentd.end)

    def script(self, name, text):
        (self.root / name).write_text(text, encoding="utf-8")
        (self.root / name).chmod(0o755)

    def start(self, where, *words, **env):
        home = self.root / where
        env = {"HOME": str(home), "PATH": f"{self.root}/bin:/usr/bin:/bin",
               "LHRE_SOCKET": str(self.root / "agentd.sock") if where == "machine" else "", **env}
        process = subprocess.Popen([str(self.root / "bin/lhre"), *words], cwd=home, env=env, encoding="utf-8",
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(process.kill)  # a test that fails leaves it running
        return process

    def lhre(self, where, *words, code=0, **env):
        """What the command prints, also its errors. Its exit code must be `code`."""
        process = self.start(where, *words, **env)
        out, err = process.communicate(timeout=60)
        self.assertEqual(process.returncode, code, out + err)
        return out + err

    def call(self, op):
        return [call for call in self.agentd.calls if call["op"] == op][-1]

    def refused(self, where, *words, **env):
        """The error of a command that must not change anything."""
        before = len(self.agentd.calls)
        said = self.lhre(where, *words, code=2, **env)
        self.assertEqual([call for call in self.agentd.calls[before:] if call["op"] not in ("status", "get")], [])
        return said


class Run(Program):
    def test_each_word_arrives_as_it_was_typed(self):
        for where, on in [("machine", []), ("laptop", ["--on", "hil"])]:
            with self.subTest(where):
                self.lhre(where, "run", *on, "-m", ODD[1], "--wait", "--", sys.executable, "-c", PRINT_ARGS, *ODD)
                job = list(self.agentd.jobs.values())[-1]
                self.assertEqual(json.loads((pathlib.Path(job["out"]) / "log").read_text(encoding="utf-8")), ODD)
                self.assertEqual(job["title"], ODD[1])

    def test_at_most_four_lines_say_what_a_filer_needs(self):
        self.agentd.status["machines"][0]["sample"]["cpu"]["by_owner"]["unfiled"] = 24
        said = self.lhre("laptop", "run", "--on", "hil", "-m", "Crash cases, #577", "-c", "8", "--agent", "tire",
                        "--for", "Ben Ortiz", "--", "sleep", "1", CLAUDECODE="1").splitlines()
        self.assertEqual(len(said), 4)
        self.assertIn("hil-430 runs now. For Ben Ortiz (Claude Code, tire).", said[0])
        self.assertIn("sleep 1", said[1])
        self.assertIn("8 threads", said[1])
        self.assertIn(self.agentd.jobs["hil-430"]["out"], said[2])
        self.assertTrue(said[2].endswith("lhre wait hil-430"))
        self.assertIn("nobody filed uses 24 of 48 threads", said[3])

    def test_a_warning_of_agentd_reaches_the_person(self):
        self.agentd.warning = "The disk of the log is full."
        for where, on in [("machine", []), ("laptop", ["--on", "hil"])]:
            with self.subTest(where):
                said = self.lhre(where, "run", *on, "-m", "x", "--json", "--", "true")
                self.assertIn("The disk of the log is full.", said)

    def test_light_work_that_nobody_filed_gives_no_warning(self):
        self.agentd.status["machines"][0]["sample"]["cpu"]["by_owner"]["unfiled"] = 4
        self.assertNotIn("nobody filed", self.lhre("machine", "run", "-m", "x", "--", "true"))

    def test_a_job_that_waits_says_for_what(self):
        self.lhre("machine", "run", "-m", "big", "-c", "40", "--", "sleep", "60")
        said = self.lhre("machine", "run", "-m", "next", "-c", "20", "--", "true")
        self.assertIn("hil-431 waits: needs 20 threads, 8 are free.", said)

    def test_a_job_that_does_not_start_does_not_look_started(self):
        for state, reason, text, code in [
            ("failed", "systemd did not start it: x", "hil-430 failed: systemd did not start it: x.", 1),
            ("paused", "Dee Ito has hil", "hil-431 is paused: Dee Ito has hil.", 0),
        ]:
            with self.subTest(state):
                self.agentd.at_start = {"state": state, "reason": reason, "ended_at": 5 if state == "failed" else None}
                said = self.lhre("laptop", "run", "--on", "hil", "-m", "x", "--", "true", code=code)
                self.assertIn(text, said)
                self.assertNotIn("runs now", said)

    def test_what_the_flags_ask_for_reaches_the_queue(self):
        self.lhre("machine", "run", "-m", "  Two \n lines #5 ", "--ref", "#7", "--ref", "5", "-c", "6", "--mem", "16G",
                 "--gpu", "--spare", "--personal", "--ends", "+3h", "--stop-at-end", "--after", "hil-9", "--now",
                 "--why", "demo", "--production", "--agent", "ekf", "-C", "~", "--", "true",
                 MARK="from the shell", GEMINI_CLI="1")
        call = self.call("submit")
        args = call["args"]
        self.assertEqual(call["why"], "demo")
        self.assertEqual(args["title"], "Two lines #5")
        self.assertEqual(args["refs"], ["#7", "#5"])
        self.assertEqual(args["needs"], {"threads": 6, "memory": 16 << 30, "gpu": True, "exclusive": False, "spare": True})
        names = ("personal", "now", "production", "stop_at_end", "after", "agent", "tool")
        self.assertEqual([args[name] for name in names], [True, True, True, True, ["hil-9"], "ekf", "Gemini CLI"])
        self.assertEqual(args["cwd"], str(self.root / "machine"))
        self.assertEqual(args["env"]["MARK"], "from the shell")
        self.assertEqual(args["end"]["kind"], "declared")
        self.assertAlmostEqual(args["end"]["low"], time.time() + 3 * 3600, delta=60)

    def test_without_flags_the_machine_decides(self):
        self.lhre("machine", "run", "-m", "x", "--", "true")
        call = self.call("submit")
        self.assertEqual(call["args"]["needs"],
                         {"threads": None, "memory": None, "gpu": False, "exclusive": False, "spare": False})
        self.assertEqual([call["args"]["end"], call["args"]["agent"], call["args"]["tool"], call["person"], call["why"]], [None] * 5)
        self.assertEqual([call["args"][name] for name in ("personal", "now", "production", "stop_at_end")], [False] * 4)

    def test_json_is_the_record_of_the_job(self):
        for where, on in [("machine", []), ("laptop", ["--on", "hil"])]:
            job = json.loads(self.lhre(where, "run", "--json", *on, "-m", "x", "--", "true"))
            self.assertEqual((job["title"], job["machine"], job["person"]), ("x", "hil", "Ada Park"))
            self.assertNotIn("log_tail", job)
        job = json.loads(self.lhre("machine", "run", "--json", "--wait", "-m", "x", "--", "sh", "-c", "exit 3", code=3))
        self.assertEqual((job["state"], job["exit_code"]), ("failed", 3))

    def test_it_returns_while_the_job_runs(self):
        self.lhre("laptop", "run", "--on", "hil", "-m", "x", "--", "sleep", "60")
        self.assertEqual(self.agentd.jobs["hil-430"]["state"], "running")


class Any(Program):
    def setUp(self):
        super().setUp()
        self.machines = {machine["name"]: machine for machine in self.agentd.status["machines"]}
        self.machines["jet-sone"]["only_by_name"] = False

    def called(self):
        """The machine of each call over ssh."""
        return [line.split()[1] for line in (self.root / "ssh.log").read_text(encoding="utf-8").splitlines()]

    def test_it_files_on_the_machine_where_the_job_starts_first(self):
        said = self.lhre("laptop", "run", "--on", "any", "-m", "x", "-c", "4", "--", "echo", "any")
        self.assertIn("lhre takes hil: it has 48 threads free, the most of all machines.\n", said)
        self.assertEqual(self.called(), ["hil"] * 3)
        self.assertEqual(self.agentd.jobs["hil-430"]["command"], "echo any")
        self.lhre("machine", "run", "-m", "x", "-c", "44", "--", "sleep", "60")
        job = json.loads(self.lhre("laptop", "run", "--on=any", "--json", "-m", "x", "-c", "6", "--", "true").split("\n")[0])
        self.assertEqual((job["title"], self.called()[-3:]), ("x", ["hil", "hil", "jet-sone"]))

    def test_an_error_has_the_name_of_the_machine(self):
        (self.root / "laptop/job.sh").write_text("true\n", encoding="utf-8")
        said = self.refused("laptop", "run", "--on", "any", "-m", "x", "--", "bash", "job.sh")
        self.assertIn("Type: lhre run --on hil -m x --send job.sh -- bash job.sh", said)

    def test_a_refusal_says_what_each_machine_lacks(self):
        said = self.refused("laptop", "run", "--on", "any", "-m", "x", "-c", "49", "--", "true")
        for text in ("hil has only 48 threads", "jet-sone has only 12 threads", "telem-server takes only jobs with --production",
                     "beam-machine belongs to the person who sits there", "red-mesa has an older tool", "lhre free"):
            self.assertIn(text, said)
        self.assertNotIn("bevo-old", said)

    def test_the_next_machine_answers_when_one_is_down(self):
        ssh = (self.root / "bin/ssh").read_text(encoding="utf-8")
        self.script("bin/ssh", ssh.replace('"$machine" = nowhere', '"$machine" = hil'))
        self.machines["hil"]["online"] = False
        self.lhre("laptop", "run", "--on", "any", "-m", "x", "-c", "4", "--", "true")
        self.assertEqual(self.called(), ["hil", "telem-server", "telem-server", "jet-sone"])
        (self.root / "down").touch()
        self.assertIn("No ssh connection to telem-server", self.lhre("laptop", "run", "--on", "any", "-m", "x", "--", "true", code=255))

    def test_a_machine_reaches_no_other_one(self):
        self.assertIn("only on your own computer", self.refused("machine", "run", "--on", "any", "-m", "x", "--", "true"))


class Leave(Program):
    SUDO = """#!/bin/sh
echo "$*" >> ROOT/sudo.log
[ "$1" = -n ] && exit CODE
echo "Removed."
exit END
"""

    def setUp(self):
        super().setUp()
        self.sudo()

    def sudo(self, code=0, end=0):
        self.script("bin/sudo", self.SUDO.replace("ROOT", str(self.root)).replace("CODE", str(code)).replace("END", str(end)))

    def asked(self):
        log = self.root / "sudo.log"
        return log.read_text(encoding="utf-8").splitlines() if log.exists() else []

    def test_it_waits_for_the_jobs_and_then_removes_the_tool(self):
        for where in ("machine", "laptop"):
            with self.subTest(where):
                self.lhre("machine", "open", "hil", "--why", "x")
                (self.root / "sudo.log").unlink(missing_ok=True)
                self.lhre("machine", "run", "-m", "The last one", "--", "sleep", "60")
                job = list(self.agentd.jobs)[-1]
                process = self.start(where, "leave", "hil", "--why", "back to its owner")
                while self.agentd.calls[-1]["op"] != "wait":
                    self.assertIsNone(process.poll())
                    time.sleep(0.05)
                self.assertEqual(self.asked(), ["-n true"])  # It looks at sudo first, and not in some hours.
                self.agentd.finish(job)
                out, err = process.communicate(timeout=60)
                self.assertEqual((process.returncode, err), (0, ""))
                self.assertIn("The last one", out)
                self.assertTrue(out.endswith("Removed.\n"))
                self.assertEqual(self.asked(), ["-n true", "sh /opt/lhre/current/deploy/install.sh leave"])
                call = self.call("leave")
                self.assertEqual((call["args"], call["why"]), ({"now": False}, "back to its owner"))

    def test_now_stops_the_jobs(self):
        self.lhre("machine", "run", "-m", "x", "--", "sleep", "60")
        self.assertIn("Removed.", self.lhre("machine", "leave", "--now", "--why", "x"))
        self.assertEqual((self.call("leave")["args"], self.agentd.jobs["hil-430"]["state"]), ({"now": True}, "stopped"))

    def test_without_sudo_nothing_happens(self):
        self.sudo(code=1)
        self.assertIn("in a terminal on the machine itself", self.refused("laptop", "leave", "hil", "--why", "x"))
        self.assertEqual(self.asked(), ["-n true"])

    def test_somebody_opens_it_again(self):
        self.lhre("machine", "run", "-m", "x", "--", "sleep", "60")
        process = self.start("machine", "leave", "--why", "x")
        while self.agentd.calls[-1]["op"] != "wait":
            time.sleep(0.05)
        self.lhre("machine", "open", "hil", "--for", "Ben Ortiz", "--why", "we need it")
        self.agentd.finish("hil-430")
        out, err = process.communicate(timeout=60)
        self.assertEqual(process.returncode, 2)
        self.assertIn("hil does not leave any more. It is open. Ben Ortiz: we need it", err)
        self.assertEqual(self.asked(), ["-n true"])

    def test_when_the_tool_is_not_removed(self):
        self.sudo(end=1)
        self.assertIn("lhre is not removed: Removed.", self.lhre("machine", "leave", "--why", "x", code=2))

    def test_it_never_guesses_which_machine(self):
        said = self.refused("laptop", "leave", "--why", "x")
        self.assertIn("Type: lhre leave MACHINE --why x", said)
        self.assertNotIn("hil", said)
        self.assertIn("lhre leave hil --why TEXT", self.refused("laptop", "leave", "hil"))
        self.lhre("laptop", "leave", "jet-sone", "--why", "x", code=0)
        self.assertEqual((self.root / "ssh.log").read_text(encoding="utf-8").split()[1], "jet-sone")

    def test_the_last_word_to_the_server(self):
        self.lhre("machine", "close", "hil", "--until", "never", "--why", "x")
        self.agentd.told = 1
        self.assertEqual(self.lhre("machine", "_left"), "The server knows that this machine has left.\n")
        self.lhre("machine", "run", "-m", "x", "--", "sleep", "60")
        self.assertIn("These still run: hil-430", self.lhre("machine", "_left", code=2))
        self.agentd.stop()
        self.assertIn("does not answer", self.lhre("machine", "_left", code=255))


class Mistakes(Program):
    def test_the_error_shows_the_correct_command(self):
        for typed, fix in [
            (["run", "--", "bash", "x y.sh"], "lhre run -m 'WHY, #ISSUE' -- bash 'x y.sh'"),
            (["run", "-m", "why", "bash", "x.sh", "-c", "4"], "lhre run -m why -- bash x.sh -c 4"),
            (["run", "-m", "two", "words", "-c", "4", "--", "true"], "lhre run -m 'two words' -c 4 -- true"),
            (["run", "-m", "x", "--ends", "Jan", "4", "18:00", "--", "true"], "lhre run -m x --ends 'Jan 4 18:00' -- true"),
            (["run", "-m", "x", "--personal", "--", "true"], "lhre run -m x --personal --ends +3h -- true"),
            (["run", "-m", "x", "--exclusive", "--", "true"], "lhre run -m x --exclusive --ends +3h -- true"),
            (["run", "-m", "x", "--ends", "never", "--", "true"], "lhre run -m x --ends never --why TEXT -- true"),
            (["run", "-m", "x", "--now", "--", "true"], "lhre run -m x --now --why TEXT -- true"),
            (["run", "-m", "x"], "lhre run -m x -- COMMAND"),
            (["run", "-m", "x", "--", "sh -c true"], "lhre run -m x -- sh -c true"),
            (["stop", "hil-430"], "lhre stop hil-430 --why TEXT"),
            (["pause", "hil-430"], "lhre pause hil-430 --why TEXT"),
            (["resume", "hil"], "lhre resume hil --why TEXT"),
            (["open", "hil"], "lhre open hil --why TEXT"),
            (["close", "hil"], "lhre close hil --why TEXT --until +3h"),
            (["reserve", "hil", "--why", "x"], "lhre reserve hil --why x --until +3h"),
            (["adopt", "-m", "x"], "lhre adopt -m x --pid N"),
            (["stop", "hil-430", "--why", "wrong", "branch"], "lhre stop hil-430 --why 'wrong branch'"),
            (["end", "hil-430"], "lhre end hil-430 --ends +3h"),
            (["leave"], "lhre leave --why TEXT"),
        ]:
            with self.subTest(typed):
                self.assertIn(f"Type: {fix}\n", self.refused("machine", *typed))

    def test_a_laptop_must_name_the_machine(self):
        self.assertIn("Type: lhre run --on hil -m x -- true\n", self.refused("laptop", "run", "-m", "x", "--", "true"))

    def test_quotes_that_plain_ssh_removed(self):
        ssh = {"SSH_CONNECTION": "1 2 3 4"}
        self.assertIn('Type: ssh MACHINE "lhre run -m \'two words\' -- true"',
                      self.refused("machine", "run", "-m", "two", "words", "--", "true", **ssh))
        for lost in (["bash", "-c", "echo", "a b"], ["bash", "-lc", "cd", "/x"], ["sh", "-e", "-c", "true", "x"], ["bash", "-c"]):
            with self.subTest(lost):
                self.assertIn("quotes of your command were lost", self.refused("machine", "run", "-m", "x", "--", *lost, **ssh))
        self.lhre("machine", "run", "-m", "x", "--", "bash", "-c", "echo $1", "_", "a")
        self.lhre("machine", "run", "-m", "x", "--", "bash", "-c", "echo a b")

    def test_a_script_that_is_only_on_the_laptop(self):
        (self.root / "laptop/job.sh").write_text("true\n", encoding="utf-8")
        said = self.refused("laptop", "run", "--on", "hil", "-m", "x", "--", "bash", "job.sh")
        self.assertIn("Type: lhre run --on hil -m x --send job.sh -- bash job.sh", said)
        (self.root / "machine/job.sh").write_text("true\n", encoding="utf-8")
        self.lhre("laptop", "run", "--on", "hil", "-m", "x", "--", "bash", "job.sh")

    def test_what_would_fail_at_once_is_refused(self):
        self.assertIn('no command "cd"', self.refused("machine", "run", "-m", "x", "--", "cd", "/x"))
        self.assertIn('no command "./no.sh"', self.refused("machine", "run", "-m", "x", "--", "./no.sh"))
        (self.root / "machine/.local/bin").mkdir(parents=True)
        self.script("machine/.local/bin/uv", "#!/bin/sh\n")
        self.lhre("laptop", "run", "--on", "hil", "-m", "x", "--", "uv")
        self.assertIn("no folder", self.refused("machine", "run", "-m", "x", "-C", "/not/here", "--", "true"))
        self.assertIn("19:60", self.refused("machine", "run", "-m", "x", "--ends", "19:60", "--", "true"))

    def test_flags_of_other_tools(self):
        self.assertIn("Use --ends +1h", self.refused("machine", "run", "-m", "x", "-t", "1h", "--", "true"))
        self.assertIn("Use --why TEXT", self.refused("machine", "stop", "hil-430", "--reason", "x"))

    def test_end_does_not_stop_a_job(self):
        self.assertIn("lhre stop hil-430 --why TEXT", self.refused("machine", "end", "hil-430"))

    def test_an_error_of_agentd_reaches_the_person(self):
        said = self.lhre("laptop", "show", "hil-9", code=2)
        self.assertIn("lhre: There is no job hil-9.\nlhre jobs shows the jobs.", said)
        self.assertEqual(json.loads(self.lhre("machine", "show", "--json", "hil-9", code=2))["error"], "There is no job hil-9.")

    def test_no_agentd(self):
        self.agentd.stop()
        said = self.lhre("laptop", "run", "--on", "hil", "-m", "x", "--", "true", code=255)
        self.assertIn("lhre-agentd does not answer", said)


class Person(Program):
    def test_the_first_of_flag_saved_name_and_login(self):
        self.lhre("laptop", "run", "--on", "hil", "-m", "x", "--", "true")
        self.assertIsNone(self.call("submit")["person"])
        self.assertIn("Ben Ortiz", self.lhre("laptop", "me", "Ben Ortiz"))
        self.lhre("laptop", "run", "--on", "hil", "-m", "x", "--", "true")
        self.assertEqual(self.call("submit")["person"], "Ben Ortiz")
        self.lhre("laptop", "run", "--on", "hil", "-m", "x", "--for", "Dee Ito", "--", "true")
        self.assertEqual(self.call("submit")["person"], "Dee Ito")
        self.assertEqual(json.loads(self.lhre("laptop", "me", "--json")), {"person": "Ben Ortiz"})

    def test_a_shared_machine_saves_no_name(self):
        self.assertIn("--for NAME", self.refused("machine", "me", "Ben Ortiz"))
        self.assertEqual(list((self.root / "machine").rglob("me")), [])

    def test_the_tool_that_calls(self):
        for env, tool in [({"CLAUDECODE": "1"}, "Claude Code"), ({"CLAUDECODE": "1", "CODEX_THREAD_ID": "x"}, "Codex"), ({}, None)]:
            self.lhre("laptop", "run", "--on", "hil", "-m", "x", "--", "true", **env)
            self.assertEqual(self.call("submit")["args"]["tool"], tool)


class Send(Program):
    def test_files_go_to_one_new_folder_and_the_job_runs_there(self):
        (self.root / "laptop/sub").mkdir()
        (self.root / "laptop/sub/job.sh").write_bytes(b"\xef\xbb\xbf#!/bin/bash\r\necho \"ok $(wc -c < data.bin)\"\r\n")
        (self.root / "laptop/data.bin").write_bytes(b"\r\n\x00\r\n")
        said = self.lhre("laptop", "run", "--on", "hil", "-m", "x", "--wait", "--send", "sub/job.sh", "data.bin", "--", "./job.sh")
        self.assertIn("Changed the Windows line endings of job.sh.", said)
        job = self.agentd.jobs["hil-430"]
        self.assertEqual((pathlib.Path(job["out"]) / "log").read_text(encoding="utf-8"), "ok 5\n")
        self.assertEqual(pathlib.Path(job["folder"]).parent, self.root / "machine/lhre-jobs/sent")
        self.assertEqual(sorted(file.name for file in pathlib.Path(job["folder"]).iterdir()), ["data.bin", "job.sh"])

    def test_a_file_that_is_there_is_replaced_only_on_request(self):
        target = self.root / "machine/work"
        target.mkdir()
        send = ["run", "--on", "hil", "-m", "x", "-C", "~/work", "--send", "job.sh", "new.sh"]
        (self.root / "laptop/job.sh").write_bytes(b"true new\r\n")
        (self.root / "laptop/new.sh").write_text("true\n", encoding="utf-8")
        (target / "job.sh").write_text("old\n", encoding="utf-8")
        (target / "job.sh").chmod(0o600)
        said = self.refused("laptop", *send, "--", "bash", "job.sh")
        self.assertIn(f"{target} has another job.sh.", said)
        self.assertIn("Type: lhre run --on hil -m x -C '~/work' --send job.sh new.sh --overwrite -- bash job.sh", said)
        self.assertEqual([file.name for file in target.iterdir()], ["job.sh"])  # nothing was written
        self.assertEqual((target / "job.sh").read_text(encoding="utf-8"), "old\n")
        with open(target / "job.sh", encoding="utf-8") as running:
            self.lhre("laptop", *send, "--overwrite", "--", "bash", "job.sh")
            self.assertEqual(running.read(), "old\n")  # bash reads a script while it runs
        self.assertEqual((target / "job.sh").read_bytes(), b"true new\n")
        self.assertEqual((target / "job.sh").stat().st_mode & 0o777, 0o600)  # a private file stays private
        self.assertEqual(sorted(file.name for file in target.iterdir()), ["job.sh", "new.sh"])
        self.lhre("laptop", *send, "--", "bash", "job.sh")  # the same content again is fine

    def test_a_place_that_takes_no_file(self):
        (self.root / "machine/work/job.sh").mkdir(parents=True)
        (self.root / "laptop/job.sh").write_text("true\n", encoding="utf-8")
        for more, text in [([], "has another job.sh"), (["--overwrite"], "cannot write")]:
            with self.subTest(more):
                self.assertIn(text, self.refused("laptop", "run", "--on", "hil", "-m", "x", "-C", "~/work", "--send", "job.sh",
                                                 *more, "--", "true"))
                self.assertEqual([file.name for file in (self.root / "machine/work").iterdir()], ["job.sh"])

    def test_what_cannot_be_sent(self):
        (self.root / "laptop/a").mkdir()
        (self.root / "laptop/job.sh").write_text("", encoding="utf-8")
        (self.root / "laptop/a/job.sh").write_text("", encoding="utf-8")
        for files, text in [(["a"], "is a folder"), (["nothing.sh"], "cannot read"), (["job.sh", "a/job.sh"], "same name")]:
            with self.subTest(files):
                self.assertIn(text, self.refused("laptop", "run", "--on", "hil", "-m", "x", "--send", *files, "--", "true"))


class Wait(Program):
    def job(self, *command):
        self.lhre("machine", "run", "-m", "x", "-c", "1", "--", *(command or ["sleep", "60"]))
        return list(self.agentd.jobs)[-1]

    def until_it_waits(self, process):
        while self.agentd.calls[-1]["op"] != "wait":
            self.assertIsNone(process.poll())
            time.sleep(0.05)

    def end(self, process):
        out, err = process.communicate(timeout=60)
        return process.returncode, out, err

    def test_the_exit_code_of_the_job(self):
        for code in (0, 3, 124, 255):
            with self.subTest(code):
                job = self.job("sh", "-c", f"exit {code}")
                for where in ("machine", "laptop"):
                    self.assertIn(f"{job} {'failed' if code else 'finished'}", self.lhre(where, "wait", job, code=code))

    def test_it_is_not_0_when_something_went_wrong(self):
        units = {"total": 20, "done": 20, "failed": 1, "parallel": 8, "items": [
            {"name": "good", "exit_code": 0}, {"name": "lite ekf_kill", "exit_code": 7}]}
        for fields, code, text in [
            ({"units": units}, 1, "20 of 20 runs done, 1 failed"),
            ({"units": units}, 1, "lite ekf_kill (exit 7). So lhre exits with 1. The job itself had 0."),
            ({"state": "stopped", "exit_code": None, "reason": "stopped by Ben Ortiz: demo"}, 1, ", by Ben Ortiz: demo."),
            ({"state": "failed", "reason": "step scoring exited 125"}, 1, "step scoring exited 125"),
            ({"state": "lost", "exit_code": None, "reason": "the machine restarted"}, 1, "the machine restarted"),
            ({"notes": ["disturbed"]}, 0, "Do not trust its timing"),
            ({"result": "81 of 81 rows pass"}, 0, "81 of 81 rows pass"),
        ]:
            with self.subTest(fields):
                job = self.job()
                self.agentd.finish(job, **fields)
                self.assertIn(text, self.lhre("machine", "wait", job, code=code))

    def test_after_the_time_it_says_how_far_the_job_is(self):
        job = self.job()
        self.agentd.jobs[job]["units"] = {"total": 20, "done": 8, "failed": 1, "parallel": 8, "items": []}
        for where in ("machine", "laptop"):
            with self.subTest(where):
                start = time.monotonic()
                said = self.lhre(where, "wait", job, "--for", "1s", code=124)
                self.assertGreaterEqual(time.monotonic() - start, 1)
                self.assertEqual(len(said.splitlines()), 1)
                self.assertIn(f"{job} is not done: running, 8 of 20 runs done, 1 failed", said)

    def test_a_restart_of_agentd_does_not_end_it(self):
        job = self.job()
        process = self.start("machine", "wait", job)
        self.until_it_waits(process)
        self.agentd.stop()
        time.sleep(1.5)
        self.agentd.start()
        self.agentd.finish(job, state="failed", exit_code=5)
        code, out, err = self.end(process)
        self.assertEqual((code, err), (5, ""))
        self.assertTrue(out.startswith(f"{job} failed"), out)

    def test_a_connection_that_breaks_does_not_end_it(self):
        job = self.job()
        for command in (["wait", job], ["run", "--on", "hil", "--wait", "-m", "x", "-c", "1", "--", "sleep", "60"]):
            with self.subTest(command[0]):
                self.lhre("machine", "jobs")  # so that the last call is not a wait
                process = self.start("laptop", *command)
                self.until_it_waits(process)
                (self.root / "down").touch()
                calls = (self.root / "ssh.log").read_text(encoding="utf-8").splitlines()
                os.kill(int(calls[-1].split()[0]), signal.SIGKILL)
                while (self.root / "ssh.log").read_text(encoding="utf-8").splitlines() == calls:
                    time.sleep(0.05)  # until the laptop tries again
                filed = len(self.agentd.jobs)
                (self.root / "down").unlink()
                self.agentd.finish(list(self.agentd.jobs)[-1], state="failed", exit_code=255)
                code, out, err = self.end(process)
                self.assertEqual((code, err), (255, ""))
                self.assertEqual(out.count(" failed"), 1)
                self.assertEqual(len(self.agentd.jobs), filed)  # not filed a second time

    def test_a_job_is_not_filed_twice_when_the_answer_gets_lost(self):
        ssh = (self.root / "bin/ssh").read_text(encoding="utf-8")
        self.script("bin/ssh", ssh.replace("cd ", "echo '{\"hello\": 1}'; exit 255\ncd "))
        for more in ([], ["--wait"]):
            (self.root / "ssh.log").unlink(missing_ok=True)
            said = self.lhre("laptop", "run", "--on", "hil", *more, "-m", "x", "--", "true", code=255)
            self.assertIn("lhre jobs --all --on hil", said)
            self.assertEqual(len((self.root / "ssh.log").read_text(encoding="utf-8").splitlines()), 1)

    def test_no_contact_is_not_the_end_of_a_job(self):
        said = self.lhre("laptop", "wait", "nowhere-5", code=255)
        self.assertIn("No ssh connection to nowhere: ssh: connect to host nowhere port 22: Connection timed out", said)
        self.assertIn("bare has no lhre command", self.lhre("laptop", "wait", "bare-5", code=255))


class Log(Program):
    def test_the_last_lines_or_all(self):
        self.lhre("machine", "run", "-m", "x", "--wait", "--", "seq", "50000")
        lines = [str(number) for number in range(1, 50001)]
        for where in ("machine", "laptop"):
            self.assertEqual(self.lhre(where, "log", "hil-430").split(), lines[-40:])
        self.assertEqual(self.lhre("machine", "log", "hil-430", "-n", "3").split(), lines[-3:])
        self.assertEqual(self.lhre("laptop", "log", "hil-430", "-n", "0").split(), lines)

    def test_a_large_log_is_read_from_its_end(self):
        self.lhre("machine", "run", "-m", "x", "--wait", "--", "true")
        with open(pathlib.Path(self.agentd.jobs["hil-430"]["out"]) / "log", "w", encoding="utf-8") as log:
            log.writelines(f"line {number}\n" for number in range(300_000))  # 3.5 MB
        for lines, most in [(40, 2**16), (20_000, 2**20)]:
            before = len(self.agentd.calls)
            self.assertEqual(self.lhre("machine", "log", "hil-430", "-n", str(lines)).splitlines(),
                             [f"line {number}" for number in range(300_000 - lines, 300_000)])
            offsets = [call["args"]["offset"] for call in self.agentd.calls[before:] if call["op"] == "log"]
            read = [offset for offset in offsets if offset != -1]
            self.assertTrue(read and all(-most <= offset < 0 or offset >= 3_488_890 - most for offset in read), offsets)
        said = self.lhre("laptop", "log", "hil-430", "-n", "250000")
        self.assertIn("only the last 1 MB of the log. -n 0 shows all", said)
        self.assertIn("line 299999\n", said)
        self.assertEqual(len(self.lhre("laptop", "log", "hil-430", "-n", "0").splitlines()), 300_000)
        self.assertEqual(len(json.loads(self.lhre("machine", "log", "hil-430", "-n", "0", "--json"))["text"].splitlines()), 300_000)

    def test_all_of_a_log_ends_while_the_job_prints(self):
        self.lhre("machine", "run", "-m", "x", "--wait", "--", "echo", "one")
        self.agentd.grows = 10**6
        self.assertTrue(self.lhre("machine", "log", "hil-430", "-n", "0").startswith("one\nmore\n"))

    def test_follow_gives_all_that_a_job_printed_last(self):
        self.lhre("machine", "run", "-m", "x", "--wait", "--", "echo", "one")
        self.agentd.grows = 3
        self.assertEqual(self.lhre("machine", "log", "-f", "-n", "2", "hil-430"), "one\nmore\nmore\nmore\n")

    def test_follow_prints_what_comes_and_stops_at_the_end(self):
        self.lhre("machine", "run", "-m", "x", "--", "sh", "-c", "echo one; sleep 2; echo two")
        self.assertEqual(self.lhre("laptop", "log", "-f", "hil-430").split(), ["one", "two"])


class Changes(Program):
    def setUp(self):
        super().setUp()
        self.lhre("machine", "run", "-m", "x", "--", "sleep", "60")

    def test_stop_pause_and_resume_carry_the_name_and_the_reason(self):
        for where, command, text in [
            ("machine", "pause", "hil-430 is frozen"), ("laptop", "resume", "hil-430 goes on"),
            ("laptop", "stop", "hil-430 stopped after"),
        ]:
            with self.subTest(command):
                said = self.lhre(where, command, "hil-430", "--for", "Ben Ortiz", "--why", "timing run first")
                self.assertIn(text, said)
                call = self.call(command)
                self.assertEqual((call["args"], call["person"], call["why"]),
                                 ({"id": "hil-430"}, "Ben Ortiz", "timing run first"))

    def test_end_changes_the_end(self):
        said = self.lhre("machine", "end", "hil-430", "--ends", "~+3h", "--stop-at-end")
        self.assertIn("hil-430 ends about", said)
        args = self.call("set_end")["args"]
        self.assertEqual((args["end"]["kind"], args["stop_at_end"]), ("approximate", True))
        self.assertIn("Say why with --why", self.lhre("machine", "end", "hil-430", "--ends", "+3h", "--for", "Ben Ortiz", code=2))

    def test_marks(self):
        for command, state, kind in [
            (["close", "red-mesa", "--until", "never"], "closed", "indefinite"),
            (["reserve", "hil", "--until", "+3h"], "reserved", "declared"),
            (["reserve", "red-mesa", "--exclusive", "--ends", "~+3h"], "exclusive", "approximate"),
            (["open", "hil"], "open", None),
            (["pause", "hil"], "paused", None),
            (["resume", "hil"], "open", None),
        ]:
            with self.subTest(command):
                mark = json.loads(self.lhre("laptop", *command, "--json", "-m", "showcase"))
                self.assertEqual((mark["machine"], mark["state"], mark["reason"], mark["until_kind"]),
                                 (command[1], state, "showcase", kind))
                self.assertEqual(mark["until_at"] is None, kind in (None, "indefinite"))

    def test_adopt(self):
        said = self.lhre("machine", "adopt", "--pid", "7660", "-m", "sweep", "--spare")
        self.assertIn("hil-431", said)
        args = self.call("adopt")["args"]
        self.assertEqual((args["pid"], args["container"], args["needs"]["spare"]), (7660, None, True))


    def test_a_shell_runs_as_the_job(self):
        self.script("bin/myshell", '#!/bin/sh\necho "$LHRE_JOB_ID $LHRE_OUT $PATH"; exit 4\n')
        said = self.lhre("machine", "shell", "-m", "gdb", code=4, SHELL=str(self.root / "bin/myshell"))
        self.assertIn(f"hil-431 {self.agentd.jobs['hil-431']['out']} /opt/lhre-bin:", said)


class Look(Program):
    def test_free_has_one_line_for_each_machine(self):
        now = int(time.time())
        hil = self.agentd.status["machines"][0]
        hil["free"] = {"low": now + 7200, "high": now + 7200, "text": "then hil-431"}
        self.lhre("machine", "run", "-m", "x", "-c", "34", "--agent", "dds", "--", "sleep", "60")
        for where in ("machine", "laptop"):
            lines = {line.split()[0]: line for line in self.lhre(where, "free").splitlines()}
            # 48 threads, 39.5 busy. 56 GB, 32 used. 1676 GB, 476 used.
            for text in ("open", "up to 14 threads", "8 of 48", "24 GB", "41%", "1.2 TB", when.clock(now + 7200), "then hil-431",
                         "hil-430 Ada Park/dds, 34 threads"):
                self.assertIn(text, lines["hil"])
            self.assertIn("Cam Reyes: Game server, personal", lines["red-mesa"])
            self.assertIn("?", lines["red-mesa"])
            self.assertIn("up to 12 threads", lines["telem-server"])
            self.assertIn("only with --production", lines["telem-server"])
            self.assertIn("Dee Ito: claimed in Slack", lines["beam-machine"])
            self.assertIn("bevo-old", lines["Take"])

    def test_what_can_start_now(self):
        def starts():
            rows = self.lhre("machine", "free", "--on", "hil").splitlines()
            return rows[1][rows[0].index("STARTS NOW"):rows[0].index("IDLE")].strip()

        self.assertEqual(starts(), "up to 48 threads")
        self.lhre("machine", "run", "-m", "x", "-c", "40", "--spare", "--", "sleep", "60")
        self.assertEqual(starts(), "up to 48 threads")  # a spare job makes nobody wait
        self.lhre("machine", "run", "-m", "x", "-c", "47", "--now", "--why", "x", "--", "sleep", "60")
        self.assertEqual(starts(), "up to 1 thread")
        self.agentd.jobs["hil-431"]["state"] = "paused"
        self.assertEqual(starts(), "up to 48 threads")
        self.agentd.jobs["hil-431"]["state"] = "running"
        self.lhre("machine", "run", "-m", "x", "-c", "2", "--", "true")
        self.assertEqual(starts(), "waits in line")
        for state, text in [("reserved", "only Ben Ortiz"), ("exclusive", "nothing"), ("closed", "nothing"), ("paused", "nothing")]:
            self.agentd.status["machines"][0]["mark"] = {"state": state, "person": "Ben Ortiz", "reason": "x", "job": None}
            self.assertEqual(starts(), text)

    def test_old_numbers_are_not_shown_as_now(self):
        self.agentd.status["machines"][0]["collector"] = "silent"
        line = next(line for line in self.lhre("machine", "free").splitlines() if line.startswith("hil"))
        self.assertNotIn("8 of 48", line)
        self.assertIn("?", line)

    def test_a_laptop_asks_the_next_machine_when_one_is_down(self):
        ssh = (self.root / "bin/ssh").read_text(encoding="utf-8")
        self.script("bin/ssh", ssh.replace('"$machine" = nowhere', '"$machine" = hil'))
        self.assertIn("red-mesa", self.lhre("laptop", "free"))
        (self.root / "down").touch()
        said = self.lhre("laptop", "free", code=255)
        for machine in ("hil", "telem-server", "jet-sone"):
            self.assertIn(f"No ssh connection to {machine}", said)

    def test_jobs_and_show(self):
        self.lhre("machine", "run", "-m", "Long one", "--", "sleep", "60")
        self.lhre("machine", "run", "-m", "Short one", "--wait", "--", "echo", "hi")
        self.assertNotIn("Short one", self.lhre("laptop", "jobs"))
        self.assertIn("Short one", self.lhre("laptop", "jobs", "--all"))
        self.assertEqual([job["id"] for job in json.loads(self.lhre("machine", "jobs", "--json"))["jobs"]], ["hil-430"])
        self.assertEqual(self.lhre("machine", "jobs", "--on", "jet-sone").strip(), "No jobs.")
        said = self.lhre("laptop", "show", "hil-431")
        for text in ("Short one", "finished", "echo hi", "Ada Park"):
            self.assertIn(text, said)
        self.assertEqual(json.loads(self.lhre("laptop", "show", "--json", "hil-431"))["log_tail"], "hi\n")


class OtherPeople(Program):
    """What another person wrote must not hide the jobs of others or control a terminal."""

    def setUp(self):
        super().setUp()
        self.lhre("machine", "run", "-m", "The good one", "-c", "3", "--", "sleep", "60")
        self.lhre("machine", "run", "-m", "The bad one", "-c", "1", "--", "sleep", "60")
        self.bad = self.agentd.jobs["hil-431"]

    def test_a_time_that_is_no_time(self):
        far = time.time() + 99999999 * 86400
        for at in (far, 1e300, float("inf")):
            self.bad.update(end={"kind": "declared", "low": at, "high": at, "basis": None}, filed_at=at, started_at=at,
                            actions=[{"at": at, "what": "pause", "person": "Ben Ortiz", "reason": "x"}])
            self.agentd.status["machines"][1]["free"] = {"low": at, "high": at, "text": "then jet-sone-9"}
            for where in ("machine", "laptop"):
                with self.subTest(at=at, where=where):
                    said = self.lhre(where, "jobs").splitlines()
                    self.assertTrue(any("hil-430" in line and "The good one" in line for line in said))
                    self.assertTrue(any("The bad one" in line and line.endswith("end unknown") for line in said))
                    lines = {line.split()[0]: line for line in self.lhre(where, "free").splitlines()}
                    self.assertIn("hil-430 Ada Park, 3 threads", lines["hil"])
                    self.assertIn("unknown, then jet-sone-9", lines["jet-sone"])
                    self.assertIn("filed unknown, started unknown, end unknown", self.lhre(where, "show", "hil-431"))

    def test_any_other_wrong_value(self):
        self.agentd.status["machines"][1]["sample"]["cpu"]["busy"] = None
        for field, value in [("needs", {"threads": "many", "spare": False}), ("units", {"total": 3}), ("end", None)]:
            with self.subTest(field):
                good = self.bad[field]
                self.bad[field] = value
                self.assertIn("The good one", self.lhre("machine", "jobs"))
                lines = {line.split()[0]: line for line in self.lhre("machine", "free").splitlines()}
                self.assertIn("hil-430 Ada Park, 3 threads", lines["hil"])
                self.assertIn("wrong value", lines["jet-sone"])
                self.assertIn("Cam Reyes", lines["red-mesa"])
                self.bad[field] = good

    def tricky(self, text):
        return f"{text}{''.join(TRICKS)}\nhil-999 forged"

    def assert_plain(self, said):
        for trick in TRICKS:
            self.assertNotIn(trick, said)
        self.assertNotIn("[31m", said)
        self.assertFalse([line for line in said.splitlines() if line.startswith("hil-999")], said)

    def test_control_characters_do_not_reach_the_terminal(self):
        units = {"total": 2, "done": 2, "failed": 1, "parallel": 1, "items": [{"name": self.tricky("case"), "exit_code": 1}]}
        self.bad.update({field: self.tricky(field) for field in ("title", "person", "agent", "tool", "command", "folder",
                                                                  "out", "result", "reason", "commit")},
                        units=units, steps=[{"name": self.tricky("step"), "ended_at": 1, "exit_code": 0}],
                        actions=[{"at": 1, "what": "stop", "person": self.tricky("who"), "reason": self.tricky("why")}])
        self.agentd.status["machines"][0]["mark"].update(state="closed", person=self.tricky("Ben"), reason=self.tricky("disk"))
        for where in ("machine", "laptop"):
            for words, text in [(["jobs"], "title"), (["free"], "Ben"), (["show", "hil-431"], "folder"), (["show", "hil-431"], "why"),
                                (["wait", "hil-431", "--for", "1s"], "1 failed")]:
                with self.subTest(where=where, words=words):
                    said = self.lhre(where, *words, code=124 if "wait" in words else 0)
                    self.assert_plain(said)
                    self.assertIn(text, said)
                    if words == ["jobs"]:  # what nobody sees takes no room in the table
                        rows = said.splitlines()
                        self.assertEqual(rows[2].index("2 of 2 runs"), rows[0].index("RUNS"))
        self.agentd.finish("hil-431", state="stopped")
        said = self.lhre("laptop", "wait", "hil-431", code=1)
        self.assert_plain(said)
        self.assertIn("case", said)
        job = json.loads(self.lhre("laptop", "show", "--json", "hil-431"))
        self.assertEqual(job["title"], self.tricky("title"))

    def test_an_error_and_a_warning_of_agentd(self):
        self.agentd.warning = self.tricky("disk is full")
        self.assert_plain(self.lhre("machine", "jobs"))
        self.agentd.jobs["hil-430"]["person"] = self.tricky("Cam")
        said = self.lhre("laptop", "end", "hil-430", "--ends", "+3h", code=2)
        self.assertIn("is the job of Cam", said)
        self.assert_plain(said)

    def test_a_log_keeps_its_lines_and_tabs(self):
        text = f"one\ttab\r\n{''.join(TRICKS[:5])}two \x1b[1;32mOK\x1b[0m\n10%\r20%\nlast \x1b]unclosed\nend\n"
        (pathlib.Path(self.bad["out"]) / "log").write_text(text, encoding="utf-8", newline="")
        for where in ("machine", "laptop"):
            self.assertEqual(self.lhre(where, "log", "hil-431"), "one\ttab\ntwo OK\n10%\n20%\nlast unclosed\nend\n")
            self.assertEqual(self.lhre(where, "log", "hil-431", "-n", "4"), "10%\n20%\nlast unclosed\nend\n")
        self.assertEqual(json.loads(self.lhre("machine", "log", "--json", "hil-431"))["text"], text)
        self.agentd.finish("hil-431")
        self.assertEqual(self.lhre("machine", "log", "hil-431", "-f", "-n", "1"), "end\n")


if __name__ == "__main__":
    unittest.main()
