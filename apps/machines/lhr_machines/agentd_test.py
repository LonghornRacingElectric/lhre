"""agentd with real sockets and real files, on a fake machine."""

import json
import os
import pathlib
import select
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

if sys.platform != "linux":
    raise unittest.SkipTest("agentd runs on Linux")

import pwd

from lhr_machines import agentd
from lhr_machines.jobs import marks
from lhr_machines.jobs.for_tests import NOON, FakeSystemd
from lhr_machines.sample import Sampler

HERE = pathlib.Path(__file__).parent


class FakeSampler:
    def __init__(self):
        self.fails = False

    def sample(self, active):
        if self.fails:
            raise ValueError("a strange counter")
        return {"schema": 1, "machine": "hil", "jobs": list(active)}

    def work(self, active):
        return {"schema": 1, "machine": "hil", "groups": []}

    def events(self):
        return []

    def unfiled(self):
        return 0.0

    def login_of(self, pid):
        return {"at": NOON, "from": "ada-pc", "person": "Ada Park", "key": None}


class Case(unittest.TestCase):
    config = {"name": "hil", "takes_jobs": True, "interval": 10}

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = pathlib.Path(folder.name)
        self.systemd, self.sampler = FakeSystemd(self.root), FakeSampler()
        self.systemd.prepare = lambda caps: None
        for name, value in [("agentd.Systemd", lambda run, prefix, together: self.systemd),
                            ("agentd.sample.Sampler", lambda config, clock: self.sampler),
                            ("agentd.sample.about", lambda config: {"threads": 48}), ("agentd.signal.signal", lambda *_: None)]:
            patch = mock.patch(f"lhr_machines.{name}", value)
            patch.start()
            self.addCleanup(patch.stop)
        self.start()
        self.addCleanup(self.stop)

    def start(self, **config):
        ready = threading.Event()

        def run():  # SQLite wants to stay in one thread
            self.agentd = agentd.Agentd({**self.config, **config}, self.root)
            ready.set()
            self.agentd.run()
        self.thread = threading.Thread(target=run)
        self.thread.start()
        self.assertTrue(ready.wait(10))

    def stop(self):
        self.agentd._stop()
        self.thread.join(10)
        for caller in list(self.agentd._callers):
            self.agentd._close(caller)
        for key in list(self.agentd._selector.get_map().values()):
            key.fileobj.close()  # the kernel does this for a process that is gone
        self.agentd._selector.close()

    def connect(self, name="agentd.sock"):
        link = socket.socket(socket.AF_UNIX)
        self.addCleanup(link.close)
        link.settimeout(10)
        end = time.monotonic() + 10
        while True:
            try:
                link.connect(str(self.root / "run/lhr" / name))
                return link
            except (FileNotFoundError, ConnectionRefusedError):
                if time.monotonic() > end:
                    raise
                time.sleep(0.01)

    def send(self, link, op, args=None, person="Ben Ortiz", why="a reason"):
        link.sendall(json.dumps({"op": op, "args": args or {}, "person": person, "why": why}).encode() + b"\n")
        return link

    def hear(self, link):
        with link.makefile("rb") as file:
            return json.loads(file.readline())

    def call(self, op, args=None, **more):
        return self.hear(self.send(self.connect(), op, args, **more))

    def run_job(self, **args):
        answer = self.call("submit", {"title": "Gate laps", "command": ["true"], "cwd": "/w", "env": {}, **args})
        self.assertTrue(answer["ok"], answer)
        return answer["result"]["id"]

    def finish(self, number, code):
        # The exit code first: agentd runs beside this test.
        self.systemd.exits[number] = {"at": NOON, "exit_code": code, "signal": None}
        self.systemd.units[f"/cg/lhr-j{number}.slice"].alive = False

    def is_quiet(self, link, seconds=0.3):
        return not select.select([link], [], [], seconds)[0]

    def files(self, kind):
        found = sorted((self.root / "var/lib/lhr/outbox").glob(f"*-{kind}.json"), key=lambda path: float(path.name.split("-")[0]))
        return [json.loads(file.read_text(encoding="utf-8")) for file in found]


