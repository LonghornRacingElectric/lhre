"""Which machine `lhre run --on any` takes. Each rule of CONTRACT.md, "Any machine", once."""

import copy
import unittest

from lhre_machines.cli import words
from lhre_machines.cli.choose import choose

GB = 1 << 30
NOW = 1798483440
CAPS = {"max_threads": None, "max_memory": None, "allow_exclusive": True, "low_priority": False, "ask": None}
OPEN = {"state": "open", "person": None, "reason": None, "job": None}
ANYTHING = {"threads": None, "memory": None, "gpu": False, "exclusive": False, "spare": False}


def machine(name, threads=48, **fields):
    return {"name": name, "threads": threads, "memory": 64 * GB, "gpu": None, "takes_jobs": True, "yields": False, "only_by_name": False,
            "online": True, "collector": "ok", "sample": {"at": NOW}, "mark": OPEN, "caps": CAPS,
            "free": {"low": None, "high": None, "text": "unknown"}, **fields}


def job(where, threads=8, memory=GB, state="running", spare=False):
    return {"machine": where, "state": state, "needs": {"threads": threads, "memory": memory, "spare": spare}}


def take(machines, jobs=(), **needs):
    return choose(copy.deepcopy(machines), list(jobs), {**ANYTHING, **needs})


class Choose(unittest.TestCase):
    def refused(self, *texts, machines, jobs=(), **needs):
        with self.assertRaises(words.Refused) as found:
            take(machines, jobs, **needs)
        for text in texts:
            self.assertIn(text, found.exception.text)

    def test_the_one_with_the_most_free_threads(self):
        machines = [machine("a", 48), machine("b", 32), machine("c", 16)]
        self.assertEqual(take(machines), ("a", "it has 48 threads free, the most of all machines"))
        self.assertEqual(take(machines, [job("a", 20)])[0], "b")
        self.assertEqual(take(machines, [job("a", 20), job("b", 20)], threads=14), ("a", "it has 28 threads free, the most of all machines"))
        self.assertEqual(take(machines[:1]), ("a", "it has 48 threads free"))

    def test_what_a_machine_can_lack(self):
        """Each of them alone keeps the larger machine out, and the refusal says it."""
        for fields, text, needs in [
            ({"yields": True}, "big belongs to the person who sits there", {}),
            ({"caps": {**CAPS, "ask": "--production"}}, "big takes only jobs with --production", {}),
            ({"only_by_name": True}, "big takes only jobs that name it", {}),
            ({"only_by_name": None}, "big has an older tool", {}),
            ({"online": False}, "big is offline", {}), ({"online": None}, "big is offline", {}),
            ({"collector": "silent"}, "big sends no data", {}),
            ({"sample": {"at": NOW - 181}}, "big sends no data", {}),
            ({"mark": {**OPEN, "state": "closed", "person": "Ben Ortiz", "reason": "new disk"}}, "big is closed (Ben Ortiz: new disk)", {}),
            ({"mark": {**OPEN, "state": "reserved", "person": "Ada Park", "reason": "demo"}}, "big is reserved (Ada Park: demo)", {}),
            ({"mark": {**OPEN, "state": "paused", "person": "Ada Park", "reason": "x"}}, "big is paused", {}),
            ({"mark": {**OPEN, "state": "exclusive", "person": "Ada Park", "reason": "game"}}, "big is exclusive", {}),
            ({"threads": 8}, "big has only 8 threads", {"threads": 9}),
            ({"caps": {**CAPS, "max_threads": 8}}, "big has only 8 threads", {"threads": 9}),
            ({"memory": 8 * GB}, "big has only 8.0 GB of memory", {"memory": 9 * GB}),
            ({"caps": {**CAPS, "max_memory": 8 * GB}}, "big has only 8.0 GB of memory", {"memory": 9 * GB}),
            ({"gpu": None}, "big has no GPU", {"gpu": True}),
            ({"caps": {**CAPS, "allow_exclusive": False}}, "big takes no exclusive jobs", {"exclusive": True}),
            ({"threads": "many"}, "big has a wrong value", {"threads": 2}),
        ]:
            with self.subTest(fields):
                big, small = machine("big", **{"threads": 64, "gpu": "RTX", **fields}), machine("small", 16, gpu="RTX")
                self.assertEqual(take([big, small], **needs)[0], "small")
                fresh = machine("other", takes_jobs=False)  # so that an old sample is old
                self.refused("No machine can take this job", text, machines=[big, fresh], **needs)

    def test_a_machine_that_takes_no_jobs_is_not_even_named(self):
        self.refused("none of them takes jobs", machines=[machine("a", takes_jobs=False)])

    def test_each_machine_says_what_it_lacks(self):
        self.refused("a has only 48 threads; b is offline.", machines=[machine("a"), machine("b", online=False)], threads=49)

    def test_a_line_or_no_room_means_later(self):
        later = {"low": NOW + 50, "high": NOW + 100, "text": ""}
        full, small = machine("full", 48, free=later), machine("small", 9)
        for jobs, needs in [([job("full", 40)], {"threads": 9}), ([job("full", 1, 60 * GB)], {"memory": 5 * GB}), ([job("full", 1, state="queued")], {}),
                            ([job("full", 1)], {"exclusive": True}), ([job("full", 40)], {}), ([job("full", 1, 60 * GB)], {})]:
            with self.subTest(jobs=jobs, needs=needs):
                self.assertEqual(take([full, small], jobs, **needs), ("small", "it has 9 threads free"))
                self.assertEqual(take([full], jobs, **needs), ("full", "the job waits in line there. No other machine is free earlier"))

    def test_an_exclusive_job_holds_a_machine_only_until_its_end(self):
        held = machine("held", mark={**OPEN, "state": "exclusive", "person": "Ada Park", "reason": "timing", "job": "held-4"}, free={"low": 1, "high": NOW + 60, "text": ""})
        self.assertEqual(take([held, machine("small", 8)])[0], "small")
        self.assertEqual(take([held])[0], "held")

    def test_spare_and_frozen_jobs(self):
        a = machine("a", 48)
        spare, frozen = job("a", 48, spare=True), job("a", 48, state="paused")
        self.assertIn("48 threads free", take([a], [spare, job("a", 48, state="queued", spare=True)])[1])
        self.assertIn("waits in line", take([a], [spare], spare=True)[1])
        self.assertIn("48 threads free", take([a], [job("a", state="queued")], spare=True)[1])
        self.assertIn("48 threads free", take([a], [frozen])[1])
        self.assertIn("waits in line", take([a], [job("a", 1, 60 * GB, state="paused")])[1])  # it keeps its memory

    def test_the_one_that_is_free_first_and_an_unknown_end_is_last(self):
        def busy(name, high, text="", threads=48):
            return machine(name, threads, free={"low": high and high - 9, "high": high, "text": text})

        jobs = [job(name, 48) for name in "abc"]
        machines = [busy("a", None, threads=64), busy("b", NOW + 500), busy("c", NOW + 400)]
        self.assertEqual(take(machines, jobs, threads=40)[0], "c")
        self.assertEqual(take(machines[:2], jobs, threads=40)[0], "b")
        self.assertEqual(take([busy("a", None, threads=32), busy("b", None)], jobs, threads=30), ("b", "the job waits in line there. Nobody knows which machine is free first"))

    def test_without_a_number_it_is_a_quarter_of_the_machine(self):
        a = machine("a", 48)
        self.assertIn("12 threads free", take([a], [job("a", 36)])[1])
        self.assertIn("waits in line", take([a], [job("a", 37)])[1])


class OnAny(unittest.TestCase):
    def test_the_name_takes_the_place_of_any(self):
        for typed, there in [
            (["run", "--on", "any", "-m", "any", "--", "x", "--on", "any"], ["run", "--on", "hil", "-m", "any", "--", "x", "--on", "any"]),
            (["run", "--on=any", "-m", "x", "--", "y"], ["run", "--on=hil", "-m", "x", "--", "y"]),
            (["run", "--on", "any"], ["run", "--on", "hil"]),
        ]:
            self.assertEqual(words.on(typed, "hil"), there)

    def test_what_does_not_go_with_it(self):
        for typed, text, fix in [
            (["free", "--on", "any"], "only with lhre run", None),
            (["shell", "--on", "any", "-m", "x"], "only with lhre run", None),
            (["run", "--on", "any", "-m", "x", "--after", "hil-4", "--", "y"], "its own machine", "lhre run --on hil -m x --after hil-4 -- y"),
        ]:
            with self.subTest(typed), self.assertRaises(words.Refused) as found:
                words.parse(typed)
            self.assertIn(text, found.exception.text)
            self.assertEqual(found.exception.fix, fix)


if __name__ == "__main__":
    unittest.main()
