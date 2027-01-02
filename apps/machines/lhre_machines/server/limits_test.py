"""What a machine, or somebody who has its token, cannot do to the answers about all the others."""

import contextlib
import copy
import http.client
import io
import json
import random
import socket
import threading
import time
import unittest
from unittest import mock

from lhre_machines import contract
from lhre_machines.server import fields, ingest, listen, store
from lhre_machines.server.for_tests import ABOUT, NOW, TOKENS, Running, entries, example, job, mark, sample, sent

DAY = 86400
YEARS = 2 * 366 * DAY


class Fields(unittest.TestCase):
    """The table against the contract, so that a new field is not lost without a word."""

    def test_the_table_has_each_field_of_a_job(self):
        new = contract.new_job()
        self.assertEqual(set(fields.JOB), set(new))
        empty = {"id": "hil-1", "machine": "hil", "state": "queued", "filed_at": NOW}
        found = fields.clean("job", fields.JOB, empty, NOW)
        for part in ("needs", "used", "end"):
            self.assertEqual(found[part], new[part], part)
        # All that is not known is as in a new job, except what each job must have.
        self.assertEqual({**found, "rev": 1}, {**new, **empty, "title": "unknown", "person": "unknown"})

    def test_the_examples_lose_nothing(self):
        for name in ("job.json", "job_failed.json"):
            self.assertEqual(fields.clean("job", fields.JOB, example(name), NOW), example(name))
        self.assertEqual(fields.clean("sample", fields.SAMPLE, example("sample.json"), NOW), sent("sample.json"))
        self.assertEqual(fields.clean("work", fields.WORK, example("work.json"), NOW), {**sent("work.json"), "folders": None})
        for machine in example("now.json")["machines"]:
            shown = {k: v for k, v in machine["mark"].items()}
            self.assertEqual(fields.clean("mark", fields.MARK, {**shown, "from_at": NOW}, NOW) | {"from_at": shown["from_at"]},
                             {"schema": None, "via": None, **shown})

    def test_a_number_out_of_its_range_is_unknown_and_the_sample_stays(self):
        gpu = {"name": "x", "util": 5000, "mem_used": -1, "mem_total": 5, "temp": 9999}
        found = fields.clean("sample", fields.SAMPLE, sample(NOW, gpu=[gpu], temps={"cpu": -999}, idle_for=-3), NOW)
        self.assertEqual((found["gpu"], found["temps"], found["idle_for"]),
                         ([{"name": "x", "util": None, "mem_used": None, "mem_total": 5, "temp": None}], {"cpu": None}, None))

    def test_a_field_that_the_table_does_not_have_is_dropped(self):
        for name, path in (("job", []), ("job", ["end"]), ("job", ["login"]), ("job", ["units"])):
            record = job()
            record["units"] = {"total": 1, "done": 0, "failed": 0, "parallel": None, "items": []}
            part = record
            for step in path:
                part = part[step]
            part["new_field"] = {"deep": [[[[[[[[[[1]]]]]]]]]]}
            self.assertNotIn("new_field", json.dumps(fields.clean(name, fields.JOB, record, NOW)))

    def test_a_long_text_is_cut_and_a_long_list_too(self):
        record = job(title="t" * 5000, command="c" * 10**6, log_tail="old" + "n" * 65536, result="x" * 400, refs=["#1"] * 500, out="a\x1b[2J\nb\x9b",
                     actions=[{"at": NOW, "what": "pause", "person": "p" * 500, "reason": f"{n}"} for n in range(150)])
        shown = fields.clean("job", fields.JOB, record, NOW)
        self.assertEqual(shown["title"], "t" * 299 + "…")
        self.assertEqual((len(shown["command"]), shown["log_tail"], shown["result"]), (65536, "n" * 65536, "x" * 400))
        self.assertEqual((len(shown["refs"]), shown["out"]), (50, "a [2J b "))
        names = {f"{n}\x1b" + "n" * 200: 0.01 for n in range(30)}
        by_job = fields.clean("sample", fields.SAMPLE, sample(NOW, jobs=names), NOW)["cpu"]["by_job"]
        self.assertEqual((len(by_job), list(by_job)[0]), (20, "0 " + "n" * 117 + "…"))
        # The last ones say what happened now.
        self.assertEqual([shown["actions"][0]["reason"], shown["actions"][-1]["reason"], len(shown["actions"])], ["50", "149", 100])


