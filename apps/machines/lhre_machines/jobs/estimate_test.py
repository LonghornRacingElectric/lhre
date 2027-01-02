"""When a job ends. The expected times are from the formula in CONTRACT.md, worked out by hand."""

import unittest

from lhre_machines import contract
from lhre_machines.jobs import estimate


def units(done, total, parallel):
    return {"total": total, "done": done, "failed": 0, "parallel": parallel, "items": []}


def past(number, seconds, total=None, parallel=None, **fields):
    return contract.new_job(id=f"hil-{number}", started_at=1000, ended_at=1000 + seconds,
                            units=units(total, total, parallel) if total else None, **fields)


class Estimate(unittest.TestCase):
    def guess(self, records, now_units, elapsed):
        found = estimate.duration(estimate.earlier(records), now_units, elapsed)
        return found and (round(found[0]), round(found[1]), found[2])

    def test_only_the_count(self):
        # 1620 x (20 + 4) / (8 + 4) = 3240 s, and 40% around it
        self.assertEqual(self.guess([], units(8, 20, 8), 1620), (1944, 4536, "8 of 20 runs"))
        # from three quarters on, 15%: 1000 x (20 + 1) / (15 + 1) = 1312.5 s
        self.assertEqual(self.guess([], units(15, 20, 2), 1000), (1116, 1509, "15 of 20 runs"))
        self.assertEqual(self.guess([], units(14, 20, 2), 1000)[0], 840)  # 1400 s, still 40%

    def test_earlier_jobs_first_and_the_count_from_half_way(self):
        earlier = [past(427, 2000, 20, 8)]  # 100 s for each run
        self.assertEqual(self.guess(earlier, units(0, 40, 8), 50), (2400, 5600, "hil-427"))
        # a quarter done: half of 4000 s and half of 1000 x 44 / 14 = 3142.9 s
        self.assertEqual(self.guess(earlier, units(10, 40, 8), 1000), (2143, 5000, "hil-427 and 10 of 40 runs"))
        # half done: 2000 x 44 / 24 = 3666.7 s, and nothing from before
        self.assertEqual(self.guess(earlier, units(20, 40, 8), 2000), (2200, 5133, "20 of 40 runs"))

    def test_another_number_at_a_time_is_another_kind_of_run(self):
        self.assertIsNone(self.guess([past(1, 2000, 20, 4)], units(0, 20, 8), 50))

    def test_without_a_count_three_earlier_jobs_are_needed(self):
        jobs = [past(3, 300), past(2, 100), past(1, 200)]
        self.assertIsNone(self.guess(jobs[:2], None, 0))
        self.assertEqual(self.guess(jobs, None, 0), (120, 280, "3 earlier runs of this kind"))

    def test_jobs_that_took_too_long_do_not_count(self):
        slow = [past(n, 9000, notes=[note]) for n, note in enumerate(["stalled", "disturbed", "adopted"])]
        slow.append(past(4, 9000, actions=[{"at": 1, "what": "pause", "person": "Ben Ortiz", "reason": "x"}]))
        normal = [past(5, 100, notes=["skipped_line"]), past(6, 100), past(7, 100)]
        self.assertEqual(self.guess(slow + normal, None, 0)[:2], (60, 140))


if __name__ == "__main__":
    unittest.main()
