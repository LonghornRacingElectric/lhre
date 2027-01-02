"""agentd with real sockets and real files, on a fake machine."""

import contextlib
import itertools
import json
import logging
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

from lhre_machines import agentd
from lhre_machines.jobs import marks
from lhre_machines.jobs.for_tests import NOON, FakeSystemd
from lhre_machines.sample import Sampler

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
        for name, value in [("agentd.Systemd", lambda run, state, prefix, together: self.systemd),
                            ("agentd.sample.Sampler", lambda config, clock: self.sampler),
                            ("agentd.sample.about", lambda config: {"threads": 48}), ("agentd.signal.signal", lambda *_: None)]:
            patch = mock.patch(f"lhre_machines.{name}", value)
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

    def connect(self, name="agentd.sock"):
        link = socket.socket(socket.AF_UNIX)
        self.addCleanup(link.close)
        link.settimeout(10)
        end = time.monotonic() + 10
        while True:
            try:
                link.connect(str(self.root / "run/lhre" / name))
                return link
            except (FileNotFoundError, ConnectionRefusedError, BlockingIOError):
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
        self.systemd.units[f"/cg/lhre-j{number}.slice"].alive = False

    def wait_for(self, what):
        end = time.monotonic() + 10
        while not (found := what()):
            self.assertLess(time.monotonic(), end, "too slow")
            time.sleep(0.02)
        return found

    def is_quiet(self, link, seconds=0.3):
        return not select.select([link], [], [], seconds)[0]

    def files(self, kind):
        found = sorted((self.root / "var/lib/lhre/outbox").glob(f"*-{kind}.json"), key=lambda path: float(path.name.split("-")[0]))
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

    def test_root_hears_when_the_server_took_the_last_record(self):
        Root = agentd.Peer
        self.assertEqual([self.call("leave")["result"][name] for name in ("left", "told")], [False, False])
        with mock.patch("lhre_machines.agentd.Peer", lambda pid, uid, gid: Root(pid, 0, 0)):
            self.assertEqual([self.call("leave")["result"][name] for name in ("left", "told")], [True, False])
            file, = (self.root / "var/lib/lhre/outbox").glob("*-leave.json")
            self.assertEqual([(record["person"], record["why"]) for record in self.files("leave")], [("Ben Ortiz", "a reason")])
            file.rename(file.with_suffix(".refused"))  # as push does
            self.assertFalse(self.call("leave")["result"]["told"])
            file.with_suffix(".refused").unlink()
            self.assertTrue(self.call("leave")["result"]["told"])

    def test_strange_requests_break_nothing(self):
        deep = b"[" * 58_000 + b"]" * 58_000
        with self.assertNoLogs(level="ERROR"):  # a user must not fill the journal
            for text in [b"hello\n", b"[]\n", b"{}\n", b"\n", b'{"op": "__init__"}\n', b'{"op": "get", "args": {"id": {}}}\n',
                         b'{"op": "get", "args": [1]}\n', b'{"op": "wait", "args": {"id": "hil-9"}}\n',
                         b'{"op": "submit", "args": {"title": 5, "command": "true", "cwd": 7}}\n', b'{"op": "ci_start"}\n',
                         b'{"op": "status", "why": ' + deep + b"}\n",
                         b'{"op": "mark", "args": {"state": "closed", "until_kind": "declared"}, "person": "B", "why": "x"}\n',
                         b'{"op": "mark", "args": {"state": "closed"}, "person": {"a": 1}, "why": "x"}\n']:
                with self.subTest(text[:80]):
                    link = self.connect()
                    link.sendall(text)
                    self.assertFalse(self.hear(link)["ok"])
            self.connect().close()
            time.sleep(1.2)  # a tick later, all still works
            self.assertEqual(self.call("status")["result"]["machines"][0]["mark"]["state"], "open")
        self.assertIn("op must be one of submit", self.call("nothing")["error"])

    def connect_as(self, uid, count=1):
        """Connections of this Linux user, when agentd has let all of them in."""
        came = []

        def caller(link, ci, real=agentd.Caller):
            found = real(link, ci)
            found.peer = found.peer._replace(uid=uid)
            came.append(found)
            return found
        with mock.patch.object(agentd, "Caller", caller):
            links = [self.connect() for _ in range(count)]
            self.wait_for(lambda: len(came) == count)
        return links

    def test_a_user_with_many_requests_does_not_hold_the_others_up(self):
        """Once, 150 calls of one user made the next caller wait for 30 s."""
        with mock.patch.object(agentd.Queue, "_do_list", lambda *_: time.sleep(0.05) or []):
            links = [self.send(link, "list") for link in self.connect_as(4001, 100)]  # they need 5 s
            for uid in (4002, 4003):
                start = time.monotonic()
                self.assertTrue(self.hear(self.send(*self.connect_as(uid), "status"))["ok"])
                self.assertLess(time.monotonic() - start, 1)
            self.assertFalse(self.is_quiet(links[0]))
            self.assertTrue(self.is_quiet(links[-1], 0))
            links[50].close()  # before its turn
            self.assertEqual([self.hear(link)["ok"] for link in links[51:]], [True] * 49)

    def test_many_who_wait_outside_come_in_together(self):
        """Else each of them waits for a request of the one before it."""
        inside = []
        with mock.patch.object(agentd.Queue, "_do_list", lambda *_: inside.append(len(self.agentd._callers)) or time.sleep(0.5) or []):
            first = self.send(self.connect(), "list")
            time.sleep(0.2)
            links = [self.connect() for _ in range(40)]  # agentd is busy
            self.hear(self.send(links[0], "list"))
            self.hear(first)
        self.assertEqual(inside, [1, 40])

    def is_closed(self, link):
        try:
            return link.recv(1) == b""
        except ConnectionResetError:
            return True

    def test_one_user_cannot_take_all_connections(self):
        links = [self.connect() for _ in range(agentd.CALLERS_OF_ONE + 30)]
        self.assertTrue(all(self.is_closed(link) for link in links[-30:]))
        self.assertTrue(self.is_quiet(links[0], 0))
        for link in links:
            link.close()
        end = time.monotonic() + 10
        while self.is_closed(link := self.connect_and_ask()):  # until agentd has seen that they are gone
            self.assertLess(time.monotonic(), end)

    def connect_and_ask(self):
        link = self.connect()
        with contextlib.suppress(BrokenPipeError):
            self.send(link, "status")
        return link

    def test_a_caller_that_says_more_than_one_line_is_gone(self):
        link = self.connect()
        link.sendall(b'{"op": "status"}\nmore')
        self.assertTrue(self.is_closed(link))
        link = self.send(self.connect(), "wait", {"id": self.run_job()})
        time.sleep(0.3)
        link.sendall(b"more")
        self.assertTrue(self.is_closed(link))

    def test_a_request_without_an_end(self):
        with mock.patch.object(agentd, "LONGEST_REQUEST", 1000):
            link = self.connect()
            link.sendall(b"x" * 2000)
            self.assertEqual(self.hear(link)["error"], "The request is too long.")

    def test_a_caller_that_is_slow_is_gone(self):
        with mock.patch.object(agentd, "SLOW", 1.5):
            speaks = self.connect()
            speaks.sendall(b'{"op": ')
            self.assertTrue(self.is_closed(speaks))
            job, listens = self.run_job(title="x"), self.connect()
            with mock.patch.object(agentd.Queue, "_do_get", lambda *_: "y" * 9_000_000):
                self.send(listens, "get", {"id": job})
                time.sleep(3.5)
                heard = 0
                while part := listens.recv(2**20):
                    heard += len(part)
                self.assertLess(heard, 9_000_000)
            waits = self.send(self.connect(), "wait", {"id": job})
            self.assertTrue(self.is_quiet(waits, 3))  # but a job may take as long as it wants

    def test_one_user_cannot_fill_the_memory(self):
        with mock.patch.object(agentd, "HELD_FOR_ONE", 300_000):
            links = [self.connect() for _ in range(4)]
            for link in links:
                link.sendall(b"x" * 100_000)
            gone = self.wait_for(lambda: [link for link in links if not self.is_quiet(link, 0)])
            self.assertTrue(self.is_closed(gone[0]))
            time.sleep(0.3)
            self.assertEqual(len([link for link in links if self.is_quiet(link, 0)]), 3)

    def test_a_fault_with_one_caller_ends_only_that_one(self):
        with mock.patch.object(agentd.Agentd, "_do", side_effect=ValueError("strange")), self.assertLogs(level="ERROR") as said:
            self.assertTrue(self.is_closed(self.send(self.connect(), "status")))
            self.wait_for(lambda: said.output)
        with mock.patch.object(agentd, "Caller", side_effect=OSError(24, "Too many open files")), self.assertLogs(level="ERROR") as said:
            self.assertTrue(self.is_closed(self.connect()))
            self.wait_for(lambda: said.output)
        self.assertTrue(self.call("status")["ok"])

    def test_a_queue_that_is_busy_with_many_callers_still_ticks(self):
        ticks, tick = [], agentd.Queue.tick
        links = [*self.connect_as(os.getuid(), 50), *(link for uid in range(4001, 4041) for link in self.connect_as(uid))]
        with mock.patch.object(agentd.Queue, "_do_list", lambda *_: time.sleep(0.08) or []), mock.patch.object(
                agentd.Queue, "_do_status", lambda *_: time.sleep(0.5)), mock.patch.object(
                agentd.Queue, "tick", lambda queue: ticks.append(time.monotonic()) or tick(queue)):
            first = self.send(self.connect(), "status")
            time.sleep(0.2)
            for link in links:  # they wait together, and need 7 s. The first round needs 3 s, because each user has one
                self.send(link, "list")
            self.hear(first)
            self.assertEqual([self.hear(link)["ok"] for link in links], [True] * 90)
        self.assertGreater(len(ticks), 5)
        self.assertLess(max(after - before for before, after in itertools.pairwise(ticks)), 2)

    def test_a_large_request_in_parts(self):
        link = self.connect()
        request = json.dumps({"op": "submit", "args": {"title": "x", "command": ["true"], "cwd": "/w", "env": {"A": "b" * 300000}}, "person": "Ada Park"})
        for start in range(0, len(request), 50000):
            link.sendall(request[start:start + 50000].encode())
            time.sleep(0.01)
        link.sendall(b"\n")
        self.assertEqual(self.hear(link)["result"]["state"], "running")


