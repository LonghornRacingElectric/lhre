"""The time axis of the first page: the load, the marks and the jobs of all machines in one answer."""

import json
import unittest
from unittest import mock

from lhre_machines.server import store, view
from lhre_machines.server.for_tests import ABOUT, NOW, Running, job, mark, sample

MINUTE, HOUR, DAY = 60, 3600, 86400


class Timeline(unittest.TestCase):
    def setUp(self):
        self.running = Running(self)
        self.store = self.running.store
        self.store.add("hil", ABOUT, [], NOW)

    def ask(self, start, end=NOW, points=300):
        status, answer = self.running.get(f"/api/v1/timeline?from={start}&to={end}&points={points}")
        self.assertEqual(status, 200, answer)
        return answer

    def of(self, name, *question, **more):
        return next(m for m in self.ask(*question, **more)["machines"] if m["name"] == name)

    def add(self, *samples, machine="hil"):
        self.store.add(machine, None, [("sample", s) for s in samples], NOW)

    def jobs(self, *jobs):
        self.store.add("hil", None, [("job", j) for j in jobs], NOW)

    def test_the_load_is_that_of_each_machine(self):
        """The same numbers as in `/load`, which store_test.py checks against the samples."""
        self.add(*(sample(NOW - 10 * n, filed=n % 7, unfiled=n % 3, jobs={"hil-1": 1}) for n in range(1, 2000) if not 500 < n < 900))
        self.add(*(sample(NOW - 60 * n, ci=n % 5, machine="jet-sone", interval=60) for n in range(1, 300)), machine="jet-sone")
        for span, points in ((5 * HOUR, 300), (3 * DAY, 400), (31 * DAY, 400), (HOUR, 20)):
            answer = self.ask(NOW - span, points=points)
            self.assertLessEqual(len(answer["t"]), points)
            self.assertEqual((answer["from"], answer["to"]), (NOW - span, NOW))
            for machine in answer["machines"]:
                with self.subTest(span=span, name=machine["name"]):
                    load = self.running.get(f"/api/v1/machines/{machine['name']}/load?from={NOW - span}&to={NOW}&points={points}")[1]
                    if load["step"] == answer["step"]:
                        self.assertEqual((machine["by_owner"], answer["t"]), (load["by_owner"], load["t"]))
                    else:
                        # A chart of one machine that sends each minute has longer steps.
                        self.assertEqual((machine["name"], answer["step"], load["step"]), ("jet-sone", 60, 120))
        self.assertEqual([m["name"] for m in answer["machines"]], [m["name"] for m in self.running.get("/api/v1/now")[1]["machines"]])
        self.assertEqual(self.of("hil", NOW - HOUR)["threads"], 48)

    def test_a_machine_that_sends_each_minute_has_no_holes_in_short_steps(self):
        self.add(*(sample(NOW - 10 * n) for n in range(1, 360)))
        sent = [NOW - 62 * n for n in range(1, 50) if not 20 < n < 30]
        self.add(*(sample(at, filed=at % 11, machine="jet-sone", interval=60) for at in sent), machine="jet-sone")
        answer = self.ask(NOW - 3000, NOW - 120, points=150)
        self.assertEqual(answer["step"], 20)
        filed = next(m for m in answer["machines"] if m["name"] == "jet-sone")["by_owner"]["filed"]
        for at, value in zip(answer["t"], filed, strict=True):
            following = min(s for s in sent if s >= at)
            with self.subTest(at=at - NOW):
                self.assertEqual(value, following % 11 if following - at < 140 else None)
        self.assertIn(None, filed)

    def test_marks_with_their_end(self):
        """Each mark ends with the next one, at its declared end or with its job, whatever comes first."""
        self.jobs(job(7, state="finished", started_at=NOW - 5000, ended_at=NOW - 4000), job(8))
        declared = {"until_kind": "declared"}
        self.store.add("hil", None, [("mark", mark(**m)) for m in (
            {"state": "closed", "from_at": NOW - 90000}, {"state": "reserved", "from_at": NOW - 9000}, {"state": "open", "from_at": NOW - 8000},
            {"state": "closed", "from_at": NOW - 7000, "until_at": NOW - 6500, **declared}, {"state": "paused", "from_at": NOW - 6000, "until_at": NOW - 100, **declared},
            {"state": "exclusive", "from_at": NOW - 5000, "job": "hil-7", "until_at": NOW - 4900, **declared}, {"state": "reserved", "from_at": NOW - 3000, "until_at": NOW - 2000, "until_kind": "approximate"},
            {"state": "exclusive", "from_at": NOW - 1000, "job": "hil-8", "until_at": NOW - 500, **declared})], NOW)

        def shown(*question):
            return [(m["state"], m["from_at"] - NOW, m["ended_at"] and m["ended_at"] - NOW) for m in self.of("hil", *question)["marks"]]

        self.assertEqual(shown(NOW - DAY), [("closed", -90000, -9000), ("reserved", -9000, -8000), ("closed", -7000, -6500), ("paused", -6000, -5000),
                                            ("exclusive", -5000, -4000), ("reserved", -3000, -1000), ("exclusive", -1000, None)])
        self.assertEqual(shown(NOW - 8500, NOW - 6900), [("reserved", -9000, -8000), ("closed", -7000, -6500)])
        self.assertEqual(shown(NOW - 7900, NOW - 7100), [])
        # Who scrolls back sees the end that is known today.
        self.assertEqual(shown(NOW - 2000, NOW - 1500), [("reserved", -3000, -1000)])
        self.store.add("hil", None, [("mark", mark(state="closed", from_at=NOW - 10, until_at=NOW + 10, **declared))], NOW)
        self.assertEqual(shown(NOW - 400)[-1], ("closed", -10, None))
        self.assertEqual(set(self.of("hil", NOW - 400)["marks"][0]), {"machine", "state", "person", "reason", "from_at", "until_at", "until_kind", "job", "via", "ended_at"})

    def test_a_mark_that_was_over_before_does_not_show(self):
        self.store.add("hil", None, [("mark", mark(from_at=NOW - 9000, until_at=NOW - 8000, until_kind="declared"))], NOW)
        self.assertEqual(self.of("hil", NOW - 5000)["marks"], [])

    def test_the_jobs_of_that_time(self):
        ended = {"state": "finished", "exit_code": 0}
        self.jobs(job(1, filed_at=NOW - 9000, ended_at=NOW - 7000, **ended), job(2, filed_at=NOW - 5000, ended_at=NOW - 4000, **ended),
                  job(3, filed_at=NOW - 4500, state="queued", started_at=None), job(4, filed_at=NOW - 100, ended_at=NOW - 50, **ended))

        def numbers(*question):
            answer = self.ask(*question)
            self.assertEqual(answer["more"], 0)
            return [j["id"] for j in answer["jobs"]]

        # The longest in that time first. hil-3 still waits.
        self.assertEqual(numbers(NOW - 10000), ["hil-3", "hil-1", "hil-2", "hil-4"])
        self.assertEqual(numbers(NOW - 7000, NOW - 5000), ["hil-1"])
        self.assertEqual(numbers(NOW - 6999, NOW - 4999), ["hil-2"])
        self.assertEqual(numbers(NOW - 6999, NOW - 5001), [])
        self.assertEqual(numbers(NOW - 4600, NOW - 4400), ["hil-2", "hil-3"])
        shown, listed = self.ask(NOW - 200)["jobs"][-1], self.running.get("/api/v1/now")[1]["jobs"]
        self.assertIn(shown, listed)

    def test_very_many_jobs_are_cut_with_a_count(self):
        self.jobs(*(job(n, filed_at=NOW - 10 * n, state="finished", ended_at=NOW - 5) for n in range(1, 601)))
        answer = self.ask(NOW - DAY)
        self.assertEqual([j["id"] for j in answer["jobs"]], [f"hil-{n}" for n in range(600, 100, -1)])
        self.assertEqual(answer["more"], 100)
        with mock.patch.object(store, "PAGE_BYTES", 30_000):
            answer = self.ask(NOW - DAY)
        self.assertLess(len(json.dumps(answer["jobs"])), 33_000)
        self.assertEqual(len(answer["jobs"]) + answer["more"], 600)

    def test_very_many_marks_are_cut(self):
        self.store.add("hil", None, [("mark", mark(from_at=NOW - n)) for n in range(1, 301)], NOW)
        shown = self.of("hil", NOW - DAY)["marks"]
        self.assertEqual([m["from_at"] for m in shown], [NOW - n for n in range(200, 0, -1)])

    def test_wrong_questions(self):
        for query in (f"from={NOW - 31 * DAY - 1}", f"from={NOW}", "from=x", f"from={NOW - 9}&points=401", f"from={NOW - 9}&points=0", f"from={NOW - 9}&points=1.5"):
            self.assertEqual(self.running.get(f"/api/v1/timeline?{query}")[0], 400, query)
        self.assertEqual(len(self.ask(NOW - 31 * DAY, points=400)["machines"]), 3)

    def test_it_reads_over_its_own_connection(self):
        self.add(sample(NOW))
        self.running.get("/api/v1/now")
        with self.store.read_lock, mock.patch.object(self.running.site.overview, "seconds", 99):
            self.running.site.overview.at = self.running.site.overview.clock()
            self.assertEqual(self.ask(NOW - DAY)["more"], 0)
        with self.running.view.charts.read_lock:
            self.assertEqual(self.running.get("/api/v1/now")[0], 200)


class Holes(unittest.TestCase):
    def test_a_hole_takes_the_next_value_if_that_is_near(self):
        self.assertEqual(view._without_holes([None, None, None, 1, None, 2, None], 2), [None, 1, 1, 1, 2, 2, None])
        self.assertEqual(view._without_holes([None, 1, None], 0), [None, 1, None])


if __name__ == "__main__":
    unittest.main()
