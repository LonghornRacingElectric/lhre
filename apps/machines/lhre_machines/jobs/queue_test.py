"""The rules of the queue, on a fake machine with 48 threads and 60 GB. CONTRACT.md has the rules."""

import json
import os
import sys
import time
import tracemalloc
import unittest
from unittest import mock

if sys.platform != "linux":
    raise unittest.SkipTest("the queue runs on Linux")

from lhre_machines import contract
from lhre_machines.agentd import Peer
from lhre_machines.jobs import calls, marks, untrusted
from lhre_machines.jobs.for_tests import BOX, GB, NOON, ROOT, SERVICE, Machine, Unit
from lhre_machines.server import ingest


class Line(Machine):
    def test_a_job_starts_when_its_threads_fit_beside_the_others(self):
        first, second, third = self.run_job(40), self.run_job(8), self.run_job(1)
        self.assertEqual(self.states(first, second, third), ["running", "running", "queued"])
        self.assertEqual(self.job(third)["reason"], "needs 1 threads, 0 are free beside hil-1 and hil-2")
        self.finish(second)
        self.pass_time(1)
        self.assertEqual(self.states(first, second, third), ["running", "finished", "running"])

    def test_memory_counts_too(self):
        self.assertEqual(self.states(self.run_job(1, 40 * GB), self.run_job(1, 20 * GB)), ["running", "running"])
        for job in ("hil-1", "hil-2"):
            self.finish(job)
        self.pass_time(1)
        first, second, third = self.run_job(1, 40 * GB), self.run_job(1, 21 * GB), self.run_job(1, 20 * GB)
        self.assertEqual(self.states(first, second), ["running", "queued"])
        self.assertIn("needs 21 GB of memory, 20 GB are free", self.job(second)["reason"])
        self.assertEqual(self.job(third)["reason"], "in line after hil-4")

    def test_nobody_passes_the_first_one_in_the_line(self):
        self.run_job(40)
        big, small = self.run_job(20), self.run_job(1)
        self.assertEqual(self.states(big, small), ["queued", "queued"])

    def test_a_job_that_is_too_big_for_the_machine_runs_alone(self):
        small, big = self.run_job(1), self.run_job(96, 200 * GB)
        self.assertEqual(self.states(big), ["queued"])
        self.finish(small)
        self.pass_time(1)
        self.assertEqual(self.states(big), ["running"])

    def test_load_that_nobody_filed_makes_no_job_wait(self):
        self.unfiled = 48.0
        self.assertEqual(self.states(self.run_job(48)), ["running"])

    def test_after_waits_for_the_end_and_holds_nobody_up(self):
        first = self.run_job(1)
        later, other = self.run_job(1, after=[first]), self.run_job(1)
        self.assertEqual((self.states(later, other), self.job(later)["reason"]), (["queued", "running"], "after hil-1"))
        self.finish(first, code=1)  # also after a failure
        self.pass_time(1)
        self.assertEqual(self.states(first, later), ["failed", "running"])

    def test_now_skips_the_line_and_the_record_says_who_and_why(self):
        self.run_job(40)
        waits = self.run_job(20)
        urgent = self.run_job(30, now=True, why="demo in 10 minutes")
        self.assertEqual(self.states(waits, urgent), ["queued", "running"])
        self.assertEqual(self.job(urgent)["notes"], ["skipped_line"])
        self.assertEqual(self.job(urgent)["actions"], [
            {"at": NOON, "what": "skip", "person": "Ada Park", "reason": "demo in 10 minutes"}])
        self.call("start_now", {"id": waits}, "Ben Ortiz", "it is short")
        self.assertEqual(self.states(waits), ["running"])

    def test_now_does_not_pass_a_closed_machine(self):
        self.call("mark", {"state": "closed"}, "Ben Ortiz", "new disk")
        urgent = self.run_job(1, now=True, why="demo")
        self.assertEqual((self.states(urgent), self.job(urgent)["reason"]), (["queued"], "Ben Ortiz closed hil: new disk"))


class Exclusive(Machine):
    def test_it_waits_for_the_others_and_then_has_the_machine_alone(self):
        first = self.run_job(1)
        alone, late = self.run_job(4, exclusive=True, title="Timing run"), self.run_job(1)
        self.assertEqual(self.job(alone)["reason"], "needs hil alone, after hil-1")
        self.assertEqual(self.states(alone, late), ["queued", "queued"])
        self.finish(first)
        self.pass_time(1)
        self.assertEqual(self.states(alone, late), ["running", "queued"])
        self.assertEqual(self.job(late)["reason"], "hil-2 has hil alone")
        sent = [record for kind, record in self.queue.changed() if kind == "mark"][-1]
        self.assertEqual((sent["state"], sent["job"], sent["person"], sent["reason"], sent["until_at"]),
                         ("exclusive", "hil-2", "Ada Park", "Timing run", NOON + 3600))
        self.finish(alone)
        self.pass_time(2)
        self.assertEqual(self.states(alone, late), ["finished", "running"])
        sent = [record for kind, record in self.queue.changed() if kind == "mark"][-1]
        self.assertEqual((sent["state"], sent["job"]), ("open", None))
        self.assertGreater(sent["from_at"], NOON + 1)  # newer than the mark of the job, or the server keeps that one

    def test_what_a_person_declared_before_comes_back_after_it(self):
        self.call("mark", {"state": "reserved", "until_at": NOON + 9000, "until_kind": "declared"}, "Ada Park", "capture")
        alone = self.run_job(1, exclusive=True)
        self.assertEqual(self.queue.mark()["job"], alone)
        self.finish(alone)
        self.pass_time(1)
        self.assertEqual((self.queue.mark()["state"], self.queue.mark()["until_at"]), ("reserved", NOON + 9000))

    def test_a_spare_job_freezes_and_goes_on_after_it(self):
        spare, alone = self.run_job(48, spare=True), self.run_job(1, exclusive=True)
        self.assertEqual(self.states(spare, alone), ["paused", "running"])
        self.assertTrue(self.unit(spare).frozen)
        self.assertEqual(self.job(spare)["reason"], "hil-2 has hil alone")
        self.refused(self.call("resume", {"id": spare}), "hil-2 has hil alone")
        self.finish(alone)
        self.pass_time(1)
        self.assertEqual((self.states(spare), self.unit(spare).frozen), (["running"], False))
        self.assertEqual([action["what"] for action in self.job(spare)["actions"]], ["pause", "resume"])

    def test_a_spare_job_that_a_person_paused_stays_paused_after_it(self):
        spare = self.run_job(1, spare=True)
        self.call("pause", {"id": spare})
        alone = self.run_job(1, exclusive=True)
        self.finish(alone)
        self.pass_time(1)
        self.assertEqual((self.states(spare), self.unit(spare).frozen), (["paused"], True))

    def test_other_load_disturbs_only_an_exclusive_job_and_only_above_two_threads(self):
        normal = self.run_job(1)
        self.unfiled = 9.0
        self.pass_time(30)
        self.finish(normal)
        self.unfiled = 2.0
        alone = self.run_job(1, exclusive=True)
        self.pass_time(30)
        self.assertEqual([self.job(normal)["notes"], self.job(alone)["notes"]], [[], []])
        self.unfiled = 2.1
        self.pass_time(10)
        self.assertEqual(self.job(alone)["notes"], ["disturbed"])


class Spare(Machine):
    def test_it_never_makes_another_job_wait(self):
        running = self.run_job(48, 60 * GB, spare=True)
        waiting = self.run_job(48, 60 * GB, spare=True)
        normal = self.run_job(48, 60 * GB)
        self.assertEqual(self.states(running, waiting, normal), ["running", "queued", "running"])

    def test_it_waits_for_a_place_itself_and_uses_what_the_line_leaves(self):
        self.run_job(40)
        self.run_job(20)  # the first in the line
        small, big = self.run_job(8, spare=True), self.run_job(1, spare=True)
        self.assertEqual(self.states(small, big), ["running", "queued"])

    def test_it_runs_in_the_slice_that_stands_beside_all_other_work(self):
        self.run_job(1, spare=True)
        self.run_job(1)
        self.assertEqual(list(self.queue.active()), ["lhrespare-j1.slice", "lhre-j2.slice"])


class People(Machine):
    def test_a_stop_needs_a_name_and_a_reason(self):
        job = self.run_job(1)
        self.login = None  # an ssh key that nobody knows
        for op in ("stop", "pause", "resume", "start_now"):
            with self.subTest(op):
                self.refused(self.call(op, {"id": job}, person=None), "--for NAME")
                self.refused(self.call(op, {"id": job}, why=None), "--why TEXT")
        self.assertEqual((self.unit(job).terms, self.job(job)["actions"]), (0, []))

    def test_a_stop_says_who_and_why_and_waits_until_all_is_gone(self):
        job = self.run_job(1)
        self.call("stop", {"id": job}, "Ben Ortiz", "wrong branch")
        self.assertEqual(self.unit(job).terms, 1)
        self.finish(job, 143, "SIGTERM", gone=False)
        self.pass_time(29)
        self.assertEqual((self.states(job), self.unit(job).kills), (["running"], 0))
        self.pass_time(3)
        self.assertEqual(self.states(job), ["running"])
        self.assertGreater(self.unit(job).kills, 0)  # a container that ignores TERM
        self.unit(job).alive = False
        self.pass_time(1)
        record = self.job(job)
        self.assertEqual((record["state"], record["reason"], record["exit_code"]),
                         ("stopped", "stopped by Ben Ortiz: wrong branch", 143))
        self.assertEqual(record["ended_at"], NOON)  # the end of the main process
        self.assertEqual(record["actions"], [{"at": NOON, "what": "stop", "person": "Ben Ortiz", "reason": "wrong branch"}])

    def test_after_a_stop_systemd_can_forget_the_exit_code(self):
        job = self.run_job()
        self.call("stop", {"id": job})
        self.unit(job).alive = False
        self.pass_time(1)
        self.assertEqual((self.states(job), self.job(job)["exit_code"]), (["stopped"], None))

    def test_a_job_in_the_line_stops_at_once(self):
        self.run_job(48)
        job = self.run_job(1)
        self.call("stop", {"id": job}, "Ben Ortiz", "not needed")
        self.assertEqual((self.states(job), self.systemd.starts), (["stopped"], [1]))
        self.refused(self.call("stop", {"id": job}), "has ended already")

    def test_a_pause_frees_the_threads_and_keeps_the_memory(self):
        job, threads, memory = self.run_job(48, 30 * GB), self.run_job(40, GB), self.run_job(1, 40 * GB)
        self.call("pause", {"id": job}, "Ben Ortiz", "timing run first")
        self.assertEqual(self.states(job, threads, memory), ["paused", "running", "queued"])
        self.assertTrue(self.unit(job).frozen)
        self.call("resume", {"id": job})
        self.assertEqual((self.states(job), self.unit(job).frozen, self.job(job)["reason"]), (["running"], False, None))

    def test_the_end_of_the_main_process_ends_its_containers(self):
        job = self.run_job(1)
        self.unit(job).main_gone = True  # systemd did not see it yet
        self.pass_time(1)
        self.assertEqual((self.states(job), self.unit(job).terms), (["running"], 0))
        self.finish(job, gone=False)
        self.pass_time(1)
        self.assertEqual((self.states(job), self.unit(job).terms), (["running"], 1))
        self.unit(job).alive = False
        self.systemd.docker = {job}  # Docker needs a moment to see it
        self.pass_time(2)
        self.assertEqual(self.states(job), ["running"])
        self.systemd.docker = set()
        self.pass_time(1)
        self.assertEqual(self.states(job), ["finished"])

    def test_a_stop_waits_for_a_container_that_docker_still_makes(self):
        """Docker shows it only when it is ready, seconds after the job is gone."""
        stopped, ended = self.run_job(), self.run_job()
        self.pass_time(20)
        self.systemd.docker_calls = {1: self.clock.at, 2: self.clock.at}
        self.call("stop", {"id": stopped})
        self.finish(stopped, 143, "SIGTERM")
        self.finish(ended)
        self.pass_time(9)
        self.assertEqual(self.states(stopped, ended), ["running", "finished"])
        self.pass_time(1)
        self.assertEqual(self.states(stopped), ["stopped"])

    def test_docker_must_not_start_a_container_again_after_the_end(self):
        """With a restart policy, one started 34 times after each KILL, and stayed."""
        ends, stopped, shell = self.run_job(), self.run_job(), "hil-3"
        self.systemd.processes[100] = self.process()
        self.assertTrue(self.call("shell", {"title": "x"})["ok"])
        self.pass_time(1)
        self.assertEqual(self.systemd.docker_stops, [])
        self.systemd.docker.add(ends)
        self.finish(ends)
        self.call("stop", {"id": stopped})
        self.systemd.units["/cg/lhre-j3.slice/scope"].alive = False
        self.pass_time(1)
        self.assertEqual(sorted(self.systemd.docker_stops), [ends, stopped, shell])
        self.assertEqual(self.states(ends), ["running"])  # Docker is not done with it
        self.systemd.docker.clear()
        self.pass_time(2)
        self.assertEqual(self.states(ends), ["finished"])
        self.unit(ends).alive = True  # it came late
        self.pass_time(1)
        self.assertEqual(self.systemd.docker_stops[3:], [ends])
        # One that came after the first `docker stop`, and hears no TERM.
        self.pass_time(25)
        self.assertEqual(self.systemd.docker_stops.count(stopped), 1)
        self.pass_time(8)
        self.assertGreater(self.systemd.docker_stops.count(stopped), 1)

    def test_a_container_that_docker_starts_after_the_end_is_stopped(self):
        job = self.run_job(1)
        self.finish(job)
        self.pass_time(2)
        self.unit(job).alive = True
        self.pass_time(1)
        self.assertGreater(self.unit(job).kills, 0)

    def test_the_end_of_somebody_elses_job_needs_a_reason(self):
        job, end = self.run_job(1), {"kind": "declared", "low": NOON + 60, "high": NOON + 60}
        self.refused(self.call("set_end", {"id": job, "end": end}, "Ben Ortiz", None), "--why TEXT")
        self.assertTrue(self.call("set_end", {"id": job, "end": end}, "Ada Park", None)["ok"])
        self.assertEqual((self.job(job)["end"]["high"], self.job(job)["actions"][0]["what"]), (NOON + 60, "end"))


