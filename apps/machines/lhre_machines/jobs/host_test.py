"""The Beam machine gives way to people. The states are in CONTRACT.md, "A computer that people sit at"."""

import sys
import unittest
from unittest import mock

if sys.platform != "linux":
    raise unittest.SkipTest("the queue runs on Linux")

from lhre_machines import contract
from lhre_machines.agentd import Peer
from lhre_machines.jobs import marks
from lhre_machines.jobs.for_tests import GB, NOON, SERVICE, Machine


class Beam(Machine):
    config = {"name": "beam-machine", "takes_jobs": True, "yields": True}

    def setUp(self):
        super().setUp()
        self.screens("free")

    def screens(self, state, memory=50 * GB):
        """One line from the program on the screens."""
        answer = self.host(state, memory)
        self.assertTrue(answer["ok"], answer)
        return answer["result"]

    def pass_time(self, seconds, state=None, memory=50 * GB):
        """With `state`, the program goes on to say it, each 5 s."""
        for _ in range(0, seconds, 5 if state else seconds):
            super().pass_time(5 if state else seconds)
            if state:
                self.screens(state, memory)

    def leave(self, job, code=143, signal="SIGTERM"):
        """All processes of a job are gone after TERM."""
        self.finish(job, code, signal)
        super().pass_time(1)


