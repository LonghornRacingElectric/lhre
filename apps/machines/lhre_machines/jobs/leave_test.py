"""A machine leaves: what the queue does, and who can make it do that. CONTRACT.md, "Join, leave", has the steps."""

import json
import sys
import unittest

if sys.platform != "linux":
    raise unittest.SkipTest("the queue runs on Linux")

from lhre_machines.agentd import Peer
from lhre_machines.jobs import marks
from lhre_machines.jobs.for_tests import NOON, ROOT, Machine
from lhre_machines.server import fields, ingest


class Leave(Machine):
    def setUp(self):
        super().setUp()
        self.peer = Peer(100, 1000, 1000)  # never root, also when root runs the tests

    def leave(self, peer=None, why="back to its owner", **args):
        answer = self.call("leave", args, "Ada Park", why, peer)
        self.assertTrue(answer["ok"], answer)
        return answer["result"]

    def sent(self, kind):
        return [record for one, record in self.queue.changed() if one == kind]

    def submit(self):
        return self.call("submit", {"title": "x", "command": ["x"], "cwd": "/w"})

    def test_nothing_new_starts_and_what_runs_goes_on(self):
        runs, waits = self.run_job(48), self.run_job(48)
        found = self.leave()
        self.assertEqual((found["runs"], found["left"]), ([runs], False))
        self.assertEqual(self.states(runs, waits), ["running", "stopped"])
        self.assertEqual(self.job(waits)["reason"], "hil leaves: back to its owner")
        self.assertEqual(self.job(waits)["actions"][-1], {"at": NOON, "what": "stop", "person": "Ada Park", "reason": "back to its owner"})
        mark = self.sent("mark")[-1]
        self.assertEqual([mark[name] for name in ("machine", "state", "person", "reason", "until_at", "leaves")],
                         ["hil", "closed", "Ada Park", "back to its owner", None, True])
        self.systemd.processes[100] = self.process()
        for answer in (self.submit(), self.call("submit", {"title": "x", "command": ["x"], "cwd": "/w", "now": True}),
                       self.call("shell", {"title": "x", "cwd": "/"}), self.call("adopt", {"title": "x", "pid": 100})):
            self.refused(answer, "hil leaves the team's machines: back to its owner", "lhre free")
        self.pass_time(400)
        self.assertEqual((self.states(runs), self.unit(runs).terms), (["running"], 0))

    def test_now_stops_what_runs(self):
        job, frozen = self.run_job(), self.run_job()
        self.call("pause", {"id": frozen})
        self.assertEqual(self.leave(now=True)["runs"], [job, frozen])
        self.assertEqual([self.unit(name).terms for name in (job, frozen)], [1, 1])
        for name in (job, frozen):
            self.finish(name, 143)
        self.pass_time(1)
        self.assertEqual(self.states(job, frozen), ["stopped", "stopped"])
        self.assertEqual(self.job(job)["reason"], "hil leaves: back to its owner")
        self.assertEqual(self.leave(why=None)["runs"], [])

    def test_only_root_sends_the_last_record_and_only_when_no_job_runs(self):
        job = self.run_job()
        self.assertFalse(self.leave(ROOT)["left"])
        self.finish(job)
        self.pass_time(1)
        self.assertFalse(self.leave()["left"])
        self.assertFalse(self.leave(now=True)["left"])
        self.assertEqual(self.sent("leave"), [])
        self.assertTrue(self.leave(ROOT, why=None)["left"])
        record, = self.sent("leave")
        self.assertEqual(record, {"schema": 1, "machine": "hil", "at": self.clock.at, "person": "Ada Park", "why": "back to its owner"})
        self.assertEqual(ingest.check({"kind": "leave", "record": record}, "hil", {"hil": False}, self.clock.at), ("leave", record))

    def test_it_is_sent_once_and_after_all_others(self):
        self.run_job(48)
        self.run_job(48)
        self.leave(now=True)
        self.finish("hil-1")
        self.queue.changed()
        self.pass_time(1)
        self.leave(ROOT)
        self.assertEqual([kind for kind, _ in self.queue.changed()], ["job", "leave"])
        self.assertTrue(self.leave(ROOT)["left"])
        self.start_agentd()
        self.assertTrue(self.leave(ROOT, why=None)["left"])
        self.assertEqual(self.sent("leave"), [])

    def test_after_a_restart_it_still_leaves(self):
        runs = self.run_job(48)
        self.leave()
        self.start_agentd()
        self.refused(self.submit(), "hil leaves")
        self.assertEqual(self.leave(why=None)["runs"], [runs])

    def test_a_crash_before_the_line_is_empty(self):
        self.run_job(48)
        waits = self.run_job(48)
        self.queue._set_mark(marks.new("hil", "closed", person="Ada Park", reason="x", from_at=NOON, leaves=True))
        self.start_agentd()
        self.pass_time(1)
        self.assertEqual(self.states(waits), ["stopped"])

    def test_open_takes_it_back_until_the_last_record(self):
        runs = self.run_job()
        self.leave()
        self.assertTrue(self.call("mark", {"state": "open"})["ok"])
        self.assertTrue(self.submit()["ok"])
        self.assertEqual(self.states(runs), ["running"])
        self.refused(self.call("leave", why=None, peer=ROOT), "Say why hil leaves")
        for name in (runs, "hil-2"):
            self.finish(name)
        self.pass_time(1)
        self.leave(ROOT)
        self.refused(self.call("mark", {"state": "open"}), "hil has left", "--join")
        self.assertTrue(self.queue.mark()["leaves"])

    def test_an_exclusive_job_ends_first(self):
        job = self.run_job(exclusive=True)
        self.leave()
        self.assertEqual((self.queue.mark()["job"], self.leave(ROOT)["left"]), (job, False))
        self.finish(job)
        self.pass_time(1)
        self.assertEqual((self.queue.mark()["state"], self.queue.mark()["leaves"]), ("closed", True))
        self.assertTrue(self.leave(ROOT)["left"])

    def test_it_needs_a_name_and_a_reason(self):
        self.login = None
        self.refused(self.call("leave", why=None), "Say why hil leaves", "--why TEXT")
        self.refused(self.call("leave", person=None), "Who says that hil leaves", "--for NAME")
        self.assertEqual(self.queue.mark()["state"], "open")
        self.leave()
        self.refused(self.call("leave", {"now": True}, why=None), "Say why")

    def test_the_server_or_another_machine_cannot_make_it_leave(self):
        """Each machine can send a mark for each other one, over the server."""
        runs, waits = self.run_job(48), self.run_job(48)
        mark = marks.new("hil", "closed", person="Eve", reason="x", from_at=NOON + 1, leaves=True)
        self.assertNotIn("leaves", fields.clean("mark", fields.MARK, mark, NOON))
        self.server_says(machines=[{"name": "hil", "mark": mark}])
        self.pass_time(2)
        self.assertEqual((self.queue.mark()["state"], self.queue.mark()["leaves"]), ("closed", False))
        self.assertEqual(self.states(runs, waits), ["running", "queued"])
        self.start_agentd()
        self.pass_time(1)
        self.assertEqual(self.states(waits), ["queued"])
        self.refused(self.call("leave", why=None, peer=ROOT), "Say why")
        self.refused(self.call("leave", {"machine": "red-mesa"}), "has no field 'machine'")

    def test_nobody_opens_it_from_outside_after_the_last_record(self):
        self.leave(ROOT)
        self.server_says(machines=[{"name": "hil", "mark": marks.new("hil", "open", person="Ben Ortiz", from_at=NOON + 50)}])
        self.pass_time(1)
        self.assertEqual(self.queue.mark()["state"], "closed")

    def test_a_computer_that_people_sit_at_leaves_by_hand(self):
        self.start_agentd(yields=True)
        self.refused(self.call("leave", peer=ROOT), "People sit at hil", "beam/README.md")
        self.assertEqual(self.queue.mark()["state"], "open")

    def test_the_file_of_the_mark_from_before_has_no_such_field(self):
        file = self.root / "var/lib/lhre/mark.json"
        self.call("mark", {"state": "closed"})
        kept = json.loads(file.read_text(encoding="utf-8"))
        del kept["mark"]["leaves"], kept["left"]
        file.write_text(json.dumps(kept), encoding="utf-8")
        self.start_agentd()
        self.assertEqual((self.queue.mark()["state"], self.queue.mark()["leaves"]), ("closed", False))


if __name__ == "__main__":
    unittest.main()