class Filing(Machine):
    def test_what_is_missing_comes_back_with_the_flag_to_add(self):
        end = {"kind": "declared", "low": NOON + 60, "high": NOON + 60}
        ask = {"title": "x", "command": ["true"], "cwd": "/w", "env": {}}
        for args, words in [({"title": " "}, ["-m"]), ({"command": []}, ["--"]), ({"personal": True}, ["--personal", "--ends"]),
                            ({"needs": {"exclusive": True}}, ["--exclusive", "--ends"]), ({"now": True}, ["--why"]),
                            ({"end": {"kind": "indefinite"}}, ["--why"]), ({"end": {**end, "high": NOON}}, ["over"]),
                            ({"needs": {"exclusive": True, "spare": True}, "end": end}, ["--spare"]),
                            ({"after": ["hil-77"]}, ["no job hil-77"]), ({"needs": {"threads": 0}}, ["args.needs.threads"])]:
            with self.subTest(args):
                self.refused(self.call("submit", {**ask, **args}, why=None), *words)
        self.login = None
        self.refused(self.call("submit", ask, person=None), "--for NAME")
        self.assertEqual(self.run_job(person="Cam Reyes"), "hil-1")  # a refusal uses no number
        self.assertEqual(self.systemd.lingers, self.peer.uid)  # so that a logout deletes none of its files
        for low, high in [(NOON + 60, NOON + 99_999_999), (NOON - 99_999_999, NOON + 60), (NOON + 90, NOON + 60)]:
            self.assertFalse(self.call("set_end", {"id": "hil-1", "end": {"kind": "declared", "low": low, "high": high}})["ok"])

    def test_the_record_has_what_the_team_sees(self):
        command = ("bash", "run.sh", "--token", "abc", "8")
        job = self.job(self.run_job(6, 5 * GB, "Gate  laps,\n #577", command, agent="tire", tool="Codex", refs=["#589", "#577"],
                                    cwd=str(self.root / "home/agents"), personal=True))
        contract.check_job(job)
        self.assertEqual((job["title"], job["person"], job["agent"], job["refs"], job["folder"], job["out"]),
                         ("Gate laps, #577", "Ada Park", "tire", ["#577", "#589"], "~/agents", "~/lhre-jobs/1"))
        self.assertEqual((job["command"], job["login"], job["filed_at"]), ("bash run.sh --token *** 8", self.login, NOON))

    def test_secrets_and_variables_are_in_no_file_but_the_one_for_the_start(self):
        self.run_job(48)
        self.run_job(1, command=("x", "--token", "hunter2"), env={"API": "hunter3"})
        self.assertEqual(self.systemd.files[2]["env"], {"API": "hunter3"})
        self.queue._store._db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        texts = [file.read_bytes() for file in self.root.rglob("*") if file.is_file()]
        self.assertGreater(len(texts), 1)
        self.assertFalse([text for text in texts if b"hunter" in text])

    def test_a_very_long_word_in_a_command_does_not_hold_the_queue(self):
        start = time.process_time()
        job = self.job(self.run_job(command=("x", "a" * 200000, "--token", "b" * 200000, "/p" * 99999)))
        self.assertLess(time.process_time() - start, 2)
        self.assertTrue(job["command"].startswith("x aaa"))
        self.assertNotIn("bbb", job["command"])

    def test_without_numbers_a_job_gets_those_of_the_last_one_like_it(self):
        ask = {"title": "x", "command": ["bash", "run.sh", "1"], "cwd": "/w", "env": {}, "needs": {}}
        first = self.call("submit", ask)["result"]
        self.assertEqual((first["needs"]["threads"], first["needs"]["memory"]), (12, 15 * GB))  # a quarter of the machine
        like = self.run_job(7, command=("bash", "run.sh", "2"))
        self.unit(like).memory_peak = 3 * GB
        self.finish(like)
        self.pass_time(1)
        again = self.call("submit", ask)["result"]
        self.assertEqual((again["needs"]["threads"], again["needs"]["memory"]), (7, 3 * GB))


class Caps(Machine):
    config = {"name": "telem-server", "takes_jobs": True, "caps": {
        "max_threads": 12, "max_memory": 16 * GB, "allow_exclusive": False, "low_priority": True, "ask": "--production"}}

    def test_the_machine_is_as_small_as_its_caps_and_asks_for_the_flag(self):
        self.refused(self.call("submit", {"title": "x", "command": ["true"], "cwd": "/w"}), "--production", "12 threads")
        first, second = self.run_job(8, production=True), self.run_job(5, production=True)
        self.assertEqual(self.states(first, second), ["running", "queued"])
        self.assertEqual(list(self.queue.active()), ["lhrespare-j1.slice"])  # low priority
        end = {"kind": "declared", "low": NOON + 60, "high": NOON + 60}
        self.refused(self.call("submit", {"title": "x", "command": ["true"], "cwd": "/w", "production": True,
                                          "needs": {"exclusive": True}, "end": end}), "no exclusive jobs")

    def test_a_machine_without_a_queue_takes_nothing(self):
        self.start_agentd(takes_jobs=False)
        self.refused(self.call("submit", {"title": "x", "command": ["true"], "cwd": "/w"}), "takes no jobs")


class WithServer(Machine):
    def mark(self, state, person, at, **more):
        return marks.new("hil", state, person=person, reason="claimed in Slack", from_at=at, **more)

    def server_marks(self, mark):
        self.server_says(machines=[{"name": "hil", "mark": mark}, {"name": "red-mesa", "mark": marks.new("red-mesa")}])
        self.pass_time(1)