class States(Beam):
    def test_jobs_start_only_while_the_computer_is_free(self):
        for state, words in [("used", "somebody uses beam-machine"), ("asking", "asks if somebody still uses it"),
                             ("hold", "somebody is at beam-machine")]:
            with self.subTest(state):
                self.screens(state)
                job = self.run_job()
                self.assertEqual(self.states(job), ["queued"])
                self.assertIn(words, self.job(job)["reason"])
                self.screens("free")
                self.assertEqual(self.states(job), ["running"])

    def test_the_status_says_that_it_takes_jobs_also_before_the_server_answers(self):
        here = self.call("status")["result"]["machines"][0]
        self.assertEqual((here["name"], here["takes_jobs"], here["sample"]), ("beam-machine", True, None))

    def test_a_hand_on_the_mouse_freezes_all_jobs_and_a_mistake_changes_nothing(self):
        jobs = [self.run_job(), self.run_job(spare=True), self.run_job(exclusive=False)]
        answer = self.screens("hold")
        self.assertEqual(self.states(*jobs), ["paused"] * 3)
        self.assertTrue(all(self.unit(job).frozen for job in jobs))
        self.assertEqual([job["state"] for job in answer["jobs"]], ["paused"] * 3)
        self.pass_time(290, "hold")
        self.screens("free")
        self.assertEqual(self.states(*jobs), ["running"] * 3)
        self.assertFalse(any(self.unit(job).frozen or self.unit(job).terms for job in jobs))
        self.assertEqual([self.job(job)["actions"] for job in jobs], [[], [], []])  # no news for the team

    def test_a_service_is_never_frozen(self):
        """To stop a frozen one, systemd of the whole machine could hang."""
        job = self.follow(SERVICE)
        unit = self.systemd.units[f"/cg/{SERVICE}"]
        for state in ("hold", "asking"):
            self.screens(state)
            self.pass_time(10, state)
            self.assertEqual((self.states(job), unit.frozen), (["running"], False))
        self.screens("used")
        self.assertEqual((unit.terms, unit.stopped_while_frozen), (1, False))

    def test_all_jobs_freeze_before_the_first_record(self):
        """A record can take long on a busy disk, and a person waits for the computer."""
        jobs, save, seen = [self.run_job() for _ in range(3)], self.queue._store.save, []

        def slow_save(*args):
            seen.append([self.unit(job).frozen for job in jobs])
            save(*args)
        with mock.patch.object(self.queue._store, "save", slow_save):
            self.screens("hold")
        self.assertEqual(seen[0], [True] * 3)

    def test_a_job_that_a_person_paused_stays_paused_after_a_hold(self):
        job = self.run_job()
        self.call("pause", {"id": job})
        self.screens("hold")
        self.screens("free")
        self.assertEqual((self.states(job), self.unit(job).frozen), (["paused"], True))

    def test_silence_counts_as_a_person(self):
        job = self.run_job()
        self.pass_time(19)
        self.assertEqual(self.states(job), ["running"])
        self.pass_time(1)
        self.assertEqual((self.states(job), self.unit(job).frozen), (["paused"], True))
        self.assertIn("does not answer", self.job(job)["reason"])
        self.pass_time(39)
        self.assertEqual(self.unit(job).terms, 0)
        self.pass_time(1)
        self.assertEqual(self.unit(job).terms, 1)

    def test_a_new_agentd_knows_what_the_screens_said_last(self):
        job = self.run_job()
        self.jump(3)
        self.start_agentd()
        self.pass_time(1)
        self.assertEqual((self.states(job), self.unit(job).frozen), (["running"], False))
        self.jump(30)
        self.start_agentd()
        self.pass_time(1)
        self.assertEqual(self.states(job), ["paused"])

    def test_before_the_first_word_nothing_starts(self):
        (self.root / "run/lhre/host.json").unlink()
        self.start_agentd()
        self.assertEqual(self.states(self.run_job()), ["queued"])

    def test_who_may_say_it_and_where(self):
        for peer, args in [(self.peer, {"state": "free"}), (Peer(1, 0, 0), {"state": "away"}), (Peer(1, 0, 0), {"state": "free", "max_memory": "all"}),
                           (Peer(1, 0, 0), {"state": "free", "max_memory": 0})]:
            with self.subTest(args):
                self.assertFalse(self.call("host", args, peer=peer)["ok"])
        self.start_agentd(yields=False)
        self.refused(self.host("free"), "yields")
        self.assertEqual(self.states(self.run_job()), ["running"])  # and no call is needed there

    def test_the_answer_says_what_runs(self):
        job = self.run_job(title="Gate laps", person="Ada Park")
        self.run_job(96)
        self.unit(job).memory_peak = 7 * GB
        self.jump(5)
        self.unit(job).cpu = 60
        answer = self.screens("free")
        self.assertEqual(answer, {"jobs": [{"id": job, "title": "Gate laps", "person": "Ada Park", "end": contract.UNKNOWN_END, "state": "running"}],
                                  "waiting": 1, "threads": 12.0, "memory": 7 * GB})

    def test_a_docker_build_of_a_job_is_not_the_work_of_a_person(self):
        """It runs in groups of Docker beside the job. The program on the screens would stop our own job for it."""
        docker, threads = self.systemd.build_groups, lambda: self.screens("free")["threads"]
        self.assertEqual(threads(), 0)
        job = self.run_job()
        self.jump(5)
        # Docker's service has the time of weeks. Only what it does from now on counts.
        self.assertEqual(threads(), 0)
        self.jump(5)
        docker["docker.service"] += 5
        docker["system.slice:docker:a1"] = 20
        self.assertEqual(threads(), 5.0)
        # One step ends, its group goes away, and the next step begins.
        self.jump(5)
        del docker["system.slice:docker:a1"]
        docker["system.slice:docker:b2"] = 15
        self.unit(job).cpu = 10
        self.assertEqual(threads(), 5.0)
        # Without a job of ours, a build is the work of somebody else.
        self.leave(job, 0, None)
        self.assertEqual(threads(), 0)
        self.jump(5)
        docker["system.slice:docker:b2"] += 50
        self.assertEqual(threads(), 0)