class Times(unittest.TestCase):
    """`lhre run --ends +99999999d` broke the site, the command and the bot."""

    def setUp(self):
        self.running = Running(self)

    def refused(self, kind, record):
        status, answer = self.running.post({"machine": "hil", "records": entries(kind, [record])})
        self.assertEqual(status, 200)
        return answer["refused"]

    def shown(self, **fields):
        """A new job with these fields, as the page of the job shows it."""
        self.number = getattr(self, "number", 1000) + 1
        self.assertEqual(self.refused("job", {**job(self.number), **fields}), [])
        return self.running.get(f"/api/v1/jobs/hil-{self.number}")[1]

    def test_an_end_is_at_most_two_years_away(self):
        for at, good in ((NOW + YEARS, True), (NOW + YEARS + 1, False), (NOW + 99999999 * DAY, False), (-1, False)):
            with self.subTest(at=at):
                self.assertEqual(not self.refused("mark", mark(until_at=at, until_kind="approximate")), good)
                self.assertEqual(self.shown(end={"kind": "declared", "low": NOW, "high": at, "basis": "x"})["end"],
                                 {"kind": "declared", "low": NOW, "high": at, "basis": "x"} if good else contract.UNKNOWN_END)
                self.assertEqual(self.shown(end={"kind": "estimate", "low": at, "high": NOW + YEARS, "basis": None})["end"]["low"], at if good else NOW + YEARS)
                self.assertEqual(self.shown(end={"kind": "indefinite", "low": None, "high": at, "basis": "why"})["end"],
                                 {"kind": "indefinite", "low": at if good else None, "high": at if good else None, "basis": "why"})
        self.assertEqual(self.refused("mark", mark(until_at=NOW + YEARS + 9, until_kind="declared")), ["record 0: mark until_at is more than 2 years away"])

    def test_what_happened_is_not_in_the_future(self):
        for at, shown in ((NOW + DAY, NOW + DAY), (NOW + DAY + 1, None)):
            part = {"name": "x", "started_at": NOW, "ended_at": at, "exit_code": 0}
            with self.subTest(at=at):
                job_shown = self.shown(started_at=at, steps=[part], actions=[{"at": at, "what": "stop", "person": "x", "reason": "y"}],
                                       units={"total": 1, "done": 1, "failed": 0, "parallel": 1, "items": [part]})
                self.assertEqual([job_shown["started_at"], job_shown["steps"][0]["ended_at"], job_shown["actions"][0]["at"],
                                  job_shown["units"]["items"][0]["ended_at"]], [shown] * 4)
                self.assertEqual(bool(self.refused("job", job(99, filed_at=at))), shown is None)

    def test_a_sample_that_is_older_than_the_server_keeps_is_refused(self):
        work = example("work.json")
        for kind, record, kept in (("sample", sample(0), 2 * DAY), ("work", work, 7 * DAY), ("event", {"machine": "hil", "kind": "disk", "text": "x"}, 365 * DAY)):
            for age, good in ((kept, True), (kept + 1, False)):
                with self.subTest(kind=kind, age=age):
                    self.assertEqual(not self.refused(kind, {**record, "at": NOW - age}), good)
        self.assertEqual(store.KEPT[10], 2 * DAY)

    def test_a_wrong_start_of_a_process_becomes_null_and_the_record_stays(self):
        work = example("work.json")
        for at, shown in ((NOW + DAY, NOW + DAY), (NOW + DAY + 1, None), (0, 0), (-1, None)):
            work["groups"][0]["started_at"] = work["groups"][0]["processes"][0]["started_at"] = work["groups"][0]["login"]["at"] = at
            group = fields.clean("work", fields.WORK, work, NOW)["groups"][0]
            self.assertEqual([group["started_at"], group["processes"][0]["started_at"], group["login"]["at"]], [shown] * 3)