class Marks(WithServer):
    def test_what_each_state_lets_start(self):
        for state, ada, ben in [("reserved", "running", "queued"), ("paused", "queued", "queued"),
                                ("closed", "queued", "queued"), ("exclusive", "queued", "queued")]:
            with self.subTest(state):
                self.assertTrue(self.call("mark", {"state": state}, "Ada Park", "capture")["ok"])
                jobs = self.run_job(person="Ada Park"), self.run_job(person="Ben Ortiz")
                self.assertEqual(self.states(*jobs), [ada, ben])
                self.call("mark", {"state": "open"}, "Ada Park", "done")
                self.assertEqual(self.states(*jobs), ["running", "running"])

    def test_running_jobs_go_on_when_the_queue_is_paused(self):
        job = self.run_job()
        self.call("mark", {"state": "paused"})
        self.pass_time(400)
        self.assertEqual((self.states(job), self.unit(job).frozen), (["running"], False))

    def test_a_mark_needs_a_name_a_reason_and_a_machine_that_exists(self):
        self.login = None
        self.refused(self.call("mark", {"state": "closed"}, person=None), "--for NAME")
        self.refused(self.call("mark", {"state": "closed"}, why=None), "--why TEXT")
        self.refused(self.call("mark", {"state": "closed", "machine": "hli"}), "There is no machine hli", "hil")
        for until, kind in [(NOON + 60, None), (NOON + 60, "indefinite"), (None, "declared"), (None, "approximate"),
                            (NOON - 1, "declared"), (NOON + 99_999_999, "declared")]:
            with self.subTest(until=until, kind=kind):
                self.assertFalse(self.call("mark", {"state": "closed", "until_at": until, "until_kind": kind})["ok"])
        self.assertEqual(self.queue.mark()["state"], "open")

    def test_a_mark_ends_at_its_exact_end_only(self):
        for kind, state in [("declared", "open"), ("approximate", "closed"), ("indefinite", "closed")]:
            with self.subTest(kind):
                until = self.clock.at + 60 if kind != "indefinite" else None
                self.call("mark", {"state": "closed", "until_at": until, "until_kind": kind})
                self.pass_time(59)
                self.assertEqual(self.queue.mark()["state"], "closed")
                self.queue.changed()
                self.pass_time(1)
                self.assertEqual(self.queue.mark()["state"], state)
                sent = [mark["state"] for kind, mark in self.queue.changed() if kind == "mark"]
                self.assertEqual(sent, ["open"] if state == "open" else [])

    def test_the_newest_mark_wins_wherever_it_comes_from(self):
        self.server_marks(self.mark("closed", "Ben Ortiz", NOON - 50))
        self.assertEqual(self.queue.mark()["state"], "closed")
        self.call("mark", {"state": "open"}, "Ada Park", "it works again")
        self.server_marks(self.mark("closed", "Ben Ortiz", NOON - 40))  # the server does not know ours yet
        self.assertEqual(self.queue.mark()["state"], "open")
        self.server_marks(self.mark("closed", "Ben Ortiz", self.clock.at + 1))
        self.assertEqual(self.queue.mark()["state"], "closed")
        self.start_agentd()
        self.assertEqual(self.queue.mark()["state"], "closed")

    def test_each_mark_that_goes_out_is_newer_than_all_before_it(self):
        """The newest one wins on the site. With an older one, it showed `open` during an exclusive job."""
        sent = []

        def send():
            sent.extend(mark for kind, mark in self.queue.changed() if kind == "mark")
        first, second = self.run_job(exclusive=True), self.run_job(exclusive=True)
        send()
        self.finish(first)
        self.clock.at += 0.4  # the second one starts in the same second
        self.queue.tick()
        send()
        self.assertEqual((sent[-1]["job"], self.queue.mark()["from_at"]), (second, sent[-1]["from_at"]))
        end = {"kind": "declared", "low": NOON + 9000, "high": NOON + 9000}
        self.call("set_end", {"id": second, "end": end}, "Ada Park", None)
        self.call("mark", {"state": "closed"})
        third = self.run_job(exclusive=True)
        self.finish(second)
        self.queue.tick()
        self.call("mark", {"state": "open"})  # this starts the third one
        send()
        self.assertEqual([mark["job"] or mark["state"] for mark in sent],
                         [first, "open", second, second, "closed", second, "closed", "open", third])
        times = [mark["from_at"] for mark in sent]
        self.assertEqual(times, sorted(set(times)))
        self.start_agentd()
        self.assertEqual(self.queue.mark()["from_at"], times[-1])

    def test_the_site_says_for_all_the_time_that_an_exclusive_job_has_the_machine(self):
        """The newest mark wins there. After any other one, it said `open` while the job ran."""
        job = self.run_job(exclusive=True)
        changes = [lambda: self.call("mark", {"state": "open"}),
                   lambda: self.call("mark", {"state": "reserved", "until_at": self.clock.at + 5, "until_kind": "declared"}),
                   lambda: self.pass_time(6),  # it runs out
                   lambda: self.server_marks(self.mark("closed", "Ben Ortiz", self.clock.at + 30))]  # from the site or from Slack
        newest = 0
        for change in changes:
            self.queue.changed()
            change()
            sent = [mark for kind, mark in self.queue.changed() if kind == "mark"]
            self.assertEqual(sent[-1]["job"], job)
            self.assertEqual([mark["from_at"] for mark in sent], sorted({newest, *(mark["from_at"] for mark in sent)} - {newest}))
            newest = sent[-1]["from_at"]
        self.assertEqual(self.queue.mark()["from_at"], newest)
        self.assertGreater(newest, self.clock.at + 28)  # also later than the one from the site, which has another clock
        self.finish(job)
        self.pass_time(1)
        self.assertEqual(self.queue.mark()["state"], "closed")

    def test_a_slow_clock_does_not_lose_a_mark_of_the_site(self):
        late = self.mark("closed", "Ben Ortiz", NOON + 900)
        self.server_marks(late)
        self.assertEqual((self.queue.mark()["state"], self.queue.mark()["from_at"] < NOON + 9), ("closed", True))
        self.assertIn("behind the clock of the server", " ".join(self.queue.news()))
        self.call("mark", {"state": "open"}, "Ada Park", "it works")
        for _ in range(2):  # the same mark in the next answers, and after a restart
            self.server_marks(late)
            self.assertEqual(self.queue.mark()["state"], "open")
            self.start_agentd()

    def test_our_own_exclusive_job_does_not_come_back_from_the_server(self):
        job = self.run_job(exclusive=True)
        ours = self.queue.mark()
        self.finish(job)
        self.pass_time(1)
        self.server_marks({**ours, "from_at": self.clock.at + 5})
        self.assertEqual(self.queue.mark()["state"], "open")

    def test_a_mark_for_another_machine_goes_out_and_changes_nothing_here(self):
        self.server_marks(None)
        self.queue.changed()
        self.call("mark", {"state": "closed", "machine": "red-mesa"}, "Ada Park", "game server")
        self.assertEqual([(kind, mark["machine"], mark["state"]) for kind, mark in self.queue.changed()],
                         [("mark", "red-mesa", "closed")])
        self.assertEqual(self.queue.mark()["state"], "open")


class GiveWay(WithServer):
    config = {"name": "hil", "takes_jobs": True, "yields": True}

    def pass_time(self, seconds, step=1):
        """The program on the screens says all the time that the computer is free."""
        for _ in range(0, seconds, step):
            self.host("free")
            super().pass_time(min(seconds, step))

    def start_agentd(self, **config):
        super().start_agentd(**config)
        self.host("free")

    def test_a_claim_freezes_at_once_and_stops_after_five_minutes(self):
        ours, theirs = self.run_job(person="Ada Park"), self.run_job(person="Dee Ito")
        self.server_marks(self.mark("reserved", "Dee Ito", NOON + 1))
        self.assertEqual((self.states(ours, theirs), self.unit(ours).frozen), (["paused", "running"], True))
        self.pass_time(299)
        self.assertEqual(self.unit(ours).terms, 0)
        self.pass_time(2)
        self.assertEqual((self.unit(ours).terms, self.unit(ours).frozen), (1, False))
        self.finish(ours, 143, "SIGTERM")
        self.pass_time(1)
        self.assertEqual((self.job(ours)["state"], self.job(ours)["reason"]), ("stopped", "gave way to Dee Ito"))
        self.assertEqual(self.states(theirs), ["running"])

    def test_the_jobs_go_on_when_the_claim_ends_before_that(self):
        job = self.run_job(person="Ada Park")
        self.server_marks(self.mark("reserved", "Dee Ito", NOON + 1))
        self.pass_time(200)
        self.server_marks(self.mark("open", None, self.clock.at))
        self.assertEqual((self.states(job), self.unit(job).frozen), (["running"], False))
        self.server_marks(self.mark("reserved", "Dee Ito", self.clock.at))
        self.pass_time(200)  # the five minutes start again
        self.assertEqual(self.unit(job).terms, 0)

    def test_a_service_goes_on_until_the_stop(self):
        job = self.follow(SERVICE)
        unit = self.systemd.units[f"/cg/{SERVICE}"]
        self.server_marks(self.mark("reserved", "Dee Ito", NOON + 1))
        self.pass_time(298)
        self.assertEqual((self.states(job), unit.frozen, unit.terms), (["running"], False, 0))
        self.pass_time(4)
        self.assertEqual((unit.terms, unit.stopped_while_frozen), (1, False))
        unit.alive = False
        self.pass_time(2)
        self.assertEqual(self.job(job)["reason"], "gave way to Dee Ito")

    def test_a_claim_of_two_people_is_for_both(self):
        job = self.run_job(person="Ben Ortiz")
        self.server_marks(self.mark("reserved", "Dee Ito and Ben Ortiz", NOON + 1))
        self.assertEqual(self.states(job), ["running"])

    def test_an_exclusive_job_gives_way_too(self):
        job = self.run_job(exclusive=True)
        self.server_marks(self.mark("reserved", "Dee Ito", NOON + 1))
        self.assertEqual((self.states(job), self.queue.mark()["person"]), (["paused"], "Dee Ito"))
        self.queue.changed()
        self.server_marks(self.mark("reserved", "Ben Ortiz", NOON + 5))  # Ben takes it over, and the job stays out of it
        self.assertEqual([mark for kind, mark in self.queue.changed() if kind == "mark"], [])

    def test_a_machine_that_does_not_yield_lets_them_run(self):
        self.start_agentd(yields=False)
        job = self.run_job()
        self.server_marks(self.mark("reserved", "Dee Ito", NOON + 1))
        self.pass_time(400)
        self.assertEqual(self.states(job), ["running"])


class Ends(Machine):
    def test_how_a_job_ended(self):
        for end, lines, state, reason in [
            ({}, "", "finished", None), ({"code": 3}, "", "failed", "exit 3"),
            ({"code": 139, "signal": "SIGSEGV"}, "", "failed", "killed by SIGSEGV"),
            ({}, "=== step build exit 0\n=== step scoring exit 125\nALLDONE\n", "failed", "step scoring exited 125"),
            ({}, "=== [1/2] a exit 1\n=== [2/2] b exit 0\n", "finished", None)]:
            with self.subTest(reason or lines):
                job = self.run_job()
                self.print(job, lines)
                self.finish(job, **end)
                self.pass_time(1)
                record = contract.check_job(self.job(job))
                self.assertEqual((record["state"], record["reason"], record["exit_code"]), (state, reason, end.get("code", 0)))

    def test_a_job_without_memory_failed_whatever_its_script_says(self):
        job = self.run_job()
        self.unit(job).out_of_memory = 2
        self.finish(job)
        self.pass_time(1)
        self.assertEqual(self.job(job)["state"], "failed")
        self.assertIn("memory ran out", self.job(job)["reason"])

    def test_a_job_that_is_gone_without_an_exit_code_is_lost(self):
        job = self.run_job()
        self.unit(job).alive = False
        self.pass_time(1)
        self.assertEqual(self.states(job), ["lost"])

    def test_a_job_past_its_end_goes_on_with_a_note(self):
        job = self.run_job(personal=True)
        for _ in range(35):
            self.unit(job).cpu += 100
            self.pass_time(100, 100)
        self.pass_time(99, 99)
        self.assertEqual(self.job(job)["notes"], [])
        self.pass_time(1)
        self.assertEqual((self.states(job), self.job(job)["notes"]), (["running"], ["past_end"]))
        self.call("set_end", {"id": job, "end": {"kind": "declared", "low": NOON + 9999, "high": NOON + 9999}}, "Ada Park", None)
        self.assertEqual(self.job(job)["notes"], [])

    def test_it_stops_at_its_end_only_when_its_person_asked_for_that(self):
        job = self.run_job(personal=True, stop_at_end=True)
        self.pass_time(3600, 60)
        self.assertEqual(self.unit(job).terms, 1)
        self.finish(job, 143, "SIGTERM")
        self.pass_time(1)
        self.assertEqual(self.states(job), ["stopped"])

    def test_a_job_without_an_end_is_asked_again_each_week(self):
        job, week = self.run_job(end={"kind": "indefinite"}, why="game server"), 7 * 86400
        self.assertEqual((self.job(job)["end"]["high"], self.job(job)["end"]["basis"]), (NOON + week, "game server"))
        self.pass_time(week - 1, week)
        self.assertEqual(self.job(job)["actions"], [])
        self.pass_time(1)
        self.pass_time(week - 1, week)
        self.assertEqual([action["what"] for action in self.job(job)["actions"]], ["ask"])
        self.pass_time(1)
        self.assertEqual([action["what"] for action in self.job(job)["actions"]], ["ask", "ask"])
        self.assertEqual((self.states(job), "past_end" in self.job(job)["notes"]), (["running"], True))

    def test_a_job_that_does_nothing_for_15_minutes_is_stalled_until_it_does(self):
        quiet, works, prints = self.run_job(), self.run_job(), self.run_job()
        for minute in range(15):
            self.assertEqual([self.job(job)["notes"] for job in (quiet, works, prints)], [[], [], []], minute)
            self.print(prints, "still here\n")
            for _ in range(6):
                self.unit(quiet).cpu += 0.4  # 4% of one thread
                self.unit(works).cpu += 0.6
                self.pass_time(10)
        self.assertEqual([self.job(job)["notes"] for job in (quiet, works, prints)], [["stalled"], [], []])
        self.print(quiet, "line\n")
        self.pass_time(20)
        self.assertEqual(self.job(quiet)["notes"], [])