class BackInLine(Beam):
    def test_a_job_that_ends_is_never_frozen_again(self):
        """systemd of the whole machine can hang on a frozen job that ends. It happened on hil."""
        stops, ends = self.run_job(), self.run_job()
        self.finish(ends, gone=False)
        super().pass_time(1)
        self.screens("used")
        for state in ("used", "hold", "used"):
            self.screens(state)
            super().pass_time(1)
            self.assertEqual([self.unit(job).frozen for job in (stops, ends)], [False, False])
        self.refused(self.call("pause", {"id": ends}), "ends now")
        self.assertEqual(self.unit(stops).terms, 1)

    def test_a_job_that_had_to_stop_starts_again_as_the_same_job(self):
        first, second = self.run_job(40, title="Gate laps"), self.run_job(40)
        self.print(first, "=== step build exit 0\n=== [1/9] a exit 0\n=== [2/9] b exit 1")
        super().pass_time(1)
        self.queue._set_mark(marks.new("beam-machine", "reserved", person="Dee Ito", from_at=self.clock.at))
        self.screens("used")
        self.assertEqual((self.unit(first).terms, self.unit(first).frozen), (1, False))
        self.leave(first)
        job = contract.check_job(self.job(first))
        self.assertEqual((job["state"], job["notes"], job["started_at"], job["units"], job["steps"], job["exit_code"]),
                         ("queued", ["gave_way"], None, None, [], None))
        self.assertEqual([(action["what"], action["person"]) for action in job["actions"]], [("stop", "Dee Ito")])
        self.assertIn("starts from the beginning (try 2)", job["actions"][0]["reason"])
        self.call("mark", {"state": "open"}, "Dee Ito", "done")
        self.screens("free")
        self.assertEqual(self.states(first, second), ["running", "queued"])  # its old place in the line
        self.assertEqual(self.systemd.starts, [1, 1])
        self.print(first, "\n=== [1/9] a exit 0\n=== [2/9] b exit 0\n")
        self.finish(first)
        super().pass_time(1)
        self.assertEqual((self.states(first), self.job(first)["units"]["done"]), (["finished"], 2))

    def test_it_comes_back_exactly_as_it_was_after_the_environment_was_off(self):
        runs, waits = self.run_job(40, env={"SEED": "4"}, command=("bash", "gate.sh", "a b")), self.run_job(40)
        before = [dict(self.systemd.filed[number]) for number in (1, 2)]
        self.systemd.boot_id, self.systemd.units, self.systemd.files = "b2", {}, {}
        (self.root / "run/lhre/host.json").unlink()
        for file in (self.root / "run/lhre/jobs").iterdir():
            file.unlink()
        self.start_agentd()
        self.assertEqual(self.states(runs, waits), ["queued", "queued"])
        self.assertEqual([self.job(job)["notes"] for job in (runs, waits)], [["gave_way"], []])
        self.screens("free")
        self.assertEqual(self.states(runs, waits), ["running", "queued"])
        self.assertEqual(self.systemd.filed[1], {**before[0], "try": 2})
        self.assertEqual(self.systemd.filed[2], before[1])

    def test_a_secret_is_never_on_the_disk_and_its_job_does_not_come_back(self):
        for args in ({"env": {"HF_TOKEN": "hunter2", "A": "b"}}, {"env": {"DB": "pg://me:hunter2@db"}}, {"command": ["x", "--password", "hunter2"]}):
            with self.subTest(args):
                answer = self.call("submit", {"title": "x", "command": ["true"], "cwd": "/w", "env": {}, **args})
                self.assertIn("looks like a secret", answer["warning"])
                self.assertFalse([f for f in (self.root / "var").rglob("*") if f.is_file() and b"hunter2" in f.read_bytes()])
                job = answer["result"]["id"]
                self.screens("used")
                self.leave(job)
                self.assertEqual(self.states(job), ["stopped"])
                self.assertIn("File it again", self.job(job)["reason"])
                self.screens("free")
        # We do not search for secrets in a text of this size, because that takes too long.
        for args in ({"command": ["echo", *["ab"] * 11_000]}, {"command": ["true"], "env": {"A": "b " * 60_000}}):
            self.assertIn("looks like a secret", self.call("submit", {"title": "x", "cwd": "/w", **args})["warning"])
        answer = self.call("submit", {"title": "x", "command": ["true"], "cwd": "/w", "env": {"PATH": "/bin", "SSH_ASKPASS": "/x"}})
        self.assertNotIn("warning", answer)

    def test_the_start_is_on_the_disk_for_root_only_and_only_until_the_end(self):
        job = self.run_job()
        file = self.root / "var/lib/lhre/again/1.json"
        self.assertEqual((oct(file.stat().st_mode & 0o777), oct(file.parent.stat().st_mode & 0o777)), ("0o600", "0o700"))
        self.finish(job)
        super().pass_time(1)
        self.assertFalse(file.exists())
        self.start_agentd(yields=False)
        self.run_job()
        self.assertEqual(list(file.parent.iterdir()), [])

    def test_a_person_can_stop_it_for_good_while_it_gives_way(self):
        job = self.run_job()
        self.screens("used")
        self.call("stop", {"id": job}, "Ben Ortiz", "not needed")
        self.leave(job)
        self.assertEqual((self.states(job), self.job(job)["reason"]), (["stopped"], "stopped by Ben Ortiz: not needed"))

    def test_work_that_lhre_did_not_start_does_not_come_back(self):
        self.systemd.processes[7] = {"uid": self.peer.uid, "command": ["x"], "folder": "/", "started_at": NOON,
                                     "cgroup": f"/cg/user.slice/user-{self.peer.uid}.slice/s"}
        self.assertTrue(self.call("adopt", {"pid": 7, "title": "x"})["ok"])
        self.screens("used")
        self.systemd.units["/cg/lhre-j1.slice/scope"].alive = False
        super().pass_time(2)
        self.assertEqual(self.states("beam-machine-1"), ["stopped"])