class Jobs(unittest.TestCase):
    def setUp(self):
        self.running = Running(self)
        self.store = self.running.store

    def numbers(self, query=""):
        return [int(j["id"].removeprefix("hil-")) for j in self.running.get("/api/v1/jobs" + query)[1]["jobs"]]

    def add(self, *jobs):
        self.assertEqual(self.store.add(jobs[0]["machine"], None, [("job", j) for j in jobs], NOW), [])

    def ended(self, number, at, **fields):
        return job(number, state="finished", filed_at=at - 10, started_at=at - 9, ended_at=at, **fields)

    def test_a_job_stays_two_years(self):
        self.add(self.ended(1, NOW - 730 * DAY - 1), self.ended(2, NOW - 730 * DAY + 1), job(3, filed_at=NOW - 800 * DAY))
        self.store.drop_old(NOW)
        self.assertEqual(self.numbers(), [2, 3])

    def test_each_machine_keeps_its_last_jobs(self):
        self.add(*(self.ended(n, NOW - 1000 + n) for n in range(1, 9)), job(20, filed_at=NOW - 5000))
        other = {**self.ended(1, NOW - 9000), "id": "jet-sone-1", "machine": "jet-sone"}
        self.add(other)
        with mock.patch.object(store, "JOBS", 4):
            self.store.drop_old(NOW)
        # The one that runs stays, although it is the oldest. The other machine loses nothing.
        self.assertEqual(self.numbers("?machine=hil"), [8, 7, 6, 20])
        self.assertIsNotNone(self.store.job("jet-sone-1"))

    def test_the_logs_of_old_jobs_go_before_the_jobs(self):
        log = random.Random(1).randbytes(20000).hex()
        self.add(*({**self.ended(n, NOW - 1000 + n, log_tail=log, command="bash x.sh"),
                    "units": {"total": 1, "done": 1, "failed": 0, "parallel": 1, "items": []}} for n in range(1, 9)))
        one = self.store.read("SELECT length(rest) FROM job LIMIT 1")[0][0]
        with mock.patch.object(store, "LOG_BYTES", int(3.5 * one)):
            self.store.drop_old(NOW)
        kept = {n: self.running.get(f"/api/v1/jobs/hil-{n}")[1] for n in range(1, 9)}
        self.assertEqual([n for n, j in kept.items() if j["log_tail"] == log], [6, 7, 8])
        self.assertEqual(kept[1]["log_tail"], "The server dropped this old log. It can still be on hil, in ~/lhre-jobs/430.\n")
        self.assertEqual((kept[1]["title"], kept[1]["units"]["items"]), (kept[8]["title"], []))

    def test_many_large_jobs_of_one_machine_take_nothing_from_the_others(self):
        long = {"reason": "r" * 400, "result": "s" * 400, "folder": "f" * 1000}
        self.store.add("jet-sone", None, [("sample", sample(NOW - 300 * DAY, machine="jet-sone"))], NOW)
        self.add(*(self.ended(n, NOW - 1000 + n, **long) for n in range(1, 101)))
        size = self.store.read("SELECT sum(length(body) + length(text)) FROM job")[0][0]
        with mock.patch.object(store, "JOB_BYTES", int(size * 0.505)):
            self.store.drop_old(NOW)
        self.assertEqual(self.store.read("SELECT count(*), min(filed_at) > ? FROM job", NOW - 1000 + 40), [(50, 1)])
        self.assertEqual(self.store.read("SELECT count(*) FROM load WHERE machine = 'jet-sone'"), [(1,)])

    def test_marks_events_work_and_samples_have_a_limit_too(self):
        event = {"machine": "hil", "kind": "disk", "text": "x"}
        self.store.add("hil", None, [
            *(("mark", mark(from_at=NOW - n)) for n in range(9)), *(("event", {**event, "at": NOW - n}) for n in range(9)),
            *(("sample", sample(NOW - n, jobs={"hil-1": 0.1})) for n in range(9)),
            *(("work", {**example("work.json"), "at": NOW - 60 * n}) for n in range(9))], NOW)
        one = self.store.read("SELECT max(length(body)) FROM work")[0][0]
        with mock.patch.multiple(store, MARKS=4, EVENTS_HELD=5, ROWS=6, JOB_ROWS=7, WORK_BYTES=3 * one + 9):
            self.store.drop_old(NOW)
        for table, time_of, number in (("mark", "from_at", 4), ("event", "at", 5), ("load WHERE step = 10", "at", 6),
                                       ("job_load WHERE step = 10", "at", 7), ("work", "at", 3)):
            with self.subTest(table):
                self.assertEqual(self.store.read(f"SELECT count(*), max({time_of}) FROM {table}"), [(number, NOW)])

    def test_the_store_does_not_wait_an_hour_when_it_grows_fast(self):
        dice = random.Random(1)
        with mock.patch.multiple(store, GROWN=20000, JOBS=3):
            self.add(*(self.ended(n, NOW - 100 + n) for n in range(1, 5)))
            self.assertEqual(len(self.numbers()), 4)
            self.add(*(self.ended(n, NOW - 100 + n, command=dice.randbytes(20000).hex()) for n in range(5, 9)))
            self.assertEqual(self.numbers(), [8, 7, 6])


