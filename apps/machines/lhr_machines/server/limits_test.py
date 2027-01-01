"""What a machine, or somebody who has its token, cannot do to the answers about all the others."""

import contextlib
import io
import json
import random
import socket
import time
import unittest
from unittest import mock

from lhr_machines import contract
from lhr_machines.server import fields, ingest, listen, store
from lhr_machines.server.for_tests import ABOUT, NOW, TOKENS, Running, entries, example, job, mark, sample, sent

DAY = 86400
YEARS = 2 * 366 * DAY


class Fields(unittest.TestCase):
    """The table against the contract, so that a new field is not lost without a word."""

    def test_the_table_has_each_field_of_a_job(self):
        new = contract.new_job()
        self.assertEqual(set(fields.JOB), set(new))
        for part in ("needs", "used", "end"):
            self.assertEqual(set(fields.JOB[part]), set(new[part]), part)

    def test_the_examples_lose_nothing(self):
        for name in ("job.json", "job_failed.json"):
            self.assertEqual(fields.clean("job", fields.JOB, example(name), NOW), example(name))
        self.assertEqual(fields.clean("sample", fields.SAMPLE, example("sample.json"), NOW), sent("sample.json"))
        self.assertEqual(fields.clean("work", fields.WORK, example("work.json"), NOW), {**sent("work.json"), "folders": None})
        for machine in example("now.json")["machines"]:
            shown = {k: v for k, v in machine["mark"].items()}
            self.assertEqual(fields.clean("mark", fields.MARK, {**shown, "from_at": NOW}, NOW) | {"from_at": shown["from_at"]},
                             {"schema": None, "via": None, **shown})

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
    """`lhr run --ends +99999999d` broke the site, the command and the bot."""

    def setUp(self):
        self.running = Running(self)

    def refused(self, kind, record):
        status, answer = self.running.post({"machine": "hil", "records": entries(kind, [record])})
        self.assertEqual(status, 200)
        return answer["refused"]

    def test_an_end_is_at_most_two_years_away(self):
        for at, good in ((NOW + YEARS, True), (NOW + YEARS + 1, False), (NOW + 99999999 * DAY, False), (-1, False)):
            for side in ("low", "high"):
                end = {"kind": "declared", "low": NOW, "high": NOW, "basis": None, side: at}
                with self.subTest(at=at, side=side):
                    self.assertEqual(not self.refused("job", job(1, rev=int(time.time_ns() % 10**9), end=end)), good)
            with self.subTest(at=at):
                self.assertEqual(not self.refused("mark", mark(until_at=at, until_kind="approximate")), good)
        self.assertEqual(self.refused("job", job(1, end={"kind": "declared", "low": None, "high": NOW + YEARS + 9, "basis": None})),
                         ["record 0: job end.high is more than 2 years away"])

    def test_a_wrong_start_of_a_process_becomes_null_and_the_record_stays(self):
        work = example("work.json")
        for at, shown in ((NOW + DAY, NOW + DAY), (NOW + DAY + 1, None), (0, 0), (-1, None)):
            work["groups"][0]["started_at"] = work["groups"][0]["processes"][0]["started_at"] = work["groups"][0]["login"]["at"] = at
            group = fields.clean("work", fields.WORK, work, NOW)["groups"][0]
            self.assertEqual([group["started_at"], group["processes"][0]["started_at"], group["login"]["at"]], [shown] * 3)

    def test_what_happened_is_not_in_the_future(self):
        unit = {"total": 1, "done": 1, "failed": 0, "parallel": 1}
        for at, good in ((NOW + DAY, True), (NOW + DAY + 1, False)):
            part = {"name": "x", "started_at": NOW, "ended_at": at, "exit_code": 0}
            for number, change in enumerate(({"filed_at": at}, {"started_at": at}, {"state": "finished", "ended_at": at}, {"steps": [part]},
                                             {"actions": [{"at": at, "what": "stop", "person": "x", "reason": "y"}]})):
                with self.subTest(change):
                    self.assertEqual(not self.refused("job", job(10 * good + number, **change)), good)
            self.assertEqual(not self.refused("job", {**job(50 + good), "units": {**unit, "items": [part]}}), good)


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
        self.assertEqual(kept[1]["log_tail"], "The server dropped this old log. It can still be on hil, in ~/lhr-jobs/430.\n")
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
        with mock.patch.multiple(store, MARKS=4, EVENTS_HELD=5, SAMPLES=6, WORK_BYTES=3 * one + 9):
            self.store.drop_old(NOW)
        for table, time_of, number in (("mark", "from_at", 4), ("event", "at", 5), ("load WHERE step = 10", "at", 6),
                                       ("job_load WHERE step = 10", "at", 6), ("work", "at", 3)):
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


class Connections(unittest.TestCase):
    """Each connection to the door of the machines has a thread. Any computer of the tailnet can open one."""

    def setUp(self):
        self.running = Running(self)
        self.door = self.running.door

    def open(self, sends=b""):
        connection = socket.create_connection(("127.0.0.1", self.door.server_port), timeout=10)
        self.addCleanup(connection.close)
        connection.sendall(sends)
        return connection

    def wait_for(self, number):
        for _ in range(500):
            if self.door.held.total() == number:
                return
            time.sleep(0.01)
        self.fail(f"{self.door.held} and not {number}")

    def test_one_address_has_six_and_the_seventh_is_closed(self):
        held = [self.open() for _ in range(listen.EACH_MACHINE)]
        self.wait_for(6)
        self.assertEqual(self.open().recv(1), b"")
        held.pop().close()
        self.wait_for(5)
        self.assertEqual(self.running.post({"machine": "hil", "records": []})[0], 200)

    def test_all_addresses_together_have_a_limit(self):
        self.door.each, self.door.most = 100, 3
        held = [self.open() for _ in range(3)]
        self.wait_for(3)
        self.assertEqual(self.open().recv(1), b"")
        for connection in held:
            connection.close()
        self.wait_for(0)
        self.assertEqual(self.door.held, {})
        # The unit allows 128 tasks.
        self.assertLess(listen.SITE_CONNECTIONS + listen.MACHINE_CONNECTIONS, 120)

    def test_who_sends_no_token_in_time_is_closed(self):
        with mock.patch.object(listen.Ingest, "HEAD", 0.3), contextlib.redirect_stderr(io.StringIO()):
            start = time.monotonic()
            silent, slow = self.open(), self.open(b"POST /ingest HTTP/1.1\r\n")
            # One letter at a time does not buy more time.
            with contextlib.suppress(ConnectionError):
                while time.monotonic() - start < 5:
                    slow.sendall(b"X")
                    time.sleep(0.05)
                    if self.door.held.total() == 0:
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