class Memory(Beam):
    def test_one_limit_for_all_jobs(self):
        self.screens("free", 30 * GB)
        self.assertEqual(self.systemd.limit, 30 * GB)
        first, second = self.run_job(1, 20 * GB), self.run_job(1, 20 * GB)
        self.assertEqual(self.states(first, second), ["running", "queued"])
        self.screens("free", 40 * GB)
        self.assertEqual((self.states(second), self.systemd.limit), (["running"], 40 * GB))
        self.screens("free", 40.5 * GB)
        self.assertEqual(self.systemd.limit, 40 * GB)  # not each small change
        self.screens("free", 39 * GB)
        self.assertEqual(self.systemd.limit, 39 * GB)

    def test_when_windows_needs_memory_the_newest_job_goes_and_not_any(self):
        old, new = self.run_job(1, 10 * GB), self.run_job(1, 10 * GB)
        self.unit(old).memory_peak, self.unit(new).memory_peak = 15 * GB, 18 * GB
        self.screens("free", 30 * GB)
        self.assertEqual((self.unit(old).terms, self.unit(new).terms, self.systemd.limit), (0, 1, 50 * GB))
        self.screens("free", 10 * GB)
        self.assertEqual((self.unit(old).terms, len(self.job(new)["actions"])), (0, 1))  # first one, and then we see
        self.leave(new)
        self.assertEqual(self.states(old, new), ["running", "queued"])
        self.assertIn("can spare 30 GB now, and this job came last", self.job(new)["actions"][0]["reason"])
        self.unit(new).memory_peak = 0
        self.screens("free", 30 * GB)
        self.assertEqual(self.systemd.limit, 30 * GB)
        self.assertEqual(self.states(new), ["running"])  # 10 and 18 GB fit in 30
        self.assertEqual(self.job(new)["needs"]["memory"], 18 * GB)


class Car(Machine):
    config = {"name": "jet-sone", "takes_jobs": True}
    why = "lhr-car.service started, and it needs jet-sone for itself"

    def test_all_jobs_stop_and_none_starts(self):
        runs, frozen, waits = self.run_job(4), self.run_job(4), self.run_job(96)
        self.call("pause", {"id": frozen}, why="a look")
        self.queue.clear("lhr-car.service", self.why)
        self.assertFalse(self.queue.is_clear())
        for job in (runs, frozen):
            self.assertEqual((self.unit(job).terms, self.unit(job).frozen), (1, False))  # a frozen process hears no TERM
            self.finish(job, 143, "SIGTERM")
        late = self.run_job(1)
        self.pass_time(3)
        self.assertTrue(self.queue.is_clear())
        self.assertEqual(self.states(runs, frozen, waits, late), ["stopped", "stopped", "queued", "queued"])
        self.assertEqual(self.job(runs)["reason"], f"{self.why}. File it again")
        self.assertEqual((self.job(runs)["actions"][-1]["person"], self.job(late)["reason"]), ("lhr-car.service", self.why))
        # After the car, a new agentd goes on with those that waited.
        self.start_agentd()
        self.pass_time(2)
        self.assertEqual(self.states(waits, late), ["running", "queued"])  # the large one is first in the line


if __name__ == "__main__":
    unittest.main()
