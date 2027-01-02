"""What `/now` says about a machine and what needs a look, from records that arrive over time."""

import unittest

from lhre_machines import contract
from lhre_machines.server.for_tests import NOW, Running, example, job, mark, sample

DAY = 86400
GB = contract.GB


class Now(unittest.TestCase):
    def setUp(self):
        self.running = Running(self)
        self.clock = self.running.clock

    def send(self, kind, *records):
        self.running.send(kind, *records)

    def now(self):
        return self.running.get("/api/v1/now")[1]

    def machine(self, name="hil"):
        return next(m for m in self.now()["machines"] if m["name"] == name)

    def items(self):
        """{text: item} of what needs a look."""
        return {item["text"]: item for item in self.now()["attention"]}

    def run_for(self, minutes, **load):
        """Time goes on, with a sample each 30 s. Returns the texts that stood there at any time."""
        seen = set()
        for _ in range(int(minutes * 2)):
            self.clock.now += 30
            self.send("sample", sample(self.clock.now - 2, **load))
            seen |= set(self.items())
        return seen


class Attention(Now):
    def test_ended_jobs(self):
        failed, units = example("job_failed.json"), {"total": 20, "done": 20, "failed": 2, "parallel": 8, "items": [
            {"name": "lite gate", "started_at": 1, "ended_at": 2, "exit_code": 0},
            {"name": "lite ekf_kill", "started_at": 1, "ended_at": 2, "exit_code": 1},
            {"name": "lite gps_kill", "started_at": 1, "ended_at": 2, "exit_code": 3}]}
        ended = NOW - 3600
        self.send("job", failed, job(2, state="lost", ended_at=ended, reason="hil restarted"),
                  {**job(3, state="finished", ended_at=ended - 60), "units": units},
                  {**job(4, state="finished", ended_at=ended), "units": {**units, "failed": 0, "items": []}},
                  job(5, state="stopped", ended_at=ended))
        found = [(i["level"], i["machine"], i["job"], i["text"], i["detail"], i["at"]) for i in self.now()["attention"]]
        self.assertEqual(found, [
            ("bad", "hil", "hil-2", "Lost: hil restarted", None, ended),
            ("bad", "hil", "hil-423", "Failed: step scoring exited 125", "23 of 36 runs failed", failed["ended_at"]),
            ("look", "hil", "hil-3", "2 of 20 runs failed", "lite ekf_kill, exit 1, and 1 more", ended - 60)])
        self.clock.now = ended - 60 + DAY - 1
        self.assertEqual([i["job"] for i in self.now()["attention"]], ["hil-2", "hil-3"])
        self.clock.now = ended + DAY
        self.assertEqual(self.now()["attention"], [])

    def test_notes_on_running_jobs(self):
        end = {"kind": "declared", "low": NOW - 600, "high": NOW - 600, "basis": None}
        self.send("job", job(1, notes=["past_end"], end=end), job(2, notes=["stalled"]), job(3, notes=["adopted", "skipped_line"]))
        items = self.items()
        self.assertEqual({i["job"]: i["at"] for i in items.values()}, {"hil-1": NOW - 600, "hil-2": NOW})
        self.clock.now += 300
        self.assertEqual(self.items(), items)
        self.send("job", job(1, rev=8, notes=[], end=end), job(2, rev=8, notes=["stalled"], state="stopped", ended_at=NOW))
        self.assertEqual(self.items(), {})

    def test_unfiled_work_for_ten_minutes_and_not_shorter(self):
        self.assertEqual(self.run_for(12, unfiled=3.9), set())
        self.send("work", {**example("work.json"), "at": self.clock.now, "groups": [
            {**example("work.json")["groups"][2], "title": title, "cpu": cpu} for title, cpu in (("~/sweep", 20), ("~/bob", 9), ("~/zoo", 3), ("~/arm", 5), ("~/idle", 0.2))]})
        self.assertEqual(self.run_for(7, unfiled=29), set())
        before = self.clock.now
        self.run_for(4, unfiled=29)
        (item,) = self.items().values()
        self.assertRegex(item["text"], r"^\d+ threads of work that nobody filed$")
        self.assertEqual((item["level"], item["machine"], item["detail"]), ("look", "hil", "~/arm from ben-laptop, ~/bob from ben-laptop, ~/sweep from ben-laptop"))
        self.assertTrue(before < item["at"] <= self.clock.now)
        self.assertEqual(self.machine()["free"], {"low": None, "high": None, "text": "unknown, work is unfiled"})
        self.run_for(12)
        self.assertEqual(self.items(), {})
        self.assertEqual(self.machine()["free"]["text"], "now")

    def test_unfiled_work_near_the_limit_does_not_flicker(self):
        def wobble(minutes):
            """How often the item was there and how often not."""
            there = []
            for step in range(minutes * 2):
                self.run_for(0.5, unfiled=4 + [0.3, -0.3, 0.4, -0.1, 0.2][step // 2 % 5])
                there.append(len(self.items()))
            return set(there)

        self.assertEqual(wobble(30), {0})
        self.run_for(12, unfiled=6)
        self.assertEqual(wobble(30), {1})

    def test_work_on_a_machine_that_one_person_has_is_not_unfiled(self):
        self.send("mark", mark(state="reserved", from_at=NOW))
        self.assertEqual(self.run_for(15, unfiled=40), set())

    def test_disks(self):
        disk = {"mount": "/data", "total": 100 * GB, "device": "sdb"}

        def shown(used):
            self.clock.now += 10
            self.send("sample", sample(self.clock.now, disks=[{**disk, "used": used * GB}]))
            return list(self.items().values())

        self.assertEqual(shown(90), [])
        (item,) = shown(96)
        self.assertEqual((item["text"], item["detail"], item["at"]), ("Disk /data is 96% full", "4.0 GB left", self.clock.now))
        (later,) = shown(89.5)
        self.assertEqual(later["at"], item["at"])
        self.assertEqual(shown(89), [])
        self.assertEqual(shown(89.5), [])

    def test_a_silent_collector(self):
        self.running.tailnet.peers = {"hil": (True, NOW)}
        self.send("sample", sample(NOW))
        self.clock.now += 120
        self.assertEqual((self.items(), self.machine()["collector"]), ({}, "ok"))
        self.clock.now += 1
        (item,) = self.items().values()
        self.assertEqual((item["text"], item["at"]), ("The machine is online, but its collector sends nothing", NOW))
        machine = self.machine()
        self.assertEqual((machine["collector"], machine["measured"], machine["free"]["text"]), ("silent", None, "unknown, no data"))
        # A machine that is off is not a broken collector.
        self.running.tailnet.peers = {"hil": (False, NOW + 60)}
        self.assertEqual(self.items(), {})
        self.assertEqual({k: self.machine()[k] for k in ("online", "last_seen_at")}, {"online": False, "last_seen_at": NOW + 60})

    def test_a_sample_after_a_long_sleep_does_not_hide_a_silent_collector(self):
        """The interval of that sample is the whole sleep. The Orin sends each 60 s, and gets three of those."""
        for interval, quiet in ((30000, 180), (60, 180), (10, 120)):
            at = self.clock.now = self.clock.now + 1000
            self.send("sample", sample(at, interval=interval))
            for after, collector in ((quiet, "ok"), (quiet + 1, "silent")):
                self.clock.now = at + after
                with self.subTest(interval=interval, after=after):
                    self.assertEqual(self.machine()["collector"], collector)

    def test_a_collector_that_is_gone_for_a_week_is_not_silent(self):
        self.send("sample", sample(NOW))
        self.clock.now += 7 * DAY
        self.assertEqual((self.machine()["collector"], self.machine()["sample"], self.items()), ("none", None, {}))

    def test_after_a_pause_of_the_server_the_machines_get_two_minutes(self):
        self.send("sample", sample(NOW))
        self.clock.now = self.running.view.started_at = NOW + 3600
        self.assertEqual((self.items(), self.machine()["collector"]), ({}, "ok"))
        self.clock.now += 121
        self.assertEqual(self.machine()["collector"], "silent")

    def test_other_load_beside_an_exclusive_job(self):
        self.run_for(5, unfiled=10)
        self.send("mark", mark(state="exclusive", job="hil-430", from_at=self.clock.now))
        self.assertEqual(self.run_for(4, filed=30, system=3, unfiled=1.5, jobs={"hil-430": 30}), set())
        self.assertEqual(self.run_for(0.5, filed=36, ci=3, jobs={"hil-430": 30}), set())
        self.run_for(2.5, filed=36, ci=3, jobs={"hil-430": 30})
        (item,) = self.items().values()
        self.assertEqual(item["job"], "hil-430")
        self.assertRegex(item["text"], r"^hil-430 asked to be alone, but \d+ threads of other work run$")
        self.run_for(5, filed=30, jobs={"hil-430": 30})
        self.assertEqual(self.items(), {})

    def test_a_disk_that_did_not_mount(self):
        def event(at, kind, text):
            self.send("event", {"machine": "hil", "at": at, "kind": kind, "text": text})
            return [(i["text"], i["at"]) for i in self.now()["attention"]]

        failed = "Disk /data failed to mount"
        self.send("sample", sample(NOW))
        event(NOW - 900, "boot", "hil started")
        self.assertEqual(event(NOW - 800, "disk", failed), [(failed, NOW - 800)])
        self.assertEqual(event(NOW - 700, "service", "docker stopped"), [(failed, NOW - 800)])
        # The collector started again and says it again.
        self.assertEqual(event(NOW - 600, "disk", failed), [(failed, NOW - 800)])
        self.assertEqual(event(NOW - 500, "disk", "Disk /data is mounted again"), [])
        self.assertEqual(event(NOW - 400, "disk", failed), [(failed, NOW - 400)])
        self.assertEqual(event(NOW - 300, "boot", "hil started"), [])
        event(NOW - 200, "disk", failed)
        self.send("sample", sample(NOW + 1, disks=[{"mount": "/data", "total": 9, "used": 1, "device": "x"}]))
        self.assertEqual(self.now()["attention"], [])

    def test_the_start_of_an_item_stays_after_a_restart(self):
        self.send("sample", sample(NOW, disks=[{"mount": "/", "total": 100, "used": 95, "device": "x"}]))
        self.assertEqual([i["at"] for i in self.items().values()], [NOW])
        other = type(self.running.view)(self.running.store, {}, self.running.tailnet, self.running.ci, lambda: NOW + 50)
        self.addCleanup(other.close)
        self.assertEqual([i["at"] for i in other.now()["attention"]], [NOW])


class Machines(Now):
    def free(self):
        found = self.machine()["free"]
        return found["low"] and found["low"] - NOW, found["high"] and found["high"] - NOW, found["text"]

    def end(self, low, high, kind="estimate"):
        return {"kind": kind, "low": None if low is None else NOW + low, "high": None if high is None else NOW + high, "basis": None}

    def queued(self, number, filed_at=NOW - 100, **fields):
        return job(number, state="queued", started_at=None, filed_at=filed_at, **fields)

    def test_when_a_machine_is_free(self):
        self.send("sample", sample(NOW))
        self.assertEqual(self.free(), (0, 0, "now"))
        self.send("job", job(1, end=self.end(600, 900)))
        self.assertEqual(self.free(), (600, 900, "no job waits"))
        self.send("job", job(2, end=self.end(300, 1200)))
        self.assertEqual(self.free(), (600, 1200, "no job waits"))
        self.send("job", self.queued(9, NOW - 50), self.queued(8, NOW - 90))
        self.assertEqual(self.free(), (600, 1200, "then hil-8"))
        self.send("job", job(3, end=self.end(None, None, "unknown")))
        self.assertEqual(self.free(), (None, None, "unknown, hil-3 gives no end"))
        self.send("job", job(3, rev=8, end=self.end(-20, -10)))
        self.assertEqual(self.free(), (None, None, "unknown, hil-3 is past its end"))
        # An indefinite job carries the day when the bot asks again. That is no end.
        self.send("job", job(3, rev=9, end=self.end(600, 600, "indefinite")))
        self.assertEqual(self.free(), (None, None, "unknown, hil-3 gives no end"))
        self.send("job", *(job(n, rev=10, state="finished", ended_at=NOW) for n in (1, 2, 3)))
        self.assertEqual(self.free(), (None, None, "hil-8 is next"))

    def test_a_spare_job_holds_nobody_up(self):
        needs = {**example("job.json")["needs"], "spare": True}
        self.send("sample", sample(NOW))
        self.send("job", job(1, needs=needs, end=self.end(None, None, "unknown")), self.queued(2, needs=needs))
        self.assertEqual(self.free(), (0, 0, "now"))

    def test_a_mark_says_when_a_machine_is_free(self):
        self.send("sample", sample(NOW))
        for at, fields, free in [
            (1, {"state": "reserved"}, (None, None, "when Ben Ortiz is off")),
            (2, {"state": "closed", "until_at": NOW + 500, "until_kind": "declared"}, (500, 500, "closed until then")),
            (3, {"state": "exclusive", "until_kind": "indefinite"}, (None, None, "no end given")),
            (4, {"state": "paused"}, (None, None, "unknown, the queue is paused")),
            (5, {"state": "open"}, (0, 0, "now")),
        ]:
            with self.subTest(fields):
                self.send("mark", mark(from_at=NOW - 100 + at, **fields))
                self.assertEqual(self.free(), free)
        # An exclusive job has its own end.
        self.send("job", job(7, end=self.end(50, 60)))
        self.send("mark", mark(state="exclusive", from_at=NOW, job="hil-7"))
        self.assertEqual(self.free(), (50, 60, "no job waits"))

    def test_a_declared_end_of_a_mark_opens_the_machine_and_another_does_not(self):
        for at, kind, state in ((1, "approximate", "closed"), (2, "declared", "open")):
            self.send("mark", mark("red-mesa", from_at=NOW - 50 + at, until_at=NOW + 60, until_kind=kind))
            self.clock.now = NOW + 59
            self.assertEqual(self.machine("red-mesa")["mark"]["state"], "closed")
            self.clock.now = NOW + 60
            self.assertEqual(self.machine("red-mesa")["mark"]["state"], state)

    def test_the_mark_of_a_job_ends_with_the_job_and_not_before(self):
        end = {"kind": "declared", "low": NOW + 60, "high": NOW + 60, "basis": None}
        alone = mark(state="exclusive", job="hil-7", from_at=NOW, until_at=NOW + 60, until_kind="declared")
        self.send("sample", sample(NOW))

        def shown():
            found = self.machine()["mark"]
            return found["state"], found["job"], self.machine()["free"]["text"]

        # The mark can come before the record of its job. And a job that nobody here knows can still run.
        self.send("mark", alone)
        self.assertEqual(shown(), ("exclusive", "hil-7", "unknown, hil-7 has it alone"))
        self.clock.now = NOW + 61
        self.assertEqual(shown(), ("exclusive", "hil-7", "unknown, hil-7 has it alone"))
        self.clock.now = NOW
        self.send("job", job(7, end=end))
        self.assertEqual(shown(), ("exclusive", "hil-7", "no job waits"))
        # The job is past its declared end and goes on.
        self.clock.now = NOW + 61
        self.assertEqual(shown(), ("exclusive", "hil-7", "unknown, hil-7 is past its end"))
        # The record of the end can come before the next mark.
        self.send("job", job(7, rev=8, end=end, state="finished", ended_at=NOW + 90))
        self.clock.now = NOW + 91
        self.assertEqual(shown(), ("open", None, "now"))
        self.assertEqual(self.machine()["mark"]["from_at"], NOW + 90)
        self.send("mark", mark(state="closed", from_at=NOW + 91))
        self.assertEqual(shown()[0], "closed")

    def test_two_exclusive_jobs_in_a_row(self):
        for number, (start, ended) in enumerate(((NOW - 100, NOW - 10), (NOW - 10.5, None)), 1):
            self.send("job", job(number, started_at=start, ended_at=ended, state="finished" if ended else "running"))
        self.send("mark", mark(state="exclusive", job="hil-1", from_at=NOW - 100), mark(state="open", from_at=NOW - 10),
                  mark(state="exclusive", job="hil-2", from_at=NOW - 9.999))
        found = self.machine()["mark"]
        self.assertEqual((found["state"], found["job"]), ("exclusive", "hil-2"))

    def test_a_machine_without_a_collector_comes_from_the_config(self):
        self.running.tailnet.peers = {"raspberrypi": (False, NOW - 9000), "red-mesa": (True, NOW - 7)}
        machine = self.machine("bevo-orion")
        self.assertEqual({k: machine[k] for k in ("role", "os", "threads", "online", "last_seen_at", "collector", "sample", "spark", "measured")},
                         {"role": "On a car", "os": "Linux", "threads": None, "online": False, "last_seen_at": NOW - 9000,
                          "collector": "none", "sample": None, "spark": None, "measured": None})
        self.assertEqual(machine["free"]["text"], "takes no jobs")
        self.assertEqual((self.machine("red-mesa")["online"], self.machine("red-mesa")["free"]["text"]), (True, "unknown, no data"))
        # An old answer of Tailscale says nothing about now.
        self.clock.now += 301
        self.assertEqual((self.machine("red-mesa")["online"], self.machine("red-mesa")["last_seen_at"]), (None, None))

    def test_measured(self):
        cpu = sample(NOW)["cpu"]
        for changes, word in [({"busy": 2.39}, "idle"), ({"busy": 2.41}, "busy"), ({"busy": 2.3, "pressure": 19.9}, "idle"),
                              ({"busy": 30, "pressure": 20.0}, "full"), ({"busy": 2, "pressure": None, "load1": 48.0}, "idle"),
                              ({"busy": 2, "pressure": None, "load1": 48.1}, "full")]:
            self.clock.now += 10
            busy = changes["busy"]
            owners = {"filed": 0, "ci": 0, "unfiled": busy, "system": 0}
            self.send("sample", sample(self.clock.now, cpu={**cpu, **changes, "by_owner": owners}))
            with self.subTest(changes):
                self.assertEqual(self.machine()["measured"], word)
        memory = sample(NOW)["memory"]
        self.clock.now += 10
        self.send("sample", sample(self.clock.now, memory={**memory, "used": memory["total"] * 0.91}))
        self.assertEqual(self.machine()["measured"], "full")
        self.clock.now += 10
        self.send("sample", sample(self.clock.now))
        self.send("job", job(1))
        self.assertEqual(self.machine()["measured"], "busy")

    def test_the_spark_has_twelve_hours_and_its_gaps(self):
        first = NOW // 300 * 300 - 143 * 300
        self.send("sample", *(sample(first + 300 * i + 20, filed=i, system=0.5) for i in range(144) if i != 100))
        spark = self.machine()["spark"]
        self.assertEqual((spark["from_at"], spark["step"], len(spark["points"])), (first, 300, 144))
        self.assertEqual(spark["points"][143], {"filed": 143, "ci": 0, "unfiled": 0, "system": 0.5})
        self.assertEqual([i for i, p in enumerate(spark["points"]) if p is None], [100])

    def test_the_answer_has_all_fields_of_the_example(self):
        self.send("sample", sample(NOW))
        self.send("work", example("work.json"))
        self.assertLessEqual(set(example("now.json")), set(self.now()))
        self.assertLessEqual(set(example("machine.json")), set(self.running.get("/api/v1/machines/hil")[1]))
        load = self.running.get("/api/v1/machines/hil/load")[1]
        self.assertLessEqual(set(example("load.json")), set(load))
        self.assertLessEqual(set(example("now.json")["ci"]), set(self.now()["ci"]))

    def test_jobs_come_in_the_order_of_the_line(self):
        self.send("job", self.queued(1, NOW - 10), self.queued(2, NOW - 20), job(3, started_at=NOW - 500), job(4, started_at=NOW - 50),
                  *(job(n, state="finished", ended_at=NOW - n) for n in (5, 6)), job(7, state="finished", ended_at=NOW - DAY))
        self.assertEqual([j["id"] for j in self.now()["jobs"]], [f"hil-{n}" for n in (4, 3, 2, 1, 5, 6)])

    def test_what_ran_at_another_time(self):
        work = example("work.json")
        for at, title in ((NOW - 3600, "then"), (NOW - 30, "now")):
            self.send("work", {**work, "at": at, "groups": [{**work["groups"][0], "title": title}]})
        titles = [self.running.get("/api/v1/machines/hil" + query)[1]["work"]["groups"][0]["title"] for query in ("", f"?at={NOW - 3500}")]
        self.assertEqual(titles, ["now", "then"])
        self.assertIsNone(self.running.get(f"/api/v1/machines/hil?at={NOW - 9000}")[1]["work"])


if __name__ == "__main__":
    unittest.main()