class Calls(Case):
    def test_the_login_of_the_caller_is_the_person(self):
        job = self.call("submit", {"title": "Gate laps", "command": ["true"], "cwd": "/w"}, person=None)["result"]
        self.assertEqual((job["person"], job["login"]["from"]), ("Ada Park", "ada-pc"))

    def test_wait_answers_when_the_job_ends(self):
        job = self.run_job()
        link = self.send(self.connect(), "wait", {"id": job, "timeout": 60})
        self.assertTrue(self.is_quiet(link))
        self.assertTrue(self.call("status")["ok"])  # one that waits does not hold the others
        self.finish(1, 3)
        self.assertEqual(self.hear(link)["result"]["exit_code"], 3)
        self.assertEqual(self.call("wait", {"id": job})["result"]["state"], "failed")  # it ended already

    def test_wait_answers_at_its_timeout_with_a_job_that_goes_on(self):
        job = self.run_job()
        start = time.monotonic()
        self.assertEqual(self.call("wait", {"id": job, "timeout": 1})["result"]["state"], "running")
        self.assertGreater(time.monotonic() - start, 0.9)

    def test_who_waits_hears_of_a_restart_and_can_ask_again(self):
        job = self.run_job()
        link = self.send(self.connect(), "wait", {"id": job})
        self.assertTrue(self.is_quiet(link))
        self.stop()
        self.assertEqual(self.hear(link)["result"]["ended_at"], None)
        self.finish(1, 7)
        self.start()
        self.assertEqual(self.call("wait", {"id": job})["result"]["exit_code"], 7)

    def test_strange_requests_break_nothing(self):
        with self.assertLogs(level="ERROR"):
            for text in [b"hello\n", b"[]\n", b"{}\n", b'{"op": "__init__"}\n', b'{"op": "get", "args": {"id": {}}}\n',
                         b'{"op": "get", "args": [1]}\n', b'{"op": "wait", "args": {"id": "hil-9"}}\n',
                         b'{"op": "submit", "args": {"title": 5, "command": "true", "cwd": 7}}\n']:
                with self.subTest(text):
                    link = self.connect()
                    link.sendall(text)
                    self.assertFalse(self.hear(link)["ok"])
        self.connect().close()
        self.assertEqual(self.call("nothing")["error"], "There is no call 'nothing'.")

    def test_a_large_request_in_parts(self):
        link = self.connect()
        request = json.dumps({"op": "submit", "args": {"title": "x", "command": ["true"], "cwd": "/w", "env": {"A": "b" * 300000}}, "person": "Ada Park"})
        for start in range(0, len(request), 50000):
            link.sendall(request[start:start + 50000].encode())
            time.sleep(0.01)
        link.sendall(b"\n")
        self.assertEqual(self.hear(link)["result"]["state"], "running")


class Files(Case):
    def wait_for(self, what):
        end = time.monotonic() + 10
        while not (found := what()):
            self.assertLess(time.monotonic(), end, "too slow")
            time.sleep(0.02)
        return found

    def test_the_outbox_has_plain_records_in_order(self):
        job = self.run_job()
        self.call("pause", {"id": job})
        self.call("mark", {"state": "closed"})
        records = self.files("job")
        self.assertEqual([record["state"] for record in records], ["running", "paused"])
        self.assertEqual(sorted(record["rev"] for record in records), [record["rev"] for record in records])
        self.assertEqual([mark["state"] for mark in self.files("mark")], ["closed"])
        self.assertEqual(json.loads((self.root / "var/lib/lhr/about.json").read_text(encoding="utf-8")), {"threads": 48})

    def test_a_fault_of_the_collector_does_not_hold_the_queue_and_the_team_sees_it_once(self):
        self.stop()
        self.sampler.fails = True
        with self.assertLogs(level="ERROR"):
            self.start(interval=0.1)
            self.wait_for(lambda: self.files("event"))
            time.sleep(0.5)
            self.assertEqual(self.states(self.run_job()), "running")
        self.assertEqual(len(self.files("event")), 1)
        self.assertIn("a strange counter", self.files("event")[0]["text"])

    def states(self, job):
        return self.call("get", {"id": job})["result"]["state"]

    def test_the_parts_fit_together_on_this_machine(self):
        """The real collector, with the calls that the queue and the loop make."""
        sampler = Sampler({"name": "hil", "services": []}, time.time)
        self.assertIn("by_owner", sampler.sample({})["cpu"])
        sampler.login_of(os.getpid())
        self.assertIsInstance(sampler.unfiled(), float)
        self.assertIsInstance(sampler.events(), list)