class Measured(Machine):
    def test_what_others_did_beside_it(self):
        job, other = self.run_job(), self.run_job()
        self.unfiled = 1.0
        for seconds, threads in [(100, 2), (100, 6)]:
            for _ in range(seconds // 10):
                self.unit(job).cpu += 50
                self.unit(other).cpu += threads * 10
                self.pass_time(10)
        beside = self.job(job)["other_load"]
        self.assertEqual((beside["max"], beside["jobs"]), (7.0, [other]))
        self.assertAlmostEqual(beside["mean"], 5.0, delta=0.2)
        self.assertEqual(self.job(job)["used"]["cpu_seconds"], 1000)

    def test_an_estimate_from_earlier_jobs_and_then_from_the_count(self):
        earlier = self.run_job(command=("bash", "gate.sh", "1"))
        self.print(earlier, "=== parallel 2\n" + "".join(f"=== [{n}/10] lap{n}\n" for n in range(1, 11)))
        for _ in range(20):
            self.unit(earlier).cpu += 100
            self.pass_time(50, 50)
        self.finish(earlier)
        self.pass_time(1)
        job = self.run_job(command=("bash", "gate.sh", "2"))
        self.assertEqual(self.job(job)["end"]["kind"], "unknown")  # one run without a count says too little
        start = self.clock.at
        self.print(job, "=== parallel 2\n=== [1/20] a\n")
        self.pass_time(1)
        end = self.job(job)["end"]  # 100 s for each of 20 laps
        self.assertEqual((end["kind"], end["basis"]), ("estimate", "hil-1"))
        self.assertAlmostEqual(end["low"] - start, 1200, delta=3)
        self.assertAlmostEqual(end["high"] - start, 2800, delta=3)
        self.print(job, "".join(f"=== [{n}/20] lap{n} exit 0\n" for n in range(1, 16)))
        self.jump(start + 1599 - self.clock.at)
        self.pass_time(1)
        end = self.job(job)["end"]  # 1600 x (20 + 1) / (15 + 1) = 2100 s, and 15% around it
        self.assertEqual(end["basis"], "15 of 20 runs")
        self.assertAlmostEqual(end["low"] - start, 1785, delta=3)
        self.assertAlmostEqual(end["high"] - start, 2415, delta=3)

    def test_a_job_that_was_frozen_says_nothing_about_the_next_one(self):
        for pause in (True, False):
            job = self.run_job()
            if pause:
                self.call("pause", {"id": job})
                self.call("resume", {"id": job})
            self.finish(job)
            self.pass_time(1)
        self.run_job()
        self.assertEqual([old["id"] for old in self.queue._jobs[3].own["history"]], ["hil-2"])

    def test_the_first_jobs_in_the_line_get_an_estimate_and_no_news_each_second(self):
        for _ in range(3):
            job = self.run_job()
            self.unit(job).cpu = 99
            self.pass_time(600, 300)
            self.finish(job)
            self.pass_time(1)
        runs = self.run_job(48)
        self.print(runs, "=== [1/10] a exit 0\n")
        waits = [self.run_job(48) for _ in range(25)]
        self.pass_time(31)
        # 31 s x (10 + 1/2) / (1 + 1/2) for the one that runs, and 600 s for each, all with 40% around it
        end, last = self.job(waits[0])["end"], self.job(waits[1])["end"]
        self.assertEqual((end["kind"], end["basis"]), ("estimate", "3 earlier runs of this kind"))
        self.assertAlmostEqual(end["high"] - self.job(runs)["end"]["high"], 600 * 1.4, delta=2)
        self.assertAlmostEqual(last["low"] - end["low"], 600 * 0.6, delta=2)
        self.assertEqual(self.job(waits[24])["end"]["kind"], "unknown")
        self.queue.changed()
        self.print(runs, "".join(f"=== [{n}/10] a exit 0\n" for n in range(2, 10)))
        sent = []
        for _ in range(240):  # the end of the one that runs moves by 1.3 s each second
            self.pass_time(1)
            sent += [record["id"] for _, record in self.queue.changed()]
        self.assertLess(sent.count(waits[0]), 5)

    def test_an_estimate_never_starts_in_the_past(self):
        job = self.run_job()
        self.print(job, "".join(f"=== [{n}/10] lap{n} exit 0\n" for n in range(1, 8)))
        self.pass_time(1)
        self.pass_time(999, 999)  # 1000 x (10 + 1/2) / (7 + 1/2) = 1400 s, and 40% around it: 840 to 1960 s
        self.assertEqual(self.job(job)["end"]["low"], self.clock.at)
        self.assertAlmostEqual(self.job(job)["end"]["high"], NOON + 1960, delta=3)

    def test_a_quiet_job_goes_out_only_each_30_seconds(self):
        self.run_job()
        self.pass_time(30)
        self.queue.changed()
        self.pass_time(29)
        self.assertEqual(self.queue.changed(), [])
        self.pass_time(1)
        self.assertEqual(len(self.queue.changed()), 1)

    def test_a_short_exclusive_job_hears_of_load_that_was_there_before(self):
        self.unfiled = 44.0
        self.assertEqual(self.job(self.run_job(exclusive=True))["notes"], ["disturbed"])

    def test_each_change_goes_out_with_a_higher_number(self):
        job = self.run_job()
        first = [(kind, record["id"], record["state"]) for kind, record in self.queue.changed()]
        self.assertEqual(first, [("job", job, "running")])
        before = self.job(job)["rev"]
        self.assertEqual(self.queue.changed(), [])
        self.call("pause", {"id": job})
        self.assertEqual([record["state"] for _, record in self.queue.changed()], ["paused"])
        self.assertGreater(self.job(job)["rev"], before)


class Ci(Machine):
    def test_ci_waits_for_an_exclusive_job_and_for_one_that_is_next(self):
        self.assertTrue(self.queue.ci_start({"run": 1}))
        alone = self.run_job(exclusive=True)
        self.assertEqual(self.job(alone)["reason"], "needs hil alone, after a CI job")
        self.assertFalse(self.queue.ci_start({"run": 2}))
        self.queue.ci_end()
        self.assertEqual(self.states(alone), ["running"])
        self.assertFalse(self.queue.ci_start({"run": 2}))
        self.finish(alone)
        self.pass_time(1)
        self.assertTrue(self.queue.ci_start({"run": 2}))

    def test_a_ci_job_that_never_says_its_end_holds_nobody_for_ever(self):
        self.queue.ci_start({"run": 1})
        alone = self.run_job(exclusive=True)
        self.pass_time(3599, 60)
        self.assertEqual(self.states(alone), ["queued"])
        self.pass_time(1)
        self.assertEqual(self.states(alone), ["running"])


class Adopt(Machine):
    def test_the_processes_of_a_login_move_into_the_job(self):
        self.systemd.processes = {7660: self.process(), 7661: self.process("session-9.scope")}
        job = self.call("adopt", {"pid": 7660, "title": "Sweep"}, "Ada Park", None)["result"]
        self.assertEqual((self.systemd.held, job["notes"], job["started_at"], job["command"], job["state"]),
                         ([7660, 7661], ["adopted"], NOON - 500, "python sweep.py", "starting"))
        self.pass_time(1)
        self.assertEqual(self.states("hil-1"), ["running"])
        scope = self.systemd.units["/cg/lhre-j1.slice/scope"]
        scope.alive = False
        self.pass_time(1)
        self.assertEqual((self.states("hil-1"), self.job("hil-1")["exit_code"]), (["finished"], None))
        self.assertIn("nobody knows its exit code", self.job("hil-1")["reason"])

    def test_a_container_stays_where_docker_looks_for_it(self):
        scope = f"docker-{'ab' * 32}.scope"
        self.systemd.units[f"/cg/{scope}"] = self.systemd.units[f"/cg/system.slice/{scope}"] = Unit()
        box = {"id": "ab" * 32, "image": "sim:1", "command": ["run_gate.sh"], "exit_code": 0, "running": True,
               "process": self.process(f"/cg/system.slice/{scope}", uid=0)}
        self.systemd.containers = {"gate": box, "ab" * 32: box}
        job = self.call("adopt", {"container": "gate", "title": "Gate"}, "Ada Park", None)["result"]
        self.assertEqual((list(self.queue.active()), job["image"]), ([scope], "sim:1"))
        self.refused(self.call("adopt", {"pid": 9, "title": "Gate"}), "no process 9")
        self.systemd.processes[9] = box["process"]
        self.refused(self.call("adopt", {"pid": 9, "title": "Gate"}), "part of hil-1 already")
        self.call("stop", {"id": job["id"]})
        self.assertEqual(self.systemd.units[f"/cg/{scope}"].terms, 1)
        self.systemd.units[f"/cg/{scope}"].alive = False
        self.systemd.containers["ab" * 32] = {**box, "exit_code": 143, "running": False}
        self.pass_time(1)
        self.assertEqual((self.states("hil-1"), self.job("hil-1")["exit_code"]), (["stopped"], 143))

    def test_the_system_and_the_work_of_other_users_are_no_jobs(self):
        self.systemd.processes = {1: self.process("/cg/system.slice/docker.service"), 2: self.process("/cg/user.slice/x", uid=77),
                                  3: self.process("/cg/ci.slice/user@1001.service")}
        self.refused(self.call("adopt", {"pid": 1, "title": "x"}, peer=ROOT), "part of the machine")
        self.refused(self.call("adopt", {"pid": 2, "title": "x"}), "another Linux user")
        self.refused(self.call("adopt", {"pid": 3, "title": "x"}, peer=ROOT), "part of the machine")

    def test_a_job_takes_only_what_belongs_to_its_person(self):
        """Anybody may stop a job. So with `adopt` and `stop`, a person could stop what belongs to others."""
        box = f"docker-{'ab' * 32}.scope"
        mine, service, root = self.process(), self.process("/cg/system.slice/kafka.service"), self.process(uid=0)
        theirs = self.process(f"/cg/user.slice/user-{self.peer.uid}1.slice/session-6.scope")
        for what, processes, words in [
                ("a service with a process of mine in it", {7: service}, "does not run in a login of yours, but in kafka.service"),
                ("a child with the rights of root", {7: mine, 8: root}, "Process 8 belongs to another Linux user"),
                ("a process with the rights of two users", {7: {**mine, "uid": None}}, "Process 7 belongs to another Linux user"),
                ("a login with a longer number", {7: theirs}, "does not run in a login of yours"),
                ("no process", {}, "There is no process 7")]:
            with self.subTest(what):
                self.systemd.processes = processes
                self.refused(self.call("adopt", {"pid": 7, "title": "x"}), words)
        # Docker looks for a container by its id, and a user can give a control group that name.
        self.systemd.processes = {7: self.process(f"user@1000.service/{box}")}
        self.systemd.units[f"/cg/system.slice/{box}"] = Unit()
        self.systemd.containers["ab" * 32] = {"id": "ab" * 32, "image": "x", "command": ["x"], "exit_code": 0, "running": True,
                                              "process": self.process(f"/cg/system.slice/{box}", uid=0)}
        self.systemd.in_docker_group = False
        self.refused(self.call("adopt", {"pid": 7, "title": "x"}), "group `docker`")
        self.refused(self.call("adopt", {"container": "ab" * 32, "title": "x"}), "group `docker`")
        self.systemd.in_docker_group = True
        box, self.systemd.containers["ab" * 32] = self.systemd.containers["ab" * 32], {
            **self.systemd.containers["ab" * 32], "process": self.process("/cg/system.slice/docker.service", uid=0)}
        self.refused(self.call("adopt", {"container": "ab" * 32, "title": "x"}), "no running container")
        self.assertEqual(self.queue.active(), {})
        self.systemd.containers["ab" * 32] = box
        self.assertTrue(self.call("adopt", {"container": "ab" * 32, "title": "x"})["ok"])

    def test_root_may_file_a_service(self):
        self.systemd.processes[7] = self.process("/cg/system.slice/render.service", uid=33)
        self.systemd.units["/cg/render.service"] = self.systemd.units["/cg/system.slice/render.service"] = Unit()
        self.assertTrue(self.call("adopt", {"pid": 7, "title": "x"}, peer=ROOT)["ok"])
        self.assertEqual(list(self.queue.active()), ["render.service"])

    def test_a_pid_that_goes_to_another_user_during_the_move(self):
        self.systemd.processes = {7: self.process()}
        self.systemd.moved_users = {self.peer.uid, 33}
        self.assertTrue(self.call("adopt", {"pid": 7, "title": "x"})["ok"])
        self.pass_time(1)
        self.assertEqual((self.states("hil-1"), self.queue.active()), (["failed"], {}))
        self.assertIn("another Linux user came in between", self.job("hil-1")["reason"])
        # We must not stop it. It would end a process that belongs to somebody else.
        self.pass_time(200)
        for unit in self.systemd.units.values():
            self.assertEqual((unit.terms, unit.kills), (0, 0))

    def test_systemd_needs_some_time_for_the_move(self):
        self.systemd.processes, self.systemd.late = {7: self.process()}, 2
        self.call("adopt", {"pid": 7, "title": "x"})
        self.pass_time(2)
        self.start_agentd()  # a crash in the middle
        self.assertEqual(self.states("hil-1"), ["starting"])
        self.pass_time(1)
        self.assertEqual(self.states("hil-1"), ["running"])

    def test_root_may_file_the_login_of_somebody_else_and_an_exclusive_job_has_the_machine(self):
        spare = self.run_job(spare=True)
        self.systemd.processes = {7: self.process(uid=33)}
        end = {"kind": "declared", "low": None, "high": NOON + 60}
        job = self.call("adopt", {"pid": 7, "title": "x", "needs": {"exclusive": True}, "end": end}, peer=ROOT)["result"]["id"]
        self.pass_time(1)
        self.assertEqual((self.states(job, spare), self.queue.mark()["job"]), (["running", "paused"], job))
        self.assertEqual([mark["job"] for kind, mark in self.queue.changed() if kind == "mark"], [job])

    def test_an_exclusive_container_has_the_machine_at_once(self):
        spare = self.run_job(spare=True)
        box = self.follow(BOX, needs={"exclusive": True}, end={"kind": "declared", "low": None, "high": NOON + 60})
        self.assertEqual((self.states(box, spare), [mark["job"] for kind, mark in self.queue.changed() if kind == "mark"]),
                         (["running", "paused"], [box]))

    def test_a_job_that_is_frozen_during_the_move_stays_frozen(self):
        self.systemd.processes, self.systemd.late = {7: self.process()}, 2
        self.call("adopt", {"pid": 7, "title": "x"})
        self.call("pause", {"id": "hil-1"})
        self.pass_time(9)
        self.assertEqual((self.states("hil-1"), self.unit("hil-1").frozen), (["paused"], True))

    def test_a_stop_during_the_move(self):
        self.systemd.processes, self.systemd.late = {7: self.process()}, 2
        self.call("adopt", {"pid": 7, "title": "x"})
        self.call("stop", {"id": "hil-1"})
        self.unit("hil-1").terms = 0  # systemd had nothing in the job to stop
        self.pass_time(4)
        self.assertEqual(self.unit("hil-1").terms, 1)

    def test_a_move_that_never_ends(self):
        self.systemd.processes, self.systemd.late = {7: self.process()}, 99
        self.assertTrue(self.call("adopt", {"pid": 7, "title": "x"})["ok"])
        self.pass_time(4)
        self.assertEqual((self.states("hil-1"), self.systemd.let_go_of), (["starting"], []))
        self.pass_time(3)
        self.assertEqual((self.states("hil-1"), self.systemd.let_go_of), (["failed"], ["/cg/lhre-j1.slice/scope"]))
        self.assertIn("did not move", self.job("hil-1")["reason"])
        self.assertEqual(self.queue.active(), {})

    def test_the_process_of_somebody_else_costs_no_look_at_all_processes(self):
        self.systemd.processes = {1: self.process("/cg/init.scope", uid=0), 2: self.process("/cg/user.slice/user-0.slice/x", uid=0)}
        for pid in (1, 2, 3):
            self.assertFalse(self.call("adopt", {"pid": pid, "title": "x"})["ok"])
        self.assertEqual(self.systemd.trees, 0)

    def test_work_that_ends_in_this_moment(self):
        self.refused(self.call("adopt", {"pid": 7, "title": "x"}, peer=ROOT), "no process 7 that runs")
        self.follow(SERVICE)
        self.call("stop", {"id": "hil-1"})
        self.systemd.units.clear()
        self.pass_time(1)
        self.refused(self.call("adopt", {"pid": 7, "title": "x"}, peer=ROOT), "has ended")
        self.assertEqual(self.queue.active(), {})

    def test_a_service_is_never_frozen(self):
        """To stop a service, systemd can start a program in its group. If it is frozen, systemd of the machine hangs."""
        job = self.follow(SERVICE)
        self.refused(self.call("pause", {"id": job}), "never freezes", "lhre stop hil-1")
        self.assertEqual((self.states(job), self.job(job)["actions"]), (["running"], []))
        self.call("stop", {"id": job})
        unit = self.systemd.units[f"/cg/{SERVICE}"]
        self.assertEqual((unit.terms, unit.frozen, unit.stopped_while_frozen), (1, False, False))
        self.start_again(SERVICE)
        self.refused(self.call("adopt", {"pid": 7, "title": "x", "needs": {"spare": True}}, peer=ROOT), "cannot be spare")
        self.pass_time(1)
        other = self.follow("vm-1.scope", needs={"spare": True})  # systemd starts nothing in a scope
        self.run_job(exclusive=True)
        self.assertEqual(self.states(other), ["paused"])

    def test_frozen_work_runs_again_before_systemd_stops_it(self):
        self.systemd.processes = {8: self.process()}
        self.call("adopt", {"pid": 8, "title": "x"})
        for job in ("hil-1", self.follow(BOX), self.run_job()):
            self.assertTrue(self.call("pause", {"id": job})["ok"])
        units = [self.unit("hil-1"), self.systemd.units[f"/cg/{BOX}"], self.unit("hil-3")]
        self.assertEqual([unit.frozen for unit in units], [True] * 3)
        for job in ("hil-1", "hil-2", "hil-3"):
            self.call("stop", {"id": job})
        self.assertEqual([(unit.terms, unit.stopped_while_frozen) for unit in units], [(1, False)] * 3)

    def test_what_starts_again_in_the_same_place_is_not_the_job(self):
        for name in (SERVICE, BOX):
            for seen_gone, stop in [(True, False), (False, False), (False, True)]:
                with self.subTest(name, seen_gone=seen_gone, stop=stop):
                    job = self.follow(name)
                    self.systemd.units[f"/cg/{name}"].cpu = 7.0
                    self.pass_time(11)
                    if stop:
                        self.call("stop", {"id": job})
                    self.systemd.units[f"/cg/{name}"].alive = False
                    if seen_gone:
                        self.pass_time(1)
                    unit = self.start_again(name)
                    self.pass_time(200)
                    self.assertEqual((unit.terms, unit.kills, unit.frozen), (0, 0, False))
                    record = self.job(job)
                    self.assertEqual((record["state"], record["exit_code"], record["used"]["cpu_seconds"]),
                                     ("stopped" if stop else "finished", None, 7.0))

    def test_a_service_that_starts_again_in_the_same_group(self):
        job = self.follow(SERVICE)
        unit = self.systemd.units[f"/cg/{SERVICE}"]
        unit.alive = False
        self.systemd.docker.add(job)  # so that the job is not done in the same second
        self.pass_time(1)
        unit.alive = True  # systemd did not take the group away in between
        self.pass_time(60)
        self.assertEqual((unit.terms, unit.kills, self.states(job)), (0, 0, ["finished"]))

    def test_a_stop_in_the_second_after_it_started_again(self):
        job = self.follow(BOX)
        unit = self.start_again(BOX)
        self.call("stop", {"id": job})
        self.pass_time(2)
        self.assertEqual((unit.terms, self.states(job)), (0, ["stopped"]))

    def test_after_a_crash_the_next_start_is_still_not_the_job(self):
        job = self.follow(SERVICE)
        self.systemd.units[f"/cg/{SERVICE}"].alive = False
        self.systemd.docker.add(job)  # so that the job is not done in the same second
        self.pass_time(1)
        unit = self.start_again(SERVICE)
        self.start_agentd()
        self.pass_time(1)
        self.systemd.docker.clear()
        self.pass_time(40)
        self.assertEqual((unit.terms, unit.kills, self.states(job)), (0, 0, ["finished"]))

    def test_a_shell_moves_only_its_own_caller(self):
        for process in (None, self.process(uid=0), self.process("/cg/system.slice/cron.service")):
            self.systemd.processes[100] = process
            self.assertFalse(self.call("shell", {"title": "gdb", "cwd": "/work"})["ok"])
        self.assertEqual(self.queue.active(), {})

    def test_a_name_of_a_container_cannot_be_a_request_to_docker(self):
        for name in ("x/json HTTP/1.0\r\nHost: y", "../images/json?x=", "a b", "", "x" * 200):
            self.assertFalse(self.call("adopt", {"container": name, "title": "x"})["ok"])
        self.assertEqual(self.systemd.asked, [])

    def test_a_shell_is_a_job_until_it_ends(self):
        self.systemd.processes[100] = self.process()
        answer = self.call("shell", {"title": "gdb", "cwd": "/work"}, "Ada Park", None)["result"]
        self.assertEqual((self.systemd.held, answer["cgroup"]), ([100], "/cg/lhre-j1.slice"))
        self.assertEqual((answer["env"]["LHRE_SLICE"], answer["env"]["LHRE_JOB_ID"]), ("lhre-j1.slice", "hil-1"))
        self.systemd.units["/cg/lhre-j1.slice/scope"].alive = False
        self.pass_time(2)
        self.assertEqual((self.states("hil-1"), self.job("hil-1")["reason"]), (["finished"], None))
        self.call("mark", {"state": "closed"}, "Ben Ortiz", "new disk")
        self.refused(self.call("shell", {"title": "gdb"}), "cannot wait in line", "new disk")


    def test_a_shell_ends_with_its_first_process(self):
        """Once, `sleep 300 &` in an exclusive shell held the machine after the exit."""
        self.systemd.processes[100] = self.process()
        end = {"kind": "declared", "low": None, "high": NOON + 600}
        self.call("shell", {"title": "gdb", "needs": {"exclusive": True}, "end": end})
        self.pass_time(5)
        self.assertEqual((self.states("hil-1"), self.queue.mark()["job"]), (["running"], "hil-1"))
        self.systemd.processes[100] = {**self.process(), "start": 78}  # the number belongs to another process now
        self.pass_time(1)
        self.assertEqual(self.unit("hil-1").terms, 1)
        self.unit("hil-1").alive = self.systemd.units["/cg/lhre-j1.slice/scope"].alive = False
        self.pass_time(1)
        self.assertEqual((self.states("hil-1"), self.queue.mark()["state"]), (["finished"], "open"))

    def test_adopted_work_goes_on_until_its_last_process_ends(self):
        self.systemd.processes = {7: self.process()}
        self.call("adopt", {"pid": 7, "title": "x"})
        self.pass_time(1)
        self.systemd.processes.clear()
        self.pass_time(5)
        self.assertEqual((self.states("hil-1"), self.unit("hil-1").terms), (["running"], 0))


class Crash(Machine):
    """agentd dies between two lines. The machine goes on, and a new agentd reads what it finds."""

    def test_nothing_changes_for_jobs_that_run_wait_or_are_frozen(self):
        runs, frozen, waits = self.run_job(20), self.run_job(28), self.run_job(40)
        self.call("pause", {"id": frozen})
        self.start_agentd()
        self.assertEqual(len(self.queue.changed()), 3)  # perhaps the last changes did not reach the outbox
        self.pass_time(1)
        self.assertEqual(self.states(runs, frozen, waits), ["running", "paused", "queued"])
        self.assertEqual(self.systemd.starts, [1, 2])
        self.finish(runs)
        self.pass_time(1)
        self.assertEqual(self.states(waits), ["running"])
        self.assertEqual(self.run_job(), "hil-4")

    def test_an_update_of_agentd_can_bring_new_fields(self):
        job = self.run_job()
        file = self.root / "run/lhre/jobs/1.json"
        kept = json.loads(file.read_text(encoding="utf-8"))
        for name in ("moves", "shell", "instance", "mark_at", "over"):
            del kept["own"][name]
        file.write_text(json.dumps(kept))
        self.start_agentd()
        self.finish(job, 7)
        self.pass_time(1)
        self.assertEqual(self.job(job)["reason"], "exit 7")

    def test_a_crash_before_the_start_reaches_systemd(self):
        with mock.patch.object(self.systemd, "start", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.run_job()
        self.start_agentd()
        self.pass_time(2)
        self.assertEqual((self.states("hil-1"), self.systemd.starts), (["running"], [1]))

    def test_a_crash_after_systemd_started_it(self):
        start = self.systemd.start

        def start_and_die(*args):
            start(*args)
            raise KeyboardInterrupt
        for ended in (False, True):
            with self.subTest(ended=ended):
                with mock.patch.object(self.systemd, "start", side_effect=start_and_die), self.assertRaises(KeyboardInterrupt):
                    self.run_job()
                job = f"hil-{1 + ended}"
                if ended:
                    self.finish(job, 4)
                self.start_agentd()
                self.pass_time(2)
                self.assertEqual(self.states(job), ["failed" if ended else "running"])
        self.assertEqual((self.systemd.starts, self.job("hil-2")["exit_code"]), ([1, 2], 4))

    def test_a_start_from_before_the_crash_that_is_still_on_its_way(self):
        with mock.patch.object(self.systemd, "start", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.run_job()
        self.start_agentd()
        self.systemd.fails = "Unit lhre-j1-main.service was already loaded or has a fragment file."
        self.pass_time(1)
        self.assertEqual(self.states("hil-1"), ["starting"])
        self.systemd.units["/cg/lhre-j1.slice"] = Unit()
        self.pass_time(1)
        self.assertEqual(self.states("hil-1"), ["running"])

    def test_a_job_that_ended_meanwhile_keeps_its_exit_code(self):
        job = self.run_job()
        self.finish(job, 5)
        self.jump(900)
        self.start_agentd()
        self.pass_time(1)
        self.assertEqual((self.job(job)["exit_code"], self.job(job)["ended_at"]), (5, NOON))

    def test_a_stop_goes_on(self):
        job = self.run_job()
        with mock.patch.object(self.systemd, "stop", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.call("stop", {"id": job}, "Ben Ortiz", "wrong branch")
        self.start_agentd()
        self.pass_time(1)
        self.assertEqual(self.unit(job).terms, 1)
        self.pass_time(31)
        self.assertGreater(self.unit(job).kills, 0)
        self.finish(job, 137, "SIGKILL")
        self.pass_time(1)
        self.assertEqual((self.job(job)["state"], self.job(job)["reason"]), ("stopped", "stopped by Ben Ortiz: wrong branch"))

    def test_a_crash_between_the_record_of_a_pause_and_the_freeze(self):
        job = self.run_job()
        with mock.patch.object(self.systemd, "freeze", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.call("pause", {"id": job})
        self.start_agentd()
        self.assertEqual((self.states(job), self.unit(job).frozen), (["paused"], True))

    def test_the_progress_does_not_count_twice(self):
        job = self.run_job()
        self.print(job, "=== [1/3] a exit 0\n=== [2/3] b ex")
        self.pass_time(1)
        self.start_agentd()
        self.assertIn("[1/3] a", self.job(job)["log_tail"])  # the copy for a crash leaves it out
        self.print(job, "it 1\n")
        self.pass_time(1)
        self.assertEqual({k: self.job(job)["units"][k] for k in ("done", "failed", "total")}, {"done": 2, "failed": 1, "total": 3})

    def restart(self, boot_id):
        self.systemd.boot_id, self.systemd.units, self.systemd.files = boot_id, {}, {}
        for file in (self.root / "run/lhre/jobs").iterdir():
            file.unlink()
        self.start_agentd()
        self.pass_time(2)

    def test_after_a_restart_of_the_machine_what_ran_is_lost_and_what_waited_goes_on(self):
        runs, waits, secret = self.run_job(48), self.run_job(1, env={"SEED": "4"}, command=("bash", "a b.sh")), self.run_job(1, env={"HF_TOKEN": "hunter2"})
        before, kept = dict(self.systemd.filed[2]), self.root / "var/lib/lhre/again"
        self.assertEqual([oct(path.stat().st_mode & 0o777) for path in (kept, kept / "2.json")], ["0o700", "0o600"])
        self.restart("b2")
        self.assertEqual(self.states(runs, waits, secret), ["lost", "running", "lost"])
        self.assertEqual((self.systemd.filed[2], self.systemd.starts), (before, [1, 2]))
        self.assertEqual(self.job(runs)["reason"], "hil restarted")
        self.assertRegex(self.job(secret)["reason"], "HF_TOKEN looks like a secret.*File it again")
        self.assertFalse([file for file in (self.root / "var").rglob("*") if file.is_file() and b"hunter2" in file.read_bytes()])
        # It runs now. So after the next restart, it is lost, and it never starts a second time.
        self.assertEqual(list(kept.iterdir()), [])
        self.restart("b3")
        self.assertEqual((self.states(waits), self.systemd.starts), (["lost"], [1, 2]))

    def test_no_number_comes_again_after_the_power_went_away(self):
        """The last seconds are not on the disk then. But the server has those jobs."""
        self.assertEqual(self.run_job(), "hil-1")
        self.start_agentd()
        self.assertEqual(self.run_job(), "hil-2")
        self.restart("b2")
        self.assertEqual(self.run_job(), "hil-23")
        self.start_agentd()
        self.assertEqual(self.run_job(), "hil-24")
        self.restart("b3")
        self.restart("b4")
        self.assertEqual(self.run_job(), "hil-65")

    def test_a_job_that_starts_when_the_power_goes_never_starts_two_times(self):
        """The file is still there, if the machine stops between the start and the end of the file."""
        job = self.run_job()
        file = self.root / "var/lib/lhre/again/1.json"
        file.write_text(json.dumps(self.systemd.filed[1]))
        self.restart("b2")
        self.assertEqual((self.states(job), self.systemd.starts, file.exists()), (["lost"], [1], False))

    def test_a_job_that_systemd_refuses_says_why(self):
        self.systemd.fails = "Failed to start transient service unit: no such user"
        job = self.run_job()
        self.assertEqual(self.states(job), ["failed"])
        self.assertIn("no such user", self.job(job)["reason"])


class Shutdown(Machine):
    def test_jobs_are_lost_and_not_failed_when_the_machine_restarts(self):
        """systemd ends and refuses all jobs at a shutdown. agentd lives for some more seconds and saw failures."""
        end = {"kind": "declared", "low": NOON + 2, "high": NOON + 2}
        runs, waits, other = self.run_job(40), self.run_job(40), self.run_job(1, spare=True, end=end)
        self.systemd.stopping = True
        self.systemd.fails = "Failed to start transient service unit: Transaction for x.service/start is destructive"
        self.finish(runs, 143, "SIGTERM")
        self.pass_time(3)
        self.assertEqual((self.states(runs, waits), self.job(other)["notes"]), (["running", "queued"], []))
        self.systemd.boot_id, self.systemd.units, self.systemd.files = "b2", {}, {}
        self.systemd.stopping, self.systemd.fails = False, None
        self.start_agentd()
        self.pass_time(1)
        self.assertEqual(self.states(runs, waits), ["lost", "running"])

    def test_a_job_that_a_person_stopped_before_is_stopped(self):
        job = self.run_job()
        self.call("stop", {"id": job})
        self.systemd.stopping = True
        self.finish(job, 143, "SIGTERM")
        self.pass_time(1)
        self.assertEqual(self.states(job), ["stopped"])

    def test_work_that_lhre_did_not_start_is_lost_too(self):
        self.systemd.processes = {7: self.process()}
        self.call("adopt", {"pid": 7, "title": "x"})
        box = self.follow(BOX)
        self.pass_time(1)
        self.systemd.stopping = True
        for unit in self.systemd.units.values():
            unit.alive = False
        self.pass_time(3)
        self.assertEqual(self.states("hil-1", box), ["running", "running"])
        self.systemd.boot_id = "b2"
        self.start_agentd()
        self.assertEqual(self.states("hil-1", box), ["lost", "lost"])

    def test_a_job_that_cannot_start_because_of_the_shutdown_stays_in_the_line(self):
        self.systemd.stopping, self.systemd.fails = True, "Transaction for x.service/start is destructive"
        job = self.run_job()
        self.assertEqual((self.states(job), self.job(job)["started_at"]), (["queued"], None))

    def test_systemd_is_asked_only_when_something_ended(self):
        job = self.run_job()
        self.pass_time(50)
        self.assertEqual(self.systemd.looks, 0)
        self.finish(job)
        self.pass_time(5)
        self.assertEqual(self.systemd.looks, 1)


class Clocks(Machine):
    def test_a_clock_that_goes_back_an_hour_stops_nothing(self):
        job, ends = self.run_job(), self.run_job()
        self.pass_time(30)
        self.clock.at -= 3600
        self.queue.changed()
        self.unit(job).cpu = 50
        self.pass_time(31)
        self.assertEqual(self.job(job)["used"]["cpu_seconds"], 50)
        self.assertEqual({record["id"] for _, record in self.queue.changed()}, {job, ends})
        self.call("stop", {"id": job})
        self.clock.at -= 3600
        self.pass_time(32)
        self.assertGreater(self.unit(job).kills, 0)

    def test_a_mark_is_newer_than_the_last_one_also_after_a_clock_that_went_back(self):
        self.call("mark", {"state": "closed"})
        before = self.queue.mark()["from_at"]
        self.clock.at -= 3600
        self.start_agentd()
        self.call("mark", {"state": "open"})
        self.assertGreater(self.queue.mark()["from_at"], before)

    def test_files_that_a_power_cut_left_empty_do_not_stop_agentd(self):
        job = self.run_job()
        self.call("mark", {"state": "closed"})
        for name in ("mark.json", "last-number", "about.json"):
            (self.root / "var/lib/lhre" / name).write_text("")
        with self.assertLogs(level="WARNING"):
            self.start_agentd()
            self.assertEqual((self.states(job), self.run_job(), self.queue.mark()["state"]), (["running"], "hil-2", "open"))
            self.assertTrue(self.call("status")["ok"])


class Share(Machine):
    """No job and no person gets the time or the memory of all others."""

    def test_a_job_that_prints_without_end(self):
        job, read, sizes = self.run_job(), untrusted.read, []
        self.print(job, "y\n" * 8_000_000 + "=== step scoring exit 7\n")
        with mock.patch.object(untrusted, "read", lambda path, uid, offset=0, length=2**20: sizes.append(length) or read(path, uid, offset, length)):
            self.queue.tick()
        self.assertLess(sum(sizes), 3 * 2**20)
        self.finish(job)
        self.pass_time(20)
        self.assertEqual((self.job(job)["state"], self.job(job)["reason"]), ("failed", "step scoring exited 7"))

    def test_a_log_that_is_far_ahead_of_us(self):
        """A file with a hole has any size and no bytes."""
        job = self.run_job()
        self.print(job, "x\n")
        os.truncate(self.root / "home/lhre-jobs/1/log.txt", 2**40)
        self.print(job, "\n=== [1/2] a exit 0\n")
        start = time.process_time()
        self.pass_time(3)
        self.assertLess(time.process_time() - start, 2)
        self.assertEqual(self.job(job)["units"]["done"], 1)

    def test_a_job_that_prints_only_progress_leaves_time_for_the_others(self):
        *loud, quiet = [self.run_job() for _ in range(9)]
        for job in loud:
            self.print(job, "=== [1/9] a exit 0\n" * 60_000)
        self.print(quiet, "=== [1/2] b exit 0\n")
        read, reads, records = untrusted.read, [], []
        with mock.patch.object(untrusted, "read", lambda *args: reads.append(args) or read(*args)):
            for _ in range(5):
                start = time.process_time()
                self.pass_time(1)
                self.assertLess(time.process_time() - start, 0.5)
        self.assertLess(len(reads), 5 * 5)  # four of them have the 2000 lines of a tick
        self.assertEqual(self.job(quiet)["units"]["done"], 1)  # each tick begins with another job
        for _ in range(10):
            self.pass_time(1)
            records += [record["id"] for _, record in self.queue.changed()]
        self.assertIn(records.count(loud[0]), (2, 3))  # each 5 s, and not each second

    def test_a_step_that_failed_in_the_middle_of_a_long_log(self):
        job = self.run_job()
        self.print(job, "y\n" * 2_000_000 + "=== step scoring exit 7\n" + "y\n" * 2_000_000)
        self.finish(job)
        self.pass_time(12)
        self.assertEqual(self.job(job)["reason"], "step scoring exited 7")

    def test_numbers_and_lines_that_no_honest_job_prints(self):
        job = self.run_job()
        self.print(job, f"=== [3/{'9' * 400}] x\n=== parallel {'9' * 5000}\n=== step a exit {'9' * 5000}\n=== result a{' ' * 50_000}x\n")
        start = time.process_time()
        self.pass_time(3)
        self.assertLess(time.process_time() - start, 1)
        self.assertEqual((self.queue.news(), self.job(job)["units"], self.job(job)["steps"][0]["exit_code"]), ([], None, None))
        self.print(job, "=== [1/9999999] x exit 0\n")
        self.pass_time(100)
        self.assertEqual(self.job(job)["end"]["kind"], "unknown")  # an estimate of 30 years

    def test_a_record_of_any_job_is_small_enough_for_the_server(self):
        text = "\U0001f600" * 9000
        answer = self.call("submit", {"title": text, "command": [text] * 9, "cwd": "/" + "\u6f22" * 1000, "env": {}, "agent": text, "refs": [text] * 50},
                           person=text, why=text)
        job = answer["result"]["id"]
        for n in range(700):
            self.print(job, f"=== [{n}/700] {n}{text[:300]}\n=== step {n}{text[:300]} exit {n % 2}\n=== result {text[:999]}\n")
        for _ in range(250):
            self.call("set_end", {"id": job, "end": {"kind": "indefinite"}}, text, text)
        self.refused(self.call("pause", {"id": job}), "only stop it")
        self.print(job, "\x01" * 70_000)
        self.pass_time(40)
        self.assertTrue(self.call("stop", {"id": job})["ok"])
        record = [record for kind, record in self.queue.changed() if kind == "job"][-1]
        self.assertGreater(len(record["log_tail"]), 9000)
        # /run is memory. The log itself has the tail of a job that runs.
        kept = json.loads((self.root / f"run/lhre/jobs/{job.rpartition('-')[2]}.json").read_text(encoding="utf-8"))["record"]
        self.assertEqual((kept["rev"], kept["log_tail"]), (record["rev"], ""))
        self.assertEqual(ingest.check({"kind": "job", "record": record}, "hil", {"hil": False}, self.clock.at)[1]["id"], job)
        self.assertEqual((len(record["steps"]), len(record["units"]["items"])), (200, 500))
        self.assertLess(len(record["command"]), 21_000)
        self.finish(job)
        self.pass_time(60)
        self.assertEqual(self.states(job), ["stopped"])

    def test_the_last_lines_of_a_job_with_very_many(self):
        """400,000 steps, and then the one that failed: once, the job was `finished`."""
        for end in ("\n", ""):
            job = self.run_job()
            self.print(job, "".join(f"=== step s{n} exit 0\n" for n in range(60_000)) + "=== step last exit 3" + end)
            self.finish(job)
            self.systemd.docker.add(job)  # Docker needs some time more
            self.pass_time(40)
            self.systemd.docker.clear()
            self.pass_time(1)
            self.assertEqual((self.job(job)["state"], self.job(job)["reason"]), ("failed", "step last exited 3"))
            self.assertEqual(sum(step["name"] == "last" for step in self.job(job)["steps"]), 1)

    def test_a_step_that_failed_counts_also_after_many_good_ones(self):
        job = self.run_job()
        self.print(job, "=== step first exit 9\n" + "".join(f"=== step s{n} exit 0\n" for n in range(900)))
        self.finish(job)
        self.pass_time(9)
        self.assertEqual(self.job(job)["reason"], "step first exited 9")

    def test_how_many_jobs_one_user_can_run(self):
        with mock.patch("lhre_machines.jobs.queue.MOST_RUNNING", 3):
            self.systemd.threads = 2
            self.start_agentd()
            self.systemd.processes[100] = self.systemd.processes[7] = self.process()
            jobs = [self.run_job(why="x", now=True) for _ in range(4)]
            self.assertEqual(self.states(*jobs), ["running"] * 3 + ["queued"])
            self.assertEqual(self.job(jobs[3])["reason"], "3 jobs of its Linux user run already")
            self.refused(self.call("adopt", {"pid": 7, "title": "x"}), "3 jobs of your Linux user")
            self.refused(self.call("shell", {"title": "x"}), "3 jobs of your Linux user")
            # It holds nobody else up.
            self.queue._threads = 48
            other = self.call("submit", {"title": "x", "command": ["x"], "cwd": "/w"}, peer=Peer(9, self.peer.uid + 1, 1))["result"]
            self.assertEqual(other["state"], "running")
            self.finish(jobs[0])
            self.pass_time(2)
            self.assertEqual(self.states(jobs[3]), ["running"])
        # A large machine can have a job on each thread.
        self.systemd.threads = 96
        self.start_agentd()
        self.assertEqual(self.queue._most_running, 96)

    def test_folders_that_somebody_made_before(self):
        folder = self.root / "home/lhre-jobs"
        for number in (1, 2, 3, 4):
            (folder / str(number)).mkdir(parents=True)
        with mock.patch.object(calls, "NUMBERS", 3):
            self.refused(self.call("submit", {"title": "x", "command": ["x"], "cwd": "/w"}), "~/lhre-jobs")
            (folder / "3").rmdir()
            self.assertEqual(self.run_job(), "hil-3")

    def test_a_log_that_begins_again(self):
        """A log in memory does that when it is full."""
        job = self.run_job()
        self.print(job, "=== [1/3] a\n" + "x" * 100 + "\n")
        self.pass_time(1)
        offset = self.call("log", {"id": job})["result"]["next"]
        (self.root / "home/lhre-jobs/1/log.txt").write_text("=== [2/3] b\n")
        self.pass_time(1)
        self.assertEqual([unit["name"] for unit in self.job(job)["units"]["items"]], ["a", "b"])
        self.assertEqual(self.call("log", {"id": job, "offset": offset})["result"]["text"], "=== [2/3] b\n")

    def test_how_many_jobs_and_bytes_one_user_can_file(self):
        with mock.patch.multiple(calls, JOBS=3, LARGEST_START=5000, WAIT_WITH=9000):
            self.assertIn("2 MB", self.call("submit", {"title": "x", "command": ["x"], "cwd": "/w", "env": {"A": "b" * 5000}})["error"])
            self.run_job(48)
            self.run_job(1, env={"A": "b" * 4900})
            self.refused(self.call("submit", {"title": "x", "command": ["x"], "cwd": "/w", "env": {"A": "b" * 4900}}), "hold")
            self.run_job()
            self.refused(self.call("submit", {"title": "x", "command": ["x"], "cwd": "/w"}), "3 jobs of your Linux user")
            self.call("stop", {"id": "hil-3"})
            self.assertEqual(self.states(self.run_job()), ["queued"])

    def test_a_long_line_costs_nothing_while_nothing_changes(self):
        """A thousand jobs can wait. Once, each tick looked at all of them, and each start sent all of them again."""
        first = self.run_job(48)
        for _ in range(300):
            self.run_job(48)
        self.pass_time(60)
        self.queue.changed()
        looks, look = [], self.queue._waits_for
        with mock.patch.object(self.queue, "_waits_for", lambda *args: looks.append(1) or look(*args)):
            self.pass_time(9)
            self.assertEqual((len(looks), self.queue.changed()), (0, []))
            self.finish(first)
            self.pass_time(2)
        self.assertEqual(self.states("hil-2", "hil-3", "hil-300"), ["running", "queued", "queued"])
        self.assertEqual(self.job("hil-300")["reason"], "in line after hil-299")
        self.assertLess(len(self.queue.changed()), 6)

    def test_many_jobs_that_may_start_together_start_in_several_ticks(self):
        self.call("mark", {"state": "closed"})
        jobs = [self.run_job() for _ in range(12)]
        self.call("mark", {"state": "open"})
        self.assertEqual(self.states(*jobs).count("running"), 5)
        self.pass_time(2)
        self.assertEqual(self.states(*jobs), ["running"] * 12)


class Disk(Machine):
    def fill(self):
        """SQLite gives the error of a full disk at the next new page."""
        pages = self.queue._store._db.execute("PRAGMA page_count").fetchone()[0]
        self.queue._store._db.execute(f"PRAGMA max_page_count = {pages}")

    def test_a_full_disk_stops_no_job_and_the_person_hears_about_it(self):
        self.run_job(title="before")
        self.fill()
        self.finish("hil-1", 6)
        answer = self.call("submit", {"title": "x" * 200, "command": ["y"] * 9000, "cwd": "/w"})
        self.assertEqual(answer["result"]["state"], "running")
        self.assertIn("full", answer["warning"])
        self.assertIn("full", self.queue.news()[0])
        self.finish("hil-2", 3)
        self.pass_time(1)
        self.start_agentd()  # the record is only in memory now, and a new agentd finds it there
        self.assertEqual((self.job("hil-1")["exit_code"], self.job("hil-2")["exit_code"]), (6, 3))
        self.assertNotIn("warning", self.call("get", {"id": "hil-2"}))
        self.pass_time(11)
        self.assertEqual(self.queue._store.get(2)[0]["exit_code"], 3)

    def test_a_broken_database_is_put_aside_and_numbers_go_on(self):
        job, over = self.run_job(40), self.run_job()
        self.finish(over)
        self.pass_time(1)
        self.queue.close()
        file = self.root / "var/lib/lhre/jobs.sqlite"
        file.write_bytes(b"this is not a database" * 500)
        self.start_agentd()
        self.assertEqual(self.states(job), ["running"])
        self.assertIn("broken", self.queue.news()[0])
        self.assertEqual(self.run_job(), "hil-3")
        self.assertEqual(next(file.parent.glob("jobs.sqlite.broken-*")).read_bytes()[:10], b"this is no")


class Read(Machine):
    def test_the_log_comes_in_parts_and_never_cuts_a_letter(self):
        job = self.run_job()
        self.print(job, "one\n")
        part = self.call("log", {"id": job, "offset": 0})["result"]
        self.assertEqual(part, {"text": "one\n", "next": 4, "ended": False})
        with open(self.root / "home/lhre-jobs/1/log.txt", "ab") as log:
            log.write("°".encode()[:1])
        part = self.call("log", {"id": job, "offset": 4})["result"]
        self.assertEqual((part["text"], part["next"]), ("", 4))

    def test_the_end_of_a_long_log_without_the_rest(self):
        job = self.run_job()
        self.print(job, "x\n" * 200_000 + "the end\n")
        part = self.call("log", {"id": job, "offset": -10})["result"]
        self.assertEqual((part["text"], part["next"]), ("x\nthe end\n", 400_008))
        self.assertEqual(self.call("log", {"id": job, "offset": -9_000_000})["result"]["text"][:4], "x\nx\n")
        self.assertEqual(self.call("log", {"id": job, "offset": part["next"]})["result"]["text"], "")

    def test_the_person_of_the_login_may_do_all_without_a_name(self):
        job, other = self.run_job(), self.run_job()
        for op, args in [("pause", {"id": job}), ("resume", {"id": job}), ("stop", {"id": job}),
                         ("set_end", {"id": other, "end": {"kind": "indefinite"}}), ("mark", {"state": "closed"})]:
            with self.subTest(op):
                answer = self.call(op, args, person=None)
                self.assertTrue(answer["ok"], answer)
        self.assertEqual([action["person"] for action in self.job(job)["actions"]], ["Ada Park"] * 3)
        self.assertEqual((self.job(other)["actions"][0]["person"], self.queue.mark()["person"]), ("Ada Park", "Ada Park"))
        self.call("mark", {"state": "open"}, person="Ben Ortiz")  # who says a name acts for that person
        self.assertEqual(self.queue.mark()["person"], "Ben Ortiz")
        for self.login in (None, {"at": 1, "from": "x", "person": None, "key": "k"}):
            self.refused(self.call("stop", {"id": other}, person=None), "Who wants to stop hil-2?", "--for NAME")
            self.refused(self.call("set_end", {"id": other, "end": {"kind": "indefinite"}}, person=None), "--for NAME")
            self.refused(self.call("mark", {"state": "closed"}, person=None), "--for NAME")

    def test_a_list_leaves_out_what_is_long(self):
        job = self.run_job()
        self.print(job, "=== [1/2] a exit 0\n")
        self.pass_time(31)
        self.assertEqual((len(self.job(job)["log_tail"]), len(self.job(job)["units"]["items"])), (19, 1))
        for found in (self.call("list")["result"], self.call("status")["result"]["jobs"]):
            self.assertEqual((found[0]["log_tail"], found[0]["units"]["items"], found[0]["units"]["done"]), ("", [], 1))

    def test_a_list_of_large_jobs_is_small(self):
        """Once, 500 of them held agentd for 48 s and took all its memory."""
        for _ in range(60):
            job = self.run_job(command=("echo", "x y " * 4000))
            record = self.queue._jobs[int(job.rpartition("-")[2])].record
            record["steps"] = [{"name": "s" * 99, "started_at": 1, "ended_at": 2, "exit_code": 0}] * 1000
            record["actions"] = [{"at": 1, "what": "end", "person": "Ada Park", "reason": "r" * 400}] * 200
            self.finish(job)
            self.pass_time(1)
            self.queue.changed()
        self.start_agentd()
        tracemalloc.start()
        try:
            found = self.call("list", {"limit": 100, "states": ["finished"]})["result"]
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertEqual((len(found), found[-1]["id"], len(found[-1]["command"])), (60, "hil-1", 300))
        self.assertLess(peak, 2_000_000)
        self.assertLess(len(json.dumps(found)), 60 * 2500)
        self.assertLess(len(json.dumps(self.call("status"))), 55 * 2500)
        self.assertEqual(len(self.job("hil-1")["steps"]), 1000)

    def test_old_jobs_come_into_the_memory_one_at_a_time(self):
        for _ in range(10):
            job = self.run_job()
            self.queue._jobs[int(job.rpartition("-")[2])].record["command"] = "x" * 3_000_000
            self.finish(job)
            self.pass_time(1)
        tracemalloc.start()
        try:
            self.assertEqual(len(list(self.queue._store.same_kind("bash run.sh"))), 10)
            self.assertLess(tracemalloc.get_traced_memory()[1], 12_000_000)
        finally:
            tracemalloc.stop()

    def test_a_link_in_place_of_the_log_shows_nothing(self):
        job = self.run_job()
        secret = self.root / "secret"
        secret.write_text("root only\n")
        folder = self.root / "home/lhre-jobs/1"
        folder.mkdir(parents=True)
        (folder / "log.txt").symlink_to(secret)
        self.assertEqual(self.call("log", {"id": job})["result"]["text"], "")
        self.finish(job)
        self.pass_time(1)
        self.assertEqual(self.job(job)["log_tail"], "")

    def test_old_jobs_are_still_there(self):
        for _ in range(55):
            self.finish(self.run_job())
            self.pass_time(1)
        self.queue.changed()
        self.print("hil-1", "old\n")
        self.assertEqual((self.states("hil-1"), self.call("log", {"id": "hil-1"})["result"]["text"]), (["finished"], "old\n"))
        found = self.call("list", {"states": ["finished"], "limit": 60})["result"]
        self.assertEqual([found[0]["id"], found[-1]["id"], len(found)], ["hil-55", "hil-1", 55])
        self.assertEqual([job["id"] for job in self.call("list", {"limit": 2})["result"]], ["hil-55", "hil-54"])

    def test_status_has_this_machine_now_and_the_others_from_the_server(self):
        (self.root / "var/lib/lhre/about.json").write_text(json.dumps({"role": "Simulation", "threads": 48}))
        other = {"id": "jet-sone-3", "machine": "jet-sone", "state": "running"}
        self.server_says(machines=[{"name": "hil", "mark": None, "measured": "idle", "online": False}, {"name": "jet-sone"}],
                         jobs=[other, {"id": "hil-1", "machine": "hil", "state": "queued"}])
        self.pass_time(1)
        job = self.run_job(personal=True)
        status = self.call("status")["result"]
        here = status["machines"][0]
        self.assertEqual((status["machine"], here["name"], here["role"], here["online"], here["mark"]["state"]),
                         ("hil", "hil", "Simulation", True, "open"))
        self.assertEqual(here["free"], {"low": NOON + 3600 + 1, "high": NOON + 3600 + 1, "text": ""})
        self.assertEqual([(j["id"], j["state"]) for j in status["jobs"]], [(job, "running"), ("jet-sone-3", "running")])


class Untrusted(WithServer):
    """`push` and the person of a job can write in some folders that agentd reads as root."""

    def test_a_status_of_any_form_breaks_nothing(self):
        job = self.run_job()
        file = self.root / "var/lib/lhre/inbox/status.json"
        file.parent.mkdir()
        good = self.mark("closed", "Ben Ortiz", NOON + 1)
        for text in ["", "[]", "7", "{", '{"machines": 5, "jobs": []}', "[" * 100000, '{"machines": [3, null, {"name": 4}], "jobs": [[]]}',
                     json.dumps({"machines": [{"name": "hil", "mark": {"state": "closed", "from_at": "soon"}}], "jobs": []}),
                     json.dumps({"machines": [{"name": "hil", "mark": {"state": ["closed"], "from_at": NOON}}], "jobs": []}),
                     json.dumps({"machines": [{"name": "hil", "mark": {**good, "from_at": 1e300}}], "jobs": []}),
                     json.dumps({"machines": [{"name": "hil", "mark": good}], "jobs": []}) + " " * (9 * 2**20)]:
            with self.subTest(text[:80]):
                file.write_text(text, encoding="utf-8")
                file.rename(file.with_suffix(".2"))
                file.with_suffix(".2").rename(file)
                self.pass_time(1)
                self.assertEqual((self.queue.mark()["state"], self.states(job)), ("open", ["running"]))
                self.assertEqual(self.call("status")["result"]["machines"][0]["name"], "hil")
        self.server_says(machines=[{"name": "hil", "mark": {**good, "person": {"a": 1}, "until_kind": "declared", "extra": 1}}])
        self.pass_time(1)
        self.assertEqual(self.queue.mark(), {**good, "person": None, "until_kind": None})

    def test_a_status_of_any_size(self):
        """It must fit in the memory of agentd, also as Python objects, and together with the one before it."""
        for size, name in [(2_900_000, "telem-server"), (3_100_000, "jet-sone")]:
            self.server_says(machines=[{"name": name, "mark": None}], jobs=[{"id": "x-1", "machine": "x", "state": "y" * size}])
            self.pass_time(1)
            self.assertEqual(self.queue._status["machines"][0]["name"], "telem-server")
        self.assertIn("not valid", self.queue.news()[0])

    def test_a_link_in_place_of_the_status_is_not_followed(self):
        real = self.root / "elsewhere.json"
        real.write_text(json.dumps({"machines": [{"name": "hil", "mark": self.mark("closed", "Ben Ortiz", NOON)}], "jobs": []}))
        (self.root / "var/lib/lhre/inbox").mkdir()
        (self.root / "var/lib/lhre/inbox/status.json").symlink_to(real)
        self.pass_time(1)
        self.assertEqual(self.queue.mark()["state"], "open")

    def test_a_person_here_wins_against_a_mark_with_a_wrong_clock(self):
        self.server_marks(self.mark("closed", "Ben Ortiz", self.clock.at + 50))
        self.assertEqual(self.queue.mark()["state"], "closed")
        self.call("mark", {"state": "open"}, "Ada Park", "it works")
        self.server_marks({**self.mark("closed", "Ben Ortiz", NOON + 50)})  # once more, from an old answer
        self.assertEqual(self.queue.mark()["state"], "open")

    def test_a_pipe_in_place_of_the_log_holds_nobody(self):
        job = self.run_job()
        folder = self.root / "home/lhre-jobs/1"
        folder.mkdir(parents=True)
        os.mkfifo(folder / "log.txt")
        self.pass_time(1)
        self.assertEqual(self.call("log", {"id": job})["result"]["text"], "")

    def test_a_fault_with_one_job_does_not_hold_the_others(self):
        bad, good = self.run_job(), self.run_job()
        self.finish(bad)
        self.systemd.exits[1] = {"strange": 1}
        self.finish(good)
        with self.assertLogs(level="ERROR"):
            self.pass_time(2)
        self.assertEqual(self.states(good), ["finished"])
        self.assertEqual(len([text for text in self.queue.news() if bad in text]), 1)

    def test_no_text_of_a_person_or_a_job_has_codes_for_a_terminal(self):
        """Else a reason can hide or change what the next person sees in `lhre show`."""
        bad = "a\x1b]0;x\x07\x9b2J\u202eb\u200b\nc"
        self.login = {**self.login, "key": bad}
        job = self.run_job(agent=bad, tool=bad, refs=[bad], person=bad, title=bad, cwd=f"/{bad}")
        self.print(job, f"=== [1/2] {bad.replace(chr(10), '')}\n=== step {bad.replace(chr(10), '')}\n")
        self.call("pause", {"id": job}, bad, bad)
        self.pass_time(1)
        found = json.dumps({**self.job(job), "log_tail": ""}, ensure_ascii=False)
        self.assertFalse([sign for sign in "\x1b\x07\x9b\u202e\u200b" if sign in found or json.dumps(sign)[1:-1] in found])

    def test_strange_signs_in_a_text_reach_neither_systemd_nor_the_database(self):
        job = self.job(self.run_job(title="a\0b\ud800\x1b[2J", command=("x\udc80",), person="Ada\nPark"))
        self.assertEqual((job["title"], job["command"], job["person"]), ("a b? [2J", "'x?'", "Ada Park"))


if __name__ == "__main__":
    unittest.main()