class Overview(unittest.TestCase):
    """agentd does not read a status of more than 8 MB, and then it knows nothing about the other machines."""

    def setUp(self):
        self.running = Running(self)

    def now(self):
        body = self.running.ask(self.running.site, "GET", "/api/v1/now")[2]
        return json.loads(body), len(body)

    def test_the_largest_records_of_a_machine_leave_a_small_answer(self):
        long = "\U0001f680" * 5000  # Four bytes for each letter.
        huge = job(title=long, person=long, agent=long, tool=long, command=long, folder=long, commit=long, image=long, reason=long, out=long, result=long,
                   log_tail=long, kind=long, refs=[long[:200]] * 900, after=[long[:200]] * 900, login={"at": NOW, "from": long, "person": long, "key": long},
                   notes=list(contract.NOTES), steps=[{"name": long[:300], "started_at": NOW, "ended_at": NOW, "exit_code": 1}] * 300,
                   actions=[{"at": NOW, "what": long[:50], "person": long[:500], "reason": long[:900]}] * 300,
                   other_load={"mean": 1, "max": 1, "jobs": [long[:900]] * 200}, end={"kind": "unknown", "low": None, "high": None, "basis": long})
        part = {"name": long[:300], "started_at": NOW, "ended_at": NOW, "exit_code": 1}
        huge["units"] = {"total": 9, "done": 9, "failed": 9, "parallel": 1, "items": [part] * 550}
        about = {**ABOUT, "role": long, "os": long, "cpu": long, "gpu": long, "version": long, "caps": {"ask": long, "max_threads": 1e999, "x": long}}
        disks = [{"mount": f"/{n}" + long[:900], "total": 100, "used": 99, "device": long[:900]} for n in range(200)]
        one = sample(NOW, disks=disks, temps={f"{n}{long[:300]}": 1 for n in range(90)}, gpu=[{"name": long[:900], "util": 1}] * 90, boot_id=long,
                     jobs={f"{n}{long[:300]}": 0 for n in range(300)})
        for number in range(1, 7):
            batch = {"machine": "hil", "about": about, "records": entries("job", [{**huge, "id": f"hil-{number}"}])}
            status, answer = self.running.post(json.dumps(batch, ensure_ascii=False).encode())
            self.assertEqual((status, answer["refused"]), (200, []))
        self.assertEqual(self.running.post({"machine": "hil", "about": about, "records": entries("sample", [one]) + entries(
            "mark", [mark(person=long, reason=long)])})[1]["refused"], [])
        overview, size = self.now()
        # Ten such machines still fit.
        self.assertLess(size, 800_000)
        machine = next(m for m in overview["machines"] if m["name"] == "hil")
        self.assertGreater(len(overview["jobs"]), 0)
        self.assertEqual(len(overview["jobs"]) + machine["more"], 6)
        self.assertIsNone(machine["caps"]["max_threads"])

    def test_very_many_jobs_are_cut_with_a_count(self):
        done = [job(n, state="finished", ended_at=NOW - n, exit_code=0) for n in range(1, 301)]
        unit = {"total": 1, "done": 1, "failed": 1, "parallel": 1, "items": [{"name": "x", "started_at": None, "ended_at": None, "exit_code": 1}]}
        done[298] = {**done[298], "state": "failed", "reason": "exit 2"}
        done[299] = {**done[299], "units": unit}
        line = [job(1000 + n, state="queued", started_at=None, filed_at=NOW - 1000 + n) for n in range(1, 31)]
        self.running.store.add("hil", None, [("job", j) for j in [*done, *line, job(2000)]], NOW)
        self.running.send("sample", sample(NOW))
        overview, _ = self.now()
        numbers = [int(j["id"][4:]) for j in overview["jobs"]]
        self.assertEqual(next(m for m in overview["machines"] if m["name"] == "hil")["more"], 131)
        self.assertEqual(next(m for m in overview["machines"] if m["name"] == "red-mesa")["more"], 0)
        # What runs, the line in its order, and then the newest. The two with a failure stay too.
        self.assertEqual(numbers, [2000, *range(1001, 1031), *range(1, 168), 299, 300])
        self.assertEqual({i["job"] for i in overview["attention"]}, {"hil-299", "hil-300"})
        self.assertEqual(len(self.running.get("/api/v1/jobs?limit=500")[1]["jobs"]), 331)

    def test_of_a_very_long_line_the_first_ones_stay(self):
        line = [job(n, state="queued", started_at=None, filed_at=NOW - n) for n in range(1, 251)]
        self.running.store.add("hil", None, [("job", j) for j in line], NOW)
        self.assertEqual([j["id"] for j in self.now()[0]["jobs"]], [f"hil-{n}" for n in range(250, 50, -1)])

    def test_very_many_faults_are_cut_with_a_count(self):
        self.running.store.add("hil", None, [("job", job(n, state="failed", ended_at=NOW - n, reason="x")) for n in range(1, 81)], NOW)
        self.running.store.add("jet-sone", None, [("job", {**job(1, state="stopped", machine="jet-sone", ended_at=NOW - 9000), "id": "jet-sone-1", "units": {
            "total": 2, "done": 2, "failed": 1, "parallel": 1, "items": []}})], NOW)
        items = self.now()[0]["attention"]
        self.assertEqual([i["job"] for i in items if i["level"] == "bad"], [f"hil-{n}" for n in range(1, 51)])
        self.assertEqual([(i["machine"], i["text"]) for i in items if i["level"] == "look"], [("hil", "30 more things need a look"), ("jet-sone", "1 of 2 runs failed")])

    def test_a_list_has_short_commands_and_the_job_has_all_of_it(self):
        command = "bash " + "x" * 3000
        self.running.send("job", job(command=command))
        for shown in (self.now()[0]["jobs"][0], self.running.get("/api/v1/jobs")[1]["jobs"][0]):
            self.assertEqual(shown["command"], command[:399] + "…")
        self.assertEqual(self.running.get("/api/v1/jobs/hil-430")[1]["command"], command)

    def test_a_page_of_a_list_has_a_size(self):
        self.running.store.add("hil", None, [("job", job(n, filed_at=NOW - n, folder="f" * 1000)) for n in range(1, 41)], NOW)
        with mock.patch.object(store, "PAGE_BYTES", 50_000):
            seen, before = [], ""
            while before is not None and len(seen) < 99:
                page = self.running.get(f"/api/v1/jobs?limit=500{before and '&before=' + before}")[1]
                self.assertLess(len(json.dumps(page["jobs"], ensure_ascii=False)), 60_000)
                seen += [j["id"] for j in page["jobs"]]
                before = page["before"]
        self.assertEqual(seen, [f"hil-{n}" for n in range(1, 41)])


