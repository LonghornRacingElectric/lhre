"""The lines that a job prints, and what the team reads from them. The forms are in CONTRACT.md."""

import unittest

from lhre_machines import contract
from lhre_machines.jobs import progress


class Progress(unittest.TestCase):
    def read(self, *lines):
        """One line each 10 s, from 0 on."""
        job, parallel = contract.new_job(), None
        for n, line in enumerate(lines):
            parallel = progress.read(job, line, 10 * n, parallel)
        return job

    def units(self, job):
        return {name: job["units"][name] for name in ("total", "done", "failed", "parallel")}

    def test_units_that_say_when_they_end(self):
        job = self.read("=== parallel 3", "=== [1/5] a", "=== [2/5] b", "=== [3/5] c", "=== [2/5] b exit 1", "=== [4/5] d")
        self.assertEqual(self.units(job), {"total": 5, "done": 1, "failed": 1, "parallel": 3})
        self.assertEqual(job["units"]["items"][:2], [
            {"name": "a", "started_at": 10, "ended_at": None, "exit_code": None},
            {"name": "b", "started_at": 20, "ended_at": 40, "exit_code": 1}])

    def test_how_many_run_at_a_time_when_nobody_says_it(self):
        job = self.read("=== [1/9] a", "=== [2/9] b", "=== [3/9] c", "=== [1/9] a exit 0", "=== [4/9] d", "=== [5/9] e")
        self.assertEqual(self.units(job), {"total": 9, "done": 1, "failed": 0, "parallel": 4})

    def test_units_without_an_end_line(self):
        one_by_one = self.read("=== [1/5] a", "=== [2/5] b", "=== [3/5] c")
        self.assertEqual(self.units(one_by_one), {"total": 5, "done": 2, "failed": 0, "parallel": None})
        self.assertEqual([item["ended_at"] for item in one_by_one["units"]["items"]], [10, 20, None])
        two = self.read("=== parallel 2", "=== [1/5] a", "=== [2/5] b", "=== [3/5] c", "=== [4/5] d")
        self.assertEqual(self.units(two)["done"], 2)
        some = self.read("=== [10/50] seeds", "=== [20/50] seeds")
        self.assertEqual(self.units(some)["done"], 19)

    def test_a_script_that_prints_only_the_ends(self):
        job = self.read("=== [1/2] a exit 0", "=== [2/2] b exit 124")
        self.assertEqual(self.units(job), {"total": 2, "done": 2, "failed": 1, "parallel": 1})
        self.assertIsNone(job["units"]["items"][1]["started_at"])

    def test_the_same_name_two_times(self):
        job = self.read("=== [1/2] lap", "=== [1/2] lap exit 1", "=== [2/2] lap", "=== [2/2] lap exit 0")
        self.assertEqual([item["exit_code"] for item in job["units"]["items"]], [1, 0])

    def test_steps(self):
        job = self.read("=== step build", "=== step build exit 0", "=== step runs", "=== step scoring", "=== step scoring exit 125")
        self.assertEqual(job["steps"], [
            {"name": "build", "started_at": 0, "ended_at": 10, "exit_code": 0},
            {"name": "runs", "started_at": 20, "ended_at": 30, "exit_code": None},
            {"name": "scoring", "started_at": 30, "ended_at": 40, "exit_code": 125}])

    def test_the_result_and_lines_that_mean_nothing(self):
        job = self.read("=== result 22 of 22 runs pass", "===", "=== hello", "=== [x/3] a", "== step a", "=== parallel many")
        self.assertEqual((job["result"], job["units"], job["steps"]), ("22 of 22 runs pass", None, []))

    def test_the_end_of_the_job_ends_what_was_open(self):
        job = self.read("=== step runs", "=== [1/2] a", "=== [2/2] b")
        job["state"] = "finished"
        progress.end(job, 99)
        self.assertEqual((job["steps"][0]["ended_at"], self.units(job)["done"]), (99, 2))
        stopped = self.read("=== [1/2] a", "=== [2/2] b")
        stopped["state"] = "stopped"
        progress.end(stopped, 99)
        self.assertEqual(self.units(stopped)["done"], 1)

    def test_a_sweep_of_many_units_keeps_the_count_and_the_last_ones(self):
        job = self.read(*(f"=== [{n}/2000] s{n} exit 0" for n in range(1, 2001)))
        self.assertEqual((job["units"]["done"], len(job["units"]["items"])), (2000, 500))
        self.assertEqual(job["units"]["items"][-1]["name"], "s2000")


if __name__ == "__main__":
    unittest.main()