class BeamMachine(Case):
    """The program on the screens talks to the real beam_link, and that to agentd."""

    def setUp(self):
        self.config = {**self.config, "name": "beam-machine", "yields": True, "interval": 0.1}
        super().setUp()

    def test_lines_go_in_and_answers_come_out(self):
        job = {"title": "Gate laps", "command": ["true"], "cwd": "/w", "env": {}}
        with mock.patch.object(agentd.Queue, "_do_host", lambda queue, args, *_: {"jobs": [], "heard": args}):
            link = subprocess.run([sys.executable, "-m", "lhr_machines.beam_link"], check=True, capture_output=True, text=True,
                                  input='{"state": "free", "max_memory": 2.2e11}\r\n\r\nnot json\r\n[1]\r\n{"state": "hold"}\r\n',
                                  env={"LHR_SOCKET": str(self.root / "run/lhr/agentd.sock"), "PYTHONPATH": str(HERE.parent)})
        answers = [json.loads(line) for line in link.stdout.splitlines()]
        self.assertEqual([answer.get("heard") for answer in answers], [{"state": "free", "max_memory": 2.2e11}, None, None, {"state": "hold"}])
        self.assertIn("I cannot read this line", answers[1]["error"])
        with self.assertNoLogs(level="ERROR"):  # there is no collector here
            self.assertTrue(self.call("submit", job)["ok"])
            self.assertTrue(self.call("mark", {"state": "paused"})["ok"])
            time.sleep(0.5)
        self.assertEqual({path.name.split("-")[1] for path in (self.root / "var/lib/lhr/outbox").iterdir()}, {"job.json"})
        self.assertFalse((self.root / "var/lib/lhr/about.json").exists())

    def test_an_answer_comes_before_the_next_line(self):
        with subprocess.Popen([sys.executable, "-m", "lhr_machines.beam_link"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              env={"LHR_SOCKET": str(self.root / "nothing.sock"), "PYTHONPATH": str(HERE.parent)}) as link:
            for _ in range(2):
                link.stdin.write(b'{"state": "free"}\r\n')
                link.stdin.flush()
                self.assertTrue(select.select([link.stdout], [], [], 10)[0], "no answer")
                link.stdout.readline()
            link.stdin.close()
            self.assertEqual((link.wait(10), link.stdout.read()), (0, b""))

    def test_without_agentd_each_line_still_gets_an_answer(self):
        link = subprocess.run([sys.executable, "-m", "lhr_machines.beam_link"], check=True, capture_output=True, text=True, input='{"state": "free"}\n' * 2,
                              env={"LHR_SOCKET": str(self.root / "nothing.sock"), "PYTHONPATH": str(HERE.parent)})
        self.assertEqual(["does not answer" in json.loads(line)["error"] for line in link.stdout.splitlines()], [True, True])


class Outbox(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = pathlib.Path(folder.name)
        self.outbox = agentd.Outbox(self.state / "outbox", lambda: NOON)

    def names(self):
        return sorted(path.name for path in (self.state / "outbox").iterdir())

    def test_a_link_from_push_never_leads_to_a_file_of_root(self):
        victim = self.state / "victim"
        victim.write_text("keep")
        for name in (f"{NOON:.6f}-job.json", f"{NOON:.6f}-job.json.new"):
            (self.state / "outbox" / name).symlink_to(victim)
        self.outbox.add("job", {"id": "hil-1"})
        file = self.state / "outbox" / f"{NOON:.6f}-job.json"
        self.assertEqual((victim.read_text(), file.is_symlink(), json.loads(file.read_text(encoding="utf-8"))), ("keep", False, {"id": "hil-1"}))

    def test_a_record_of_a_job_waits_for_a_full_disk_and_a_sample_does_not(self):
        with mock.patch.object(agentd, "write", side_effect=OSError(28, "No space left on device")), self.assertLogs(level="WARNING"):
            self.outbox.add("sample", {"at": 1})
            self.outbox.add("job", {"id": "hil-1", "rev": 1})
            self.outbox.add("job", {"id": "hil-1", "rev": 2})
        self.outbox.write()
        self.assertEqual([name.split("-")[1] for name in self.names()], ["job.json"])
        self.assertEqual(json.loads((self.state / "outbox" / self.names()[0]).read_text(encoding="utf-8"))["rev"], 2)


class Ci(Case):
    """In this test the CI user is the user of the test, so the other socket refuses it."""

    def setUp(self):
        user = pwd.getpwuid(os.getuid()).pw_name
        if user == "root":
            self.skipTest("root may use both sockets")
        self.config = {**self.config, "ci_user": user}
        super().setUp()

    def ask(self, op, **args):
        return self.hear(self.send(self.connect("ci.sock"), op, args))

    def test_ci_has_its_own_socket_with_two_calls(self):
        self.assertEqual(self.ask("ci_start", run=1), {"go": True})
        self.assertTrue(self.ask("ci_end", conclusion="success")["ok"])
        self.assertFalse(self.ask("submit", title="x", command=["true"], cwd="/w")["ok"])
        self.assertIn("not for your Linux user", self.call("list")["error"])

    def test_it_waits_while_the_machine_is_exclusive(self):
        self.agentd._queue._set_mark(marks.new("hil", "exclusive", person="Cam Reyes", from_at=time.time()))
        link = self.send(self.connect("ci.sock"), "ci_start")
        self.assertTrue(self.is_quiet(link, 1.2))
        self.agentd._queue._set_mark(marks.new("hil", from_at=time.time()))
        self.assertEqual(self.hear(link), {"go": True})

    def test_it_goes_elsewhere_after_a_minute(self):
        self.agentd._queue._set_mark(marks.new("hil", "exclusive", person="Cam Reyes", from_at=time.time()))
        with mock.patch.object(agentd, "CI_WAIT", 0.5):
            self.assertEqual(self.ask("ci_start"), {"go": False})


if __name__ == "__main__":
    unittest.main()