class Chart(unittest.TestCase):
    def test_a_machine_with_very_many_names_of_jobs_makes_no_endless_answer(self):
        running = Running(self)
        running.store.add("hil", None, [("sample", sample(NOW - 60 * n, filed=1, jobs={f"hil-{n}{k:02}": 0.01 for k in range(20)})) for n in range(1, 41)], NOW)
        with mock.patch.object(store, "LOAD_PARTS", 300):
            _, parts = running.store.load("hil", 60, 60, NOW - 3600, NOW)
            load = running.view.load("hil", NOW - 3600)
        self.assertEqual(len(parts), 300)
        self.assertEqual((len(load["by_job"]), load["busy"].count(1.5)), (20, 40))


class Batches(unittest.TestCase):
    def setUp(self):
        self.running = Running(self)

    def test_a_batch_has_at_most_two_thousand_records(self):
        for number, status in ((ingest.RECORDS, 200), (ingest.RECORDS + 1, 413)):
            log = io.StringIO()
            with contextlib.redirect_stderr(log):
                self.assertEqual(self.running.post({"machine": "hil", "records": [{}] * number})[0], status)
            # One line for each would fill the disk of the server.
            self.assertLess(len(log.getvalue().splitlines()), 13)
        self.assertEqual(ingest.RECORDS, 2000)

    def test_the_reasons_are_short_and_one_line(self):
        log = io.StringIO()
        with contextlib.redirect_stderr(log):
            answer = self.running.post({"machine": "hil", "records": entries("event", [{"machine": "x\n" * 10**6}]) + entries("job", [{**job(), "id": "y" * 10**6}])})[1]
        self.assertTrue(all(len(text) <= 320 for text in answer["refused"]), [len(t) for t in answer["refused"]])
        self.assertLess(len(log.getvalue()), 2000)

    def test_a_number_that_json_cannot_carry_is_unknown(self):
        """1e999 is good JSON, and Python writes it as Infinity, which no browser can read."""
        text = json.dumps({"machine": "hil", "about": {**ABOUT, "caps": {"max_threads": 7777}}, "records": entries("job", [job(exit_code=8888, used={
            "cpu_seconds": 9999, "memory_peak": 6666, "disk_written": 1})])})
        for digits, number in (("7777", "1e999"), ("8888", "-1e999"), ("9999", "9" * 400), ("6666", "9" * 5000)):
            self.assertEqual(text.count(digits), 1)
            text = text.replace(digits, number)
        status, answer = self.running.post(text.encode())
        self.assertEqual((status, answer["refused"]), (200, []))
        body = self.running.ask(self.running.site, "GET", "/api/v1/now")[2]
        overview = json.loads(body, parse_constant=self.fail)
        self.assertEqual(overview["jobs"][0]["used"], {"cpu_seconds": None, "memory_peak": None, "disk_written": 1})
        self.assertIsNone(overview["jobs"][0]["exit_code"])
        self.assertIsNone(next(m for m in overview["machines"] if m["name"] == "hil")["caps"]["max_threads"])

    def test_a_wrong_about_does_not_stop_the_records(self):
        """push sends the same `about` with each batch. So a refused batch would wait for ever."""
        for wrong in (5, {"cpu": 5}, {"caps": [1]}, {"takes_jobs": "yes"}):
            with self.subTest(wrong):
                status, answer = self.running.post({"machine": "hil", "about": wrong, "records": entries("sample", [sample(NOW)])})
                self.assertEqual((status, len(answer["refused"])), (200, 1))
                self.assertTrue(answer["refused"][0].startswith("about"))
        self.assertIsNone(self.running.store.machines()["hil"]["about"])
        self.assertIsNotNone(self.running.store.machines()["hil"]["sample"])