class Files(Case):
    def test_the_outbox_has_plain_records_in_order(self):
        job = self.run_job()
        self.call("pause", {"id": job})
        self.call("mark", {"state": "closed"})
        records = self.files("job")
        self.assertEqual([record["state"] for record in records], ["running", "paused"])
        self.assertEqual(sorted(record["rev"] for record in records), [record["rev"] for record in records])
        self.assertEqual([mark["state"] for mark in self.files("mark")], ["closed"])
        # `push` drops the old records of a job by this name.
        names = [path.name for path in (self.root / "var/lib/lhre/outbox").glob("*-job.json")]
        self.assertEqual([name.split("-", 1)[1] for name in names], ["hil-1-job.json"] * 2)
        self.assertEqual(json.loads((self.root / "var/lib/lhre/about.json").read_text(encoding="utf-8")), {"threads": 48})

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

    def test_it_starts_on_a_full_disk_and_without_a_collector(self):
        self.stop()
        full = OSError(28, "No space left on device")
        with mock.patch.object(agentd, "write", side_effect=full), mock.patch("lhre_machines.jobs.queue.write", side_effect=full), \
                mock.patch.object(agentd.sample, "Sampler", side_effect=RecursionError("a thousand groups")), self.assertLogs(level="WARNING"):
            self.systemd.prepare = mock.Mock(side_effect=full)
            self.start()
            self.assertEqual(self.states(self.run_job()), "running")
            self.call("mark", {"state": "closed"})
        self.wait_for(lambda: self.files("job") and self.files("event"))

    def test_it_makes_room_for_a_unit_that_needs_the_computer(self):
        self.stop()
        with mock.patch.object(agentd, "is_active", lambda unit: unit == "lhr-car.service"), mock.patch.object(
                agentd.Agentd, "run", lambda one, run=agentd.Agentd.run: self.__dict__.update(gave_way=run(one))):
            self.start(stop_when_unit="lhr-car.service")
            self.thread.join(10)
        self.assertTrue(self.gave_way)
        self.assertEqual(sorted(path.name for path in (self.root / "run/lhre").glob("*.sock")), [])
        self.start()

    def test_it_stays_until_the_jobs_are_gone(self):
        self.stop()
        car = threading.Event()
        with mock.patch.object(agentd, "is_active", lambda unit: car.is_set()):
            self.start(stop_when_unit="lhr-car.service")
            job = self.run_job()
            car.set()
            unit = self.systemd.units[self.systemd.cgroup(1, False)]
            self.wait_for(lambda: unit.terms)
            self.assertEqual(self.states(job), "running")  # It answers, and the job is still there.
            self.thread.join(1.5)
            self.assertTrue(self.thread.is_alive())
            unit.main_gone, unit.alive = True, False
            self.systemd.exits[1] = {"at": NOON, "exit_code": 143, "signal": "SIGTERM"}
            self.thread.join(10)
            self.assertFalse(self.thread.is_alive())
        self.start()
        self.assertEqual(self.states(job), "stopped")

    def test_the_service_of_the_car_waits_for_the_jobs_but_not_for_ever(self):
        script = HERE.parent / "deploy/clear.sh"
        if not script.is_file():
            self.skipTest("the folder deploy is not here")
        group = self.root / "lhre.slice"
        group.mkdir()
        events, kill = group / "cgroup.events", group / "cgroup.kill"

        def clear(tries=100):
            began = time.monotonic()
            done = subprocess.run(["sh", str(script), str(tries)], check=False, capture_output=True, text=True, env={**os.environ, "LHRE_GROUPS": f"{group} {self.root}/none.slice"})
            return done.returncode, time.monotonic() - began, done.stderr
        kill.write_text("")
        for populated, tries, killed in [(0, 100, ""), (1, 3, "1\n")]:
            events.write_text(f"populated {populated}\nfrozen 0\n")
            code, seconds, said = clear(tries)
            self.assertEqual((code, kill.read_text(), "killed" in said), (0, killed, bool(killed)))
            self.assertLess(seconds, 5)
        kill.write_text("")
        timer = threading.Timer(0.5, events.write_text, ("populated 0\nfrozen 0\n",))
        timer.start()
        code, seconds, said = clear()
        self.assertEqual((code, kill.read_text(), said), (0, "", ""))
        self.assertGreater(seconds, 0.3)

    def test_it_waits_until_the_unit_has_ended(self):
        group, sleeps = self.root / "lhr-car.service", []
        group.mkdir()
        (group / "cgroup.events").write_text("populated 1\nfrozen 0\n")

        def sleep(seconds):
            sleeps.append(seconds)
            if len(sleeps) == 3:
                (group / "cgroup.events").write_text("populated 0\nfrozen 0\n")
        is_active = agentd.is_active
        with mock.patch.object(agentd, "is_active", lambda unit: is_active(unit, self.root)), mock.patch.object(
                agentd.time, "sleep", sleep), self.assertLogs(level="WARNING"):
            agentd.wait_for_end_of("lhr-car.service")
        self.assertEqual(sleeps, [10, 10, 10])
        self.assertFalse(agentd.is_active("lhre-nothing.service", self.root))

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
            link = subprocess.run([sys.executable, "-m", "lhre_machines.beam_link"], check=True, capture_output=True, text=True,
                                  input='\ufeff{"state": "free", "max_memory": 2.2e11}\r\n\r\nnot json\r\n[1]\r\n{"state": "hold"}\r\n',
                                  env={"LHRE_SOCKET": str(self.root / "run/lhre/agentd.sock"), "PYTHONPATH": str(HERE.parent), "PYTHONUTF8": "1"}, encoding="utf-8")
        answers = [json.loads(line) for line in link.stdout.splitlines()]
        self.assertEqual([answer.get("heard") for answer in answers], [{"state": "free", "max_memory": 2.2e11}, None, None, {"state": "hold", "max_memory": None}])
        self.assertIn("I cannot read this line", answers[1]["error"])
        with self.assertNoLogs(level="ERROR"):  # there is no collector here
            self.assertTrue(self.call("submit", job)["ok"])
            self.assertTrue(self.call("mark", {"state": "paused"})["ok"])
            time.sleep(0.5)
        self.assertEqual({path.name.rpartition("-")[2] for path in (self.root / "var/lib/lhre/outbox").iterdir()}, {"job.json"})
        self.assertFalse((self.root / "var/lib/lhre/about.json").exists())

    def test_an_answer_comes_before_the_next_line(self):
        with subprocess.Popen([sys.executable, "-m", "lhre_machines.beam_link"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              env={"LHRE_SOCKET": str(self.root / "nothing.sock"), "PYTHONPATH": str(HERE.parent)}) as link:
            for _ in range(2):
                link.stdin.write(b'{"state": "free"}\r\n')
                link.stdin.flush()
                self.assertTrue(select.select([link.stdout], [], [], 10)[0], "no answer")
                link.stdout.readline()
            link.stdin.close()
            self.assertEqual((link.wait(10), link.stdout.read()), (0, b""))

    def test_without_agentd_each_line_still_gets_an_answer(self):
        link = subprocess.run([sys.executable, "-m", "lhre_machines.beam_link"], check=True, capture_output=True, text=True, input='{"state": "free"}\n' * 2,
                              env={"LHRE_SOCKET": str(self.root / "nothing.sock"), "PYTHONPATH": str(HERE.parent)})
        self.assertEqual(["does not answer" in json.loads(line)["error"] for line in link.stdout.splitlines()], [True, True])


class Runner(Case):
    """Without a separate user for CI, a CI job of any pull request could do all that a person can."""

    def says(self, **config):
        self.stop()
        with self.assertLogs(level="ERROR") as said:
            self.start(**config)
            logging.error("the end")
        return " ".join(said.output[:-1])

    def test_a_user_that_does_not_exist(self):
        self.assertRegex(self.says(ci_user="nobody-here"), "DANGER.*nobody-here.*no such Linux user")

    def test_a_runner_that_the_config_does_not_name(self):
        self.assertEqual(self.says(), "")
        for place in ("etc/systemd/system/actions.runner.team-lhre.hil.service", "etc/systemd/system/actions-runner.service",
                      "etc/systemd/user/actions-runner.service", "home/gha-runner/.config/systemd/user/actions-runner.service"):
            with self.subTest(place):
                unit = self.root / place
                unit.parent.mkdir(parents=True, exist_ok=True)
                unit.touch()
                self.assertRegex(self.says(), f"DANGER: /{place} runs CI.*no `ci_user`")
                self.assertEqual(self.says(ci_user=pwd.getpwuid(os.getuid()).pw_name), "")
                unit.unlink()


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
        for name in (f"{NOON:.6f}-hil-1-job.json", f"{NOON:.6f}-hil-1-job.json.new"):
            (self.state / "outbox" / name).symlink_to(victim)
        self.outbox.add("job", {"id": "hil-1"})
        file = self.state / "outbox" / f"{NOON:.6f}-hil-1-job.json"
        self.assertEqual((victim.read_text(), file.is_symlink(), json.loads(file.read_text(encoding="utf-8"))), ("keep", False, {"id": "hil-1"}))

    def test_a_record_of_a_job_waits_for_a_full_disk_and_a_sample_does_not(self):
        with mock.patch.object(agentd, "write", side_effect=OSError(28, "No space left on device")), self.assertLogs(level="WARNING"):
            self.outbox.add("sample", {"at": 1})
            self.outbox.add("job", {"id": "hil-1", "rev": 1})
            self.outbox.add("job", {"id": "hil-1", "rev": 2})
        self.outbox.write()
        self.assertEqual([name.split("-", 1)[1] for name in self.names()], ["hil-1-job.json"])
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
        link = self.connect()  # It hears that at once, and holds no connection.
        self.assertIn("not for your Linux user", self.hear(link)["error"])
        self.assertEqual(link.recv(1), b"")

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


class Unit(unittest.TestCase):
    def test_linux_never_moves_it_to_the_disk(self):
        """On a busy disk, a program that is partly on the disk does not answer for 30 s."""
        unit = pathlib.Path(__file__).parents[1] / "deploy/units/lhre-agentd.service"
        self.assertIn("\nMemorySwapMax=0\n", unit.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