class Ends(unittest.TestCase):
    """A record that says that a job ended comes once. If the server refuses it, the job runs for ever."""

    def test_only_four_fields_can_refuse_a_job(self):
        part = {"name": "gate", "started_at": NOW - 9, "ended_at": NOW - 5, "exit_code": 1}
        whole = job(state="finished", ended_at=NOW, rev=8, steps=[part], actions=[{"at": NOW, "what": "stop", "person": "x", "reason": "y"}],
                    other_load={"mean": 1, "max": 2, "jobs": ["hil-1"]}, after=["hil-1"], notes=["stalled"])
        whole["units"] = {"total": 2, "done": 2, "failed": 1, "parallel": 1, "items": [part]}
        running, others = Running(self), ("absent", None, "x", "", -5, 0.5, 5 * 10**9, 1e999, 10**18, True, [], {}, [None], {"tag": "meta"}, "x" * 10**5)

        def paths(value):
            for key in value if isinstance(value, dict) else range(len(value)):
                yield [key]
                if isinstance(value[key], (dict, list)):
                    yield from ([key, *more] for more in paths(value[key]))

        tried = 0
        for path in paths(whole):
            if path[0] in ("id", "machine", "state", "filed_at"):
                continue
            for other in others:
                wrong = copy.deepcopy(whole)
                place = wrong
                for step in path[:-1]:
                    place = place[step]
                if other == "absent":
                    del place[path[-1]]
                else:
                    place[path[-1]] = other
                tried += 1
                with self.subTest(path=path, other=str(other)[:20]):
                    good = ingest.check({"kind": "job", "record": wrong}, "hil", {"hil": False}, NOW)
                    running.store.writer.execute("DELETE FROM job")
                    running.store.add("hil", None, [("job", job(rev=7)), good], NOW)
                    shown = running.view.job("hil-430")
                    # A number below the last `rev` is an old record. Nobody can see that it is a wrong one.
                    if not (path == ["rev"] and other in (-5, 0.5) and shown["state"] == "running"):
                        self.assertEqual(shown["state"], "finished")
                        self.assertIsNotNone(shown["ended_at"])
                    json.dumps(shown, allow_nan=False)
        self.assertGreater(tried, 800)

    def test_the_two_cases_of_the_review(self):
        running = Running(self)
        running.send("job", job(rev=1))
        step = {"name": "scoring", "started_at": NOW - 9, "ended_at": NOW, "exit_code": 5000000000}
        running.send("job", job(rev=2, state="failed", ended_at=NOW, steps=[step], reason="step scoring exited"))
        shown = running.get("/api/v1/jobs/hil-430")[1]
        self.assertEqual((shown["state"], shown["steps"]), ("failed", [{**step, "exit_code": None}]))
        running.send("job", job(431, end={"kind": "estimate", "low": NOW, "high": NOW + 10**9, "basis": "1 earlier run"}))
        self.assertEqual(running.get("/api/v1/jobs/hil-431")[1]["end"], contract.UNKNOWN_END)

    def test_a_job_that_ended_at_an_impossible_time_has_ended(self):
        running = Running(self)
        running.send("job", job(1, state="finished", ended_at=NOW + 10 * DAY), job(2, state="finished", ended_at=None), job(3, ended_at=NOW - 5))
        shown = {j["id"]: (j["state"], j["ended_at"]) for j in running.get("/api/v1/now")[1]["jobs"]}
        self.assertEqual(shown, {"hil-1": ("finished", NOW), "hil-2": ("finished", NOW), "hil-3": ("running", None)})


class Flood(unittest.TestCase):
    """One token must not push out the load of the others."""

    def setUp(self):
        self.running = Running(self)
        self.store = self.running.store

    def test_samples_with_new_names_leave_little(self):
        """In the review, 10,000 samples with old times and 20 new names in each left 64 MB."""
        for apart in (3000, 1):
            taken, names = 0, iter(range(10**9))
            running = Running(self)
            for start in range(0, 4000, 2000):
                samples = [sample(NOW - apart * (start + n), jobs={f"hil-{next(names)}": 0.01 for _ in range(20)}) for n in range(2000)]
                status, answer = running.post({"machine": "hil", "records": entries("sample", samples)})
                self.assertEqual(status, 200)
                taken += 2000 - len(answer["refused"])
            with mock.patch.object(store, "JOB_ROWS", 9000):
                running.store.drop_old(NOW)
            with self.subTest(apart=apart):
                self.assertEqual(taken, min(4000, 2 * DAY // apart + 1))
                for step in (60, 600):
                    rows = running.store.read("SELECT count(*) FROM load WHERE step = ?", step)[0][0]
                    self.assertEqual(running.store.read("SELECT count(*) FROM job_load WHERE step = ?", step), [(20 * rows,)])
                self.assertLess(running.store.size(), 4 * 10**6)

    def test_the_parts_of_jobs_have_a_limit_at_each_step(self):
        self.store.add("hil", None, [("sample", sample(NOW - 600 * n, jobs={f"hil-{k}": 1 for k in range(1, 6)})) for n in range(20)], NOW)
        with mock.patch.multiple(store, JOB_ROWS=15, ROWS=8):
            self.store.drop_old(NOW)
        for step in (10, 60, 600):
            with self.subTest(step):
                self.assertEqual(self.store.read("SELECT count(*), max(at) FROM job_load WHERE step = ?", step), [(15, NOW // step * step)])
                self.assertEqual(self.store.read("SELECT count(*) FROM load WHERE step = ?", step), [(8,)])

    def test_of_many_jobs_in_ten_minutes_the_largest_stay(self):
        """Each sample has at most 20 jobs, but ten minutes can have many more."""
        samples = [sample(NOW + 10 * n, jobs={f"hil-{100 * n + k}": n + k / 100 for k in range(20)}) for n in range(1, 6)]
        self.store.add("hil", None, [("sample", s) for s in samples], NOW)
        for step in (60, 600):
            rows = self.store.read("SELECT job, round(total, 2) FROM job_load WHERE step = ? ORDER BY total", step)
            self.assertEqual(rows, [(f"hil-{500 + k}", 5 + k / 100) for k in range(20)])

    def test_over_the_limit_the_machine_that_holds_the_most_gives_first(self):
        dice = random.Random(4)
        quiet = [("sample", sample(NOW - 30 * DAY * n, machine="jet-sone")) for n in range(1, 12)]
        self.store.add("jet-sone", None, [*quiet, ("job", {**job(machine="jet-sone", filed_at=NOW - 20000, log_tail=dice.randbytes(9000).hex()), "id": "jet-sone-1"})], NOW)
        loud = [("sample", sample(NOW - 600 * n)) for n in range(1, 4000)]
        work = [("work", {**example("work.json"), "at": NOW - 3600 * n, "x": dice.randbytes(3000).hex()}) for n in range(1, 150)]
        logs = [("job", job(n, filed_at=NOW - 9000 + n, log_tail=dice.randbytes(30000).hex())) for n in range(1, 31)]
        self.store.add("hil", None, [*loud, *work, *logs], NOW)
        self.assertGreater(self.store.held_by("hil"), 5 * self.store.held_by("jet-sone"))
        self.store.drop_old(NOW)
        before = self.store.read("SELECT count(*) FROM load WHERE machine = 'jet-sone'")
        size = self.store.size()
        # The estimate is near the truth, which has also the overhead of SQLite.
        self.assertTrue(0.75 * size < self.store.held_by("hil") + self.store.held_by("jet-sone") < 1.1 * size)
        # First its old load and work, and then its logs. Its newest day and its jobs stay.
        for limit, logs_kept in ((0.85, 30), (0.5, 15)):
            self.store.drop_old(NOW, limit=int(size * limit))
            self.assertLessEqual(self.store.size(), size * limit)
            self.assertEqual(self.store.read("SELECT count(rest), count(*) FROM job WHERE machine = 'hil'"), [(logs_kept, 30)])
        self.assertIsNotNone(self.store.read("SELECT rest FROM job WHERE id = 'hil-30'")[0][0])
        self.assertGreaterEqual(self.store.read("SELECT count(*) FROM load WHERE machine = 'hil' AND step = 600")[0][0], DAY // 600 - 1)
        self.assertEqual(self.store.read("SELECT count(*) FROM load WHERE machine = 'jet-sone'"), before)
        self.assertIsNotNone(self.store.read("SELECT rest FROM job WHERE id = 'jet-sone-1'")[0][0])

    def test_work_counts_for_the_machine_that_holds_it(self):
        text = random.Random(5).randbytes(20000).hex()
        self.store.add("hil", None, [("work", {**example("work.json"), "x": text})], NOW)
        self.assertGreater(self.store.held_by("hil"), 20000)
        self.assertEqual(self.store.held_by("jet-sone"), 0)

    def test_when_nothing_is_left_to_drop_it_says_so_and_stops(self):
        self.store.add("hil", None, [("sample", sample(NOW))], NOW)
        log = io.StringIO()
        with contextlib.redirect_stderr(log):
            self.store.drop_old(NOW, limit=1)
        self.assertIn("nothing old is left to drop", log.getvalue())


class Connections(unittest.TestCase):
    """Any computer of the tailnet can open connections, and all users of one computer share its address."""

    def setUp(self):
        self.running = Running(self)
        self.door, self.site = self.running.door, self.running.site

    def open(self, sends=b"", server=None):
        connection = socket.create_connection(("127.0.0.1", (server or self.door).server_port), timeout=10)
        self.addCleanup(connection.close)
        connection.sendall(sends)
        return connection

    def wait_for(self, number, server=None):
        for _ in range(500):
            if len((server or self.door).open) == number:
                return
            time.sleep(0.01)
        self.fail(f"{len((server or self.door).open)} and not {number}")

    def wait_for_rest(self):
        """The answer comes before the server puts the connection at the end of its list."""
        for _ in range(500):
            with self.door.open_lock:
                if not any(visit.busy for visit in self.door.open.values()):
                    return
            time.sleep(0.01)
        self.fail("a connection is still busy")

    def ask(self, connection, token="hil"):
        """A batch on an open connection. Returns the first line of the answer."""
        body = json.dumps({"machine": token, "records": []})
        connection.sendall(f"POST /ingest HTTP/1.1\r\nAuthorization: Bearer {TOKENS[token]}\r\nContent-Length: {len(body)}\r\n\r\n{body}".encode())
        answer = http.client.HTTPResponse(connection)
        answer.begin()
        answer.read()
        return answer.status

    def test_idle_connections_do_not_silence_a_machine(self):
        """Six of them did, and all users of a machine and its containers can open them."""
        for number in (6, 48, 60):
            held = [self.open() for _ in range(number)]
            for _ in range(3):
                self.assertEqual(self.running.post({"machine": "hil", "records": []})[0], 200, number)
            for connection in held:
                connection.close()

    def test_the_oldest_without_a_token_goes_first(self):
        self.door.most = 4
        known = self.open()
        self.assertEqual(self.ask(known), 200)
        old, newer, newest = self.open(), self.open(), self.open()
        self.wait_for(4)
        last = self.open()
        self.assertEqual(old.recv(1), b"")
        self.wait_for(4)
        # The one with a token stays, and the newer ones can still show theirs.
        for connection in (known, newer, newest, last):
            self.assertEqual(self.ask(connection, "jet-sone" if connection is last else "hil"), 200)

    def test_the_address_with_the_most_gives_first(self):
        """Another machine that connects now must keep its time to show a token."""
        visits = {"first": listen.Visit("100.64.0.9"), **{f"many{n}": listen.Visit("100.64.0.1") for n in range(3)}, "other": listen.Visit("100.64.0.9")}
        closed = []
        with mock.patch.object(self.door, "open", visits), mock.patch.object(self.door, "_close", lambda request: closed.append(request) or True):
            self.assertTrue(self.door._make_room())
        self.assertEqual(closed, ["many0"])

    def test_one_token_has_four(self):
        held = [self.open() for _ in range(6)]
        for connection in held:
            self.assertEqual(self.ask(connection), 200)
            self.wait_for_rest()
        other = self.open()
        self.assertEqual(self.ask(other, "jet-sone"), 200)
        self.assertEqual([connection.recv(1) for connection in held[:2]], [b"", b""])
        self.wait_for(5)
        for connection in (*held[2:], other):
            self.assertEqual(self.ask(connection, "jet-sone" if connection is other else "hil"), 200)

    def test_the_tunnel_gets_through_to_the_site(self):
        for sends in (b"", b"GET / HTTP/1.1\r\nHost: x\r\n\r\n" ):
            with self.subTest(sends):
                # Once without a word, and once signed in and idle, as the tunnel leaves them.
                held = [self.open(sends, self.site) for _ in range(listen.SITE_CONNECTIONS)]
                self.wait_for(listen.SITE_CONNECTIONS, self.site)
                for connection in held if sends else []:
                    self.assertTrue(connection.recv(10))
                for _ in range(3):
                    self.assertEqual(self.running.get("/api/v1/now")[0], 200)
                for connection in held:
                    connection.close()
                self.wait_for(0, self.site)

    def test_a_connection_that_works_on_a_request_is_not_closed(self):
        self.site.most = 2
        begun, go_on = threading.Semaphore(0), threading.Event()
        self.running.view.me = lambda email: begun.release() or go_on.wait(10) and {}
        busy = [self.open(b"GET /api/v1/me HTTP/1.1\r\nHost: x\r\n\r\n", self.site) for _ in range(2)]
        for _ in busy:
            self.assertTrue(begun.acquire(timeout=10))
        self.assertEqual(self.open(server=self.site).recv(1), b"")
        go_on.set()
        for connection in busy:
            self.assertIn(b"200 OK", connection.recv(100))

    def test_the_threads_fit_into_the_unit(self):
        self.assertLess(listen.SITE_CONNECTIONS + listen.MACHINE_CONNECTIONS, 120)
        self.assertEqual((self.site.most, self.door.most, self.door.each), (listen.SITE_CONNECTIONS, listen.MACHINE_CONNECTIONS, 4))

    def test_who_sends_no_token_in_time_is_closed(self):
        with mock.patch.object(listen.Ingest, "HEAD", 0.3), contextlib.redirect_stderr(io.StringIO()):
            start = time.monotonic()
            silent, slow = self.open(), self.open(b"POST /ingest HTTP/1.1\r\n")
            # One letter at a time does not buy more time.
            with contextlib.suppress(ConnectionError):
                while time.monotonic() - start < 5:
                    slow.sendall(b"X")
                    time.sleep(0.05)
                    if not self.door.open:
                        break
            self.assertEqual(silent.recv(1), b"")
            self.wait_for(0)
            self.assertLess(time.monotonic() - start, 3)
        self.assertLessEqual(listen.Ingest.HEAD, 10)

    def test_who_has_a_token_gets_time_for_the_body(self):
        body = b'{"machine": "hil", "records": []}'
        head = f"POST /ingest HTTP/1.1\r\nAuthorization: Bearer {TOKENS['hil']}\r\nContent-Length: {len(body)}\r\n\r\n".encode()
        with mock.patch.object(listen.Ingest, "HEAD", 0.3):
            connection = self.open(head)
            time.sleep(0.6)
            connection.sendall(body)
            self.assertIn(b"200 OK", connection.recv(100))


if __name__ == "__main__":
    unittest.main()
